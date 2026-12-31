from __future__ import annotations

import gzip
import json
import os
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path
from unittest.mock import patch

from core.http_console import create_console_server
from core.log_retention import LogRetention, find_managed_log, load_retention_config
from core.application import GeminiMateService
from core.remote_ssh import RemoteSshManager
from core.storage import save_config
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

    def test_from_config_defaults_and_enabled_modes(self):
        data_root = Path(self.temporary.name) / "data-cfg"
        with patch.dict(os.environ, {"GEMINIMATE_HOME": str(data_root)}, clear=False):
            cfg = load_retention_config()
            self.assertEqual(cfg, {"enabled": False, "mode": "gzip", "max_age_days": 30, "max_files": 1000})
            self.assertIsNone(LogRetention.from_config(self.log_dir))

            save_config({"log_retention": {"enabled": True, "mode": "delete", "max_age_days": 14, "max_files": 50}})
            retention = LogRetention.from_config(self.log_dir)
            self.assertIsNotNone(retention)
            self.assertEqual(retention.mode, "delete")
            self.assertEqual(retention.max_age_days, 14)
            self.assertEqual(retention.max_files, 50)

    def test_gzip_mode_compresses_and_remains_readable(self):
        name = self._log_name("bash", 21)
        path = self.log_dir / name
        payload = "compressed log line\n" * 400
        path.write_text(payload, encoding="utf-8")
        old = time.time() - 45 * 86400
        os.utime(path, (old, old))

        retention = LogRetention(self.log_dir, max_age_days=30, max_files=100, mode="gzip")
        result = retention.run()
        self.assertEqual(result["mode"], "gzip")
        self.assertEqual(result["count"], 1)
        self.assertEqual(result["compressed"], [f"{name}.gz"])
        self.assertFalse(path.exists())
        gz_path = self.log_dir / "archive" / f"{name}.gz"
        self.assertTrue(gz_path.is_file())
        self.assertGreater(result["freed_bytes"], 0)

        located = find_managed_log(self.log_dir, name)
        self.assertIsNotNone(located)
        self.assertEqual(located.resolve(), gz_path.resolve())
        located_gz = find_managed_log(self.log_dir, f"{name}.gz")
        self.assertIsNotNone(located_gz)
        self.assertEqual(located_gz.resolve(), gz_path.resolve())
        with patch.dict(os.environ, {"GEMINIMATE_LOG_DIR": str(self.log_dir)}):
            self.assertEqual(CoreTools.read_full_log(name), payload)
            self.assertEqual(CoreTools.read_full_log(f"{name}.gz"), payload)

    def test_delete_mode_respects_grace_period_and_protects_special_files(self):
        now = 2_000_000_000.0
        old_name = self._log_name("ssh", 31)
        fresh_name = self._log_name("bash", 32)
        sym_name = self._log_name("bash", 33)

        old_path = self.log_dir / old_name
        old_path.write_text("expired ssh log", encoding="utf-8")
        os.utime(old_path, (now - 10 * 86400, now - 10 * 86400))

        fresh_path = self.log_dir / fresh_name
        fresh_path.write_text("active log", encoding="utf-8")
        os.utime(fresh_path, (now - 10, now - 10))

        target_file = Path(self.temporary.name) / "external.log"
        target_file.write_text("do not delete", encoding="utf-8")
        sym_path = self.log_dir / sym_name
        sym_path.symlink_to(target_file)

        core_log = self.log_dir / "core.log"
        core_log.write_text("core runtime", encoding="utf-8")
        os.utime(core_log, (now - 100 * 86400, now - 100 * 86400))
        job_log = self.log_dir / "job-123-abcdef.log"
        job_log.write_text("bg job", encoding="utf-8")
        os.utime(job_log, (now - 100 * 86400, now - 100 * 86400))

        retention = LogRetention(self.log_dir, max_age_days=1, max_files=1, mode="delete")
        result = retention.run(now=now)
        self.assertEqual(result["mode"], "delete")
        self.assertEqual(result["deleted"], [old_name])
        self.assertFalse(old_path.exists())
        self.assertTrue(fresh_path.is_file())
        self.assertTrue(core_log.is_file())
        self.assertTrue(job_log.is_file())
        self.assertTrue(sym_path.is_symlink())
        self.assertTrue(target_file.is_file())

    def test_http_console_log_retention_api(self):
        workspace = Path(self.temporary.name) / "workspace-http"
        workspace.mkdir()
        data_root = Path(self.temporary.name) / "data-http"
        old_name = self._log_name("bash", 41)
        old_path = self.log_dir / old_name
        old_path.write_text("old console test log\n" * 50, encoding="utf-8")
        old_ts = time.time() - 40 * 86400
        os.utime(old_path, (old_ts, old_ts))

        with patch.dict(os.environ, {"GEMINIMATE_HOME": str(data_root), "GEMINIMATE_LOG_DIR": str(self.log_dir)}):
            service = GeminiMateService(workspace)
            self.addCleanup(service.shutdown)
            server = create_console_server(service, "127.0.0.1", 0)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            self.addCleanup(lambda: (server.shutdown(), server.server_close()))
            base = f"http://127.0.0.1:{server.server_address[1]}"
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

            def _get(path: str):
                with opener.open(f"{base}{path}", timeout=5) as resp:
                    return resp.status, json.loads(resp.read().decode("utf-8"))

            def _post(path: str, payload: dict):
                req = urllib.request.Request(
                    f"{base}{path}",
                    data=json.dumps(payload).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with opener.open(req, timeout=5) as resp:
                    return resp.status, json.loads(resp.read().decode("utf-8"))

            code, pref_data = _get("/api/preferences")
            self.assertEqual(code, 200)
            self.assertEqual(pref_data["log_retention"]["mode"], "gzip")
            self.assertEqual(pref_data["log_retention"]["preview"]["count"], 1)

            code, saved = _post("/api/preferences", {
                "log_retention": {"enabled": True, "mode": "gzip", "max_age_days": 15, "max_files": 200},
            })
            self.assertEqual(code, 200)
            self.assertTrue(saved["log_retention"]["enabled"])
            self.assertEqual(saved["log_retention"]["max_age_days"], 15)
            self.assertIsNotNone(service.tools.log_retention)

            code, prev_res = _post("/api/logs/retention", {"action": "preview"})
            self.assertEqual(code, 200)
            self.assertEqual(prev_res["result"]["count"], 1)

            code, run_res = _post("/api/logs/retention", {"action": "run", "mode": "gzip"})
            self.assertEqual(code, 200)
            self.assertEqual(run_res["result"]["count"], 1)
            self.assertEqual(run_res["result"]["compressed"], [f"{old_name}.gz"])
            self.assertFalse(old_path.exists())
            self.assertTrue((self.log_dir / "archive" / f"{old_name}.gz").is_file())

    def test_remote_ssh_folded_log_schedules_retention_from_config(self):
        workspace = Path(self.temporary.name) / "workspace-ssh"
        workspace.mkdir()
        data_root = Path(self.temporary.name) / "data-ssh"
        env = {
            "GEMINIMATE_HOME": str(data_root),
            "GEMINIMATE_LOG_DIR": str(self.log_dir),
            "GEMINIMATE_LOG_RETENTION": "",
        }
        with patch.dict(os.environ, env, clear=False):
            save_config({"log_retention": {"enabled": True, "mode": "gzip", "max_age_days": 14, "max_files": 50}})
            service = GeminiMateService(workspace)
            self.addCleanup(service.shutdown)
            service.guard.set_control(mode="bypass")
            manager = RemoteSshManager(service.guard)
            fake_host = {
                "alias": "demo",
                "target": "alice@example.invalid",
                "enabled": True,
                "access": "readonly",
            }
            long_stdout = "\n".join(f"remote-line-{index}" for index in range(1500))
            completed = subprocess.CompletedProcess(["ssh"], 0, stdout=long_stdout, stderr="")
            with patch.object(manager, "get_host", return_value=fake_host), patch.object(
                manager,
                "_run_ssh_process",
                return_value=completed,
            ), patch.object(
                LogRetention,
                "from_config",
                wraps=LogRetention.from_config,
            ) as from_config, patch.object(LogRetention, "schedule") as schedule:
                result = manager.run_command("demo", "uname -a")
            self.assertTrue(result["truncated"])
            self.assertTrue(Path(result["full_log"]).is_file())
            from_config.assert_called_once_with(self.log_dir)
            schedule.assert_called_once_with()

    def test_read_full_log_rejects_same_directory_symlink_to_core_log(self):
        core_log = self.log_dir / "core.log"
        core_log.write_text("sensitive core runtime log", encoding="utf-8")
        sym_name = self._log_name("bash", 99)
        sym_path = self.log_dir / sym_name
        sym_path.symlink_to(core_log)
        with patch.dict(os.environ, {"GEMINIMATE_LOG_DIR": str(self.log_dir)}):
            with self.assertRaises(FileNotFoundError):
                CoreTools.read_full_log(sym_name)

    def test_resolve_active_respects_explicit_env_disable_without_config_fallback(self):
        data_root = Path(self.temporary.name) / "data-env-disable"
        with patch.dict(os.environ, {"GEMINIMATE_HOME": str(data_root)}, clear=False):
            save_config({"log_retention": {"enabled": True, "mode": "gzip", "max_age_days": 14, "max_files": 50}})
            for disabled_val in ("0", "false", "off"):
                with patch.dict(os.environ, {"GEMINIMATE_LOG_RETENTION": disabled_val}, clear=False):
                    self.assertIsNone(LogRetention.resolve_active(self.log_dir))
            env_copy = dict(os.environ)
            env_copy.pop("GEMINIMATE_LOG_RETENTION", None)
            with patch.dict(os.environ, env_copy, clear=True):
                active = LogRetention.resolve_active(self.log_dir)
                self.assertIsNotNone(active)
                self.assertEqual(active.mode, "gzip")


if __name__ == "__main__":
    unittest.main()
