import csv
import json
from html import escape
from pathlib import Path
from statistics import median

from .hardware import GIB, junction_edge_delta
from .config import GPU_SENSORS, THERMAL_KEYS


def fmt(x, digits=2):
    return "—" if x is None else f"{x:.{digits}f}"


def gib(x):
    return fmt(x / GIB) if x is not None else "—"


def clean(x):
    return str(x).replace("|", "/").replace("\n", " ").replace("<", "&lt;")


def save_csv(path, rows, defaults):
    columns = list(dict.fromkeys(defaults + [k for row in rows for k in row]))
    with path.open("w", newline="") as file:
        w = csv.DictWriter(file, columns)
        w.writeheader()
        for row in rows:
            w.writerow({k: "'" + v if isinstance(v, str) and v.startswith(("=", "+", "-", "@"))
                        else v for k, v in row.items()})


def graph(path, title, xlabel, series, lines=False):
    colors = ["#007b75", "#ca550b", "#6742af", "#2364a5", "#a42e62"]
    pts = [(x, y) for rows in series.values() for x, y in rows if y is not None]
    xmax = max([x for rows in series.values() for x, y in rows] + [1])
    ymax = max([y for x, y in pts] + [1]) * 1.08
    svg = ['<svg xmlns="http://www.w3.org/2000/svg" width="900" height="410" viewBox="0 0 900 410">',
           '<rect width="100%" height="100%" fill="white"/>',
           '<g font-family="sans-serif" font-size="13" fill="#192d42">',
           f'<text x="60" y="30" font-size="18">{escape(title)}</text>',
           f'<text x="405" y="397">{escape(xlabel)}</text>']
    if not pts:
        svg.append('<text x="330" y="190">No measurements</text>')
    for i in range(6):
        x, y = 75 + i * 155, 340 - i * 50
        svg.extend([f'<path d="M75 {y}h775" stroke="#dee5ec"/>',
                    f'<text x="64" y="{y+4}" text-anchor="end">{ymax*i/5:.1f}</text>',
                    f'<text x="{x}" y="363" text-anchor="middle">{xmax*i/5:.1f}</text>'])
    for j, (name, rows) in enumerate(series.items()):
        color = colors[j % len(colors)]
        svg.append(f'<text x="{75+j*155}" y="61" fill="{color}">● {escape(name)}</text>')
        # Missing samples break the line, including gaps during runtime suspend.
        segment = []
        for x, y in rows + [(None, None)]:
            if y is not None:
                segment.append((75 + x / xmax * 775, 340 - y / ymax * 250))
                continue
            if lines and len(segment) > 1:
                coords = " ".join(f"{px:.2f},{py:.2f}" for px, py in segment)
                svg.append(f'<polyline points="{coords}" fill="none" stroke="{color}" stroke-width="1.7"/>')
            else:
                for px, py in segment:
                    svg.append(f'<circle cx="{px}" cy="{py}" r="4" fill="{color}" opacity=".72"/>')
            segment = []
    path.write_text("\n".join(svg + ["</g></svg>"]))


def describe(r):
    if not r:
        return "Insufficient evidence"
    return (f"#{r['id']} · {r['context']} context · {r['prompt_eval_count']} input · "
            f"think={r['think']} · {r['output']} output limit · {r.get('placement') or 'unknown'} · "
            f"{fmt(r['elapsed_s'])} s")


