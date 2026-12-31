from __future__ import annotations

import os
import shutil
import stat
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from core.application import GeminiMateService, REMOTE_SSH_INPUT_SCHEMA
from core.remote_ssh import RemoteSshManager


def _make_mock_ssh(directory: Path, name: str, body: str) -> Path:
    script = directory / name
    script.write_text(f"#!{sys.executable}\n{body}", encoding="utf-8")
    script.chmod(0o700)
    return script


class RemoteSshEnhancementsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.workspace = self.root / "ws"
        self.workspace.mkdir()
        self.data_home = self.root / "gm_home"
        self.log_dir = self.root / "logs"
        self.missing_ssh_cfg = self.root / "no_ssh_config"

        self._env_patch = patch.dict(
            os.environ,
            {
                "GEMINIMATE_HOME": str(self.data_home),
                "GEMINIMATE_LOG_DIR": str(self.log_dir),
                "GEMINIMATE_SSH_CONFIG": str(self.missing_ssh_cfg),
            },
        )
        self._env_patch.start()
        self.addCleanup(self._env_patch.stop)

        self.service = GeminiMateService(self.workspace)
        self.addCleanup(self.service.shutdown)
        self.service.guard.set_control(mode="bypass")

    def test_control_master_injected_on_posix_and_skipped_on_windows(self) -> None:
        spec = {"target": "alice@example.invalid", "port": 2222, "auth_type": "key"}
        with patch("core.remote_ssh.IS_WINDOWS", False):
            argv = RemoteSshManager._build_ssh_argv(spec, "uptime")
        self.assertIn("ControlMaster=auto", argv)
        self.assertIn("ControlPersist=60", argv)
        ctl_opts = [item for item in argv if item.startswith("ControlPath=")]
        self.assertEqual(len(ctl_opts), 1)
        ctl_path = Path(ctl_opts[0].split("=", 1)[1])
        self.assertEqual(ctl_path.name, "%C")
        ctl_dir = ctl_path.parent
        self.assertTrue(ctl_dir.is_dir())
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(ctl_dir.stat().st_mode), 0o700)

        with patch("core.remote_ssh.IS_WINDOWS", True):
            win_argv = RemoteSshManager._build_ssh_argv(spec, "uptime")
        self.assertFalse(any(item.startswith("ControlMaster=") for item in win_argv))
        self.assertFalse(any(item.startswith("ControlPersist=") for item in win_argv))
        self.assertFalse(any(item.startswith("ControlPath=") for item in win_argv))

    def test_control_master_respects_existing_user_ssh_config(self) -> None:
        spec = {"target": "alice@example.invalid", "port": 22, "auth_type": "key"}
        cfg = self.root / "ssh_config_custom"
        cfg.write_text(
            "Host *\n"
            "  ControlMaster no\n"
            "  ControlPersist 120\n"
            "  ControlPath ~/.ssh/cm-%r@%h:%p\n",
            encoding="utf-8",
        )
        with patch.dict(os.environ, {"GEMINIMATE_SSH_CONFIG": str(cfg)}), patch("core.remote_ssh.IS_WINDOWS", False):
            argv = RemoteSshManager._build_ssh_argv(spec, "uptime")
        self.assertNotIn("ControlMaster=auto", argv)
        self.assertNotIn("ControlPersist=60", argv)
        self.assertFalse(any(item.startswith("ControlPath=") for item in argv))

    def test_control_dir_falls_back_to_short_tmp_when_data_root_too_long(self) -> None:
        if os.name != "posix":
            self.skipTest("仅 POSIX 平台测试 /tmp ControlPath 长度回退")
        long_home = self.root / ("a" * 80) / "deep_geminimate_home"
        with patch.dict(os.environ, {"GEMINIMATE_HOME": str(long_home)}), patch("core.remote_ssh.IS_WINDOWS", False):
            ctl_dir = RemoteSshManager._control_dir()
        self.assertTrue(str(ctl_dir).startswith("/tmp/gm-ssh-"))
        self.assertLessEqual(len(str(ctl_dir)) + 41, 104)
        self.assertTrue(ctl_dir.is_dir())
        self.assertEqual(stat.S_IMODE(ctl_dir.stat().st_mode), 0o700)

        short_base = Path(tempfile.mkdtemp(prefix="gm-", dir="/tmp"))
        self.addCleanup(shutil.rmtree, short_base, True)
        with patch.dict(os.environ, {"GEMINIMATE_HOME": str(short_base)}), patch("core.remote_ssh.IS_WINDOWS", False):
            short_ctl = RemoteSshManager._control_dir()
        self.assertEqual(short_ctl.resolve(), (short_base / "ctl").resolve())

    def test_remote_background_job_lifecycle_pagination_hub_and_ledger(self) -> None:
        self.assertIn("background", REMOTE_SSH_INPUT_SCHEMA["properties"])
        self.assertEqual(REMOTE_SSH_INPUT_SCHEMA["properties"]["timeout"]["maximum"], 1800)

        self.service.remote.upsert_host({
            "alias": "bg_box",
            "target": "dev@bg.invalid",
            "port": 22,
            "access": "readwrite",
            "auth_type": "key",
            "enabled": True,
        })

        mock_ssh = _make_mock_ssh(
            self.root,
            "mock_bg_ssh.py",
            "import sys, time\n"
            "cmd = sys.argv[-1]\n"
            "if 'LONG_SLEEP' in cmd:\n"
            "    print('SLEEP_STARTED', flush=True)\n"
            "    time.sleep(20)\n"
            "else:\n"
            "    print('REMOTE_LINE_1', flush=True)\n"
            "    time.sleep(0.15)\n"
            "    print('REMOTE_LINE_2_' + 'X' * 40, flush=True)\n",
        )

        with patch.dict(os.environ, {"GEMINIMATE_SSH_BIN": str(mock_ssh)}):
            started = self.service.call_tool("remote_ssh", {
                "action": "run",
                "host": "bg_box",
                "command": "echo demo",
                "background": True,
                "timeout": 600,
            })
            self.assertTrue(started["background"])
            self.assertEqual(started["status"], "running")
            jid = started["job_id"]
            self.assertTrue(jid.startswith("ssh-"))
            self.assertTrue(started["log_file"].startswith("job-ssh-"))
            self.assertTrue(Path(started["full_log"]).is_file())

            # 同时启动一个本地 bash 后台任务，验证 tool:job_status 无参合并列出
            local_started = self.service.call_tool("bash", {
                "command": f"{sys.executable} -c \"import time; print('LOCAL_OK', flush=True); time.sleep(0.05)\"",
                "background": True,
            })
            merged = self.service.call_tool("extension_hub", {
                "action": "call",
                "name": "tool:job_status",
                "arguments": {},
            })
            listed_ids = {item["job_id"] for item in merged["jobs"]}
            self.assertIn(jid, listed_ids)
            self.assertIn(local_started["job_id"], listed_ids)
            self.assertEqual(merged["count"], len(merged["jobs"]))

            # 等待远程后台任务完成
            deadline = time.monotonic() + 5.0
            st = {}
            while time.monotonic() < deadline:
                st = self.service.call_tool("extension_hub", {
                    "action": "call",
                    "name": "tool:job_status",
                    "arguments": {"job_id": jid},
                })
                if st["status"] != "running":
                    break
                time.sleep(0.05)
            self.assertEqual(st["status"], "exited")
            self.assertEqual(st["exit_code"], 0)

            # 直接分页读取输出（offset/limit）
            page1 = self.service.remote.get_job_output(jid, offset=0, limit=20)
            self.assertTrue(page1["has_more"])
            self.assertEqual(page1["offset"], 0)
            page2 = self.service.remote.get_job_output(jid, offset=page1["next_offset"], limit=1000)
            self.assertFalse(page2["has_more"])
            combined = page1["output"] + page2["output"]
            self.assertIn("REMOTE_LINE_1", combined)
            self.assertIn("REMOTE_LINE_2_", combined)

            # 通过 extension_hub tool:job_output 读取
            hub_out = self.service.call_tool("extension_hub", {
                "action": "call",
                "name": "tool:job_output",
                "arguments": {"job_id": jid},
            })
            self.assertEqual(hub_out["status"], "exited")
            self.assertIn("REMOTE_LINE_1", hub_out["output"])
            self.assertIn("REMOTE_LINE_2_", hub_out["output"])

            # 校验账本同一 event_id 已从 running 更新为 completed
            ev_id = started["event"]["event_id"]
            matched_events = [
                ev for ev in self.service.ledger.events(limit=None)
                if ev.get("event_id") == ev_id
            ]
            self.assertEqual(len(matched_events), 1)
            self.assertEqual(matched_events[0]["tool"], "remote_ssh")
            self.assertEqual(matched_events[0]["status"], "completed")
            self.assertEqual(matched_events[0]["exit_code"], 0)
            self.assertGreater(matched_events[0]["duration_ms"], 0)
            self.assertEqual(matched_events[0]["full_log"], started["log_file"])

            # 测试 tool:job_kill 终止远程长任务
            long_started = self.service.call_tool("remote_ssh", {
                "action": "run",
                "host": "bg_box",
                "command": "LONG_SLEEP",
                "background": True,
                "timeout": 1800,
            })
            long_jid = long_started["job_id"]
            killed = self.service.call_tool("extension_hub", {
                "action": "call",
                "name": "tool:job_kill",
                "arguments": {"job_id": long_jid},
            })
            self.assertTrue(killed["killed"])
            self.assertEqual(killed["status"], "killed")
            deadline = time.monotonic() + 5.0
            while self.service.remote.get_job_status(long_jid)["status"] == "running":
                self.assertLess(time.monotonic(), deadline)
                time.sleep(0.05)
            final_st = self.service.remote.get_job_status(long_jid)
            self.assertEqual(final_st["status"], "killed")

    def test_remote_background_job_switches_to_fallback_host(self) -> None:
        self.service.remote.upsert_host({
            "alias": "fb_box",
            "target": "dev@primary.invalid",
            "fallback_host": "backup.invalid",
            "port": 22,
            "access": "readwrite",
            "auth_type": "key",
            "enabled": True,
        })
        mock_ssh = _make_mock_ssh(
            self.root,
            "mock_fb_ssh.py",
            "import sys\n"
            "target = sys.argv[-2]\n"
            "if 'primary.invalid' in target:\n"
            "    sys.stderr.write('ssh: connect to host primary.invalid port 22: Connection refused\\n')\n"
            "    sys.exit(255)\n"
            "print('FALLBACK_OK', flush=True)\n",
        )
        with patch.dict(os.environ, {"GEMINIMATE_SSH_BIN": str(mock_ssh)}):
            started = self.service.call_tool("remote_ssh", {
                "action": "run",
                "host": "fb_box",
                "command": "uname -a",
                "background": True,
            })
            jid = started["job_id"]
            deadline = time.monotonic() + 5.0
            while self.service.remote.get_job_status(jid)["status"] == "running":
                self.assertLess(time.monotonic(), deadline)
                time.sleep(0.05)
            st = self.service.remote.get_job_status(jid)
            self.assertEqual(st["status"], "exited")
            self.assertEqual(st["exit_code"], 0)
            self.assertTrue(st["used_fallback"])
            self.assertEqual(st["used_target"], "dev@backup.invalid")
            out = self.service.remote.get_job_output(jid)
            self.assertIn("FALLBACK_OK", out["output"])

    def test_agent_chat_description_has_frozen_notice_and_keeps_functionality(self) -> None:
        listed = self.service.call_tool("extension_hub", {
            "action": "list",
            "query": "agent_chat",
        })
        chat_spec = next(item for item in listed["items"] if item["id"] == "tool:agent_chat")
        self.assertIn("【已冻结 · 兼容/派单回执模式】", chat_spec["description"])
        self.assertIn("不再新增群聊特性", chat_spec["description"])

        sent = self.service.call_tool("extension_hub", {
            "action": "call",
            "name": "tool:agent_chat",
            "arguments": {
                "action": "send",
                "room": "freeze-check",
                "sender": "Tester",
                "message": "receipt ok",
                "wait_seconds": 0,
            },
        })
        self.assertTrue(sent["ok"])

    def test_control_dir_reuses_fallback_mkdtemp_on_symlink_and_cleans_on_shutdown(self) -> None:
        if os.name != "posix":
            self.skipTest("仅 POSIX 平台测试 /tmp 符号链接回退")
        long_home = self.root / ("a" * 80) / "deep_geminimate_home"
        symlink_path = Path(f"/tmp/gm-ssh-{os.getuid()}")
        orig_is_symlink = Path.is_symlink

        def _fake_is_symlink(path_obj: Path) -> bool:
            if path_obj == symlink_path:
                return True
            return orig_is_symlink(path_obj)

        with patch.dict(os.environ, {"GEMINIMATE_HOME": str(long_home)}), patch(
            "core.remote_ssh.IS_WINDOWS", False
        ), patch.object(Path, "is_symlink", autospec=True, side_effect=_fake_is_symlink):
            first = RemoteSshManager._control_dir(self.service.remote._control_dirs)
            second = RemoteSshManager._control_dir(self.service.remote._control_dirs)
            self.assertEqual(first, second)
            self.assertNotEqual(first, symlink_path)
            self.assertTrue(first.is_dir())
            self.assertIn(first, self.service.remote._control_dirs)

            # shutdown() 应安全清理回退创建的临时控制目录
            self.service.remote.shutdown()
            self.assertFalse(first.exists())

    def test_remote_background_job_aborts_fallback_when_halted(self) -> None:
        self.service.remote.upsert_host({
            "alias": "halt_fb_box",
            "target": "dev@primary.invalid",
            "fallback_host": "backup.invalid",
            "port": 22,
            "access": "readwrite",
            "auth_type": "key",
            "enabled": True,
        })
        fallback_marker = self.root / "fallback_invoked.flag"
        mock_ssh = _make_mock_ssh(
            self.root,
            "mock_halt_fb_ssh.py",
            "import pathlib, sys, time\n"
            "target = sys.argv[-2]\n"
            "if 'primary.invalid' in target:\n"
            "    time.sleep(0.25)\n"
            "    sys.stderr.write('ssh: connect to host primary.invalid port 22: Connection refused\\n')\n"
            "    sys.exit(255)\n"
            f"pathlib.Path({str(fallback_marker)!r}).write_text('RAN', encoding='utf-8')\n"
            "print('FALLBACK_SHOULD_NOT_RUN', flush=True)\n",
        )
        with patch.dict(os.environ, {"GEMINIMATE_SSH_BIN": str(mock_ssh)}):
            started = self.service.call_tool("remote_ssh", {
                "action": "run",
                "host": "halt_fb_box",
                "command": "uname -a",
                "background": True,
            })
            jid = started["job_id"]
            self.service.guard.set_control(halt=True)
            self.assertTrue(self.service.guard.is_halted)
            deadline = time.monotonic() + 5.0
            while self.service.remote.get_job_status(jid)["status"] == "running":
                self.assertLess(time.monotonic(), deadline)
                time.sleep(0.05)
            st = self.service.remote.get_job_status(jid)
            self.assertFalse(st["used_fallback"])
            self.assertEqual(st["status"], "killed")
            self.assertFalse(fallback_marker.exists())

    def test_remote_ssh_reuses_log_retention_instance(self) -> None:
        with patch.dict(os.environ, {"GEMINIMATE_LOG_RETENTION": "1", "GEMINIMATE_LOG_RETENTION_MODE": "gzip"}, clear=False):
            first = self.service.remote._get_log_retention(self.log_dir)
            second = self.service.remote._get_log_retention(self.log_dir)
            self.assertIsNotNone(first)
            self.assertIs(first, second)


if __name__ == "__main__":
    unittest.main()
