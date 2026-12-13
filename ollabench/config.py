import ipaddress
import math
import re
import tomllib
from dataclasses import dataclass, fields
from pathlib import Path
from urllib.parse import urlsplit


# Prefix, PCI configuration field and expected AMD hwmon labels.
GPU_SENSORS = (("gpu", "dedicated", ("edge", "junction", "mem")),
               ("igpu", "integrated", ("edge",)))
THERMAL_KEYS = tuple(f"{prefix}_{label}" for prefix, _, labels in GPU_SENSORS for label in labels)


@dataclass(frozen=True)
class Config:
    endpoint: str = "http://127.0.0.1:11434"
    model: str = "qwen3.8:27b"
    dedicated: str = "0000:03:00.0"
    integrated: str = "0000:0e:00.0"
    contexts: tuple = (4096, 8192, 16384, 32768, 49152, 65536, 98304, 131072)
    occupancy: tuple = (10, 50, 80, 90)
    outputs: tuple = (512, 2048, 4096)
    template_tokens: int = 128
    seed: int = 7900
    endurance_minutes: tuple = (10, 30, 60)
    gpu_layers: int = 24
    sample_seconds: float = 1.0
    request_seconds: float = 300
    release_seconds: float = 3
    warning_samples: int = 3
    ram_warn_gib: float = 6
    ram_critical_gib: float = 4
    vram_warn_gib: float = 3
    vram_critical_gib: float = 2
    gpu_edge_warn_c: float = 80
    gpu_edge_critical_c: float = 90
    gpu_junction_warn_c: float = 100
    gpu_junction_critical_c: float = 105
    gpu_mem_warn_c: float = 90
    gpu_mem_critical_c: float = 100
    igpu_edge_warn_c: float = 85
    igpu_edge_critical_c: float = 95
    thermal_missing_samples: int = 3
    psi_warn_pct: float = 5
    psi_critical_pct: float = 20

    def __post_init__(self):
        for f in fields(self):
            v = getattr(self, f.name)
            if f.type is tuple:
                if (not isinstance(v, (list, tuple)) or not v or
                        any(type(x) is not int or x <= 0 for x in v)):
                    raise ValueError(f"{f.name} requires positive integers")
                object.__setattr__(self, f.name, tuple(sorted(set(v))))
            elif f.type is str:
                if not isinstance(v, str) or not v:
                    raise ValueError(f"Invalid {f.name}")
            elif (type(v) not in (int, float) or not math.isfinite(v) or v <= 0
                  or (f.type is int and type(v) is not int)):
                raise ValueError(f"Invalid {f.name}")
        u = urlsplit(self.endpoint)
        if (u.scheme != "http" or u.path not in ("", "/") or u.query or u.fragment
                or u.username is not None or not u.port
                or not ipaddress.ip_address(u.hostname).is_loopback or "%" in u.hostname):
            raise ValueError("Use a literal loopback HTTP address and port")
        if not re.fullmatch(r"[A-Za-z0-9._:/-]+", self.model) or "cloud" in self.model.lower():
            raise ValueError("Only a local model name is allowed")
        for pci in (self.dedicated, self.integrated):
            if not re.fullmatch(r"[a-f0-9]{4}:[a-f0-9]{2}:[01][a-f0-9]\.[0-7]", pci):
                raise ValueError("Expected lowercase PCI domain:bus:device.function")
        if self.integrated == self.dedicated or max(self.occupancy) >= 100:
            raise ValueError("Check PCI IDs and occupancy percentages")
        if not 0.1 <= self.sample_seconds <= 2 or self.template_tokens < 64:
            raise ValueError("Use 0.1–2s sampling and at least 64 template tokens")
        if not (self.ram_warn_gib > self.ram_critical_gib
                and self.vram_warn_gib > self.vram_critical_gib
                and all(getattr(self, k + "_warn_c") < getattr(self, k + "_critical_c")
                        for k in THERMAL_KEYS)
                and self.psi_warn_pct < self.psi_critical_pct <= 100):
            raise ValueError("Invalid warning/critical limit ordering")


def load(path):
    return Config(**tomllib.loads(Path(path).read_text())) if path else Config()
