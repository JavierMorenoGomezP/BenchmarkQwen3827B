"""Loopback HTTP fixture with independent spawned sampler. No real Ollama or GPU."""
import csv
import json
import os
import tempfile
import threading
import time
import unittest
import xml.etree.ElementTree as ET
from dataclasses import asdict, replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from ollabench import hardware, logs
from ollabench.cli import parser, run
from ollabench.config import Config
from ollabench.hardware import GIB
from ollabench.plan import plan
from ollabench.prompts import estimate, task
from ollabench.report import generate
from ollabench.runner import Runner, preflight
from ollabench.store import Store


def fake_sample(cfg, group):
    pressure = Path(group, "pressure").exists()
    return dict(ram_available=12*GIB, ram_used=20*GIB, service=2*GIB, gtt=GIB, swap=0,
                vram_total=24*GIB, vram=(23 if pressure else 12)*GIB,
                gpu_pci=cfg.dedicated, igpu_pci=cfg.integrated,
                gpu_edge_c=62, gpu_junction_c=91, igpu_edge_c=45,
                gpu_mem_c=None if Path(group, "lost").exists() else 70,
                gpu_mem_status="EBUSY" if Path(group, "lost").exists() else "ok",
                gpu_mem_hw_critical_c=108, gpu_fan_rpm=1020, gpu_runtime_status="active",
                sampler_pid=os.getpid())