def comparisons(passed):
    lines = ["## Workload comparisons", "",
             "All values below summarize successful requests only. Speed and latency are medians.",
             "", "| Thinking | Requests | Largest context | Longest measured input | "
             "First reasoning s | First answer s | Generation tok/s |",
             "|---|---:|---:|---:|---:|---:|---:|"]

    def mid(rows, k):
        values = [r[k] for r in rows if r.get(k) is not None]
        return fmt(median(values)) if values else "—"

    for level in dict.fromkeys(r["think"] for r in passed):
        group = [r for r in passed if r["think"] == level]
        lines.append(f"| {level} | {len(group)} | {max(r['context'] for r in group)} | "
                     f"{max(r['prompt_eval_count'] for r in group)} | {mid(group, 'first_reasoning_s')} | "
                     f"{mid(group, 'first_final_s')} | {mid(group, 'generation_tps')} |")
    sequential = [r for r in passed if r["phase"] == "D"]
    if sequential:
        lines.extend(["", "| D workload | Requests | Load s | Elapsed s | Cached prompt tokens | Prompt tok/s |",
                      "|---|---:|---:|---:|---:|---:|"])
        for start, kind in dict.fromkeys((r["start_type"], r["kind"]) for r in sequential):
            group = [r for r in sequential if r["start_type"] == start and r["kind"] == kind]
            lines.append(f"| {start} {kind} | {len(group)} | {mid(group, 'load_s')} | "
                         f"{mid(group, 'elapsed_s')} | {mid(group, 'prompt_eval_cached_count')} | "
                         f"{mid(group, 'prompt_tps')} |")
        timed = [r for r in sequential if r["minutes"]]
        if timed:
            span = timed[-1]["ended"] - timed[0]["started"]
            lines += ["", f"Timed segment · {len(timed)} passed requests spanning {span / 60:.2f} min "
                      f"of a {timed[0]['minutes']} min target. The last request can finish after the target."]
    return lines + ["", "Cache counts come from the API when exposed. Speed differences alone cannot establish "
                    "cache reuse. Compare paired phase C rows at the same context and budget for thinking effects.", ""]


def cooling_summary(samples, interval):
    """Summarize paired observations without affecting watchdog decisions."""
    peak = sustained = None
    window, run, episodes = [], [], []
    previous = None
    for sample in samples:
        delta = sample["gpu_junction_edge_delta_c"]
        if delta is not None:
            peak = delta if peak is None else max(peak, delta)
        if sample.get("source") != "sampler":
            continue
        ts = sample["ts"]
        if delta is None or (previous is not None and not 0 < ts - previous <= 2 * interval):
            window, run = [], []
        previous = ts
        if delta is None:
            continue
        window = (window + [delta])[-3:]
        if len(window) == 3:
            floor = min(window)
            sustained = floor if sustained is None else max(sustained, floor)
        if delta > 30:
            run.append(sample)
            if len(run) == 3:
                episodes.append(run)
        else:
            run = []
    return peak, sustained, episodes


def cooling_report(samples, campaign):
    config = campaign["config"]
    peak, sustained, episodes = cooling_summary(samples, config["sample_seconds"])
    lines = ["### Dedicated GPU junction minus edge", ""]
    if peak is None:
        return lines + ["No paired readings available.", ""]
    lines += [f"- Maximum difference across paired readings · **{peak:g} °C**",
              "- Highest difference maintained for three consecutive periodic readings · "
              + (f"**{sustained:g} °C**" if sustained is not None else "insufficient data"), ""]
    if not episodes:
        return lines + ["No sustained difference above 30 °C was observed.", ""]
    lines += [f"**Cooling investigation recommended for {config['dedicated']}.** "
              "The difference exceeded 30 °C for at least three consecutive periodic readings. "
              "This advisory does not stop inference or establish hardware failure.", "",
              "| Requests | Samples | First to last reading (s) | Minimum °C | Median °C | Maximum °C |",
              "|---|---:|---:|---:|---:|---:|"]
    for run in episodes:
        requests = dict.fromkeys(str(s["request"]) for s in run if s.get("request") is not None)
        values = [s["gpu_junction_edge_delta_c"] for s in run]
        span = run[-1]["ts"] - run[0]["ts"]
        lines.append(f"| {', '.join(requests) or '—'} | {len(run)} | {span:.2f} | "
                     f"{min(values):g} | {median(values):g} | {max(values):g} |")
    return lines + [""]


