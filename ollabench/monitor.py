"""Sampler writes independently of the inference connection and parent process."""
import multiprocessing as mp
import os
import signal
import threading
import time

from . import hardware, logs
from .api import Client, matches, placement
from .safety import Watchdog
from .config import THERMAL_KEYS
from .store import Store


def models(client, cfg):
    rows = client.running(timeout=1)
    if len(rows) > 1 or any(not matches(row, cfg.model) for row in rows):
        raise RuntimeError("Another loaded model detected")
    row = rows[0] if rows else {}
    return dict(loaded=bool(rows), effective_context=row.get("context_length"),
                placement=placement(row), model_bytes=row.get("size"),
                model_vram_bytes=row.get("size_vram"))


def log_loop(path, cid, stop, since, journal):
    db = Store(path)
    last_error = None
    while not stop.value:
        now = time.time()
        entries, error = journal(since)
        if error and error != last_error:
            db.event(cid, now, "journalctl", "unavailable", error)
        last_error = error
        for e in entries:
            db.event(cid, **e)
        if not error:
            since = now
        time.sleep(.7)


def sample_loop(cfg, group, path, cid, stop, parent, since, sampler, journal, caps):
    signal.signal(signal.SIGINT, signal.SIG_IGN)  # Parent owns cancellation and cleanup.
    db = Store(path)
    client = Client(cfg)
    guard = Watchdog(cfg, caps)
    last_placement = None
    reader = threading.Thread(target=log_loop, args=(path, cid, stop, since, journal), daemon=True)
    reader.start()
    # Prime psutil's interval counter.
    hardware.psutil.cpu_percent()
    failures = 0
    while not stop.value and os.getppid() == parent:
        begin = time.monotonic()
        rid = db.active(cid)
        data = sampler(cfg, group)
        data["source"] = "sampler"
        warnings, fatal = guard.inspect(data, inference=rid is not None, last_placement=last_placement)
        if fatal:
            db.snapshot(cid, rid, data, warnings, fatal)
            return
        try:
            data.update(models(client, cfg))
            last_placement = data["placement"]
            failures = 0
        except RuntimeError as exc:
            fatal = str(exc)
        except Exception as exc:
            failures += 1
            warnings.append(f"/api/ps unavailable {exc}")
            if failures >= 3:
                fatal = "Repeated loss of /api/ps"
        if not reader.is_alive():
            fatal = "Log reader stopped unexpectedly"
        db.snapshot(cid, rid, data, warnings, fatal)
        if fatal:
            return
        while not stop.value and time.monotonic() - begin < cfg.sample_seconds:
            time.sleep(.025)


class Monitor:
    def __init__(self, db, cid, cfg, group, initial):
        self.db, self.cid, self.cfg, self.group = db, cid, cfg, group
        ctx = mp.get_context("spawn")
        self.caps = ctx.Array("d", [initial.get(k + "_critical_c", getattr(cfg, k + "_critical_c"))
                                    for k in THERMAL_KEYS])
        self.stop = ctx.RawValue("b", 0)
        self.process = ctx.Process(target=sample_loop, daemon=True, args=(
            cfg, group, db.path, cid, self.stop, os.getpid(), time.time(), hardware.sample, logs.journal, self.caps))

    def start(self):
        self.since = time.time()
        self.process.start()
        deadline = time.monotonic() + 8
        while not self.latest():
            if not self.process.is_alive() or time.monotonic() > deadline:
                raise RuntimeError("Resource sampler did not start")
            time.sleep(.05)
        self.check()

    def latest(self):
        # Parent boundary snapshots must never mask a stalled independent sampler.
        return self.db.sql("""SELECT * FROM samples WHERE campaign=? AND ts>=?
                            AND json_extract(data,'$.source')='sampler' ORDER BY id DESC LIMIT 1""",
                           (self.cid, self.since)).fetchone()

    def check(self):
        row = self.latest()
        if not row or time.time() - row["ts"] > max(4, self.cfg.sample_seconds * 3):
            raise RuntimeError("Resource samples stale")
        if row["fatal"]:
            raise RuntimeError(row["fatal"])
        event = self.db.sql("""SELECT message FROM events WHERE campaign=?
                             AND kind IN ('driver','oom','truncation') LIMIT 1""", (self.cid,)).fetchone()
        if event:
            raise RuntimeError(f"Journal alert {event[0]}")
        if not self.process.is_alive():
            raise RuntimeError("Resource monitor lost")

    def close(self):
        self.stop.value = 1
        if self.process.pid:
            self.process.join(3)
            if self.process.is_alive():
                self.process.terminate()
                self.process.join(1)
