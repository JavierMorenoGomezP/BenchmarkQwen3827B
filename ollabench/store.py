import fcntl
import json
import os
import sqlite3
import time
from pathlib import Path

from .config import THERMAL_KEYS

SCHEMA = """
CREATE TABLE IF NOT EXISTS campaigns (
 id INTEGER PRIMARY KEY, started REAL, mode TEXT, state TEXT, reason TEXT,
 config TEXT, metadata TEXT, plan TEXT, notes TEXT);
CREATE TABLE IF NOT EXISTS requests (
 id INTEGER PRIMARY KEY, campaign INTEGER, step INTEGER, seq INTEGER, started REAL, ended REAL,
 state TEXT, spec TEXT, stats TEXT, error TEXT, UNIQUE(campaign,step,seq));
CREATE TABLE IF NOT EXISTS samples (
 id INTEGER PRIMARY KEY, campaign INTEGER, request INTEGER, ts REAL, data TEXT, warning TEXT, fatal TEXT);
CREATE INDEX IF NOT EXISTS series ON samples(campaign, id);
CREATE INDEX IF NOT EXISTS samples_by_request ON samples(request);
CREATE TABLE IF NOT EXISTS events (
 campaign INTEGER, ts REAL, source TEXT, kind TEXT, message TEXT,
 UNIQUE(campaign,ts,source,message));
CREATE TABLE IF NOT EXISTS releases (
 campaign INTEGER, request INTEGER, ts REAL, verified INTEGER, details TEXT);
"""


def lock():
    # One runner per local user, even when two different result files are selected.
    path = Path("/tmp")
    fd = os.open(path / f"ollabench-{os.getuid()}.lock",
                 os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        raise RuntimeError("Another ollabench runner is active") from None
    return os.fdopen(fd, "r+")


class Store:
    def __init__(self, path):
        self.path = str(path)
        self.db = sqlite3.connect(path, isolation_level=None, timeout=5)
        self.db.row_factory = sqlite3.Row
        self.sql("PRAGMA journal_mode=WAL")
        self.sql("PRAGMA synchronous=FULL")
        self.db.executescript(SCHEMA)

    def sql(self, stmt, args=()):
        return self.db.execute(stmt, args)

    def create(self, mode, config, metadata, plan, notes):
        return self.sql("INSERT INTO campaigns VALUES(NULL,?,?,'running',NULL,?,?,?,?)",
                        (time.time(), mode, *map(json.dumps, (config, metadata, plan, notes)))).lastrowid

    def campaign(self, cid):
        row = self.sql("SELECT * FROM campaigns WHERE id=?", (cid,)).fetchone()
        if not row:
            raise ValueError(f"No campaign {cid}")
        result = dict(row)
        for k in ("config", "metadata", "plan", "notes"):
            result[k] = json.loads(row[k])
        return result

    def state(self, cid, state, reason=None):
        self.sql("UPDATE campaigns SET state=?,reason=? WHERE id=?", (state, reason, cid))

    def start(self, cid, step, seq, spec, stats):
        return self.sql("INSERT INTO requests VALUES(NULL,?,?,?,?,NULL,'started',?,?,NULL)",
                        (cid, step, seq, time.time(), json.dumps(spec), json.dumps(stats))).lastrowid

    def finish(self, rid, stats, error=None):
        self.sql("UPDATE requests SET ended=?,state=?,stats=?,error=? WHERE id=?",
                 (time.time(), "failed" if error else "passed", json.dumps(stats), error, rid))

    def active(self, cid):
        row = self.sql("SELECT id FROM requests WHERE campaign=? AND state='started'", (cid,)).fetchone()
        return row[0] if row else None

    def event(self, cid, ts, source, kind, message):
        self.sql("INSERT OR IGNORE INTO events VALUES(?,?,?,?,?)", (cid, ts, source, kind, message))

    def recover(self):
        # Called only by the holder of the runner lock. A lost session may
        # have died between a response and confirmation of unload.
        self.sql("""UPDATE requests SET state='interrupted', error='Potentially unstable interruption'
                    WHERE state='started'""")
        self.sql("""UPDATE campaigns SET state='interrupted',reason='Unclean exit, inspect before new run'
                    WHERE state='running'""")

    def snapshot(self, cid, rid, data, warning=(), fatal=None):
        self.sql("INSERT INTO samples VALUES(NULL,?,?,?,?,?,?)",
                 (cid, rid, time.time(), json.dumps(data), json.dumps(warning), fatal))

    def peaks(self, rid):
        keys = ["ram_used", "vram", "gtt", "igpu_vram", "igpu_gtt", "swap", "service", "temp_c"]
        keys.extend(k + "_c" for k in THERMAL_KEYS)
        keys.extend(["gpu_fan_rpm", "igpu_fan_rpm", "igpu_temp_c"])
        terms = [f"max(json_extract(data,'$.{k}')) AS peak_{k}" for k in keys]
        # Older per-sensor campaigns have the pair but no stored difference.
        terms += ["""max(round(json_extract(data,'$.gpu_junction_c') -
                               json_extract(data,'$.gpu_edge_c'), 3)) AS peak_gpu_junction_edge_delta_c""",
                  "min(json_extract(data,'$.ram_available')) AS min_ram_available",
                  "min(json_extract(data,'$.vram_total')-json_extract(data,'$.vram')) AS min_vram_free"]
        return dict(self.sql("SELECT " + ",".join(terms) + " FROM samples WHERE request=?", (rid,)).fetchone())