def thermals(out, samples, campaign):
    config = campaign["config"]
    lines = ["## GPU temperatures and cooling", ""]
    legacy = "gpu_edge_warn_c" not in config and not any(
        k + "_c" in s for s in samples for k in THERMAL_KEYS)
    if legacy:
        lines += ["Historical samples contain only the maximum for each GPU. "
                  "Individual sensors, limits, RPM and runtime states were not recorded.", ""]
    else:
        lines += ["Temperatures are in °C. Limits show the lowest effective settings observed. "
                  "Gaps in the graphs indicate unavailable readings.", "",
                  "| GPU and PCI address | Sensor | Peak | Hardware critical | Warning | Critical | "
                  "Missing / required samples |", "|---|---|---:|---:|---:|---:|---:|"]

    def values(field):
        return [s[field] for s in samples if s.get(field) is not None]

    def series(field):
        return [(s["ts"] - campaign["started"], s.get(field)) for s in samples]

    temperatures, fans, states = {}, {}, []
    for prefix, role, labels in GPU_SENSORS:
        name = f"{role} {config[role]}"
        if legacy:
            temperatures[role] = series("temp_c" if prefix == "gpu" else "igpu_temp_c")
            continue
        required = [s for s in samples if s.get(prefix + "_thermal_required")]
        for label in labels:
            key = f"{prefix}_{label}"
            temperatures[f"{prefix} {label}"] = series(key + "_c")
            peak = max(values(key + "_c"), default=None)
            hw = min(values(key + "_hw_critical_c"), default=None)
            warn = min(values(key + "_warn_c"), default=None)
            critical = min(values(key + "_critical_c"), default=None)
            missing = sum(s.get(key + "_c") is None for s in required)
            lines.append(f"| {name} | {label} | {fmt(peak)} | {fmt(hw)} | {fmt(warn)} | "
                         f"{fmt(critical)} | {missing} / {len(required)} |")
        rpm = values(prefix + "_fan_rpm")
        fans[role] = series(prefix + "_fan_rpm")
        speeds = f"{min(rpm)}–{max(rpm)} RPM" if rpm else "RPM unavailable"
        status = ", ".join(sorted(set(values(prefix + "_runtime_status")))) or "unknown"
        states.append(f"- {name} · {speeds} · runtime states {clean(status)}")
    graph(out / "temperature.svg", "GPU temperatures · °C", "Elapsed seconds", temperatures, True)
    lines += ["", *states, "", "![GPU temperatures](temperature.svg)"]
    if not legacy:
        graph(out / "fans.svg", "GPU fan speed · RPM", "Elapsed seconds", fans, True)
        lines += ["![Fan speed](fans.svg)", ""]
        lines.extend(cooling_report(samples, campaign))
        graph(out / "junction-edge.svg", "Dedicated GPU junction minus edge · °C", "Elapsed seconds",
              {"Difference": series("gpu_junction_edge_delta_c")}, True)
        lines += ["![Junction minus edge](junction-edge.svg)", ""]
        alerts = dict.fromkeys(msg for s in samples for msg in json.loads(s["warning"])
                               if "GPU " in msg and "°C" in msg)
        if alerts:
            lines += ["Distinct thermal warnings (see samples.csv for timestamps and repetitions)", ""]
            lines.extend(f"- {clean(msg)}" for msg in alerts)
    return lines + [""]


def diagnostics(samples, events, releases, requests, config):
    lines = ["## Memory and stability", ""]
    runs = [r for r in requests if r["phase"] == "D" and r["state"] == "passed"]
    if len(runs) >= 3:
        lines += ["Changes from the first to last third of D requests use median sampled peaks.",
                  "", "| Metric | First GiB | Last GiB | Change GiB |", "|---|---:|---:|---:|"]
        for key in ("peak_ram_used", "peak_service", "peak_vram", "peak_gtt", "peak_swap"):
            values = [r[key] for r in runs if r.get(key) is not None]
            if len(values) >= 3:
                n = len(values) // 3
                a, b = median(values[:n]), median(values[-n:])
                lines.append(f"| {key} | {gib(a)} | {gib(b)} | {gib(b-a)} |")
        lines += ["", "Positive changes may indicate cache growth or accumulation. "
                  "Short runs and concurrent desktop activity limit confidence.", ""]
    else:
        lines.append("Too few successful sequential requests to assess accumulation.")
    lines += ["", "Post-unload minus pre-load usage in GiB. Positive values indicate residual usage at the check.",
              "", "| Last request | Unload verified | RAM | Service | VRAM | GTT | Swap |",
              "|---|---|---:|---:|---:|---:|---:|"]
    for row in releases:
        details = row["details"]
        a, b = details.get("before_load") or {}, details.get("after_unload") or {}
        deltas = [gib(b[k] - a[k]) if a.get(k) is not None and b.get(k) is not None else "—"
                  for k in ("ram_used", "service", "vram", "gtt", "swap")]
        lines.append(f"| {row['request']} | {bool(row['verified'])} | " + " | ".join(deltas) + " |")
    lines += ["", "## Journal evidence", ""]
    drivers = [e for e in events if e["kind"] == "driver"]
    if not drivers:
        lines.append("No serious driver event captured during this run. Visibility may be incomplete.")
    for event in drivers:
        s = min(samples, key=lambda x: abs(x["ts"] - event["ts"]), default=None)
        if s and abs(s["ts"] - event["ts"]) <= 2 and s.get("vram_total") and s.get("vram") is not None:
            v, r = s["vram_total"] - s["vram"], s.get("ram_available")
            spare = (r and v > config["vram_warn_gib"] * GIB and r > config["ram_warn_gib"] * GIB)
            lines.append(f"- {clean(event['message'])} near {gib(v)} GiB free VRAM and {gib(r)} GiB available RAM. "
                         + ("Driver instability is plausible even with observed headroom. Transient exhaustion remains possible."
                            if spare else "Memory pressure cannot be excluded."))
        else:
            lines.append(f"- {clean(event['message'])} without a nearby memory sample.")
    for e in events:
        if e["kind"] not in ("diagnostic", "driver"):
            lines.append(f"- {e['kind']} · {clean(e['message'])}")
    return lines


