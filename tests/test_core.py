import json
import tempfile
import unittest
from dataclasses import asdict, replace
from pathlib import Path
from unittest.mock import patch, Mock

from ollabench import api, hardware, logs
from ollabench.config import Config, load
from ollabench.hardware import GIB
from ollabench.plan import plan
from ollabench.prompts import task, score, evaluate
from ollabench.runner import check_resume, recover
from ollabench.safety import Watchdog
from ollabench.store import Store, lock


class Planning(unittest.TestCase):
    def setUp(self):
        self.cfg = load("benchmark.toml")
        self.levels = [False, "low", "medium", "high"]

    def test_defaults(self):
        self.assertEqual(self.cfg, Config())
        cases, _ = plan(self.cfg, "quick", 131072, self.levels)
        self.assertEqual(len(cases), 4)

    def test_bad_config(self):
        for kwargs in (dict(contexts=[]), dict(outputs=[-1]), dict(occupancy=[100]),
                       dict(sample_seconds=float("nan")), dict(ram_warn_gib=3),
                       dict(dedicated="card0"), dict(warning_samples=True)):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                Config(**kwargs)

    def test_local_only(self):
        for endpoint in ("http://example.org:11434", "http://127.0.0.1:99/redirect",
                         "http://127.0.0.1@8.8.8.8:99", "https://127.0.0.1:90"):
            with self.assertRaises(ValueError):
                Config(endpoint=endpoint)
        with self.assertRaises(ValueError):
            Config(model="some:cloud")

    def test_reserve_and_skip(self):
        cases, notes = plan(self.cfg, "full", 32768, self.levels)
        self.assertTrue(any("exceeds" in n for n in notes))
        for c in cases:
            self.assertLessEqual(c["context"], 32768)
            self.assertLessEqual(c["target"] + c["output"] + self.cfg.template_tokens, c["context"])
            self.assertLessEqual(task(c, 9)[2]["estimated_input"], c["target"])
        self.assertEqual({c["occupancy"] for c in cases if c["phase"] == "B"}, {10, 50, 80, 90})

    def test_pairing(self):
        cases, _ = plan(self.cfg, "full", 131072, [*self.levels, "xhigh"], phase="C")
        self.assertEqual(len(cases), 15)
        self.assertEqual({c["output"] for c in cases}, {512, 2048, 4096})
        self.assertEqual(len({task(c, 11)[0] for c in cases}), 1)

    def test_xhigh_endurance_prompt_fits_target(self):
        cfg = replace(self.cfg, outputs=(*self.cfg.outputs, 6144))
        for context, occupancy, output, records in ((8192, 10, 4096, 0), (16384, 50, 6144, 32)):
            with self.subTest(context=context, occupancy=occupancy, output=output):
                cases, _ = plan(cfg, "endurance", context, [False, "xhigh"], stress=True,
                                context=context, thinking="xhigh", output=output, occupancy=occupancy)
                case = cases[-1]
                prompt, answer, stats = task(case, cfg.seed)
                self.assertEqual(task(case, cfg.seed), (prompt, answer, stats))
                self.assertLessEqual(stats["estimated_input"], case["target"])
                self.assertEqual(len(answer.get("records", [])), records)
                self.assertEqual(score(json.dumps(answer), answer), 5)

    def test_opt_ins(self):
        cases, _ = plan(self.cfg, "full", 131072, self.levels)
        self.assertLess(max(c["context"] for c in cases), 98304)
        with self.assertRaises(ValueError):
            plan(self.cfg, "full", 131072, self.levels, context=98304)
        cases, _ = plan(self.cfg, "full", 131072, self.levels, large=True, phase="E")
        self.assertEqual(cases[-1]["context"], 131072)
        self.assertEqual(cases[-1]["gpu_layers"], 24)
        with self.assertRaises(ValueError):
            plan(self.cfg, "endurance", 131072, self.levels)
        for minutes in self.cfg.endurance_minutes:
            cases, _ = plan(self.cfg, "endurance", 131072, self.levels, stress=True, minutes=minutes)
            self.assertEqual([x["phase"] for x in cases], list("ABDDDD"))
            self.assertEqual(cases[-1]["minutes"], minutes)

    def test_levels(self):
        with self.assertRaises(ValueError):
            plan(self.cfg, "full", 8192, [])
        with self.assertRaises(ValueError):
            plan(self.cfg, "endurance", 8192, [False, True], stress=True, thinking="high")
        cases, notes = plan(self.cfg, "full", 8192, ["low", "high"])
        self.assertTrue(any("Skipping A" in n for n in notes))
        self.assertTrue(all(c["think"] in ("low", "high") for c in cases))

    def test_verifier(self):
        cases, _ = plan(self.cfg, "full", 8192, self.levels, phase="D")
        text, answer, _ = task(cases[1], 48)
        self.assertEqual(task(cases[2], 48)[0], text)
        self.assertNotEqual(task(cases[3], 48)[0], text)
        self.assertLess(text.index("Start check"), text.index("Middle check"))
        self.assertLess(text.index("Middle check"), text.index("End check"))
        self.assertEqual(score(json.dumps(answer), answer), 5)
        self.assertEqual(score("no", answer), 0)
        self.assertEqual(score(json.dumps(dict(answer, seats=True)), answer), 4)

    def test_exhaustion_and_truncation(self):
        case = dict(context=4096, output=512, phase="C", think="high")
        stats = dict(prompt_eval_count=401, eval_count=512, reasoning_chars=100,
                     answer="", estimated_input=900, done_reason="length", effective_context=4096)
        with self.assertRaisesRegex(RuntimeError, "exhausted"):
            evaluate(case, stats, {"test": 1})
        self.assertTrue(stats["suspect_truncation"])
        self.assertTrue(stats["thinking_exhausted"])


