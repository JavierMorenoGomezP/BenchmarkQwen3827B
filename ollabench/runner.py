import json
import os
import threading
import time
from pathlib import Path
from dataclasses import asdict

from . import hardware, logs
from .api import Client, discover
from .monitor import Monitor, models
from .prompts import ModelQualityError, evaluate, task
from .safety import Watchdog

RECOVERY = ("Stop all benchmark clients. Check ollama ps and journalctl -u ollama.service. "
            "If the benchmark model remains active, run ollama stop <model> manually, "
            "then verify ollama ps is empty and GPU and RAM use have settled. "
            "Inspect kernel logs before restarting any workload.")


def preflight(cfg):
    info = discover(Client(cfg))
    sys = hardware.system(cfg)
    group = sys["service"]["cgroup"]
    hardware.psutil.cpu_percent()
    time.sleep(.15)
    data = hardware.sample(cfg, group)
    warnings, fatal = Watchdog(cfg).inspect(data)
    blocks = [fatal] if fatal else []
    if info["loaded"]:
        blocks.append("Models already loaded, possibly other inference. Start with an idle, empty Ollama.")
    for key in ("dedicated", "integrated"):
        gpu = sys[key]
        if gpu["vendor"] != "0x1002" or gpu["driver"] != "amdgpu":
            (blocks if key == "dedicated" else warnings).append(f"Cannot verify AMDGPU at {gpu['pci']}")
    if data.get("igpu_vram_total") and data.get("vram_total", 0) and data["igpu_vram_total"] >= data["vram_total"]:
        blocks.append("Check PCI roles. The selected dedicated GPU has no more VRAM than the integrated GPU.")
    for key in ("igpu_vram", "service", "psi_full_avg10", "gtt"):
        if data.get(key) is None:
            warnings.append(f"Unavailable metric {key}")
    if not info["modes"] or not info["limit"]:
        blocks.append("Cannot verify supported context or thinking.values")
    if info["modes"] and False not in info["modes"]:
        warnings.append("Disabled thinking unsupported. Phase A unavailable.")
    if sys["service"]["settings"].get("OLLAMA_NUM_PARALLEL") not in (None, "1"):
        warnings.append("Service parallelism is not one. Other clients can interfere.")
    entries, err = logs.journal(time.monotonic() - 120)
    if err or not entries:
        warnings.append(err or "No recent matching logs. Journal access or coverage unverified.")
    serious = [e for e in entries if e["kind"] in ("oom", "driver")]
    if serious:
        blocks.append("Serious GPU or OOM event in the last two minutes: "
                      + " | ".join(e["message"][:512] for e in serious[:3]))
    for e in reversed(entries):
        if any(s in e["message"].lower() for s in ("rocm", "vulkan", "library=")):
            sys["service"]["backend"] = e["message"]
            break
    return dict(ollama=info, system=sys, initial=data, recent_logs=entries,
                warnings=warnings, blocked=blocks)


def collect_previous(db, cid):
    entries, error = logs.journal(previous=True)
    for e in entries:
        e["kind"] = "previous_" + e["kind"]
        db.event(cid, **e)
    if error or not entries:
        db.event(cid, time.time(), "journalctl", "previous_unavailable",
                 error or "No matching records, check permissions and persistent journal")
    return entries, error


def recover(db):
    db.recover()
    boot = hardware.read(Path("/proc/sys/kernel/random/boot_id"))
    for row in db.sql("""SELECT id FROM campaigns WHERE state='interrupted' AND NOT EXISTS
                         (SELECT 1 FROM events WHERE campaign=campaigns.id AND kind LIKE 'previous_%')"""):
        cid = row[0]
        if boot and db.campaign(cid)["metadata"]["system"]["boot"] != boot:
            collect_previous(db, cid)


def check_resume(campaign, cfg, meta, large, stress):
    if campaign["state"] != "paused":
        raise ValueError(f"Cannot resume {campaign['state']} campaign")
    if campaign["mode"] == "endurance" and not stress:
        raise ValueError("Renew --allow-stress")
    if any(c["context"] >= 98304 for c in campaign["plan"]) and not large:
        raise ValueError("Renew --allow-large")
    old, new = campaign["metadata"]["ollama"], meta["ollama"]
    if (json.loads(json.dumps(asdict(cfg))) != campaign["config"]
            or old["tag"].get("digest") != new["tag"].get("digest")
            or any(old[k] != new[k] for k in ("version", "modes", "limit"))):
        raise ValueError("Configuration, Ollama or model changed. Start a new campaign.")


