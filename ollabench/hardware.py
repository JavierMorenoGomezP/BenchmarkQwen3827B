import errno
import os
import platform
import re
import shlex
import subprocess
from pathlib import Path

import psutil

from .config import GPU_SENSORS

PCI = Path("/sys/bus/pci/devices")
HWMON = Path("/sys/class/hwmon")
GIB = 1024**3


def read(path):
    try:
        return path.read_text(errors="replace").strip()
    except OSError:
        return None


def number(path, scale=1):
    try:
        raw = int(read(path))
        return raw / scale if scale != 1 else raw
    except (TypeError, ValueError):
        return None


def command(*args):
    try:
        result = subprocess.run(args, timeout=2, text=True, capture_output=True)
        return result.stdout.strip() if result.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        return None


def identity(pci):
    root = PCI / pci
    driver = root / "driver"
    return dict(pci=pci, vendor=read(root / "vendor"), device=read(root / "device"),
                driver=driver.resolve().name if driver.exists() else None,
                description=command("lspci", "-Dnn", "-s", pci),
                product=read(root / "product_name"),
                display_connectors=[p.parent.name.split("-", 1)[-1]
                                    for p in root.glob("drm/card*/card*-*/status")
                                    if read(p) == "connected"])


def hottest(root):
    values = [number(p, 1000) for p in root.glob("temp*_input")]
    return max((x for x in values if x is not None), default=None)


def temperature(path):
    try:
        return int(path.read_text().strip()) / 1000, "ok"
    except OSError as exc:
        return None, errno.errorcode.get(exc.errno, "read_error")
    except ValueError:
        return None, "invalid"


def gpu(pci, labels=("edge", "junction", "mem")):
    root = PCI / pci
    runtime = read(root / "power/runtime_status")
    # Ignore unrelated monitors. Never infer the sensor from its channel number.
    monitors = [p for p in sorted(root.glob("hwmon/hwmon*"))
                if read(p / "name") in ("amdgpu", None)]
    hw = next((p for p in monitors if read(p / "name") == "amdgpu"),
              monitors[0] if monitors else root)
    power = number(hw / "power1_average", 1e6)
    data = dict(pci=pci, runtime_status=runtime, fan_rpm=number(hw / "fan1_input"),
                vram=number(root / "mem_info_vram_used"), vram_total=number(root / "mem_info_vram_total"),
                gtt=number(root / "mem_info_gtt_used"), busy_pct=number(root / "gpu_busy_percent"),
                watts=power if power is not None else number(hw / "power1_input", 1e6))
    channels = {}
    for path in hw.glob("temp*_label"):
        label = (read(path) or "").lower()
        if label == "memory":
            label = "mem"
        if label in labels:
            channels.setdefault(label, []).append(path.name.removesuffix("_label"))
    for label in labels:
        matches = channels.get(label, [])
        value = critical = None
        status = "ambiguous_label" if matches else "missing_label"
        if len(matches) == 1:
            channel = matches[0]
            value, status = temperature(hw / (channel + "_input"))
            critical = number(hw / (channel + "_crit"), 1000)
        data[label + "_c"] = value
        data[label + "_status"] = status
        data[label + "_hw_critical_c"] = critical if critical is not None and critical > 0 else None
    return data


def pressure():
    result = {}
    for line in (read(Path("/proc/pressure/memory")) or "").splitlines():
        key, *fields = line.split()
        for item in fields:
            measure, value = item.split("=")
            result[f"psi_{key}_{measure}"] = float(value)
    return {f"psi_{k}_{m}": result.get(f"psi_{k}_{m}")
            for k in ("full", "some") for m in ("avg10", "avg60", "avg300", "total")}


def service():
    keys = ("CONTEXT_LENGTH", "NUM_PARALLEL", "MAX_LOADED_MODELS", "GPU_OVERHEAD",
            "MULTIUSER_CACHE", "FLASH_ATTENTION", "KV_CACHE_TYPE", "LLM_LIBRARY",
            "VULKAN", "KEEP_ALIVE", "SCHED_SPREAD", "NO_CLOUD", "PROMPT_CACHE")
    allowed = ["OLLAMA_" + k for k in keys] + ["ROCR_VISIBLE_DEVICES", "HIP_VISIBLE_DEVICES"]
    raw = command("systemctl", "show", "ollama.service", "-p", "Environment",
                  "-p", "MainPID", "-p", "ControlGroup")
    props = dict(x.split("=", 1) for x in (raw or "").splitlines() if "=" in x)
    pid = props.get("MainPID")
    environ = read(Path("/proc") / pid / "environ") if pid and pid.isdigit() else None
    fields = environ.split("\0") if environ else shlex.split(props.get("Environment", ""))
    env = dict(x.split("=", 1) for x in fields if "=" in x)
    group = props.get("ControlGroup") or "/system.slice/ollama.service"
    return dict(settings={key: env.get(key) for key in allowed},
                source="process" if environ else ("systemd" if raw else None),
                cgroup=group, backend=None)


def system(cfg):
    cpu = re.search(r"model name\s+: (.+)", read(Path("/proc/cpuinfo")) or "")
    return dict(os=platform.freedesktop_os_release().get("PRETTY_NAME"),
                kernel=platform.release(), cpu=cpu[1] if cpu else None, threads=psutil.cpu_count(),
                session=os.getenv("XDG_SESSION_TYPE"), dedicated=identity(cfg.dedicated),
                integrated=identity(cfg.integrated), service=service(),
                boot=read(Path("/proc/sys/kernel/random/boot_id")))


def junction_edge_delta(data):
    """Subtract paired readings at hwmon's millidegree resolution."""
    junction, edge = data.get("gpu_junction_c"), data.get("gpu_edge_c")
    return round(junction - edge, 3) if junction is not None and edge is not None else None


def sample(cfg, group):
    vm, swap = psutil.virtual_memory(), psutil.swap_memory()
    cg = Path("/sys/fs/cgroup") / group.lstrip("/")
    temps = [hottest(hw) for hw in HWMON.glob("hwmon*")
             if read(hw / "name") in ("k10temp", "zenpower", "coretemp")]
    data = dict(ram_total=vm.total, ram_used=vm.used, ram_available=vm.available,
                swap_total=swap.total, swap=swap.used, cpu_pct=psutil.cpu_percent(),
                cpu_temp_c=max((v for v in temps if v is not None), default=None),
                service=number(cg / "memory.current"), service_peak=number(cg / "memory.peak"),
                **pressure())
    for prefix, role, labels in GPU_SENSORS:
        for key, value in gpu(getattr(cfg, role), labels).items():
            # Keep existing memory, utilization and power column names.
            legacy = prefix == "gpu" and key in ("vram", "vram_total", "gtt", "busy_pct", "watts")
            data[key if legacy else f"{prefix}_{key}"] = value
    data["gpu_junction_edge_delta_c"] = junction_edge_delta(data)
    return data