class Guard(unittest.TestCase):
    def setUp(self):
        self.guard = Watchdog(Config())
        self.ok = dict(ram_available=12*GIB, vram_total=24*GIB, vram=10*GIB)

    def test_transient(self):
        low = dict(self.ok, ram_available=5*GIB)
        for s in (low, self.ok, low, low):
            self.assertIsNone(self.guard.inspect(s)[1])
        self.assertIn("Sustained", self.guard.inspect(low)[1])

    def test_immediate(self):
        for change in (dict(ram_available=3*GIB), dict(vram=22*GIB), dict(gpu_edge_c=96),
                       dict(psi_full_avg10=22), dict(igpu_edge_c=97), dict(vram=None)):
            self.assertTrue(self.guard.inspect(dict(self.ok, **change))[1])

    def test_logs(self):
        for msg in ("amdgpu REG_WAIT timeout", "Failed to pin framebuffer with error -12",
                    "Not enough memory for command submission", "ring gfx timeout"):
            self.assertEqual(logs.classify(msg), "driver")
        self.assertEqual(logs.classify("Out of memory: Killed process"), "oom")
        self.assertEqual(logs.classify("truncating input prompt"), "truncation")
        self.assertEqual(logs.classify("GPU memory cleanup"), "diagnostic")

    def test_pci_metrics(self):
        with tempfile.TemporaryDirectory() as d, patch.object(hardware, "PCI", Path(d)):
            root = Path(d) / Config().dedicated
            hw = root / "hwmon/hwmon99"
            hw.mkdir(parents=True)
            (root / "mem_info_vram_used").write_text("123")
            (hw / "temp1_label").write_text("edge")
            (hw / "temp1_input").write_text("47000")
            (hw / "temp2_input").write_text("61000")
            (hw / "power1_average").write_text("5000000")
            data = hardware.gpu(Config().dedicated)
            self.assertEqual((data["vram"], data["edge_c"], data["watts"]), (123, 47, 5))
            self.assertIsNone(data["gtt"])
            self.assertIsNone(hardware.gpu(Config().integrated)["vram"])

    def test_placement(self):
        self.assertEqual(api.placement({"size": 20, "size_vram": 10}), "mixed")
        self.assertEqual(api.placement({"size": 20, "size_vram": 20}), "gpu")
        self.assertEqual(api.placement({"size": 20, "size_vram": 0}), "cpu")
        self.assertIsNone(api.placement({"gtt": 20}))

    def test_no_pull_or_remote(self):
        c = Mock(cfg=Config())
        c.call.side_effect = [{"version":"1"}, {"models":[]}]
        with self.assertRaisesRegex(ValueError, "installed"):
            api.discover(c)
        self.assertEqual(c.call.call_count, 2)
        c.call.side_effect = [{"version":"1"}, {"models":[{"model": Config().model}]},
                              {"remote_host":"remote"}]
        with self.assertRaisesRegex(ValueError, "Remote"):
            api.discover(c)


class Persistence(unittest.TestCase):
    def test_lock(self):
        with lock(), self.assertRaises(RuntimeError):
            lock()

    def test_recover(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Store(Path(tmp) / "bench.sqlite")
            meta = {"system": {"boot": "old"}}
            cid = db.create("quick", {}, meta, [], [])
            rid = db.start(cid, 0, 0, {}, {})
            db.snapshot(cid, rid, {"vram": 500})
            db.db.close()
            db = Store(db.path)
            event = dict(kind="driver", ts=1, source="kernel", message="REG_WAIT")
            with patch("ollabench.runner.logs.journal", return_value=([event], None)), \
                 patch("ollabench.runner.hardware.read", return_value="new"):
                recover(db)
            self.assertEqual(db.peaks(rid)["peak_vram"], 500)
            self.assertEqual(db.campaign(cid)["state"], "interrupted")
            self.assertEqual(db.sql("SELECT state FROM requests").fetchone()[0], "interrupted")
            self.assertEqual(db.sql("SELECT kind FROM events").fetchone()[0], "previous_driver")
            with self.assertRaises(ValueError):
                check_resume(db.campaign(cid), Config(), meta, True, True)
            db.db.close()

    def test_resume_gates(self):
        meta = {"ollama": dict(tag={"digest":"one"}, version="1", modes=[False], limit=98304)}
        campaign = dict(state="paused", mode="endurance", plan=[dict(context=98304)], metadata=meta,
                        config=json.loads(json.dumps(asdict(Config()))))
        for large, stress in ((False, True), (True, False)):
            with self.assertRaises(ValueError):
                check_resume(campaign, Config(), meta, large, stress)
        check_resume(campaign, Config(), meta, True, True)
        with self.assertRaises(ValueError):
            check_resume(campaign, replace(Config(), seed=2), meta, True, True)