def stream(client, payload, stats, monitor):
    cancel = threading.Event()
    exceptions = []

    def work():
        try:
            client.chat(payload, stats, cancel)
        except Exception as exc:
            exceptions.append(exc)

    worker = threading.Thread(target=work, daemon=True)
    start = time.monotonic()
    worker.start()
    try:
        while worker.is_alive():
            monitor.check()
            if time.monotonic() - start >= client.cfg.request_seconds:
                raise TimeoutError("Maximum request duration exceeded")
            worker.join(.05)
        if exceptions:
            if isinstance(exceptions[0], TimeoutError):
                raise TimeoutError("Maximum request duration exceeded")
            raise exceptions[0]
        monitor.check()
    finally:
        stats["elapsed_s"] = time.monotonic() - start
        if worker.is_alive():
            cancel.set()
            client.disconnect()
            worker.join(1)
            stats["client_still_active"] = worker.is_alive()


class Runner:
    def __init__(self, cfg, db, cid, meta):
        self.cfg, self.db, self.cid = cfg, db, cid
        self.client = Client(cfg)
        self.group = meta["system"]["service"]["cgroup"]
        self.monitor = Monitor(db, cid, cfg, self.group, meta["initial"])
        self.guard = Watchdog(cfg, self.monitor.caps)
        self.owned = False
        self.rid = None
        self.before = None
        self.clock = time.monotonic

    def snapshot(self, rid=None):
        data = hardware.sample(self.cfg, self.group)
        data["source"] = "boundary"
        warnings, fatal = self.guard.inspect(data, inference=rid is not None, advance=False)
        self.db.snapshot(self.cid, rid, data, warnings, fatal)
        if fatal:
            raise RuntimeError(fatal)
        return data

    def release(self):
        if not self.owned:
            return
        details = {"before_load": self.before}
        verified = False
        try:
            reply = self.client.unload()
            details["ack"] = reply
            if reply.get("done") is not True or reply.get("done_reason") not in (None, "unload"):
                raise RuntimeError("Unload not acknowledged")
            # Verify server state independently, including a delayed second poll.
            end = time.monotonic() + 8
            while self.client.running():
                if time.monotonic() > end:
                    raise RuntimeError("Ollama still has a loaded model")
                time.sleep(.25)
            time.sleep(self.cfg.release_seconds)
            if self.client.running():
                raise RuntimeError("Ollama model reappeared")
            verified = True
        except (Exception, KeyboardInterrupt) as exc:
            details["error"] = str(exc) or type(exc).__name__
        finally:
            self.owned = False
            details["after_unload"] = {}
            try:
                details["after_unload"] = hardware.sample(self.cfg, self.group)
            finally:
                self.db.sql("INSERT INTO releases VALUES(?,?,?,?,?)",
                            (self.cid, self.rid, time.time(), verified, json.dumps(details)))
        if not verified:
            raise RuntimeError(f"Unload unverified ({details.get('error')}). {RECOVERY}")

    def request(self, case, step, seq):
        self.monitor.check()
        text, expected, stats = task(case, self.cfg.seed)
        status = models(self.client, self.cfg)
        if status["loaded"] and not self.owned:
            raise RuntimeError("Unexpected model load before request")
        stats["start_type"] = "warm" if status["loaded"] else "cold"
        if not status["loaded"]:
            self.before = self.snapshot()
        stats["expected"] = expected
        options = dict(num_ctx=case["context"], num_predict=case["output"],
                       seed=self.cfg.seed, temperature=0)
        if case["gpu_layers"] is not None:
            options["num_gpu"] = case["gpu_layers"]
        payload = dict(model=self.cfg.model, stream=True, think=case["think"], options=options,
                       messages=[dict(role="user", content=text)], format="json", keep_alive="5m")
        print(f"  {step+1}.{seq} {case['phase']} ctx={case['context']} "
              f"input~{stats['estimated_input']} think={case['think']} "
              f"output={case['output']} {case['kind']}", flush=True)
        self.rid = self.db.start(self.cid, step, seq, case, stats)
        error = None
        try:
            self.snapshot(self.rid)
            self.monitor.check()
            self.owned = True
            stream(self.client, payload, stats, self.monitor)
            stats.update(models(self.client, self.cfg))
            self.snapshot(self.rid)
            if (getattr(self, "_c20_quality_policy", False) or
                    getattr(self, "_c36_quality_policy", False) or
                    getattr(self, "_c37_quality_policy", False)) and (
                    stats.get("placement") != "gpu" or stats.get("loaded") is not True):
                raise RuntimeError("Endurance quality policy requires verified full GPU placement")
            evaluate(case, stats, expected)
            self.monitor.check()
        except BaseException as exc:
            error = str(exc) or type(exc).__name__
            if stats.get("client_still_active"):
                error += ". " + RECOVERY
                raise RuntimeError(error) from exc
            raise
        finally:
            stats.update(self.db.peaks(self.rid))
            self.db.finish(self.rid, stats, error)
        return stats

    def execute(self, plan, max_tests=None):
        self._c20_quality_policy = os.environ.get("OLLABENCH_C20_CONTINUE_QUALITY") == "1"
        self._c36_quality_policy = os.environ.get("OLLABENCH_C36_CONTINUE_QUALITY") == "1"
        self._c37_quality_policy = os.environ.get("OLLABENCH_C37_CONTINUE_QUALITY") == "1"
        quality_failures = 0
        count = 0
        self.db.state(self.cid, "running")
        state, reason = "completed", None
        try:
            self.monitor.start()
            for step, case in enumerate(plan):
                done = self.db.sql("SELECT * FROM requests WHERE campaign=? AND step=? ORDER BY seq",
                                   (self.cid, step)).fetchall()
                if any(row["state"] != "passed" for row in done):
                    raise RuntimeError("Unsafe prior result. Refusing continuation.")
                if done:
                    continue
                if max_tests and count >= max_tests and case["kind"] in ("cold", "single"):
                    state = "paused"
                    break
                if case["phase"] != "D" or case["kind"] == "cold":
                    self.release()
                if case["kind"] == "timed":
                    deadline = self.clock() + case["minutes"] * 60
                    seq = 0
                    while self.clock() < deadline:
                        variant = 0 if seq % 2 == 0 else 2 + seq // 2
                        try:
                            self.request(dict(case, variant=variant,
                                              kind="changed" if variant else "repeat"), step, seq)
                        except ModelQualityError:
                            if not (case["phase"] == "D" and case["think"] == "xhigh"
                                    and case["output"] == 6144 and (
                                        (self._c20_quality_policy and case["context"] == 16384
                                         and case["minutes"] == 10) or
                                        (self._c36_quality_policy and case["context"] == 98304
                                         and case["occupancy"] == 80 and case["minutes"] == 60) or
                                        (self._c37_quality_policy and case["context"] == 65536
                                         and case["occupancy"] == 80 and case["minutes"] == 60))):
                                raise
                            # The request's finally block must have persisted the failure.
                            row = self.db.sql(
                                "SELECT state FROM requests WHERE campaign=? AND step=? AND seq=?",
                                (self.cid, step, seq)).fetchone()
                            if row is None or row["state"] != "failed":
                                raise RuntimeError("Model-quality failure was not recorded")
                            self.monitor.check()
                            quality_failures += 1
                            print(f"MODEL QUALITY FAILURE: step={step+1} seq={seq}; "
                                  "recorded as failed; continuing timed workload", flush=True)
                        seq += 1
                else:
                    self.request(case, step, 0)
                count += 1
            self.release()
            self.monitor.check()
            if quality_failures:
                state = "failed"
                reason = (f"Timed workload completed with {quality_failures} "
                          "model-quality failure(s)")
        except BaseException as exc:
            state, reason = "failed", str(exc) or type(exc).__name__
            try:
                self.release()
            except BaseException as cleanup:
                reason += f". {cleanup}"
                if RECOVERY not in reason:
                    reason += ". " + RECOVERY
        finally:
            self.monitor.close()
            self.db.state(self.cid, state, reason)
        return state, reason