def generate(db, cid, root):
    campaign = db.campaign(cid)
    out = Path(root) / f"campaign-{cid}"
    out.mkdir(parents=True, exist_ok=True)

    def rows(table):
        return [dict(row) for row in db.sql(f"SELECT * FROM {table} WHERE campaign=? ORDER BY rowid", (cid,))]

    reqs, samples, events, releases = map(rows, ("requests", "samples", "events", "releases"))
    for r in reqs:
        r.update(json.loads(r.pop("spec")))
        r.update(json.loads(r.pop("stats")))
        r.update(db.peaks(r["id"]))
    for s in samples:
        s.update(json.loads(s.pop("data")))
        s.setdefault("gpu_junction_edge_delta_c", junction_edge_delta(s))
    for r in releases:
        r["details"] = json.loads(r["details"])
    for filename, obj in (("metadata", campaign), ("events", events), ("releases", releases), ("requests", reqs)):
        (out / f"{filename}.json").write_text(json.dumps(obj, indent=2, ensure_ascii=False))
    save_csv(out / "requests.csv", reqs, ["id", "state", "phase", "context", "effective_context",
             "target", "estimated_input", "prompt_eval_count", "prompt_eval_cached_count", "think",
             "output", "eval_count", "reasoning_chars", "final_chars", "prompt_tps", "generation_tps",
             "load_s", "first_reasoning_s", "first_final_s", "elapsed_s", "http_status",
             "done_reason", "correct", "placement", "error"])
    save_csv(out / "samples.csv", samples, ["ts", "request", "effective_context", "placement", "fatal"])
    for key in ("generation", "prompt"):
        series = {}
        for r in reqs:
            series.setdefault(f"think={r['think']}", []).append((r["context"], r.get(key + "_tps")))
        graph(out / f"{key}.svg", f"{key.title()} speed · tokens/s", "Requested context", series)
    memory = {k: [(s["ts"] - campaign["started"], s[k] / GIB if s.get(k) is not None else None)
                  for s in samples] for k in ("ram_used", "vram", "gtt", "swap", "service")}
    graph(out / "memory.svg", "Memory · GiB", "Elapsed seconds", memory, True)
    failed = [r for r in reqs if r["state"] != "passed"]
    passed = [r for r in reqs if r["state"] == "passed"]
    bad = {r["context"] for r in failed}
    stable = [r for r in passed if r["context"] not in bad and r["phase"] != "A"]
    if campaign["state"] in ("failed", "interrupted") and not failed and reqs:
        stable = [r for r in stable if r["context"] != reqs[-1]["context"]]
    fast = min((r for r in stable if r["think"] is False), key=lambda r: r["elapsed_s"], default=None)
    deep = max((r for r in stable if r.get("reasoning_chars") and r["think"] is not False),
               key=lambda r: (r["prompt_eval_count"], -r["elapsed_s"]), default=None)
    long = max(stable, key=lambda r: r["prompt_eval_count"], default=None)
    sustained = next((r for r in reversed(stable) if r["phase"] == "D" and r["minutes"]
                      and campaign["state"] == "completed"), None)
    meta = campaign["metadata"]
    model = meta["ollama"]
    lines = [f"# Ollama benchmark {cid}", "", f"{campaign['mode']} · **{campaign['state']}** · "
             f"{len(passed)} passed of {len(reqs)} started", "", clean(campaign["reason"] or ""),
             "", f"Model `{campaign['config']['model']}` · {model['quantization']} · Ollama {model['version']} · "
             f"model context limit {model['limit']} · controls {model['modes']}",
             "", f"{meta['system']['os']} · {meta['system']['kernel']} · {meta['system']['cpu']}",
             "", "## Measured limits", ""]
    for label, place in (("Stable in sampled tasks", None), ("Fully GPU-resident", "gpu"),
                         ("Partial CPU/GPU offload", "mixed")):
        best = max((r["context"] for r in stable if not place or r.get("placement") == place), default="unknown")
        lines.append(f"- {label} · **{best}**")
    gpu_load = max((r["context"] for r in passed if r.get("placement") == "gpu"), default="unknown")
    lines.append(f"- Largest successful GPU load including short capacity probes · **{gpu_load}**")
    lines.extend(["", "## Candidate settings", "", f"- Fast classification · {describe(fast)}",
                  f"- Deep reasoning · {describe(deep)}", f"- Long analysis · {describe(long)}",
                  f"- Sustained workload · {describe(sustained)}",
                  "", "Classification favors shortest elapsed time with thinking off. Reasoning favors the longest "
                  "correct input with a separate trace, breaking ties by latency. Long analysis favors measured input. "
                  "Sustained use requires a completed timed run. These tasks measure retrieval, classification and simple "
                  "arithmetic, not general reasoning ability.", "", "## Measurements", "",
                  "![Generation](generation.svg)", "![Prompt](prompt.svg)", "![Memory](memory.svg)", "",
                  "| ID | Phase | Context | Input target / measured | Think | Output limit / generated | "
                  "Start | Placement | Prompt / generation tok/s | Peak VRAM GiB | Score / 5 | Status |",
                  "|---:|---|---:|---|---|---|---|---|---|---:|---:|---|"])
    for r in reqs:
        lines.append(f"| {r['id']} | {r['phase']} {r['kind']} | {r['context']} | {r['target']} / "
                     f"{r.get('prompt_eval_count','—')} | {r['think']} | {r['output']} / {r.get('eval_count','—')} "
                     f"| {r.get('start_type','—')} | {r.get('placement') or '—'} | {fmt(r.get('prompt_tps'))} / "
                     f"{fmt(r.get('generation_tps'))} | {gib(r['peak_vram'])} | {r.get('score','—')} | {r['state']} |")
    lines.extend(["", "## Failed or unfinished configurations", ""])
    if not failed:
        lines.append("None recorded at request level.")
    for r in failed:
        lines.append(f"- #{r['id']} · {r['context']} · {r['occupancy']}% · {r['think']} · "
                     f"output {r['output']} · {clean(r['error'] or r['state'])}")
    lines.extend([""] + comparisons(passed))
    lines.extend(thermals(out, samples, campaign))
    lines.extend([""] + diagnostics(samples, events, releases, reqs, campaign["config"]))
    warn_count = sum(bool(json.loads(s["warning"])) for s in samples)
    lines.extend(["", "## Confidence and coverage", "",
                  f"{len(samples)} resource snapshots, including {warn_count} with warnings. "
                  "See the time series for measured headroom and the last observation before any failure.", "",
                  "Stable means at least one successful non-capacity task with no observed request failure at "
                  "that context. Capacity-only passes do not establish stability. A short test cannot predict "
                  "hours of use. Peaks may miss sub-second pressure. API placement uses model bytes, not GTT. "
                  "Prompt counts include the template and may reflect caching. See requests.csv for cache counts, "
                  "samples.csv for warnings and events.json for recorded log messages. Missing metrics are unknown.", ""])
    lines.extend(f"- {clean(note)}" for note in campaign["notes"] + meta["warnings"])
    path = out / "report.md"
    path.write_text("\n".join(lines) + "\n")
    return path
