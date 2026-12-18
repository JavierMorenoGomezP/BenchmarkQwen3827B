"""Regression controls for journal classification and clock-independent filtering."""
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from ollabench import logs

BOOT = "0123456789abcdef0123456789abcdef"


def item(message, mono, wall, cursor="c1", boot=BOOT):
    return {"MESSAGE": message, "__MONOTONIC_TIMESTAMP": str(int(mono * 1e6)),
            "__REALTIME_TIMESTAMP": str(int(wall * 1e6)), "__CURSOR": cursor,
            "_BOOT_ID": boot, "_TRANSPORT": "kernel"}


def response(*rows, stderr=""):
    return SimpleNamespace(returncode=0, stdout="\n".join(json.dumps(row) for row in rows), stderr=stderr)


class JournalClockRegression(unittest.TestCase):
    def test_benign_default(self):
        self.assertEqual(logs.classify("amdgpu 0000:0e:00.0: Trusted Memory Zone (TMZ) feature disabled as experimental (default)"), "diagnostic")

    def test_serious_signatures(self):
        for message in ("amdgpu: device lost from bus!", "SMU is in hanged state, failed to send smu message!",
                        "MES failed to respond to msg", "SMU: bus error for message: SetWorkloadMask(36)",
                        "amdgpu: ring gfx timeout", "amdgpu: VM_L2_PROTECTION_FAULT_STATUS",
                        "REG_WAIT timeout 1us", "failed to pin framebuffer", "amdgpu: GPU faults detected"):
            with self.subTest(message=message):
                self.assertEqual(logs.classify(message), "driver")
        self.assertEqual(logs.classify("Out of memory: Killed process"), "oom")
        self.assertEqual(logs.classify("truncating input prompt"), "truncation")

    @patch.object(logs.Path, "read_text", return_value=BOOT)
    @patch.object(logs.subprocess, "run")
    def test_clock_jump(self, run, boot):
        run.return_value = response(item("amdgpu: GPU reset", 10, 20000),
                                    item("amdgpu: GPU reset", 140, 16000, "c2"))
        events, err = logs.journal(100)
        self.assertIsNone(err)
        self.assertEqual([e["ts"] for e in events], [16000])
        self.assertNotIn("--since", run.call_args.args[0])

    @patch.object(logs.Path, "read_text", return_value=BOOT)
    @patch.object(logs.subprocess, "run")
    def test_cursor_tracks_unclassified_rows(self, run, boot):
        run.side_effect = [response(item("amdgpu: GPU reset", 140, 16000),
                                    item("ordinary message", 141, 16001, "c2")),
                           response(item("amdgpu: device lost from bus!", 142, 15000, "c3"))]
        state = {}
        events, err = logs.journal(100, cursor=state)
        self.assertIsNone(err)
        self.assertEqual(len(events), 1)
        self.assertEqual(state["value"], "c2")
        events, err = logs.journal(100, cursor=state)
        self.assertEqual(len(events), 1)
        self.assertIn("c2", run.call_args.args[0])
        self.assertEqual(state["value"], "c3")

    @patch.object(logs.Path, "read_text", return_value=BOOT)
    @patch.object(logs.subprocess, "run")
    def test_wrong_boot(self, run, boot):
        run.return_value = response(item("amdgpu: GPU reset", 140, 16000, boot="bad"))
        events, err = logs.journal(100)
        self.assertEqual(events, [])
        self.assertIn("boot ID", err)

    @patch.object(logs.Path, "read_text", return_value=BOOT)
    @patch.object(logs.subprocess, "run")
    def test_failure_does_not_advance_cursor(self, run, boot):
        state = {"value": "old"}
        run.return_value = response(item("amdgpu: GPU reset", 140, 16000), stderr="journal access warning")
        events, err = logs.journal(100, cursor=state)
        self.assertEqual(len(events), 1)
        self.assertTrue(err)
        self.assertEqual(state["value"], "old")
        run.return_value = SimpleNamespace(returncode=1, stdout="", stderr="Permission denied")
        self.assertEqual(logs.journal(100, cursor=state), ([], "Permission denied"))
        self.assertEqual(state["value"], "old")

    @patch.object(logs.Path, "read_text", return_value=BOOT)
    @patch.object(logs.subprocess, "run")
    def test_previous_boot_not_filtered(self, run, boot):
        run.return_value = response(item("amdgpu: GPU reset", 10, 20000, boot="other"))
        events, err = logs.journal(previous=True)
        self.assertIsNone(err)
        self.assertEqual(len(events), 1)
        self.assertIn("-1", run.call_args.args[0])
