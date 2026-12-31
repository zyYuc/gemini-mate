from __future__ import annotations

import json
import os
import re
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.ledger import Ledger
from core.runtime_log import log_info, sanitize_log_text, truncate_core_log_if_needed


class LedgerRotationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.data_home = Path(self.temporary.name) / "gm-home"
        self.data_home.mkdir()

    def test_default_threshold_is_20mb(self):
        self.assertEqual(Ledger.MAX_FILE_BYTES, 20 * 1024 * 1024)
        with patch.dict(os.environ, {"GEMINIMATE_HOME": str(self.data_home)}, clear=False):
            os.environ.pop("GEMINIMATE_LEDGER_MAX_BYTES", None)
            ledger = Ledger()
            self.assertEqual(ledger._effective_max_bytes(), 20 * 1024 * 1024)

    def test_rotation_archives_atomically_without_losing_current_event(self):
        with patch.dict(os.environ, {"GEMINIMATE_HOME": str(self.data_home)}, clear=False):
            ledger = Ledger(max_bytes=260)
            first = ledger.record({"tool": "read", "target": "a.py", "status": "completed"})
            second = ledger.record({"tool": "write", "target": "b.py", "added": 10, "removed": 2, "status": "completed"})
            self.assertEqual(len(ledger.events(limit=None)), 2)

            # 触发轮转：当前文件 + 新事件超过 260 字节
            third = ledger.record({"tool": "bash", "target": "pytest -q " + ("x" * 120), "duration_ms": 42, "exit_code": 0, "status": "completed"})

            archives = sorted(self.data_home.glob("events-*.jsonl"))
            self.assertEqual(len(archives), 1)
            archive = archives[0]
            self.assertRegex(archive.name, r"^events-\d{8}-\d{6}-[0-9a-f]{6}\.jsonl$")
            if os.name != "nt":
                self.assertEqual(stat.S_IMODE(archive.stat().st_mode), 0o600)
                self.assertEqual(stat.S_IMODE(ledger.path.stat().st_mode), 0o600)

            archived_lines = [json.loads(line) for line in archive.read_text(encoding="utf-8").splitlines() if line.strip()]
            self.assertEqual([item["target"] for item in archived_lines], [first["target"], second["target"]])

            active_events = ledger.events(limit=None)
            self.assertEqual(len(active_events), 1)
            self.assertEqual(active_events[0]["target"], third["target"])

            summary = ledger.aggregate("7d")
            self.assertEqual(summary["calls"], 1)
            self.assertEqual(summary["tools"].get("bash"), 1)
            report = ledger.export_markdown("7d")
            self.assertIn("GeminiMate 工作报告", report)
            self.assertIn("pytest -q", report)

    def test_rotation_threshold_configurable_via_env(self):
        with patch.dict(
            os.environ,
            {"GEMINIMATE_HOME": str(self.data_home), "GEMINIMATE_LEDGER_MAX_BYTES": "180"},
            clear=False,
        ):
            ledger = Ledger()
            self.assertEqual(ledger._effective_max_bytes(), 180)
            ledger.record({"tool": "read", "target": "one.py", "status": "completed"})
            ledger.record({"tool": "read", "target": "two.py " + ("z" * 100), "status": "completed"})
            archives = list(self.data_home.glob("events-*.jsonl"))
            self.assertEqual(len(archives), 1)
            self.assertEqual(len(ledger.events(limit=None)), 1)

    def test_runtime_log_sanitizes_secrets_and_truncates_oversized_core_log(self):
        cleaned = sanitize_log_text("Authorization: Bearer secret_abc123 token=xyz999 /mcp/tok_1234567890")
        self.assertNotIn("secret_abc123", cleaned)
        self.assertNotIn("xyz999", cleaned)
        self.assertNotIn("tok_1234567890", cleaned)

        log_dir = self.data_home / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        core_log = log_dir / "core.log"
        core_log.write_text(("line-payload-0123456789\n") * 500, encoding="utf-8")
        self.assertGreater(core_log.stat().st_size, 4096)

        truncated = truncate_core_log_if_needed(max_bytes=4096, log_path=core_log)
        self.assertTrue(truncated)
        self.assertLess(core_log.stat().st_size, 4096)
        content = core_log.read_text(encoding="utf-8")
        self.assertIn("自动截断旧日志", content)

        with patch.dict(os.environ, {"GEMINIMATE_LOG_DIR": str(log_dir)}, clear=False):
            line = log_info("test", "hello password=mysecret")
        self.assertIn("[INFO] [test]", line)
        self.assertNotIn("mysecret", line)

    def test_update_across_rotation_recovers_from_archive_without_key_error(self):
        with patch.dict(os.environ, {"GEMINIMATE_HOME": str(self.data_home)}, clear=False):
            ledger = Ledger(max_bytes=260)
            running = ledger.record({
                "event_id": "bg-rotate-1",
                "tool": "bash",
                "target": "[background:job-1] long build",
                "status": "running",
                "duration_ms": 0,
            })
            # 写入足够大的事件触发轮转，使 bg-rotate-1 落入归档文件
            ledger.record({
                "tool": "bash",
                "target": "trigger-rotation " + ("x" * 220),
                "status": "completed",
                "duration_ms": 10,
            })
            archives = list(self.data_home.glob("events-*.jsonl"))
            self.assertEqual(len(archives), 1)

            updated = ledger.update("bg-rotate-1", {
                "status": "completed",
                "exit_code": 0,
                "duration_ms": 456,
            })
            self.assertEqual(updated["event_id"], "bg-rotate-1")
            self.assertEqual(updated["status"], "completed")
            self.assertEqual(updated["exit_code"], 0)
            self.assertEqual(updated["tool"], "bash")
            self.assertEqual(updated["target"], running["target"])
            self.assertEqual(updated["timestamp"], running["timestamp"])

            active_match = [ev for ev in ledger.events(limit=None) if ev.get("event_id") == "bg-rotate-1"]
            self.assertEqual(len(active_match), 1)
            self.assertEqual(active_match[0]["status"], "completed")

            # 即使活动账本与归档均无原记录，也不应抛 KeyError
            orphan = ledger.update("orphan-event-id", {"tool": "remote_ssh", "status": "failed", "exit_code": 1})
            self.assertEqual(orphan["event_id"], "orphan-event-id")
            self.assertEqual(orphan["status"], "failed")


if __name__ == "__main__":
    unittest.main()
