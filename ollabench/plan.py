"""Small diagnostic sweeps, with explicit admission gates for risky work."""
from dataclasses import dataclass, asdict


@dataclass(frozen=True)
class Case:
    phase: str
    context: int
    occupancy: int
    target: int
    output: int
    think: bool | str
    variant: int = 0
    kind: str = "single"
    minutes: int = 0
    gpu_layers: int | None = None


def plan(cfg, mode, limit, modes, *, large=False, stress=False, phase=None,
         context=None, minutes=10, thinking=None, output=None, occupancy=None):
    if mode == "endurance" and (not stress or minutes not in cfg.endurance_minutes):
        raise ValueError("Endurance requires --allow-stress and a configured duration")
    if context and context not in cfg.contexts:
        raise ValueError("Context not configured")
    if context and context >= 98304 and not large:
        raise ValueError("96K+ requires --allow-large")
    if not limit or not modes:
        raise ValueError("Missing context limit or supported thinking.values from /api/show")
    if thinking is not None and thinking not in modes:
        raise ValueError("Unsupported thinking mode")
    if output is not None and output not in cfg.outputs:
        raise ValueError("Output not configured")
    if occupancy is not None and occupancy not in cfg.occupancy:
        raise ValueError("Occupancy not configured")
    notes, cases, sizes = [], [], []
    for n in cfg.contexts:
        if context and n != context:
            continue
        if n > limit:
            notes.append(f"{n} exceeds model context")
        elif n >= 98304 and not large:
            notes.append(f"{n} requires --allow-large")
        else:
            sizes.append(n)
    if not sizes:
        raise ValueError("No eligible context")
    if mode == "quick":
        sizes = sizes[:2]
    base = modes[0]
    if base is not False:
        notes.append(f"Disabled unavailable. Skipping A. Baseline for other phases is {base}")
    budget = output or cfg.outputs[0]
    occ = occupancy or min(cfg.occupancy, key=lambda x: abs(x - 50))

    def add(p, n, percent, out, level, **kwargs):
        target = n * percent // 100 if percent else min(384, n // 5)
        if target < 256 or target + out + cfg.template_tokens > n:
            notes.append(f"Skipped {p} {n} {percent}% output {out} for space")
            return False
        cases.append(asdict(Case(p, n, percent, target, out, level, **kwargs)))
        return True

    if mode == "endurance":
        n = sizes[0]
        level = base if thinking is None else thinking
        if base is False:
            add("A", n, 0, cfg.outputs[0], False)
        if add("B", n, occ, budget, level):
            for variant, kind in [(0, "cold"), (0, "repeat"), (1, "changed")]:
                add("D", n, occ, budget, level, variant=variant, kind=kind)
            add("D", n, occ, budget, level, kind="timed", minutes=minutes)
        else:
            raise ValueError("Endurance configuration does not fit")
    else:
        phases = phase or ("AB" if mode == "quick" else "ABCD")
        if "A" in phases and base is False:
            for n in sizes:
                add("A", n, 0, cfg.outputs[0], False)
        if "B" in phases:
            for n in sizes:
                for percent in (cfg.occupancy[:1] if mode == "quick" else cfg.occupancy):
                    add("B", n, percent, cfg.outputs[0], base)
        if "C" in phases:
            n = next((s for s in sizes if s * occ // 100 + cfg.outputs[-1] + cfg.template_tokens <= s and s >= 8192), sizes[-1])
            for out in cfg.outputs:
                for level in modes:
                    add("C", n, occ, out, level)
        if "D" in phases:
            n = sizes[0]
            if phase == "D":
                add("B", n, occ, budget, base)
            if any(c["phase"] == "B" and c["context"] == n and c["occupancy"] == occ
                   for c in cases):
                for variant, kind in [(0, "cold"), (0, "repeat"), (1, "changed")]:
                    add("D", n, occ, budget, base, variant=variant, kind=kind)
        if "E" in phases:
            for n in sizes:
                add("E", n, occ, budget, base, gpu_layers=cfg.gpu_layers)
    if not cases:
        raise ValueError("No eligible tests. " + " / ".join(notes))
    return cases, list(dict.fromkeys(notes))
