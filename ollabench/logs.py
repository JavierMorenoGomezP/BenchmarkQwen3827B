import json
import re
import subprocess

DRIVER = re.compile(r"failed to pin framebuffer|not enough memory for command submission|"
                    r"REG_WAIT|GPU (?:reset|fault|hang)|ring .*timeout|amdgpu.*(?:timeout|fault|error)|"
                    r"VM_L2_PROTECTION_FAULT|page fault.*gpu", re.I)
OOM = re.compile(r"oom.kill|out of memory|killed process|memory cgroup out of memory", re.I)
INTEREST = re.compile(r"amdgpu|gpu memory|drm.*error|cache|flash.att|offload|rocm|vulkan|"
                      r"library=|context|truncat|error|memory|\b500\b|runner|parallel", re.I)


def classify(message):
    if DRIVER.search(message):
        return "driver"
    if OOM.search(message):
        return "oom"
    if re.search(r"truncat(?:ing|ed).*(prompt|input)", message, re.I):
        return "truncation"
    if INTEREST.search(message):
        return "diagnostic"


def journal(since=None, previous=False):
    args = ["journalctl", "--no-pager", "-q", "-o", "json", "-b", "-1" if previous else "0",
            "--output-fields=MESSAGE,_SYSTEMD_UNIT,_TRANSPORT,_COMM"]
    if since is not None:
        args += ["--since", f"@{since:.6f}"]
    if previous:
        args += ["-n", "20000"]
    args += ["_TRANSPORT=kernel", "+", "_SYSTEMD_UNIT=ollama.service", "+",
             "_COMM=ollama", "+", "_COMM=gnome-shell"]
    try:
        proc = subprocess.run(args, timeout=8 if previous else 2, capture_output=True, text=True)
        if proc.returncode:
            return [], proc.stderr.strip() or "journal unavailable"
        events = []
        for line in proc.stdout.splitlines():
            item = json.loads(line)
            msg = str(item.get("MESSAGE", ""))
            kind = classify(msg)
            if kind:
                events.append(dict(ts=int(item["__REALTIME_TIMESTAMP"]) / 1e6,
                                   source=item.get("_COMM") or item.get("_TRANSPORT"),
                                   kind=kind, message=msg[:2048]))
        return events, proc.stderr.strip() or None
    except (OSError, subprocess.SubprocessError, ValueError, KeyError) as exc:
        return [], str(exc)
