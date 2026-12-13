from contextlib import nullcontext

from .config import GPU_SENSORS, THERMAL_KEYS
from .hardware import GIB


class Watchdog:
    def __init__(self, cfg, caps=None):
        self.cfg = cfg
        self.counts = {}
        # A temporarily unreadable hardware limit must never raise the stop point.
        self.caps = caps if caps is not None else [getattr(cfg, k + "_critical_c") for k in THERMAL_KEYS]
        self.cap_lock = caps.get_lock() if caps is not None else nullcontext()

    def _thresholds(self, data, key):
        i = THERMAL_KEYS.index(key)
        hw = data.get(key + "_hw_critical_c")
        # The sampler and parent may both see a lower cap at the same time.
        with self.cap_lock:
            if hw is not None and hw > 0:
                self.caps[i] = min(self.caps[i], hw)
            critical = self.caps[i]
        warn = getattr(self.cfg, key + "_warn_c")
        if warn >= critical:
            warn = max(0, critical - 1)
        data[key + "_warn_c"] = warn
        data[key + "_critical_c"] = critical
        return warn, critical

    def _streak(self, key, breached, advance):
        if advance:
            self.counts[key] = self.counts.get(key, 0) + 1 if breached else 0
        return self.counts.get(key, 0)

    def inspect(self, data, *, inference=False, advance=True, last_placement=None):
        """Annotate raw samples with the actual thresholds and monitoring state.

        Boundary snapshots can trigger immediate stops. Only periodic samples
        advance streaks, so short requests cannot produce false sustained alarms.
        """
        c = self.cfg
        warnings, stops, sustained = [], [], []
        if data.get("ram_available") is None or not data.get("vram_total") or data.get("vram") is None:
            return [], "Required RAM or dedicated VRAM monitoring unavailable"
        free = (data["vram_total"] - data["vram"]) / GIB
        limits = [
            ("available RAM GiB", data["ram_available"] / GIB, c.ram_warn_gib, c.ram_critical_gib),
            ("free VRAM GiB", free, c.vram_warn_gib, c.vram_critical_gib),
            ("memory PSI full avg10", data.get("psi_full_avg10"), c.psi_warn_pct, c.psi_critical_pct)]
        for name, value, warn, critical in limits:
            sign = 1 if critical > warn else -1
            if value is not None and sign * value >= sign * critical:
                stops.append(f"Critical {name} {value:.2f}")
            breached = value is not None and sign * value >= sign * warn
            count = self._streak(name, breached, advance)
            if breached:
                warnings.append(f"{name} {value:.2f}")
                if count >= c.warning_samples:
                    sustained.append(f"Sustained warning {warnings[-1]}")

        for prefix, role, labels in GPU_SENSORS:
            pci = getattr(c, role)
            busy = data.get("busy_pct" if prefix == "gpu" else "igpu_busy_pct")
            suspended = data.get(prefix + "_runtime_status") == "suspended"
            working = busy is not None and busy > 0
            # A request can start with the dedicated device asleep. Once GPU
            # placement is observed, a missing utilization counter is no excuse.
            placement = data.get("placement", last_placement)
            placed = prefix == "gpu" and placement in ("gpu", "mixed")
            awake = not suspended and (prefix == "gpu" or busy is None)
            required = working or (inference and (placed or awake))
            data[prefix + "_thermal_required"] = required
            for label in labels:
                key = f"{prefix}_{label}"
                name = f"{role} GPU {pci} {label}"
                value = data.get(key + "_c")
                warn, critical = self._thresholds(data, key)
                count = self._streak(key, value is not None and value >= warn, advance)
                missing = self._streak(key + "_missing", required and value is None, advance)
                if value is None:
                    if suspended and not required:
                        continue
                    status = data.get(key + "_status", "missing")
                    msg = (f"{name} unavailable ({status}), warning {warn:g}°C, "
                           f"critical {critical:g}°C")
                    if required:
                        msg += f", missing {missing}/{c.thermal_missing_samples} required samples"
                        if missing >= c.thermal_missing_samples:
                            sustained.append("Thermal monitoring lost for " + msg)
                    warnings.append(msg)
                elif value >= critical:
                    stops.append(f"Critical {name} {value:g}°C >= {critical:g}°C")
                elif value >= warn:
                    warnings.append(f"{name} {value:g}°C >= warning {warn:g}°C")
                    if count >= c.warning_samples:
                        sustained.append(f"Sustained warning {warnings[-1]}")
        return warnings, " / ".join(stops or sustained) or None
