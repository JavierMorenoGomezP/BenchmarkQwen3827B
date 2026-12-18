import argparse
import json
import os
import signal
import sys
import time
from dataclasses import asdict, replace
from pathlib import Path

from . import logs
from .config import load
from .plan import plan
from .report import generate
from .runner import Runner, check_resume, preflight, recover
from .store import Store, lock


def positive(value):
    x = int(value)
    if x <= 0:
        raise argparse.ArgumentTypeError("Positive integer required")
    return x


def parser():
    p = argparse.ArgumentParser(prog="ollabench", description="Local Ollama stability testing")
    p.add_argument("--config", help="TOML path (default ./benchmark.toml if present)")
    p.add_argument("--db", default="results/bench.sqlite")
    p.add_argument("--out", default="results")
    p.add_argument("--model")
    subs = p.add_subparsers(dest="action", required=True)
    for action in ("quick", "full", "endurance", "resume"):
        sub = subs.add_parser(action, allow_abbrev=False)
        sub.add_argument("--dry-run", action="store_true")
        sub.add_argument("--allow-large", action="store_true", help="Enable 98304 tokens or larger")
        if action in ("endurance", "resume"):
            sub.add_argument("--allow-stress", action="store_true")
        if action == "resume":
            sub.add_argument("id", type=positive)
        else:
            sub.add_argument("--context", type=positive)
        if action == "full":
            sub.add_argument("--phase", choices=list("ABCDE"))
        if action == "endurance":
            sub.add_argument("--minutes", type=positive, default=10)
            sub.add_argument("--thinking", choices=["disabled", "low", "medium", "high", "xhigh", "enabled"])
            sub.add_argument("--output", type=positive)
            sub.add_argument("--occupancy", type=positive)
        else:
            sub.add_argument("--max-tests", type=positive, help="Pause at a safe group boundary")
    subs.add_parser("preflight")
    subs.add_parser("report").add_argument("id", type=positive)
    subs.add_parser("crashes")
    return p


def matrix(args, cfg, meta=None):
    info = meta["ollama"] if meta else dict(limit=max(cfg.contexts),
                                           modes=[False, "low", "medium", "high", "xhigh", True])
    opts = {k: v for k, v in vars(args).items() if k in
            ("context", "phase", "minutes", "thinking", "output", "occupancy")}
    if "thinking" in opts:
        opts["thinking"] = {"enabled": True, "disabled": False}.get(opts["thinking"], opts["thinking"])
    return plan(cfg, args.action, info["limit"], info["modes"], large=args.allow_large,
                stress=args.dry_run or getattr(args, "allow_stress", False), **opts)


def show_plan(cases, notes):
    print("Phase   Context  Target  Occupancy  Think      Limit  Work")
    for x in cases:
        occupancy = str(x["occupancy"]) + "%" if x["occupancy"] else "short"
        print(f"{x['phase']:5} {x['context']:9} {x['target']:7} {occupancy:>10}  "
              f"{str(x['think']):9} {x['output']:6}  {x['kind']} "
              f"{str(x['minutes'])+' min' if x['minutes'] else ''}"
              f"{'GPU layers '+str(x['gpu_layers']) if x['gpu_layers'] else ''}")
    if notes:
        print(*notes, sep="\n")


def run(args):
    action = args.action
    if action in ("report", "resume") and not Path(args.db).exists():
        raise ValueError(f"No database {args.db}")
    if action == "report":
        print(generate(Store(args.db), args.id, args.out))
        return 0
    if action == "crashes":
        Path(args.db).parent.mkdir(parents=True, exist_ok=True)
        with lock():
            db = Store(args.db)
            recover(db)
            entries, err = logs.journal(previous=True)
            data = dict(previous_boot=entries, journal_error=err, campaigns=[dict(r) for r in db.sql(
                "SELECT id,started,state,reason FROM campaigns WHERE state IN ('interrupted','failed')")])
            print(json.dumps(data, indent=2))
            return 0
    cfg = load(args.config or ("benchmark.toml" if Path("benchmark.toml").exists() else None))
    if args.model:
        cfg = replace(cfg, model=args.model)
    if getattr(args, "dry_run", False):
        if action == "resume":
            db = Store(args.db)
            c = db.campaign(args.id)
            completed = {r[0] for r in db.sql("SELECT step FROM requests WHERE campaign=? AND state='passed'",
                                              (args.id,))}
            print(f"Campaign {args.id} · {c['state']}")
            show_plan([case for i, case in enumerate(c["plan"]) if i not in completed], c["notes"])
        else:
            print("Offline preview. Controls and context sizes are conditional on /api/show.")
            if action == "endurance":
                print("Execution requires --allow-stress and successful short checks.")
            show_plan(*matrix(args, cfg))
        return 0
    if action not in ("resume", "preflight"):
        matrix(args, cfg)  # Reject missing opt-ins before any API access.
    Path(args.db).parent.mkdir(parents=True, exist_ok=True)
    with lock():
        db = Store(args.db)
        recover(db)
        if action == "resume":
            c = db.campaign(args.id)
            if c["state"] == "completed":
                print("Already completed", generate(db, args.id, args.out))
                return 0
            if c["state"] != "paused":
                raise ValueError(f"Refusing to rerun {c['state']} campaign. Inspect crashes and report.")
        meta = preflight(cfg)
        if action == "preflight":
            Path(args.out).mkdir(parents=True, exist_ok=True)
            path = Path(args.out) / f"preflight-{time.time_ns()}.json"
            path.write_text(json.dumps(meta, indent=2))
            print(path)
            print(json.dumps({**meta, "ollama": {k: v for k, v in meta["ollama"].items()
                                                if k != "show"}}, indent=2))
            return int(bool(meta["blocked"]))
        for warning in meta["warnings"]:
            print("Warning", warning, file=sys.stderr)
        if meta["blocked"]:
            raise RuntimeError(" / ".join(meta["blocked"]))
        if action == "resume":
            check_resume(c, cfg, meta, args.allow_large, args.allow_stress)
            cid, cases, notes = args.id, c["plan"], c["notes"]
            db.event(cid, time.time(), "runner", "resume", json.dumps(meta))
        else:
            cases, notes = matrix(args, cfg, meta)
            cid = db.create(action, asdict(cfg), meta, cases, notes)
        print(f"Campaign {cid}", flush=True)
        show_plan(cases, notes)
        state, reason = Runner(cfg, db, cid, meta).execute(cases, getattr(args, "max_tests", None))
        print(state, reason or "", flush=True)
        print(generate(db, cid, args.out))
        return int(state == "failed")


def main(argv=None):
    args = parser().parse_args(argv)
    os.umask(0o077)
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    try:
        return run(args)
    except KeyboardInterrupt:
        print("Interrupted. Inspect model state and logs before restarting.", file=sys.stderr)
        return 130
    except Exception as exc:
        print(f"Stopped · {exc}", file=sys.stderr)
        return 1
