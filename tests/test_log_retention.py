from __future__ import annotations

import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from core.log_retention import LogRetention, find_managed_log
from core.application import GeminiMateService
from core.remote_ssh import RemoteSshManager
from core.tools_core import CoreTools


class LogRetentionTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.log_dir = Path(self.temporary.name) / "logs"
        self.log_dir.mkdir()

    @staticmethod
    def _log_name(prefix: str, index: int) -> str:
        return f"{prefix}-{1_700_000_000 + index}-123-{index:08x}.log"

    def test_retention_is_off_unless_explicitly_enabled(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(LogRetention.from_environment(self.log_dir))
        with patch.dict(os.environ, {
            "GEMINIMATE_LOG_RETENTION": "1",
            "GEMINIMATE_LOG_RETENTION_MAX_AGE_DAYS": "7",
            "GEMINIMATE_LOG_RETENTION_MAX_FILES": "12",
        }, clear=True):
            retention = LogRetention.from_environment(self.log_dir)
        self.assertIsNotNone(retention)
        self.assertEqual(retention.max_age_days, 7)
        self.assertEqual(retention.max_files, 12)

    def test_preview_is_read_only_and_archive_uses_age_or_count(self):
        now = 2_000_000_000.0
        names = [self._log_name("bash", index) for index in range(3)]
        for index, name in enumerate(names):
            path = self.log_dir / name
            path.write_text(f"content-{index}", encoding="utf-8")
            os.utime(path, (now - (index + 1) * 86400, now - (index + 1) * 86400))
        (self.log_dir / "job-1.log").write_text("job", encoding="utf-8")
        (self.log_dir / "core.log").write_text("core", encoding="utf-8")
        (self.log_dir / "other-1-2-12345678.log").write_text("other", encoding="utf-8")

        retention = LogRetention(self.log_dir, max_age_days=2, max_files=1)
        preview = retention.preview(now=now)
        self.assertEqual(preview["count"], 2)
        self.assertTrue(all((self.log_dir / name).is_file() for name in names))
        self.assertFalse((self.log_dir / "archive").exists())

        archived = retention.archive(now=now)
        self.assertEqual(archived["count"], 2)
        self.assertEqual(sorted(archived["moved"]), sorted(names[1:]))
        self.assertEqual((self.log_dir / "job-1.log").read_text(encoding="utf-8"), "job")
        self.assertEqual((self.log_dir / "core.log").read_text(encoding="utf-8"), "core")
        self.assertEqual((self.log_dir / "archive" / names[1]).read_text(encoding="utf-8"), "content-1")

    def test_archived_full_log_remains_readable_by_existing_name(self):
        name = self._log_name("ssh", 9)
        path = self.log_dir / name
        path.write_text("saved ssh output", encoding="utf-8")
        old = time.time() - 40 * 86400
        os.utime(path, (old, old))
        retention = LogRetention(self.log_dir, max_age_days=30, max_files=100)
        self.assertEqual(retention.archive()["count"], 1)
        archived_path = find_managed_log(self.log_dir, name)
        self.assertIsNotNone(archived_path)
        self.assertEqual(archived_path.name, name)
        self.assertEqual(archived_path.parent.name, "archive")
        with patch.dict(os.environ, {"GEMINIMATE_LOG_DIR": str(self.log_dir)}):
            self.assertEqual(CoreTools.read_full_log(name), "saved ssh output")
        self.assertIsNone(find_managed_log(self.log_dir, "../job-123.log"))

    def test_archive_failures_are_reported_without_raising(self):
        name = self._log_name("bash", 2)
        path = self.log_dir / name
        path.write_text("old", encoding="utf-8")
        old = time.time() - 40 * 86400
        os.utime(path, (old, old))
        retention = LogRetention(self.log_dir, max_age_days=30)
        with patch("core.log_retention.os.rename", side_effect=OSError("mock archive failure")):
            result = retention.archive()
        self.assertEqual(result["moved"], [])
        self.assertEqual(result["failures"][0]["name"], name)

    def test_ssh_argv_adds_keepalive_defaults_without_overriding_user_config(self):
        spec = {"target": "alice@example.invalid", "port": 2202, "auth_type": "key"}
        with patch.dict(os.environ, {"GEMINIMATE_SSH_CONFIG": str(self.log_dir / "missing-ssh-config")}):
            argv = RemoteSshManager._build_ssh_argv(spec, "uptime")
        self.assertIn("ServerAliveInterval=15", argv)
        self.assertIn("ServerAliveCountMax=3", argv)
        self.assertEqual(argv[argv.index("-p") + 1], "2202")

        config = self.log_dir / "ssh_config"
        config.write_text("Host *\n  ServerAliveInterval 45\nHost example.invalid\n  ServerAliveCountMax=9\n", encoding="utf-8")
        with patch.dict(os.environ, {"GEMINIMATE_SSH_CONFIG": str(config)}):
            argv = RemoteSshManager._build_ssh_argv(spec, "uptime")
        self.assertNotIn("ServerAliveInterval=15", argv)
        self.assertNotIn("ServerAliveCountMax=3", argv)

    def test_core_bash_schedules_retention_after_full_log_is_closed(self):
        workspace = Path(self.temporary.name) / "workspace"
        workspace.mkdir()
        data_root = Path(self.temporary.name) / "data"
        with patch.dict(os.environ, {
            "GEMINIMATE_HOME": str(data_root),
            "GEMINIMATE_LOG_DIR": str(self.log_dir),
            "GEMINIMATE_LOG_RETENTION": "1",
            "GEMINIMATE_OUTPUT_LINES": "20",
        }):
            service = GeminiMateService(workspace)
            self.addCleanup(service.shutdown)
            service.guard.set_control(mode="bypass")
            retention = service.tools.log_retention
            self.assertIsNotNone(retention)
            with patch.object(retention, "schedule") as schedule, patch.object(
                service.tools,
                "_run_bash_subprocess",
                return_value=("\n".join(f"line-{index}" for index in range(50)), 0),
            ):
                result = service.tools.bash("echo generated")
            self.assertTrue(Path(result["full_log"]).is_file())
            schedule.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
