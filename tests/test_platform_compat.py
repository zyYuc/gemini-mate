from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import platform_compat
from core.application import GeminiMateService


class PlatformCompatTests(unittest.TestCase):
    def test_username_home_and_termination_codes_are_non_empty(self):
        self.assertTrue(platform_compat.current_username())
        self.assertTrue(platform_compat.real_home_dir())
        codes = platform_compat.normal_termination_codes()
        self.assertIn(0, codes)
        self.assertFalse(any(item is None for item in codes))

    def test_resolve_shell_argv_for_posix_and_mock_windows(self):
        with patch.object(platform_compat, "IS_WINDOWS", False):
            argv = platform_compat.resolve_shell_argv("echo ok")
            self.assertEqual(argv[-2:], ["-c", "echo ok"])

        with patch.object(platform_compat, "IS_WINDOWS", True), \
             patch.dict(os.environ, {"GEMINIMATE_WINDOWS_SHELL": "cmd", "COMSPEC": "cmd.exe"}):
            argv = platform_compat.resolve_shell_argv("echo ok")
            self.assertEqual(argv, ["cmd.exe", "/d", "/s", "/c", "echo ok"])

    def test_bash_and_prompts_adapt_cleanly_when_sandbox_unavailable(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            ws = base / "ws"
            data = base / "data"
            ws.mkdir()
            data.mkdir()
            with patch.dict(os.environ, {"GEMINIMATE_HOME": str(data)}):
                service = GeminiMateService(ws)
                self.addCleanup(service.shutdown)
                service.guard.set_control(mode="bypass")
                with patch("core.tools_core.IS_MACOS", False), \
                     patch("core.tools_core.sandbox_supported", return_value=False), \
                     patch("core.application.sandbox_supported", return_value=False):
                    cmd = f'"{sys.executable}" -c "print(\'CROSS_PLATFORM_OK\')"'
                    res = service.call_tool("bash", {"command": cmd})
                    self.assertEqual(res["exit_code"], 0, res["output"])
                    self.assertIn("CROSS_PLATFORM_OK", res["output"])

                    defs = {item["name"]: item for item in service.tool_definitions()}
                    self.assertIn("不支持 macOS 系统沙盒", defs["bash"]["description"])
                    init_res = service.handle_jsonrpc({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
                    self.assertIn("无 macOS 系统沙盒", init_res["result"]["instructions"])


if __name__ == "__main__":
    unittest.main()
