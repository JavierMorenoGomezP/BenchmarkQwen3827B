import errno
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ollabench import hardware
from ollabench.config import Config
from ollabench.hardware import GIB
from ollabench.report import cooling_report, cooling_summary, generate, graph
from ollabench.safety import Watchdog
from ollabench.store import Store


def normal(**overrides):
    data = dict(ram_available=12*GIB, vram_total=24*GIB, vram=12*GIB,
                gpu_edge_c=62, gpu_junction_c=91, gpu_mem_c=72, igpu_edge_c=40,
                gpu_runtime_status="active", igpu_runtime_status="active",
                busy_pct=0, igpu_busy_pct=0)
    return {**data, **overrides}


class Hardware(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.enterContext(patch.object(hardware, "PCI", self.root))
        self.enterContext(patch.object(hardware, "HWMON", self.root / "hwmon"))
        self.cfg = Config()
        for pci, index in ((self.cfg.dedicated, 19), (self.cfg.integrated, 2)):
            dev = self.root / pci
            (dev / "power").mkdir(parents=True)
            (dev / "power/runtime_status").write_text("active")
            hw = dev / "hwmon" / f"hwmon{index}"
            hw.mkdir(parents=True)
            (hw / "name").write_text("amdgpu")
            if pci == self.cfg.dedicated:
                self.dg = hw
                (hw / "fan1_input").write_text("1540")
                (dev / "mem_info_vram_used").write_text(str(GIB))
                (dev / "mem_info_vram_total").write_text(str(24*GIB))
                channels = [(7, "MEM", 73, 108), (9, "edge", 62, 100), (1, "junction", 91, 110)]
            else:
                channels = [(4, "edge", 45, None)]
            for channel, label, value, critical in channels:
                (hw / f"temp{channel}_label").write_text(label + "\n")
                (hw / f"temp{channel}_input").write_text(str(value * 1000))
                if critical:
                    (hw / f"temp{channel}_crit").write_text(str(critical * 1000))

    def test_labels_and_pci_are_independent_of_channel_and_hwmon_index(self):
        data = hardware.sample(self.cfg, "test-fixture")
        self.assertEqual(data["gpu_pci"], self.cfg.dedicated)
        self.assertEqual(data["igpu_pci"], self.cfg.integrated)
        for key, value, limit in (("gpu_edge", 62, 100), ("gpu_junction", 91, 110),
                                  ("gpu_mem", 73, 108), ("igpu_edge", 45, None)):
            self.assertEqual(data[key + "_c"], value)
            self.assertEqual(data[key + "_hw_critical_c"], limit)
        self.assertEqual(data["gpu_fan_rpm"], 1540)
        self.assertEqual(data["gpu_junction_edge_delta_c"], 29)
        self.assertIsNone(data["igpu_fan_rpm"])
        self.assertEqual(data["gpu_runtime_status"], "active")
        self.assertNotIn("temp_c", data)

    def test_suspended_ebusy(self):
        (self.root / self.cfg.dedicated / "power/runtime_status").write_text("suspended")
        read = Path.read_text

        def busy(path, *args, **kwargs):
            if path.parent == self.dg and path.name.endswith("_input"):
                raise OSError(errno.EBUSY, "Device or resource busy")
            return read(path, *args, **kwargs)

        with patch.object(Path, "read_text", busy):
            data = hardware.sample(self.cfg, "test-fixture")
        self.assertEqual(data["gpu_edge_status"], "EBUSY")
        self.assertIsNone(data["gpu_edge_c"])
        self.assertIsNone(data["gpu_junction_edge_delta_c"])
        self.assertIsNone(data["gpu_fan_rpm"])
        guard = Watchdog(self.cfg)
        for _ in range(6):
            self.assertEqual(guard.inspect(data), ([], None))

    def test_unknown_label_and_bad_input_are_not_zero(self):
        (self.dg / "temp1_label").write_text("other")
        (self.dg / "temp9_input").write_text("invalid")
        data = hardware.gpu(self.cfg.dedicated)
        self.assertIsNone(data["junction_c"])
        self.assertIsNone(data["edge_c"])
        self.assertEqual(data["edge_status"], "invalid")


class Thermals(unittest.TestCase):
    def test_limits_by_label(self):
        for key, pci, warn, crit in (("gpu_edge", "03", 80, 90), ("gpu_junction", "03", 100, 105),
                                     ("gpu_mem", "03", 90, 100), ("igpu_edge", "0e", 85, 95)):
            with self.subTest(sensor=key):
                guard = Watchdog(Config())
                for i in range(3):
                    warnings, stop = guard.inspect(normal(**{key + "_c": warn + .5}))
                    self.assertEqual(len(warnings), 1)
                    self.assertIn(f"0000:{pci}:00.0 {key.split('_')[1]} {warn + .5}°C", warnings[0])
                    self.assertIn(f"warning {warn}°C", warnings[0])
                    self.assertEqual(bool(stop), i == 2)
                self.assertIn(warnings[0], stop)
                stop = Watchdog(Config()).inspect(normal(**{key + "_c": crit}), advance=False)[1]
                self.assertIn("Critical", stop)
                self.assertIn(f"{crit}°C >= {crit}°C", stop)

    def test_junction_91_is_not_edge_91(self):
        guard = Watchdog(Config())
        for _ in range(5):
            self.assertEqual(guard.inspect(normal()), ([], None))
        self.assertIn("edge 91°C >= 90°C", guard.inspect(normal(gpu_edge_c=91))[1])

    def test_independent_streaks_and_resets(self):
        guard = Watchdog(Config())
        for data in [normal(gpu_edge_c=81), normal(gpu_edge_c=81), normal(gpu_mem_c=94),
                     normal(gpu_edge_c=81), normal(gpu_mem_c=94)]:
            self.assertIsNone(guard.inspect(data)[1])
        self.assertIsNone(guard.inspect(normal(gpu_mem_c=94), advance=False)[1])
        self.assertIsNone(guard.inspect(normal(gpu_mem_c=94))[1])
        self.assertIn("mem", guard.inspect(normal(gpu_mem_c=94))[1])

    def test_hardware_limit_and_temporary_loss(self):
        guard = Watchdog(Config(gpu_edge_warn_c=102, gpu_edge_critical_c=109))
        sample = normal(gpu_edge_hw_critical_c=100)
        guard.inspect(sample)
        self.assertEqual(sample["gpu_edge_critical_c"], 100)
        self.assertLess(sample["gpu_edge_warn_c"], 100)
        self.assertIn(">= 100°C", guard.inspect(normal(gpu_edge_c=100))[1])
        with self.assertRaises(ValueError):
            Config(igpu_edge_warn_c=95)

    def test_inference_with_unknown_utilization_and_one_missing_sensor(self):
        guard = Watchdog(Config(thermal_missing_samples=2))
        missing = normal(gpu_junction_c=None, busy_pct=None)
        for data in (missing, normal(), missing):
            self.assertIsNone(guard.inspect(data, inference=True)[1])
        self.assertIn("junction unavailable", guard.inspect(missing, inference=True)[1])

    def test_busy_overrides_suspension_and_unrelated_idle_gpu_stays_optional(self):
        guard = Watchdog(Config(thermal_missing_samples=2))
        sample = normal(igpu_edge_c=None, igpu_runtime_status="suspended", busy_pct=80)
        for _ in range(5):
            self.assertEqual(guard.inspect(sample, inference=True), ([], None))
        sample["igpu_busy_pct"] = 20
        self.assertIsNone(guard.inspect(sample)[1])
        self.assertIn("integrated GPU 0000:0e:00.0 edge unavailable", guard.inspect(sample)[1])

    def test_suspended_but_gpu_model_in_use(self):
        data = normal(gpu_runtime_status="suspended", busy_pct=None, gpu_edge_c=None, placement="mixed")
        guard = Watchdog(Config(thermal_missing_samples=1))
        self.assertIn("edge unavailable", guard.inspect(data, inference=True)[1])


class Cooling(unittest.TestCase):
    @staticmethod
    def samples(*deltas):
        return [dict(ts=i, source="sampler", request=26, gpu_junction_edge_delta_c=d)
                for i, d in enumerate(deltas)]

    def test_campaign_8_pattern_advisory_only(self):
        guard = Watchdog(Config())
        old = Watchdog(Config(gpu_junction_warn_c=95))
        samples = self.samples(35, 37, 38, 37, 38, 38, 37)
        for edge in (57, 57, 58):
            data = normal(gpu_junction_c=95, gpu_edge_c=edge, gpu_mem_c=70)
            self.assertEqual(guard.inspect(data, inference=True), ([], None))
            _, old_stop = old.inspect(data)
        self.assertIn("junction 95°C", old_stop)
        peak, sustained, episodes = cooling_summary(samples, 1)
        self.assertEqual((peak, sustained, len(episodes[0])), (38, 37, 7))
        lines = cooling_report(samples, {"config": {"sample_seconds": 1, "dedicated": Config().dedicated}})
        self.assertIn("Cooling investigation recommended", "\n".join(lines))
        self.assertIn("| 26 | 7 | 6.00 | 35 | 37 | 38 |", lines)

    def test_strict_threshold_and_isolated_spikes(self):
        self.assertEqual(cooling_summary(self.samples(30, 38, 39, 30, 40), 1), (40, 30, []))
        self.assertEqual(cooling_summary(self.samples(None, None), 1), (None, None, []))
        self.assertEqual(cooling_summary(self.samples(35, 36, None, 37), 1), (37, None, []))

    def test_boundary_and_gap_do_not_manufacture_streak(self):
        samples = self.samples(37, 42, 38, 36)
        samples[1]["source"] = "boundary"
        samples[3]["ts"] = 10
        self.assertEqual(cooling_summary(samples, 1), (42, None, []))

    def test_pairing_and_precision(self):
        for edge, junction, expected in [(None, 95, None), (58, None, None),
                                         (58, 58, 0), (57.1, 87.1, 30), (58, 95, 37)]:
            data = normal(gpu_edge_c=edge, gpu_junction_c=junction)
            self.assertEqual(hardware.junction_edge_delta(data), expected)

    def test_historical_request_peak_uses_simultaneous_pairs(self):
        db = Store(":memory:")
        self.addCleanup(db.db.close)
        for edge, junction in [(54, 92), (58, 95), (None, 100)]:
            db.snapshot(8, 26, normal(gpu_edge_c=edge, gpu_junction_c=junction))
        self.assertEqual(db.peaks(26)["peak_gpu_junction_edge_delta_c"], 38)


class Compatibility(unittest.TestCase):
    def test_legacy_samples_round_trip_without_relabeling(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "old.sqlite"
            old = Store(path)
            cfg = dict(model="fixture", dedicated=Config().dedicated, integrated=Config().integrated,
                       gpu_warn_c=88, gpu_critical_c=95)
            meta = dict(ollama=dict(quantization="test", version="fixture", limit=4096, modes=[False]),
                        system=dict(os="Linux", kernel="test", cpu="test"), warnings=[])
            cid = old.create("quick", cfg, meta, [], [])
            old.snapshot(cid, None, dict(temp_c=91, igpu_temp_c=42), ["GPU C 91.00"])
            old.state(cid, "failed", "Sustained warning GPU C 91.00")
            raw = old.sql("SELECT data FROM samples").fetchone()[0]
            old.db.close()
            db = Store(path)
            report = generate(db, cid, tmp).read_text()
            self.assertIn("Historical samples", report)
            self.assertIn("Sustained warning GPU C 91.00", report)
            self.assertEqual(db.sql("SELECT data FROM samples").fetchone()[0], raw)
            self.assertNotIn("gpu_edge_c", json.loads(raw))
            self.assertEqual(db.campaign(cid)["config"], cfg)
            new = db.create("quick", {}, {}, [], [])
            db.snapshot(new, 1, normal())
            self.assertEqual(db.peaks(1)["peak_gpu_junction_c"], 91)
            self.assertIsNone(db.peaks(1)["peak_temp_c"])
            db.db.close()

    def test_no_interpolation_through_unavailable_temperatures(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "temperature.svg"
            graph(path, "Test", "seconds", {"edge": [(0, 40), (1, None), (2, 60)]}, True)
            self.assertEqual(path.read_text().count("<circle"), 2)
            self.assertNotIn("<polyline", path.read_text())