def fake_journal(since, *, cursor=None):
    return [], None


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, *responses, code=200):
        try:
            self.send_response(code)
            self.end_headers()
            for row in responses:
                self.wfile.write(json.dumps(row).encode() + b"\n")
        except OSError:
            pass

    def do_GET(self):
        s = self.server
        if self.path == "/api/version":
            self.send({"version": "fixture"})
        elif self.path == "/api/tags":
            self.send({"models": [{"model": s.cfg.model, "digest": "fixture"}]})
        elif self.path == "/api/ps":
            self.send({"models": s.loaded})
        else:
            self.send({}, code=404)

    def do_POST(self):
        s = self.server
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/api/show":
            self.send({"model_info":{"test.context_length":8192},
                       "details":{"quantization_level":"Q4"}, "thinking":{"values":[False, "high"]}})
        elif self.path == "/api/generate":
            s.unloads.append(payload)
            s.loaded = []
            self.send({"done": s.behavior != "unverified"})
        elif self.path == "/api/chat":
            db = Store(s.db)
            rid = db.active(s.cid)
            db.db.close()
            s.chats.append((rid, payload))
            options = payload["options"]
            size = options["num_ctx"]
            s.loaded = [dict(model=s.cfg.model, size=20, size_vram=10 if "num_gpu" in options else 20,
                             context_length=size if s.behavior != "wrong" else size // 2)]
            if s.behavior == "500":
                return self.send({"error": "cannot allocate"}, code=500)
            if s.behavior in ("timeout", "critical", "driver", "lost"):
                if s.behavior == "lost":
                    Path(s.tmp, "lost").touch()
                if s.behavior == "critical":
                    Path(s.tmp, "pressure").touch()
                if s.behavior == "driver":
                    db = Store(s.db)
                    db.event(s.cid, time.time(), "kernel", "driver", "REG_WAIT timeout")
                    db.db.close()
                s.waiter.wait(3)
            text = payload["messages"][0]["content"]
            answer = s.answers[text]
            if s.behavior == "quality" and len(s.chats) == 6:
                answer = {}
            thinking = "trace" if payload["think"] else ""
            self.send(dict(message=dict(thinking=thinking), done=False),
                      dict(message=dict(content=json.dumps(answer)), done=False),
                      dict(done=True, done_reason="stop", load_duration=100000000,
                           prompt_eval_count=estimate(text)+10, prompt_eval_cached_count=10,
                           prompt_eval_duration=1000000000, eval_duration=500000000, eval_count=25))
        else:
            self.send({}, code=404)


class Integration(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        s = self.s = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(s.server_close)
        self.addCleanup(s.shutdown)
        s.tmp, s.waiter = self.tmp, threading.Event()
        self.addCleanup(s.waiter.set)
        s.loaded, s.chats, s.unloads, s.answers, s.behavior = [], [], [], {}, "ok"
        s.cfg = Config(endpoint=f"http://127.0.0.1:{s.server_port}", sample_seconds=.1,
                       release_seconds=.03, request_seconds=2)
        threading.Thread(target=s.serve_forever, args=(.03,), daemon=True).start()
        self.db = Store(self.tmp / "bench.sqlite")
        self.addCleanup(self.db.db.close)
        s.db = self.db.path
        gpu = dict(vendor="0x1002", driver="amdgpu")
        system = dict(service=dict(settings={}, cgroup=tmp.name), boot="current", os="linux",
                      kernel="test", cpu="fixture", dedicated=gpu, integrated=gpu)
        for obj, name, fn in [(hardware, "system", lambda cfg: system),
                              (hardware, "sample", fake_sample), (logs, "journal", fake_journal)]:
            p = patch.object(obj, name, fn)
            p.start()
            self.addCleanup(p.stop)
        self.meta = preflight(s.cfg)
        self.assertFalse(self.meta["blocked"])
        self.assertEqual(self.meta["ollama"]["modes"], [False, "high"])

    def prepare(self, behavior="ok", phase=None):
        s = self.s
        s.behavior = behavior
        if behavior == "timeout":
            s.cfg = replace(s.cfg, request_seconds=.2)
        cases, notes = plan(s.cfg, "full" if phase else "quick", 8192, [False, "high"], phase=phase)
        for c in cases:
            text, expected, _ = task(c, s.cfg.seed)
            s.answers[text] = expected
        s.cid = self.db.create("quick", asdict(s.cfg), self.meta, cases, notes)
        return Runner(s.cfg, self.db, s.cid, self.meta), cases

    def test_sustained_group_and_exports(self):
        runner, cases = self.prepare(phase="D")
        self.assertEqual(runner.execute(cases), ("completed", None))
        self.assertTrue(all(rid for rid, _ in self.s.chats))
        self.assertEqual(len(self.s.unloads), 2)
        path = generate(self.db, self.s.cid, self.tmp)
        self.assertIn("Stable in sampled tasks · **4096**", path.read_text())
        rows = json.loads((path.parent / "requests.json").read_text())
        self.assertEqual([r["start_type"] for r in rows], ["cold", "cold", "warm", "warm"])
        self.assertEqual(rows[1]["prompt_sha256"], rows[2]["prompt_sha256"])
        self.assertNotEqual(rows[2]["prompt_sha256"], rows[3]["prompt_sha256"])
        self.assertEqual(rows[1]["generation_tps"], 50)
        self.assertEqual(rows[1]["prompt_tps"], rows[1]["estimated_input"])
        self.assertEqual(rows[1]["peak_vram"], 12*GIB)
        self.assertTrue(any(json.loads(r[0])["sampler_pid"] != os.getpid()
                            for r in self.db.sql("SELECT data FROM samples")))
        self.assertIn("1020 RPM", path.read_text())
        self.assertIn("dedicated 0000:03:00.0 | mem | 70.00 | 108.00", path.read_text())
        with (path.parent / "samples.csv").open() as f:
            sample = next(csv.DictReader(f))
            self.assertEqual(sample["gpu_mem_hw_critical_c"], "108")
            self.assertEqual(sample["gpu_junction_edge_delta_c"], "29")
            self.assertEqual(sample["gpu_runtime_status"], "active")
        with (path.parent / "requests.csv").open() as f:
            request = next(csv.DictReader(f))
            self.assertEqual(request["peak_gpu_junction_c"], "91")
            self.assertEqual(request["peak_gpu_junction_edge_delta_c"], "29.0")
            self.assertEqual(request["peak_gpu_fan_rpm"], "1020")
        for key in ("memory", "generation", "prompt", "temperature", "fans", "junction-edge"):
            ET.parse(path.parent / f"{key}.svg")

    def test_thinking(self):
        runner, cases = self.prepare(phase="C")
        self.assertEqual(runner.execute(cases)[0], "completed")
        results = [json.loads(r[0]) for r in self.db.sql("SELECT stats FROM requests")]
        self.assertEqual(results[1]["reasoning_chars"], 5)
        self.assertLessEqual(results[1]["first_reasoning_s"], results[1]["first_final_s"])

    def test_offload(self):
        runner, cases = self.prepare(phase="E")
        self.assertEqual(runner.execute(cases)[0], "completed")
        stats = json.loads(self.db.sql("SELECT stats FROM requests").fetchone()[0])
        self.assertEqual(stats["placement"], "mixed")

    def test_pause_resume(self):
        runner, cases = self.prepare()
        self.assertEqual(runner.execute(cases, 1)[0], "paused")
        self.assertEqual(len(self.s.chats), 1)
        runner = Runner(self.s.cfg, self.db, self.s.cid, self.meta)
        self.assertEqual(runner.execute(cases)[0], "completed")
        self.assertEqual(len(self.s.chats), len(cases))

    def failure(self, behavior, expected):
        runner, cases = self.prepare(behavior)
        state, reason = runner.execute(cases)
        self.assertEqual(state, "failed")
        self.assertIn(expected, reason)
        self.assertEqual(len(self.s.chats), 1)
        self.assertEqual(len(self.s.unloads), 1)
        self.assertEqual(self.s.unloads[0]["keep_alive"], 0)
        self.assertIn(expected, generate(self.db, self.s.cid, self.tmp).read_text())

    def test_500(self):
        self.failure("500", "HTTP 500")

    def test_unverified(self):
        self.failure("unverified", "ollama stop")

    def test_context_mismatch(self):
        self.failure("wrong", "effective context")

    def test_timeout(self):
        self.failure("timeout", "Maximum request duration")

    def test_critical_midstream(self):
        self.failure("critical", "Critical free VRAM")

    def test_driver_midstream(self):
        self.failure("driver", "REG_WAIT")

    def test_busy(self):
        self.s.loaded = [{"model":"other"}]
        self.assertTrue(preflight(self.s.cfg)["blocked"])
        self.assertFalse(self.s.unloads or self.s.chats)

    def test_dry(self):
        with patch("ollabench.cli.preflight", side_effect=AssertionError):
            self.assertEqual(run(parser().parse_args(["quick", "--dry-run"])), 0)

    def test_endurance_short_gate(self):
        runner, _ = self.prepare("500")
        cases, _ = plan(self.s.cfg, "endurance", 4096, [False], stress=True)
        self.assertEqual(runner.execute(cases)[0], "failed")
        self.assertEqual(len(self.s.chats), 1)

    def test_simulated_endurance_clock(self):
        runner, _ = self.prepare(phase="D")
        cases, _ = plan(self.s.cfg, "endurance", 4096, [False], stress=True)
        for c in cases + [dict(cases[-1], variant=2)]:
            text, expected, _ = task(c, self.s.cfg.seed)
            self.s.answers[text] = expected
        runner.clock = iter([0, 1, 200, 400, 600]).__next__
        self.assertEqual(runner.execute(cases), ("completed", None))
        self.assertEqual(len(self.s.chats), 8)
        self.assertEqual(self.s.chats[-1][1], self.s.chats[-3][1])
        self.assertNotEqual(self.s.chats[-1][1], self.s.chats[-2][1])
        report = generate(self.db, self.s.cid, self.tmp).read_text()
        self.assertIn("Timed segment · 3 passed", report)

    def test_quality_failure_continues_timed_workload_but_fails_campaign(self):
        s = self.s
        s.behavior = "quality"
        cfg = replace(s.cfg, outputs=(*s.cfg.outputs, 6144))
        cases, notes = plan(cfg, "endurance", 16384, [False, "xhigh"], stress=True,
                            context=16384, thinking="xhigh", output=6144)
        for case in [*cases, dict(cases[-1], variant=2)]:
            text, expected, _ = task(case, cfg.seed)
            s.answers[text] = expected
        s.cid = self.db.create("endurance", asdict(cfg), self.meta, cases, notes)
        runner = Runner(cfg, self.db, s.cid, self.meta)
        runner.clock = iter([0, 1, 200, 400, 600]).__next__
        with patch.dict(os.environ, {"OLLABENCH_C20_CONTINUE_QUALITY": "1"}):
            state, reason = runner.execute(cases)
        self.assertEqual(state, "failed")
        self.assertIn("Timed workload completed with 1 model-quality failure", reason)
        self.assertEqual(self.db.campaign(s.cid)["state"], "failed")
        states = self.db.sql("SELECT state FROM requests WHERE campaign=? AND step=? ORDER BY seq",
                             (s.cid, len(cases) - 1))
        self.assertEqual([row["state"] for row in states], ["failed", "passed", "passed"])

    def test_recent_driver_failure_blocks_preflight(self):
        event = dict(kind="driver", message="REG_WAIT")
        with patch.object(logs, "journal", return_value=([event], None)):
            self.assertTrue(preflight(self.s.cfg)["blocked"])
        self.assertFalse(self.s.chats)

    def test_cli_campaign_and_completed_resume(self):
        import contextlib
        import io
        cfg = self.tmp / "local.toml"
        cfg.write_text(f'endpoint = "{self.s.cfg.endpoint}"\nrelease_seconds = 0.02\n')
        args = ["--config", str(cfg), "--db", self.db.path, "--out", str(self.tmp)]
        cases, _ = plan(self.s.cfg, "quick", 8192, [False, "high"])
        for c in cases:
            text, expected, _ = task(c, self.s.cfg.seed)
            self.s.answers[text] = expected
        self.s.cid = 1
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(run(parser().parse_args(args + ["quick", "--max-tests", "1"])), 0)
            self.assertEqual(self.db.campaign(1)["state"], "paused")
            self.assertEqual(run(parser().parse_args(args + ["resume", "1"])), 0)
            self.assertEqual(self.db.campaign(1)["state"], "completed")
            self.assertEqual(run(parser().parse_args(args + ["resume", "1"])), 0)
        self.assertEqual(len(self.s.chats), len(cases))
        self.assertTrue((self.tmp / "campaign-1/report.md").is_file())

    def test_loss_of_active_sensor_stops_and_unloads(self):
        self.failure("lost", "Thermal monitoring lost for dedicated GPU 0000:03:00.0 mem")
        fatal = self.db.sql("SELECT fatal FROM samples WHERE fatal IS NOT NULL").fetchone()[0]
        self.assertIn("EBUSY", fatal)
        self.assertIn("3/3", fatal)
        self.assertIn("100°C", fatal)
