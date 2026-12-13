from .hardware import GIB


class Watchdog:
    def __init__(self, cfg):
        self.cfg = cfg
        self.counts = {}

    def inspect(self, data):
        c = self.cfg
        if data.get("ram_available") is None or not data.get("vram_total") or data.get("vram") is None:
            return [], "Required RAM or dedicated VRAM monitoring unavailable"
        free = (data["vram_total"] - data["vram"]) / GIB
        limits = [
            ("available RAM GiB", data["ram_available"] / GIB, c.ram_warn_gib, c.ram_critical_gib),
            ("free VRAM GiB", free, c.vram_warn_gib, c.vram_critical_gib),
            ("GPU C", data.get("temp_c"), c.gpu_warn_c, c.gpu_critical_c),
            ("iGPU C", data.get("igpu_temp_c"), c.gpu_warn_c, c.gpu_critical_c),
            ("memory PSI full avg10", data.get("psi_full_avg10"), c.psi_warn_pct, c.psi_critical_pct)]
        warnings = []
        for name, value, warn, critical in limits:
            sign = 1 if critical > warn else -1
            if value is not None and sign * value >= sign * critical:
                return warnings, f"Critical {name} {value:.2f}"
            if value is not None and sign * value >= sign * warn:
                warnings.append(f"{name} {value:.2f}")
                self.counts[name] = self.counts.get(name, 0) + 1
                if self.counts[name] >= c.warning_samples:
                    return warnings, f"Sustained warning {warnings[-1]}"
            else:
                self.counts[name] = 0
        return warnings, None
