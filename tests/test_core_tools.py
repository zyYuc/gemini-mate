from __future__ import annotations

import os
import platform
import shutil
import json
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path
from unittest.mock import patch

from core.application import GeminiMateService
from core.workspace import WorkspaceError


class CoreToolsTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name)
        self.workspace_path = self.base / "workspace"
        self.workspace_path.mkdir()
        self.data_path = self.base / "data"
        self.data_path.mkdir()
        self.environment = patch.dict(os.environ, {"GEMINIMATE_HOME": str(self.data_path)})
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.service = GeminiMateService(self.workspace_path)

    def test_read_write_and_unique_edit(self):
        self.service.tools.write("notes.txt", "alpha\nbeta\n")
        result = self.service.tools.edit("notes.txt", "beta", "gamma")
        self.assertIn("-beta", result["diff"])
        self.assertEqual((self.workspace_path / "notes.txt").read_text(), "alpha\ngamma\n")
        with self.assertRaisesRegex(ValueError, "唯一匹配"):
            self.service.tools.edit("notes.txt", "a", "one")

    def test_blocks_traversal_symlinks_and_sensitive_files(self):
        outside = self.base / "outside.txt"
        outside.write_text("secret")
        paths = ["../outside.txt", ".env", "id_rsa.key"]
        try:
            (self.workspace_path / "escape").symlink_to(outside)
            paths.append("escape")
        except OSError:
            pass
        for path in paths:
            with self.subTest(path=path), self.assertRaises(WorkspaceError):
                self.service.workspace.resolve(path)

    def test_read_only_mount_rejects_write(self):
        mounted = self.base / "mounted"
        mounted.mkdir()
        self.service.workspace.add_mount("assets", mounted, read_only=True)
        with self.assertRaisesRegex(WorkspaceError, "只读"):
            self.service.workspace.resolve("@assets/file.txt", write=True)

    def test_read_lists_contents_from_the_authorized_mount(self):
        mounted = self.base / "mounted"
        mounted.mkdir()
        (mounted / "asset.txt").write_text("mounted content", encoding="utf-8")
        self.service.workspace.add_mount("assets", mounted, read_only=True)

        result = self.service.call_tool("read", {"path": "@assets"})["result"]
        self.assertEqual([item["name"] for item in result], ["asset.txt"])

    def test_read_does_not_return_sensitive_entries(self):
        (self.workspace_path / ".env").write_text("TOKEN=secret")
        (self.workspace_path / "visible.txt").write_text("ok")
        result = self.service.tools.read(".")["result"]
        self.assertEqual([entry["name"] for entry in result], ["visible.txt"])

    @unittest.skipUnless(platform.system() == "Darwin" and shutil.which("sandbox-exec"), "需要 macOS sandbox-exec")
    def test_bash_runs_in_workspace_sandbox_and_cannot_read_env_file(self):
        (self.workspace_path / ".env").write_text("TOKEN=must-not-appear")
        result = self.service.tools.bash("pwd")
        self.assertEqual(result["exit_code"], 0)
        self.assertEqual(result["output"].strip(), str(self.workspace_path.resolve()))
        blocked = self.service.tools.bash("cat .env")
        self.assertNotEqual(blocked["exit_code"], 0)
        self.assertNotIn("must-not-appear", blocked["output"])

    def test_cli_stdio_entrypoint_round_trip(self):
        (self.workspace_path / "sample.txt").write_text("hello stdio\n", encoding="utf-8")
        requests = "\n".join([
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}}),
            json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "read", "arguments": {"path": "sample.txt"}}}),
        ]) + "\n"
        env = {**os.environ, "GEMINIMATE_HOME": str(self.data_path)}
        proc = subprocess.run(
            [sys.executable, "-m", "core", "--stdio", "--workspace", str(self.workspace_path)],
            input=requests,
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
            timeout=15,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        lines = [json.loads(line) for line in proc.stdout.strip().splitlines() if line.strip()]
        self.assertEqual(len(lines), 3)
        self.assertEqual(len(lines[1]["result"]["tools"]), 5)
        self.assertIn("hello stdio", lines[2]["result"]["content"][0]["text"])

    def test_cli_http_entrypoint_and_sigterm_shutdown(self):
        def free_port() -> int:
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                return sock.getsockname()[1]

        mcp_port = free_port()
        console_port = free_port()
        env = {**os.environ, "GEMINIMATE_HOME": str(self.data_path)}
        proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "core",
                "--http",
                "--port",
                str(mcp_port),
                "--console-port",
                str(console_port),
                "--workspace",
                str(self.workspace_path),
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
        )
        def _cleanup_proc() -> None:
            if proc.poll() is None:
                proc.kill()
            try:
                proc.wait(timeout=3)
            except Exception:
                pass
            if proc.stdout:
                proc.stdout.close()
            if proc.stderr:
                proc.stderr.close()

        self.addCleanup(_cleanup_proc)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        deadline = time.monotonic() + 20.0
        state = None
        last_err: Exception | None = None
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                self.fail(f"core --http 提前退出：{proc.stderr.read()}")
            try:
                with opener.open(f"http://127.0.0.1:{console_port}/api/state", timeout=1) as resp:
                    state = json.loads(resp.read().decode("utf-8"))
                    break
            except Exception as err:
                last_err = err
                time.sleep(0.05)
        if state is None:
            proc.kill()
            out_txt, err_txt = proc.communicate(timeout=3)
            self.fail(f"core --http 在超时时间内未就绪（last_err={last_err!r}, stdout={out_txt!r}, stderr={err_txt!r}）")
        self.assertEqual(state["mcp_port"], mcp_port)
        self.assertEqual(state["workspace"]["root"], str(self.workspace_path.resolve()))
        proc.terminate()
        exit_code = proc.wait(timeout=5)
        if os.name != "nt":
            self.assertEqual(exit_code, 0)
        if proc.stdout:
            proc.stdout.close()
        if proc.stderr:
            proc.stderr.close()

    def test_read_streams_large_files_with_line_numbers_and_rejects_binary(self):
        large_file = self.workspace_path / "big.log"
        large_file.write_text("".join(f"line-{index} " + ("x" * 60) + "\n" for index in range(1, 18001)), encoding="utf-8")
        self.assertGreater(large_file.stat().st_size, 1_000_000)
        chunk = self.service.call_tool("read", {"path": "big.log", "offset": 10, "limit": 5})["result"]
        self.assertTrue(chunk["has_more"])
        self.assertIsNone(chunk["total_lines"])
        self.assertFalse(chunk["truncated"])
        self.assertIn("10: line-10 ", chunk["content"])
        self.assertIn("14: line-14 ", chunk["content"])
        self.assertNotIn("15: line-15 ", chunk["content"])

        small_file = self.workspace_path / "small.txt"
        small_file.write_text("one\ntwo\nthree\n", encoding="utf-8")
        head = self.service.call_tool("read", {"path": "small.txt", "offset": 1, "limit": 2})["result"]
        self.assertEqual(head["content"], "1: one\n2: two")
        self.assertEqual(head["total_lines"], 3)
        self.assertTrue(head["has_more"])
        tail = self.service.call_tool("read", {"path": "small.txt", "offset": 2, "limit": 10})["result"]
        self.assertFalse(tail["has_more"])

        binary_file = self.workspace_path / "blob.bin"
        binary_file.write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00")
        with self.assertRaisesRegex(ValueError, "二进制"):
            self.service.tools.read("blob.bin")

    def test_read_char_cap_and_long_line_truncation_report_accurate_has_more_and_total_lines(self):
        medium_file = self.workspace_path / "medium.txt"
        medium_file.write_text("".join(f"line-{index:04d}-" + ("x" * 90) + "\n" for index in range(1, 1501)), encoding="utf-8")
        self.assertLess(medium_file.stat().st_size, 1_000_000)
        first = self.service.call_tool("read", {"path": "medium.txt", "offset": 1, "limit": 2000})["result"]
        self.assertTrue(first["has_more"])
        self.assertTrue(first["truncated"])
        self.assertIsNone(first["total_lines"])
        first_lines = first["content"].splitlines()
        last_read_line = int(first_lines[-1].split(":", 1)[0])
        self.assertLess(last_read_line, 1500)

        second = self.service.call_tool("read", {"path": "medium.txt", "offset": last_read_line + 1, "limit": 2000})["result"]
        self.assertTrue(second["has_more"])
        self.assertTrue(second["truncated"])
        self.assertIsNone(second["total_lines"])
        second_last = int(second["content"].splitlines()[-1].split(":", 1)[0])
        third = self.service.call_tool("read", {"path": "medium.txt", "offset": second_last + 1, "limit": 2000})["result"]
        self.assertFalse(third["has_more"])
        self.assertFalse(third["truncated"])
        self.assertEqual(third["total_lines"], 1500)

        long_with_next = self.workspace_path / "long_with_next.txt"
        long_with_next.write_text(("a" * 70000) + "\nsecond line\n", encoding="utf-8")
        cut_multi = self.service.call_tool("read", {"path": "long_with_next.txt", "offset": 1, "limit": 200})["result"]
        self.assertTrue(cut_multi["truncated"])
        self.assertTrue(cut_multi["has_more"])
        self.assertIsNone(cut_multi["total_lines"])
        next_part = self.service.call_tool("read", {"path": "long_with_next.txt", "offset": 2, "limit": 200})["result"]
        self.assertEqual(next_part["content"], "2: second line")
        self.assertEqual(next_part["total_lines"], 2)
        self.assertFalse(next_part["has_more"])

        long_single = self.workspace_path / "long_single.txt"
        long_single.write_text("b" * 70000, encoding="utf-8")
        cut_single = self.service.call_tool("read", {"path": "long_single.txt", "offset": 1, "limit": 200})["result"]
        self.assertTrue(cut_single["truncated"])
        self.assertFalse(cut_single["has_more"])
        self.assertEqual(cut_single["total_lines"], 1)

    def test_tool_validation_avoids_skill_scan_and_skills_discover_uses_mtime_cache(self):
        skills_dir = self.base / "skills_cache_root"
        (skills_dir / "alpha").mkdir(parents=True)
        (skills_dir / "alpha" / "SKILL.md").write_text("---\nname: alpha\ndescription: Alpha skill\n---\n\nbody\n", encoding="utf-8")
        (self.workspace_path / "note.txt").write_text("hello\n", encoding="utf-8")

        with patch.dict(os.environ, {"GEMINIMATE_SKILL_ROOTS": str(skills_dir)}):
            svc = GeminiMateService(self.workspace_path)
            self.addCleanup(svc.shutdown)
            with patch.object(svc.skills, "discover", wraps=svc.skills.discover) as mocked_discover:
                resp = svc.handle_jsonrpc({
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {"name": "read", "arguments": {"path": "note.txt"}},
                })
                self.assertFalse(resp["result"]["isError"])
                self.assertEqual(mocked_discover.call_count, 0)

            with patch("core.skills_ext._parse_skill_frontmatter", side_effect=__import__("core.skills_ext", fromlist=["_parse_skill_frontmatter"])._parse_skill_frontmatter) as mocked_parse:
                defs1 = svc.tool_definitions()
                defs2 = svc.tool_definitions()
                self.assertEqual(len(defs1), len(defs2))
                self.assertEqual(mocked_parse.call_count, 1)

                (skills_dir / "beta").mkdir()
                (skills_dir / "beta" / "SKILL.md").write_text("---\nname: beta\ndescription: Beta skill\n---\n\nbody\n", encoding="utf-8")
                listed = svc.skills.list_skills(self.workspace_path)
                self.assertEqual({item["name"] for item in listed}, {"alpha", "beta"})
                self.assertEqual(mocked_parse.call_count, 3)

    def test_jsonrpc_distinguishes_schema_errors_from_tool_execution_errors(self):
        (self.workspace_path / "dup.txt").write_text("repeat\nrepeat\n", encoding="utf-8")
        bad_schema = self.service.handle_jsonrpc({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "read", "arguments": {"path": "dup.txt", "offset": 0}},
        })
        self.assertEqual(bad_schema["error"]["code"], -32602)

        missing_hub_name = self.service.handle_jsonrpc({
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "extension_hub", "arguments": {"action": "inspect"}},
        })
        self.assertEqual(missing_hub_name["error"]["code"], -32602)

        missing_hub_call_name = self.service.handle_jsonrpc({
            "jsonrpc": "2.0",
            "id": 21,
            "method": "tools/call",
            "params": {"name": "extension_hub", "arguments": {"action": "call"}},
        })
        self.assertEqual(missing_hub_call_name["error"]["code"], -32602)

        demo_skill = self.workspace_path / ".skills" / "demo-skill"
        demo_skill.mkdir(parents=True)
        (demo_skill / "SKILL.md").write_text("---\nname: demo-skill\ndescription: Demo\n---\n\nbody\n", encoding="utf-8")
        missing_skill_name = self.service.handle_jsonrpc({
            "jsonrpc": "2.0",
            "id": 22,
            "method": "tools/call",
            "params": {"name": "skills", "arguments": {"action": "read"}},
        })
        self.assertEqual(missing_skill_name["error"]["code"], -32602)

        missing_mcp_tool = self.service.handle_jsonrpc({
            "jsonrpc": "2.0",
            "id": 23,
            "method": "tools/call",
            "params": {"name": "external_mcp", "arguments": {"action": "inspect", "server": "demo"}},
        })
        self.assertEqual(missing_mcp_tool["error"]["code"], -32602)

        with patch.object(self.service.mcps, "enabled_servers", return_value=[{"name": "demo"}]):
            listed = self.service.handle_jsonrpc({"jsonrpc": "2.0", "id": 24, "method": "tools/list", "params": {}})
        forbidden_keywords = {"allOf", "anyOf", "oneOf", "if", "then", "else", "not"}

        def walk_keys(node):
            if isinstance(node, dict):
                for key, val in node.items():
                    yield key
                    yield from walk_keys(val)
            elif isinstance(node, list):
                for item in node:
                    yield from walk_keys(item)

        for tool_def in listed["result"]["tools"]:
            self.assertEqual(set(walk_keys(tool_def["inputSchema"])) & forbidden_keywords, set())

        duplicate_edit = self.service.handle_jsonrpc({
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "edit", "arguments": {"path": "dup.txt", "old_string": "repeat", "new_string": "once"}},
        })
        self.assertNotIn("error", duplicate_edit)
        self.assertTrue(duplicate_edit["result"]["isError"])
        self.assertIn("2 处", duplicate_edit["result"]["content"][0]["text"])

        missing_skill = self.service.handle_jsonrpc({
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {"name": "skills", "arguments": {"action": "read", "name": "missing-skill"}},
        })
        self.assertNotIn("error", missing_skill)
        self.assertTrue(missing_skill["result"]["isError"])
        self.assertIn("找不到技能", missing_skill["result"]["content"][0]["text"])

        from core.storage import update_config
        update_config(lambda cfg: cfg["tool_settings"]["enabled"].update(write=False))
        disabled_write = self.service.handle_jsonrpc({
            "jsonrpc": "2.0",
            "id": 5,
            "method": "tools/call",
            "params": {"name": "write", "arguments": {"path": "x.txt", "content": "hi"}},
        })
        self.assertNotIn("error", disabled_write)
        self.assertTrue(disabled_write["result"]["isError"])
        self.assertIn("关闭", disabled_write["result"]["content"][0]["text"])

    @unittest.skipUnless(platform.system() == "Darwin" and shutil.which("sandbox-exec"), "需要 macOS sandbox-exec")
    def test_bash_timeout_config_readonly_chain_and_sandbox_secrets(self):
        from core.storage import update_config

        if shutil.which("git"):
            sub_repo = self.workspace_path / "sub"
            sub_repo.mkdir()
            subprocess.run(["git", "init", "-q"], cwd=sub_repo, check=True)
            (sub_repo / "tracked.txt").write_text("v1\n", encoding="utf-8")
            git_chain = self.service.call_tool("bash", {"command": "git -C sub status --short && git -C sub branch --show-current"})
            self.assertEqual(git_chain["exit_code"], 0)
            self.assertIsNone(git_chain.get("workflow_hint"))

        self.service.guard.set_control(mode="bypass")
        update_config(lambda cfg: cfg["tool_settings"].update(command_timeout=1))
        timed_out = self.service.call_tool("bash", {"command": "sleep 2"})
        self.assertEqual(timed_out["exit_code"], 124)
        self.assertIn("1 秒", timed_out["output"])

        (self.workspace_path / "secrets.json").write_text("workspace-secret", encoding="utf-8")
        (self.workspace_path / "id_ed25519").write_text("private-key", encoding="utf-8")
        sandbox_check = self.service.call_tool(
            "bash",
            {
                "command": (
                    "python3 -c 'import os; p = os.path.join(os.environ[\"TMPDIR\"], \"secrets.json\"); "
                    "open(p, \"w\").write(\"temp-ok\"); print(open(p).read())' && "
                    "(cat secrets.json 2>&1 || echo secrets_denied) && "
                    "(cat id_ed25519 2>&1 || echo key_denied)"
                )
            },
        )
        self.assertEqual(sandbox_check["exit_code"], 0)
        self.assertIn("temp-ok", sandbox_check["output"])
        self.assertNotIn("workspace-secret", sandbox_check["output"])
        self.assertNotIn("private-key", sandbox_check["output"])
        self.assertIn("secrets_denied", sandbox_check["output"])
        self.assertIn("key_denied", sandbox_check["output"])

    def test_read_default_800_lines_and_turn_step_budget_hints(self):
        long_file = self.workspace_path / "five_hundred.txt"
        long_file.write_text("\n".join(f"line-{idx}" for idx in range(1, 501)), encoding="utf-8")
        full_read = self.service.call_tool("read", {"path": "five_hundred.txt"})
        self.assertFalse(full_read["result"]["has_more"])
        self.assertEqual(full_read["result"]["total_lines"], 500)
        self.assertIsNone(full_read.get("execution_hint"))

        for idx in range(2, 8):
            step_res = self.service.call_tool("read", {"path": "five_hundred.txt"})
            self.assertIsNone(step_res.get("execution_hint"), f"unexpected hint on read #{idx}")

        eighth = self.service.call_tool("read", {"path": "five_hundred.txt"})
        self.assertIn("省步提醒", eighth["execution_hint"])
        self.assertIn("read_batch", eighth["execution_hint"])

        ninth = self.service.call_tool("read", {"path": "five_hundred.txt"})
        self.assertIsNone(ninth.get("execution_hint"))

        self.service._turn_calls = 84
        near_limit = self.service.call_tool("read", {"path": "five_hundred.txt"})
        self.assertIn("85/~100", near_limit["execution_hint"])

        self.service._last_call_at -= 50.0
        reset_call = self.service.call_tool("read", {"path": "five_hundred.txt"})
        self.assertIsNone(reset_call.get("execution_hint"))
        self.assertEqual(self.service._turn_calls, 1)

    @unittest.skipUnless(platform.system() == "Darwin" and shutil.which("sandbox-exec"), "需要 macOS sandbox-exec")
    def test_transparent_security_controls_network_unsandboxed_secrets_and_dynamic_prompts(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        import threading

        class PingHandler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def do_GET(self):
                body = b"LOCAL_NET_OK"
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        srv = ThreadingHTTPServer(("127.0.0.1", 0), PingHandler)
        srv.daemon_threads = True
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.shutdown)
        self.addCleanup(srv.server_close)
        port = srv.server_address[1]

        (self.workspace_path / ".env").write_text("API_TOKEN=visible-when-off\n", encoding="utf-8")
        outside_file = self.base / "outside_allowed.txt"
        outside_file.write_text("outside_content", encoding="utf-8")
        self.service.guard.set_control(mode="bypass")

        # 1. 默认沙盒禁用网络 + 隐藏敏感文件 + 限制工作区
        net_cmd = f"python3 -c 'import urllib.request; print(urllib.request.urlopen(\"http://127.0.0.1:{port}\", timeout=2).read().decode())'"
        blocked_net = self.service.call_tool("bash", {"command": net_cmd})
        self.assertNotEqual(blocked_net["exit_code"], 0)
        defs_default = {t["name"]: t for t in self.service.tool_definitions()}
        self.assertIn("禁止网络访问", defs_default["bash"]["description"])
        init_default = self.service.handle_jsonrpc({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        self.assertIn("禁止联网", init_default["result"]["instructions"])

        # 2. 开启 allow_network 后，仍在沙盒中但可访问本地 loopback
        self.service.guard.set_control(allow_network=True)
        allowed_net = self.service.call_tool("bash", {"command": net_cmd})
        self.assertEqual(allowed_net["exit_code"], 0, allowed_net["output"])
        self.assertIn("LOCAL_NET_OK", allowed_net["output"])
        defs_net = {t["name"]: t for t in self.service.tool_definitions()}
        self.assertIn("允许网络访问", defs_net["bash"]["description"])

        # 3. 关闭 sandbox_enabled / restrict_workspace / hide_secrets，bash 直跑真实 HOME、可读写工作区外、list_files/search_text 可见 .env
        real_home = str(self.base / "real_home")
        Path(real_home).mkdir()
        self.service.guard.set_control(sandbox_enabled=False, restrict_workspace=False, hide_secrets=False)
        with patch.dict(os.environ, {"HOME": real_home}):
            unsandboxed = self.service.call_tool(
                "bash",
                {"command": "python3 -c 'import os; print(\"HOME=\" + os.environ[\"HOME\"])' && cat " + json.dumps(str(outside_file))},
            )
        self.assertEqual(unsandboxed["exit_code"], 0, unsandboxed["output"])
        self.assertIn(f"HOME={real_home}", unsandboxed["output"])
        self.assertIn("outside_content", unsandboxed["output"])

        listed = self.service.call_tool("extension_hub", {"action": "call", "name": "tool:list_files", "arguments": {"path": "."}})
        self.assertIn(".env", [item["path"] for item in listed["files"]])
        searched = self.service.call_tool("extension_hub", {"action": "call", "name": "tool:search_text", "arguments": {"query": "visible-when-off"}})
        self.assertEqual(searched["count"], 1)

        defs_full = {t["name"]: t for t in self.service.tool_definitions()}
        self.assertIn("已关闭系统沙盒", defs_full["bash"]["description"])
        self.assertIn("任意路径", defs_full["read"]["description"])
        init_full = self.service.handle_jsonrpc({"jsonrpc": "2.0", "id": 2, "method": "initialize", "params": {}})
        self.assertIn("已关闭沙盒", init_full["result"]["instructions"])
        self.assertIn("已允许读取含凭据路径", init_full["result"]["instructions"])

    def test_workspace_reloads_when_updated_externally(self):
        from core.workspace import WorkspaceManager

        other_dir = self.base / "other_ws"
        other_dir.mkdir()
        (other_dir / "moved.txt").write_text("reloaded_ok\n", encoding="utf-8")

        peer = WorkspaceManager()
        self.assertEqual(self.service.workspace.root, self.workspace_path.resolve())
        peer.set_main(other_dir)
        self.assertEqual(self.service.workspace.root, other_dir.resolve())
        read_res = self.service.call_tool("read", {"path": "moved.txt"})["result"]
        self.assertIn("reloaded_ok", read_res["content"])

    def test_stdio_smart_bridge_forwards_to_live_http_core_and_falls_back(self):
        def free_port() -> int:
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                return sock.getsockname()[1]

        (self.workspace_path / "bridge.txt").write_text("from_http_core\n", encoding="utf-8")
        mcp_port = free_port()
        console_port = free_port()
        env = {**os.environ, "GEMINIMATE_HOME": str(self.data_path)}
        proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "core",
                "--http",
                "--port",
                str(mcp_port),
                "--console-port",
                str(console_port),
                "--workspace",
                str(self.workspace_path),
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
        )
        def _cleanup_bridge_proc() -> None:
            if proc.poll() is None:
                proc.kill()
            try:
                proc.wait(timeout=3)
            except Exception:
                pass
            if proc.stdout:
                proc.stdout.close()
            if proc.stderr:
                proc.stderr.close()

        self.addCleanup(_cleanup_bridge_proc)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        deadline = time.monotonic() + 20.0
        ready = False
        last_err: Exception | None = None
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                self.fail(f"core --http 提前退出：{proc.stderr.read()}")
            try:
                with opener.open(f"http://127.0.0.1:{console_port}/api/state", timeout=1) as resp:
                    if resp.status == 200:
                        ready = True
                        break
            except Exception as err:
                last_err = err
                time.sleep(0.05)
        if not ready:
            proc.kill()
            out_txt, err_txt = proc.communicate(timeout=3)
            self.fail(f"core --http 在超时时间内未就绪（last_err={last_err!r}, stdout={out_txt!r}, stderr={err_txt!r}）")

        # 在运行中的 HTTP 主内核上加一台 SSH 主机、切到全放行，验证 stdio 桥接立即拿到最新工具和活动记账
        req_remote = urllib.request.Request(
            f"http://127.0.0.1:{console_port}/api/remote",
            data=json.dumps({"action": "upsert", "host": {"alias": "bridge_host", "target": "ops@127.0.0.1", "access": "readonly"}}).encode("utf-8"),
            headers={"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{console_port}"},
            method="POST",
        )
        with opener.open(req_remote, timeout=3) as resp:
            self.assertEqual(resp.status, 200)

        requests = "\n".join([
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}}),
            json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "read", "arguments": {"path": "bridge.txt"}}}),
        ]) + "\n"
        bridge_proc = subprocess.run(
            [sys.executable, "-m", "core", "--stdio", "--port", str(mcp_port), "--console-port", str(console_port)],
            input=requests,
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
            timeout=15,
            check=False,
        )
        self.assertEqual(bridge_proc.returncode, 0, bridge_proc.stderr)
        lines = [json.loads(line) for line in bridge_proc.stdout.strip().splitlines() if line.strip()]
        by_id = {item["id"]: item for item in lines if "id" in item}
        tool_names = {item["name"] for item in by_id[2]["result"]["tools"]}
        self.assertIn("remote_ssh", tool_names)
        self.assertIn("from_http_core", by_id[3]["result"]["content"][0]["text"])

        with opener.open(f"http://127.0.0.1:{console_port}/api/events?limit=10", timeout=3) as resp:
            events_data = json.loads(resp.read().decode("utf-8"))["events"]
        self.assertTrue(any(ev.get("tool") == "read" and ev.get("target") == "bridge.txt" for ev in events_data))

        # 关闭 HTTP 主内核后，bridge 应无缝回退进程内模式继续响应
        proc.terminate()
        proc.wait(timeout=5)
        if proc.stdout:
            proc.stdout.close()
        if proc.stderr:
            proc.stderr.close()

        fallback_proc = subprocess.run(
            [sys.executable, "-m", "core", "--stdio", "--port", str(mcp_port), "--console-port", str(console_port)],
            input=requests,
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
            timeout=15,
            check=False,
        )
        self.assertEqual(fallback_proc.returncode, 0, fallback_proc.stderr)
        fb_lines = [json.loads(line) for line in fallback_proc.stdout.strip().splitlines() if line.strip()]
        fb_by_id = {item["id"]: item for item in fb_lines if "id" in item}
        self.assertIn("from_http_core", fb_by_id[3]["result"]["content"][0]["text"])


if __name__ == "__main__":
    unittest.main()
