from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

from core.application import GeminiMateService
from core.http_console import create_console_server
from core.subagent import SubagentManager, parse_pi_jsonl, sanitize_output
from core.workspace import WorkspaceError


def _write_mock_pi(path: Path, body: str) -> Path:
    if os.name == "nt":
        py_path = path.with_suffix(".py")
        py_path.write_text(body, encoding="utf-8")
        cmd_path = path.with_suffix(".cmd")
        cmd_path.write_text(f'@echo off\r\n"{sys.executable}" "{py_path}" %*\r\n', encoding="utf-8")
        return cmd_path
    path.write_text("#!/usr/bin/env python3\n" + body, encoding="utf-8")
    path.chmod(0o755)
    return path


class SubagentTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name)
        self.workspace = self.base / "workspace"
        self.workspace.mkdir()
        (self.workspace / "sub").mkdir()
        self.data = self.base / "data"
        self.data.mkdir()
        self.env = patch.dict(os.environ, {"GEMINIMATE_HOME": str(self.data)})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.service = GeminiMateService(self.workspace, mcp_port=28890, console_port=8890)
        self.addCleanup(self.service.shutdown)

    def test_disabled_by_default_keeps_five_tools_and_blocks_run(self):
        defs = self.service.tool_definitions()
        names = [item["name"] for item in defs]
        self.assertNotIn("subagent", names)
        self.assertEqual(len(names), 5)
        with self.assertRaisesRegex(PermissionError, "尚未启用"):
            self.service.call_tool("subagent", {"action": "run", "task": "inspect"})

    def test_enabled_schema_annotations_and_server_side_validation(self):
        self.service.subagent.update_settings({"enabled": True, "allow_write": False})
        defs = {item["name"]: item for item in self.service.tool_definitions()}
        self.assertIn("subagent", defs)
        self.assertTrue(defs["subagent"]["annotations"]["readOnlyHint"])
        self.assertNotIn("allOf", defs["subagent"]["inputSchema"])
        preview = self.service.permissions_preview()
        self.assertIn("subagent", preview["tools"])
        self.assertIn("Pi", preview["instructions"])

        missing_task = self.service.handle_jsonrpc({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "subagent", "arguments": {"action": "run"}},
        })
        self.assertEqual(missing_task["error"]["code"], -32602)

        missing_job = self.service.handle_jsonrpc({
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "subagent", "arguments": {"action": "get"}},
        })
        self.assertEqual(missing_job["error"]["code"], -32602)

        self.service.subagent.update_settings({"allow_write": True})
        defs_rw = {item["name"]: item for item in self.service.tool_definitions()}
        self.assertFalse(defs_rw["subagent"]["annotations"]["readOnlyHint"])

    def test_parse_pi_jsonl_unicode_errors_retry_and_usage(self):
        line_sep = "\u2028"
        stream = "\n".join([
            json.dumps({"type": "session", "id": "sess-1", "version": 3}),
            json.dumps({
                "type": "tool_execution_end",
                "toolCallId": "c1",
                "toolName": "read",
                "isError": False,
                "durationMs": 12,
            }),
            json.dumps({
                "type": "message_end",
                "message": {
                    "role": "assistant",
                    "stopReason": "error",
                    "errorMessage": "temporary failure",
                    "content": [],
                    "usage": {"input": 10, "output": 2, "cacheRead": 0, "cacheWrite": 0, "totalTokens": 12, "cost": {"total": 0.001}},
                },
            }),
            json.dumps({
                "type": "message_end",
                "message": {
                    "role": "assistant",
                    "model": "demo/model",
                    "provider": "demo",
                    "stopReason": "stop",
                    "content": [{"type": "text", "text": f"alpha{line_sep}beta"}],
                    "usage": {"input": 20, "output": 8, "cacheRead": 5, "cacheWrite": 1, "totalTokens": 34, "cost": {"total": 0.002}},
                },
            }),
            json.dumps({"type": "turn_end", "message": {"role": "assistant"}, "toolResults": []}),
            json.dumps({
                "type": "agent_end",
                "willRetry": False,
                "messages": [{
                    "role": "assistant",
                    "model": "demo/model",
                    "provider": "demo",
                    "stopReason": "stop",
                    "content": [{"type": "text", "text": f"alpha{line_sep}beta"}],
                }],
            }),
            json.dumps({"type": "agent_settled", "aborted": False}),
        ])
        parsed = parse_pi_jsonl(stream)
        self.assertEqual(parsed["session_id"], "sess-1")
        self.assertEqual(parsed["result_text"], f"alpha{line_sep}beta")
        self.assertEqual(parsed["error_message"], "")
        self.assertEqual(parsed["turns"], 1)
        self.assertEqual(parsed["tool_calls"][0]["tool"], "read")
        self.assertEqual(parsed["usage"]["total_tokens"], 46)
        self.assertAlmostEqual(parsed["usage"]["cost"], 0.003)

    def test_sanitize_output_redacts_common_credentials(self):
        fake_key = "sk-" + "A" * 24
        fake_gh = "ghp_" + "B" * 24
        fake_begin = "-----BEGIN " + "RSA PRIVATE KEY-----"
        fake_end = "-----END " + "RSA PRIVATE KEY-----"
        raw = f"token=abc123 {fake_key} {fake_gh} {fake_begin}\nSECRET\n{fake_end}"
        cleaned = sanitize_output(raw)
        self.assertNotIn("abc123", cleaned)
        self.assertNotIn(fake_key, cleaned)
        self.assertNotIn(fake_gh, cleaned)
        self.assertNotIn("SECRET", cleaned)

    def test_mock_pi_readonly_flags_stdin_cwd_and_redaction(self):
        mock_pi = _write_mock_pi(
            self.base / "mock_pi.py",
            "import json, os, sys\n"
            "if '--version' in sys.argv:\n"
            "    print('1.11.0-mock')\n"
            "    sys.exit(0)\n"
            "task = sys.stdin.read()\n"
            "payload = {'argv': sys.argv[1:], 'cwd': os.getcwd(), 'task': task}\n"
            "fake = 'sk-' + ('Z' * 24)\n"
            "print(json.dumps({'type': 'session', 'id': 's1'}))\n"
            "print(json.dumps({'type': 'message_end', 'message': {'role': 'assistant', 'model': 'm1', 'provider': 'p1', 'stopReason': 'stop', 'content': [{'type': 'text', 'text': json.dumps(payload) + ' ' + fake}]}}))\n"
            "print(json.dumps({'type': 'agent_settled', 'aborted': False}))\n",
        )
        self.service.subagent.update_settings({"enabled": True, "model": "demo/model", "thinking": "low"})
        with patch.dict(os.environ, {"GEMINIMATE_PI_BIN": str(mock_pi)}):
            status = self.service.call_tool("subagent", {"action": "status"})
            self.assertTrue(status["available"])
            self.assertEqual(status["version"], "1.11.0-mock")
            res = self.service.call_tool("subagent", {
                "action": "run",
                "task": "--not-a-flag summarize files",
                "cwd": "sub",
            })
        self.assertEqual(res["status"], "completed")
        self.assertEqual(res["exit_code"], 0)
        self.assertNotIn("sk-" + ("Z" * 24), res["result"])
        self.assertIn("[已隐藏]", res["result"])
        data_text = res["result"].split(" [已隐藏]", 1)[0]
        captured = json.loads(data_text)
        self.assertEqual(Path(captured["cwd"]).resolve(), (self.workspace / "sub").resolve())
        self.assertEqual(captured["task"], "--not-a-flag summarize files")
        argv = captured["argv"]
        for flag in ("--no-session", "--no-mcp", "--no-extensions", "--no-skills", "--no-approve"):
            self.assertIn(flag, argv)
        self.assertEqual(argv[argv.index("--tools") + 1], "read,grep,find,ls")
        self.assertEqual(argv[argv.index("--model") + 1], "demo/model")
        self.assertEqual(argv[argv.index("--thinking") + 1], "low")

    def test_error_stop_reason_fails_even_with_exit_zero_and_truncates_output(self):
        mock_err = _write_mock_pi(
            self.base / "mock_err_pi.py",
            "import json, sys\n"
            "if '--version' in sys.argv:\n"
            "    print('1.11.0')\n"
            "    sys.exit(0)\n"
            "print(json.dumps({'type': 'message_end', 'message': {'role': 'assistant', 'stopReason': 'error', 'errorMessage': 'provider quota exceeded', 'content': []}}))\n"
            "print(json.dumps({'type': 'agent_settled', 'aborted': False}))\n",
        )
        mock_long = _write_mock_pi(
            self.base / "mock_long_pi.py",
            "import json, sys\n"
            "if '--version' in sys.argv:\n"
            "    print('1.11.0')\n"
            "    sys.exit(0)\n"
            "big = 'HEAD_' + ('A' * 20000) + '_TAIL'\n"
            "print(json.dumps({'type': 'message_end', 'message': {'role': 'assistant', 'stopReason': 'stop', 'content': [{'type': 'text', 'text': big}]}}))\n",
        )
        self.service.subagent.update_settings({"enabled": True})
        with patch.dict(os.environ, {"GEMINIMATE_PI_BIN": str(mock_err)}):
            failed = self.service.call_tool("subagent", {"action": "run", "task": "hello"})
        self.assertEqual(failed["status"], "failed")
        self.assertIn("provider quota exceeded", failed["error"])

        with patch.dict(os.environ, {"GEMINIMATE_PI_BIN": str(mock_long)}):
            long_res = self.service.call_tool("subagent", {"action": "run", "task": "long"})
        self.assertEqual(long_res["status"], "completed")
        self.assertTrue(long_res["truncated"])
        self.assertTrue(long_res["result"].startswith("HEAD_"))
        self.assertTrue(long_res["result"].endswith("_TAIL"))
        self.assertIn("read_folded_log", long_res["truncation_hint"])

    def test_permissions_cwd_traversal_and_invalid_executable(self):
        mock_pi = _write_mock_pi(
            self.base / "mock_perm_pi.py",
            "import json, sys\n"
            "if '--version' in sys.argv:\n"
            "    print('1.11.0')\n"
            "    sys.exit(0)\n"
            "print(json.dumps({'type': 'message_end', 'message': {'role': 'assistant', 'stopReason': 'stop', 'content': [{'type': 'text', 'text': 'TOOLS=' + sys.argv[sys.argv.index('--tools')+1]}]}}))\n",
        )
        self.service.subagent.update_settings({"enabled": True, "allow_write": False})
        with patch.dict(os.environ, {"GEMINIMATE_PI_BIN": str(mock_pi)}):
            with self.assertRaisesRegex(PermissionError, "未开启 Pi 子代理写入权限"):
                self.service.call_tool("subagent", {"action": "run", "task": "edit", "mode": "readwrite"})
            with self.assertRaises(WorkspaceError):
                self.service.call_tool("subagent", {"action": "run", "task": "escape", "cwd": ".."})

            self.service.subagent.update_settings({"allow_write": True})
            self.service.guard.set_control(read_only=True)
            with self.assertRaisesRegex(PermissionError, "只读保护"):
                self.service.call_tool("subagent", {"action": "run", "task": "edit", "mode": "readwrite"})

            self.service.guard.set_control(read_only=False, mode="bypass")
            rw_res = self.service.call_tool("subagent", {"action": "run", "task": "edit", "mode": "readwrite"})
            self.assertEqual(rw_res["status"], "completed")
            self.assertIn("edit,write,bash", rw_res["result"])

            self.service.guard.set_control(halt=True)
            with self.assertRaisesRegex(PermissionError, "急停"):
                self.service.call_tool("subagent", {"action": "run", "task": "read", "mode": "readonly"})

        with patch.dict(os.environ, {"GEMINIMATE_PI_BIN": str(self.base / "missing-pi")}):
            self.assertIsNone(SubagentManager.find_executable())

    def test_background_job_concurrency_limit_and_cancel(self):
        mock_sleep = _write_mock_pi(
            self.base / "mock_sleep_pi.py",
            "import json, sys, time\n"
            "if '--version' in sys.argv:\n"
            "    print('1.11.0')\n"
            "    sys.exit(0)\n"
            "task = sys.stdin.read()\n"
            "if 'QUICK' in task:\n"
            "    time.sleep(0.2)\n"
            "    print(json.dumps({'type': 'message_end', 'message': {'role': 'assistant', 'stopReason': 'stop', 'content': [{'type': 'text', 'text': 'QUICK_DONE'}]}}))\n"
            "else:\n"
            "    time.sleep(15)\n",
        )
        self.service.subagent.update_settings({"enabled": True, "max_concurrent": 1})
        with patch.dict(os.environ, {"GEMINIMATE_PI_BIN": str(mock_sleep)}):
            quick = self.service.call_tool("subagent", {"action": "run", "task": "QUICK", "background": True})
            self.assertEqual(quick["status"], "running")
            with self.assertRaisesRegex(RuntimeError, "并发任务已达上限"):
                self.service.call_tool("subagent", {"action": "run", "task": "SLOW", "background": True})
            deadline = time.monotonic() + 5.0
            cur = "running"
            while time.monotonic() < deadline:
                got = self.service.call_tool("subagent", {"action": "get", "job_id": quick["job_id"]})
                cur = got["status"]
                if cur != "running":
                    break
                time.sleep(0.05)
            self.assertEqual(cur, "completed")
            self.assertEqual(got["result"], "QUICK_DONE")

            slow = self.service.call_tool("subagent", {"action": "run", "task": "SLOW", "background": True})
            listed = self.service.call_tool("subagent", {"action": "list"})
            self.assertGreaterEqual(listed["count"], 2)
            cancelled = self.service.call_tool("subagent", {"action": "cancel", "job_id": slow["job_id"]})
            self.assertTrue(cancelled["cancelled"])
            time.sleep(0.2)
            st = self.service.call_tool("subagent", {"action": "get", "job_id": slow["job_id"]})
            self.assertEqual(st["status"], "cancelled")

    def test_sync_cancel_event_stops_running_pi(self):
        mock_slow = _write_mock_pi(
            self.base / "mock_cancel_pi.py",
            "import sys, time\n"
            "if '--version' in sys.argv:\n"
            "    print('1.11.0')\n"
            "    sys.exit(0)\n"
            "time.sleep(15)\n",
        )
        self.service.subagent.update_settings({"enabled": True})
        cancel_ev = threading.Event()
        box: list[dict] = []

        def _worker():
            self.service.guard.set_request_cancel_event(cancel_ev)
            try:
                with patch.dict(os.environ, {"GEMINIMATE_PI_BIN": str(mock_slow)}):
                    box.append(self.service.call_tool("subagent", {"action": "run", "task": "wait"}))
            finally:
                self.service.guard.set_request_cancel_event(None)

        t0 = time.monotonic()
        thread = threading.Thread(target=_worker)
        thread.start()
        deadline = time.monotonic() + 3.0
        while not self.service.guard._active_processes and time.monotonic() < deadline:
            time.sleep(0.05)
        cancel_ev.set()
        thread.join(timeout=4.0)
        self.assertFalse(thread.is_alive())
        self.assertLess(time.monotonic() - t0, 4.0)
        self.assertEqual(box[0]["status"], "cancelled")
        self.assertEqual(box[0]["exit_code"], 130)

    def test_console_api_updates_config_and_emits_tools_changed(self):
        server = create_console_server(self.service, port=0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        port = server.server_address[1]
        sub = self.service.events.subscribe()
        self.addCleanup(lambda: self.service.events.unsubscribe(sub))

        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/subagent",
            data=json.dumps({
                "action": "update",
                "enabled": True,
                "allow_write": False,
                "model": "demo/fast",
                "thinking": "medium",
                "timeout": 120,
                "max_concurrent": 3,
            }).encode("utf-8"),
            headers={"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{port}"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        self.assertTrue(payload["ok"])
        self.assertTrue(payload["subagent"]["enabled"])
        self.assertEqual(payload["subagent"]["model"], "demo/fast")
        self.assertEqual(payload["subagent"]["max_concurrent"], 3)
        emitted = []
        while not sub.empty():
            emitted.append(sub.get_nowait().get("type"))
        self.assertIn("tools_changed", emitted)

        bad_req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/subagent",
            data=json.dumps({"action": "update", "model": "--bad-flag"}).encode("utf-8"),
            headers={"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{port}"},
            method="POST",
        )
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(bad_req, timeout=5)
        self.assertEqual(ctx.exception.code, 400)
        ctx.exception.close()


if __name__ == "__main__":
    unittest.main()
