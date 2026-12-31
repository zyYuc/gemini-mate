from __future__ import annotations

import io
import json
import os
import sys
import tarfile
import tempfile
import threading
import time
import unittest
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from core.application import GeminiMateService
from core.http_console import create_console_server
from core.remote_ssh import RemoteSshError


class ExtensionsAndConsoleTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name)
        self.workspace = self.base / "workspace"
        self.workspace.mkdir()
        self.data = self.base / "data"
        self.data.mkdir()
        self.skills_root = self.base / "skills_root"
        (self.skills_root / "demo-skill").mkdir(parents=True)
        (self.skills_root / "demo-skill" / "SKILL.md").write_text(
            "---\nname: Demo Skill\ndescription: Read-only demo skill\n---\n\nFollow the demo checklist.\n",
            encoding="utf-8",
        )
        self.env = patch.dict(
            os.environ,
            {"GEMINIMATE_HOME": str(self.data), "GEMINIMATE_SKILL_ROOTS": str(self.skills_root)},
        )
        self.env.start()
        self.addCleanup(self.env.stop)
        self.service = GeminiMateService(self.workspace, mcp_port=28890, console_port=8890)
        self.addCleanup(self.service.shutdown)

    def test_skills_discovery_toggle_create_and_pinning(self):
        hub_listed = self.service.call_tool("extension_hub", {"action": "list"})
        hub_ids = {item["id"] for item in hub_listed["items"]}
        self.assertNotIn("skill:demo-skill", hub_ids)
        self.assertTrue(all("inputSchema" not in item for item in hub_listed["items"]))

        tool_defs = {tool["name"]: tool for tool in self.service.tool_definitions()}
        self.assertIn("skills", tool_defs)
        self.assertIn("demo-skill", tool_defs["skills"]["description"])

        skills_listed = self.service.call_tool("skills", {"action": "list"})
        self.assertEqual([item["name"] for item in skills_listed["items"]], ["demo-skill"])
        direct = self.service.call_tool("skills", {"action": "read", "name": "demo-skill"})
        self.assertIn("Follow the demo checklist", direct["content"])
        self.assertEqual(self.service.ledger.events(limit=1)[0]["status"], "completed")

        self.service.skills.set_enabled("demo-skill", False)
        self.assertNotIn("skills", {tool["name"] for tool in self.service.tool_definitions()})

        saved = self.service.skills.save_skill("custom-one", "My custom skill", "Step 1\nStep 2")
        self.assertTrue(saved["custom"])
        self.assertTrue(self.service.skills.delete_skill("custom-one"))

    def test_multiline_yaml_frontmatter_and_catalog_modes(self):
        (self.skills_root / "folded-yaml").mkdir()
        (self.skills_root / "folded-yaml" / "SKILL.md").write_text(
            "---\nname: folded-yaml\ndescription: >\n  Multi-line folded summary\n  describing context search.\n---\n\nBody text.\n",
            encoding="utf-8",
        )
        for idx in range(3):
            sdir = self.skills_root / f"remotion-part{idx}"
            sdir.mkdir()
            (sdir / "SKILL.md").write_text(f"---\nname: remotion-part{idx}\ndescription: Remotion part {idx}\n---\n\nbody\n", encoding="utf-8")

        by_name = {item["name"]: item for item in self.service.skills.list_skills(self.service.workspace.root)}
        self.assertEqual(by_name["folded-yaml"]["description"], "Multi-line folded summary describing context search.")

        compact_desc = next(t["description"] for t in self.service.tool_definitions() if t["name"] == "skills")
        self.assertIn("[remotion 组 · 3 项]", compact_desc)
        self.assertIn("folded-yaml", compact_desc)

        searched = self.service.call_tool("skills", {"action": "search", "query": "folded"})
        self.assertEqual([i["name"] for i in searched["items"]], ["folded-yaml"])

        from core.storage import load_config, save_config
        cfg = load_config()
        cfg["extensions"]["catalog_mode"] = "on_demand"
        save_config(cfg)
        ondemand_desc = next(t["description"] for t in self.service.tool_definitions() if t["name"] == "skills")
        self.assertNotIn("[remotion 组", ondemand_desc)
        self.assertNotIn("folded-yaml", ondemand_desc)

    def test_hub_name_resolution_skills_short_names_and_tool_parameter_help(self):
        row = next(
            item for item in self.service.call_tool(
                "extension_hub", {"action": "list", "query": "list_files"}
            )["items"]
            if item["id"] == "tool:list_files"
        )
        self.assertEqual(row["name"], "list_files")
        self.assertEqual(
            self.service.call_tool("extension_hub", {"action": "inspect", "name": row["name"]})["item"]["id"],
            "tool:list_files",
        )
        listed_files = self.service.call_tool("extension_hub", {
            "action": "call", "name": row["name"], "arguments": {"path": "."},
        })
        self.assertEqual(listed_files["root"], ".")
        self.assertEqual(self.service.ledger.events(limit=1)[0]["status"], "completed")

        self.service.remote.upsert_host({
            "alias": "list_files", "target": "tester@127.0.0.1", "access": "readonly",
        })
        with self.assertRaisesRegex(ValueError, "tool:list_files.*ssh:list_files"):
            self.service.call_tool("extension_hub", {"action": "inspect", "name": "list_files"})
        self.assertEqual(
            self.service.call_tool("extension_hub", {"action": "inspect", "name": "tool:list_files"})["item"]["id"],
            "tool:list_files",
        )

        for skill_name in ("remotion-best-practices", "remotion-captions", "other-best-practices"):
            skill_dir = self.skills_root / skill_name
            skill_dir.mkdir()
            (skill_dir / "SKILL.md").write_text(
                f"---\nname: {skill_name}\ndescription: Test guide\n---\n\n{skill_name} content\n",
                encoding="utf-8",
            )
        catalog = self.service.skills.catalog_summary(self.service.workspace.root)
        self.assertIn("remotion-{best-practices, captions}", catalog)
        skills_description = next(
            item["description"] for item in self.service.tool_definitions()
            if item["name"] == "skills"
        )
        self.assertIn("remotion-{best-practices, captions}", skills_description)
        short_read = self.service.call_tool("skills", {"action": "read", "name": "captions"})
        self.assertEqual(short_read["name"], "remotion-captions")
        with self.assertRaisesRegex(ValueError, "other-best-practices.*remotion-best-practices"):
            self.service.call_tool("skills", {"action": "read", "name": "best-practices"})

        with patch.object(self.service.mcps, "enabled_servers", return_value=[{"name": "demo"}]):
            definitions = {item["name"]: item for item in self.service.tool_definitions()}
        expected_tools = {"read", "write", "edit", "bash", "extension_hub", "skills", "external_mcp"}
        self.assertTrue(expected_tools <= definitions.keys())
        for definition in definitions.values():
            with self.subTest(tool=definition["name"]):
                self.assertTrue(all(
                    isinstance(prop.get("description"), str) and prop["description"].strip()
                    for prop in definition["inputSchema"]["properties"].values()
                ))

    def test_external_mcp_stdio_http_and_loop_prevention(self):
        for port in (8890, 28890):
            with self.assertRaisesRegex(ValueError, "死循环"):
                self.service.mcps.upsert_server({"name": "self_loop", "transport": "http", "url": f"http://127.0.0.1:{port}/mcp"})

        stdio_script = self.base / "mock_mcp_stdio.py"
        stdio_script.write_text(
            "import json, sys\n"
            "for line in sys.stdin:\n"
            "    msg = json.loads(line)\n"
            "    mid = msg.get('id')\n"
            "    m = msg.get('method')\n"
            "    if mid is None:\n"
            "        continue\n"
            "    if m == 'initialize':\n"
            "        res = {'protocolVersion': '2025-11-25', 'capabilities': {}, 'serverInfo': {'name': 'mock'}}\n"
            "    elif m == 'tools/list':\n"
            "        res = {'tools': [{'name': 'echo', 'description': 'Echo text', 'inputSchema': {'type': 'object'}}]}\n"
            "    elif m == 'tools/call':\n"
            "        res = {'echoed': msg['params']['arguments']}\n"
            "    else:\n"
            "        res = {}\n"
            "    sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': mid, 'result': res}) + '\\n')\n"
            "    sys.stdout.flush()\n",
            encoding="utf-8",
        )
        view = self.service.mcps.upsert_server(
            {"name": "mock_stdio", "transport": "stdio", "command": sys.executable, "args": [str(stdio_script)]},
            auto_refresh=True,
        )
        self.assertTrue(view["healthy"])
        self.assertIn("external_mcp", {t["name"] for t in self.service.tool_definitions()})
        srv_list = self.service.call_tool("external_mcp", {"action": "list"})
        self.assertEqual([s["server"] for s in srv_list["servers"]], ["mock_stdio"])
        searched = self.service.call_tool("external_mcp", {"action": "search", "query": "echo"})
        self.assertEqual([i["tool"] for i in searched["items"]], ["echo"])
        inspected = self.service.call_tool("external_mcp", {"action": "inspect", "server": "mock_stdio", "tool": "echo"})
        self.assertEqual(inspected["item"]["inputSchema"], {"type": "object"})
        res = self.service.call_tool("external_mcp", {"action": "call", "server": "mock_stdio", "tool": "echo", "arguments": {"msg": "hi"}})
        self.assertEqual(res["echoed"], {"msg": "hi"})
        self.assertEqual(self.service.ledger.events(limit=1)[0]["status"], "completed")

        class MockHttpMcp(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def do_POST(self):
                size = int(self.headers.get("Content-Length", "0"))
                msg = json.loads(self.rfile.read(size))
                method = msg.get("method")
                if msg.get("id") is None:
                    self.send_response(202)
                    self.end_headers()
                    return
                if method == "initialize":
                    result = {"protocolVersion": "2025-11-25"}
                elif method == "tools/list":
                    result = {"tools": [{"name": "ping_ext", "description": "Http ping", "inputSchema": {"type": "object"}}]}
                else:
                    result = {"pong": True}
                payload = json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": result}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.send_header("Mcp-Session-Id", "sess-1")
                self.end_headers()
                self.wfile.write(payload)

        http_stub = ThreadingHTTPServer(("127.0.0.1", 0), MockHttpMcp)
        http_stub.daemon_threads = True
        threading.Thread(target=http_stub.serve_forever, daemon=True).start()
        self.addCleanup(http_stub.shutdown)
        self.addCleanup(http_stub.server_close)
        http_port = http_stub.server_address[1]

        http_view = self.service.mcps.upsert_server(
            {"name": "mock_http", "transport": "http", "url": f"http://127.0.0.1:{http_port}/mcp"},
            auto_refresh=True,
        )
        self.assertTrue(http_view["healthy"])
        http_res = self.service.call_tool("external_mcp", {"action": "call", "server": "mock_http", "tool": "ping_ext", "arguments": {}})
        self.assertEqual(http_res, {"pong": True})

    def test_remote_ssh_validation_readonly_guard_and_mock_exec(self):
        with self.assertRaises(RemoteSshError):
            self.service.remote.upsert_host({"alias": "bad host!", "target": "user@127.0.0.1"})
        with self.assertRaises(RemoteSshError):
            self.service.remote.upsert_host({"alias": "badopt", "target": "-oProxyCommand=bad@host"})
        with self.assertRaises(RemoteSshError):
            self.service.remote.upsert_host({"alias": "badport", "target": "user@host", "port": 70000})

        self.service.remote.upsert_host({"alias": "lab", "target": "tester@127.0.0.1", "port": 2222, "access": "readonly"})
        with self.assertRaises(PermissionError):
            self.service.remote.run_command("lab", "rm -rf /tmp/x")
        with self.assertRaises(PermissionError):
            self.service.remote.run_command("lab", "uname -a > out.txt")

        mock_ssh = self.base / "mock_ssh.py"
        mock_ssh.write_text(
            "#!/usr/bin/env python3\n"
            "import sys\n"
            "cmd = sys.argv[-1]\n"
            "if cmd == 'ls':\n"
            "    print('A' * 12500 + '\\nTAIL_MARKER_99')\n"
            "else:\n"
            "    print('REMOTE_OK:' + cmd)\n",
            encoding="utf-8",
        )
        mock_ssh.chmod(0o755)
        with patch.dict(os.environ, {"GEMINIMATE_SSH_BIN": str(mock_ssh)}):
            output = self.service.call_tool("extension_hub", {"action": "call", "name": "ssh:lab", "arguments": {"command": "uname -a"}})
            self.assertEqual(output["exit_code"], 0)
            self.assertIn("REMOTE_OK:uname -a", output["stdout"])
            self.assertIsInstance(output["duration_ms"], int)
            self.assertGreaterEqual(output["duration_ms"], 0)
            self.assertFalse(output["truncated"])
            latest_event = self.service.ledger.events(limit=5)[-1]
            self.assertEqual(latest_event["tool"], "extension_hub")
            self.assertIsInstance(latest_event["duration_ms"], int)

            long_out = self.service.call_tool("extension_hub", {"action": "call", "name": "lab", "arguments": {"command": "ls"}})
            self.assertTrue(long_out["truncated"])
            self.assertIn("中间省略", long_out["stdout"])
            self.assertIn("TAIL_MARKER_99", long_out["stdout"])
            self.assertGreater(long_out["omitted_chars"], 500)
            self.assertGreaterEqual(long_out["omitted_bytes"], long_out["omitted_chars"])
            self.assertIn("read_folded_log", long_out["truncation_hint"])
            self.assertTrue(Path(long_out["full_log"]).is_file())
            ledger_log = self.service.ledger.events(limit=1)[0]["full_log"]
            self.assertEqual(ledger_log, Path(long_out["full_log"]).name)
            self.assertNotEqual(ledger_log, long_out["full_log"])

            sliced = self.service.call_tool(
                "extension_hub",
                {"action": "call", "name": "tool:read_folded_log", "arguments": {"query": "TAIL_MARKER_99"}},
            )
            self.assertEqual(sliced["matched"], 1)
            self.assertIn("TAIL_MARKER_99", sliced["content"])

    def test_ledger_report_respects_selection_and_recent_limit(self):
        now = time.time()
        for age in (45, 10, 1):
            self.service.ledger.record({"tool": "read", "target": f"样本-{age}日", "timestamp": now - age * 86400})
        console = create_console_server(self.service, "127.0.0.1", 0, mcp_port=28890)
        threading.Thread(target=console.serve_forever, daemon=True).start()
        self.addCleanup(console.server_close)
        self.addCleanup(console.shutdown)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        base = f"http://127.0.0.1:{console.server_address[1]}/api/"
        for period, expected in (("7d", 1), ("30d", 2), ("all", 3), ("invalid", 1)):
            with self.subTest(period=period):
                with opener.open(base + "ledger?period=" + period, timeout=3) as response:
                    ledger = json.load(response)
                with opener.open(base + "report?period=" + period, timeout=3) as response:
                    report = json.load(response)["markdown"]
                self.assertEqual(ledger["calls"], expected)
                self.assertIn(f"统计周期：`{ledger['period']}`", report)
                self.assertIn(f"总调用次数：{expected}", report)
                self.assertEqual(report.count("样本-"), expected)
                self.assertEqual(sum(day["count"] for day in ledger["daily"]), 2)
        limited = self.service.ledger.export_markdown("all", limit=1)
        self.assertIn("样本-1日", limited)
        self.assertNotIn("样本-10日", limited)
        self.assertIn("总调用次数：3", limited)

    def test_ledger_aggregation_and_console_api(self):
        self.service.call_tool("write", {"path": "hello.txt", "content": "one\ntwo\n"})
        self.service.call_tool("edit", {"path": "hello.txt", "old_string": "two", "new_string": "three\nfour"})
        self.service.ledger.record({"tool": "bash", "target": "Bearer super-secret-value", "duration_ms": 420})

        agg = self.service.ledger.aggregate("7d")
        self.assertGreaterEqual(agg["calls"], 3)
        self.assertEqual(agg["added"], 4)
        self.assertEqual(agg["removed"], 1)
        self.assertEqual(agg["net_lines"], 3)
        self.assertEqual(len(agg["daily"]), 14)
        self.assertEqual(agg["slow_commands"][0]["duration_ms"], 420)
        events_raw = (self.data / "events.jsonl").read_text(encoding="utf-8")
        self.assertNotIn("super-secret-value", events_raw)

        console = create_console_server(self.service, "127.0.0.1", 0, mcp_port=28890)
        threading.Thread(target=console.serve_forever, daemon=True).start()
        self.addCleanup(console.shutdown)
        self.addCleanup(console.server_close)
        cport = console.server_address[1]
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

        with opener.open(f"http://127.0.0.1:{cport}/api/state", timeout=3) as resp:
            state = json.loads(resp.read().decode("utf-8"))
        self.assertTrue(state["ok"])
        self.assertEqual(state["guard"]["mode"], "auto")

        steer_req = urllib.request.Request(
            f"http://127.0.0.1:{cport}/api/control/steer",
            data=json.dumps({"message": "先解释方案再继续"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with opener.open(steer_req, timeout=3) as resp:
            self.assertEqual(resp.status, 200)
        read_after_steer = self.service.call_tool("read", {"path": "hello.txt"})
        self.assertEqual(read_after_steer["user_instructions"], ["先解释方案再继续"])

        with opener.open(f"http://127.0.0.1:{cport}/api/events?limit=50&q=hello&category=write", timeout=3) as resp:
            filtered = json.loads(resp.read().decode("utf-8"))
        self.assertGreaterEqual(len(filtered["events"]), 2)
        self.assertTrue(all(item["tool"] in {"write", "edit", "restore"} for item in filtered["events"]))

        with opener.open(f"http://127.0.0.1:{cport}/api/report", timeout=3) as resp:
            report = json.loads(resp.read().decode("utf-8"))
        self.assertIn("GeminiMate 工作报告", report["markdown"])

        mount_dir = self.base / "my.docs folder"
        mount_dir.mkdir()
        ws_req = urllib.request.Request(
            f"http://127.0.0.1:{cport}/api/workspaces",
            data=json.dumps({"action": "add_mount", "alias": "", "path": str(mount_dir), "read_only": True}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with opener.open(ws_req, timeout=3) as resp:
            ws_res = json.loads(resp.read().decode("utf-8"))
        self.assertTrue(ws_res["ok"])
        self.assertEqual(ws_res["workspace"]["mounts"][0]["alias"], "my-docs-folder")

        parent_of_ssh = self.base / "fake_home"
        (parent_of_ssh / ".ssh").mkdir(parents=True)
        with patch("core.workspace.Path.home", return_value=parent_of_ssh):
            self.service.workspace.set_main(parent_of_ssh)
            mounted_home = self.service.workspace.add_mount("home", parent_of_ssh, read_only=True)
            self.assertEqual(mounted_home["alias"], "home")
            with self.assertRaises(Exception):
                self.service.workspace.add_mount("badssh", parent_of_ssh / ".ssh", read_only=True)

    def test_ledger_failure_status_and_slow_ssh_cache(self):
        w_res = self.service.call_tool("write", {"path": "dur.txt", "content": "a\nb\n"})
        self.assertIn("duration_ms", w_res["event"])
        e_res = self.service.call_tool("edit", {"path": "dur.txt", "old_string": "b", "new_string": "c"})
        self.assertIn("duration_ms", e_res["event"])

        self.service.ledger.record({"tool": "bash", "target": "exit 2", "duration_ms": 150, "exit_code": 2, "status": "failed"})
        self.service.ledger.record({"tool": "remote_ssh", "target": "demo: sleep 30", "duration_ms": 9500, "exit_code": 124, "timed_out": True, "status": "timed_out"})

        agg = self.service.ledger.aggregate("7d")
        self.assertEqual(agg["failed"], 2)
        self.assertEqual(agg["slow_commands"][0]["tool"], "remote_ssh")
        self.assertEqual(agg["slow_commands"][0]["duration_ms"], 9500)

        failed_events = self.service.ledger.events(limit=20, category="failed")
        self.assertEqual(len(failed_events), 2)
        ssh_events = self.service.ledger.events(limit=20, category="remote_ssh")
        self.assertEqual(len(ssh_events), 1)

        md = self.service.ledger.export_markdown("7d")
        self.assertIn("失败 / 超时：2", md)
        self.assertIn("失败(退出码 2)", md)
        self.assertIn("超时", md)

    def test_remote_ssh_nonzero_and_legacy_unknown_status(self):
        self.service.remote.upsert_host({"alias": "ledger_box", "target": "tester@127.0.0.1", "access": "readonly"})
        mock_ssh = self.base / "mock_ssh_exit.py"
        mock_ssh.write_text("#!/usr/bin/env python3\nprint('remote failed')\nraise SystemExit(9)\n", encoding="utf-8")
        mock_ssh.chmod(0o755)
        with patch.dict(os.environ, {"GEMINIMATE_SSH_BIN": str(mock_ssh)}):
            result = self.service.call_tool("remote_ssh", {"action": "run", "host": "ledger_box", "command": "uptime"})
        self.assertEqual(result["exit_code"], 9)
        event = self.service.ledger.events(limit=1)[0]
        self.assertEqual(event["exit_code"], 9)
        self.assertEqual(event["status"], "failed")
        self.assertEqual(self.service.ledger.aggregate("7d")["failed"], 1)

        self.service.ledger.record({"tool": "bash", "target": "legacy-no-result", "timestamp": time.time() - 3})
        self.assertIn("结果未知", self.service.ledger.export_markdown("all"))

    def test_ledger_legacy_success_boundaries_and_returned_tool_errors(self):
        legacy = [
            ("read", "legacy-read-known"),
            ("write", "legacy-write-known"),
            ("edit", "legacy-edit-known"),
            ("skills", "legacy-skill-known"),
            ("external_mcp", "legacy-mcp-known"),
            ("extension_hub", "tool:read_batch legacy-builtin-known"),
            ("bash", "legacy-bash-command"),
            ("remote_ssh", "legacy-host: uptime"),
            ("extension_hub", "ssh:legacy-host uptime"),
        ]
        for tool, target in legacy:
            self.service.ledger.record({"tool": tool, "target": target})
        report = self.service.ledger.export_markdown("all")
        for _tool, target in legacy[:4]:
            line = next(line for line in report.splitlines() if target in line)
            self.assertIn("(`成功`)", line)
        for _tool, target in legacy[4:]:
            line = next(line for line in report.splitlines() if target in line)
            self.assertIn("(`结果未知`)", line)

        with patch.object(self.service.builtins, "call", return_value={"isError": True, "message": "tool failed"}):
            self.service.extension_hub.call({"action": "call", "name": "tool:list_files", "arguments": {"path": "."}})
        self.assertEqual(self.service.ledger.events(limit=1)[0]["status"], "failed")

        with patch.object(self.service.mcps, "call_tool", return_value={"isError": True, "message": "mcp failed"}):
            self.service._call_external_mcp({"action": "call", "server": "mock", "tool": "failed_tool", "arguments": {}})
        self.assertEqual(self.service.ledger.events(limit=1)[0]["status"], "failed")

    def test_skill_symlink_merge_series_group_and_batch_toggle(self):
        real_store = self.base / "shared_store"
        claude_dir = self.base / ".claude" / "skills"
        codex_dir = self.base / ".codex" / "skills"
        for d in (real_store, claude_dir, codex_dir):
            d.mkdir(parents=True, exist_ok=True)
        symlink_created = True
        for sname in ("remotion-create", "remotion-render"):
            target = real_store / sname
            target.mkdir()
            (target / "SKILL.md").write_text(f"---\nname: {sname}\ndescription: Demo {sname}\n---\n\nbody\n", encoding="utf-8")
            try:
                (claude_dir / sname).symlink_to(target)
            except OSError:
                symlink_created = False
                import shutil
                shutil.copytree(target, claude_dir / sname)
        (codex_dir / "remotion-create").mkdir()
        (codex_dir / "remotion-create" / "SKILL.md").write_text("---\nname: remotion-create\ndescription: Duplicate\n---\n\nbody\n", encoding="utf-8")

        with patch.dict(os.environ, {"GEMINIMATE_SKILL_ROOTS": os.pathsep.join([str(claude_dir), str(codex_dir)])}):
            items = self.service.skills.list_skills(self.service.workspace.root)
            by_name = {item["name"]: item for item in items}
            self.assertIn("remotion-create", by_name)
            self.assertIn("remotion-render", by_name)
            self.assertEqual(by_name["remotion-create"]["group"], "remotion")
            self.assertEqual(by_name["remotion-create"]["agents"], ["Claude", "Codex"])
            if symlink_created:
                self.assertTrue(by_name["remotion-create"]["linked_from"])

            self.service.skills.batch_set_enabled(["remotion-create", "remotion-render"], False)
            after_off = {item["name"]: item["enabled"] for item in self.service.skills.list_skills(self.service.workspace.root)}
        self.assertFalse(after_off["remotion-create"])
        self.assertFalse(after_off["remotion-render"])

    def test_mcp_auto_discovery_json_toml_masking_and_import(self):
        from core.skills_ext import ExternalMcpManager

        claude_cfg = self.base / ".claude.json"
        claude_cfg.write_text(json.dumps({
            "mcpServers": {
                "tavily": {"type": "http", "url": "https://mcp.tavily.com/mcp/?tavilyApiKey=tvly-dev-supersecret123"},
                "self_port": {"type": "http", "url": "http://127.0.0.1:8890/mcp"},
            }
        }), encoding="utf-8")

        codex_dir = self.base / ".codex"
        codex_dir.mkdir(parents=True, exist_ok=True)
        codex_cfg = codex_dir / "config.toml"
        codex_cfg.write_text(
            '[mcp_servers.tavily]\n'
            'url = "https://mcp.tavily.com/mcp/?tavilyApiKey=tvly-dev-supersecret123"\n'
            '[mcp_servers.node_repl]\n'
            'command = "npx"\n'
            'args = ["-y", "demo-repl"]\n',
            encoding="utf-8",
        )

        with patch.dict(os.environ, {"GEMINIMATE_MCP_DISCOVERY_PATHS": os.pathsep.join([str(claude_cfg), str(codex_cfg)])}):
            mgr = ExternalMcpManager()
            views = {item["name"]: item for item in mgr.list_servers()}
            self.assertNotIn("self_port", views)
            self.assertIn("tavily", views)
            self.assertIn("node_repl", views)
            self.assertFalse(views["tavily"]["enabled"])
            self.assertEqual(views["tavily"]["sources"], ["Claude", "Codex"])
            self.assertNotIn("supersecret123", views["tavily"]["url"])
            self.assertIn("tvly-d***", views["tavily"]["display_target"])

            mgr.toggle_server("node_repl", True, auto_refresh=False)
            mgr.sync_discovered(None)
            self.assertTrue(mgr.server_view("node_repl")["enabled"])

            imported = mgr.import_json(json.dumps({"mcpServers": {"github_demo": {"command": "echo", "args": ["ok"], "note": "only read"}}}), auto_refresh=False)
            self.assertEqual(imported[0]["name"], "github_demo")
            self.assertEqual(imported[0]["note"], "only read")

    def test_magpie_list_discovery_mcp_oauth_and_legacy_sse(self):
        from core.skills_ext import ExternalMcpManager

        magpie_lib = self.base / "magpie" / "library.json"
        magpie_lib.parent.mkdir(parents=True, exist_ok=True)
        magpie_lib.write_text(json.dumps({
            "mcp": [
                {"name": "context7", "transport": "http", "url": "https://mcp.context7.com/mcp"},
                {"name": "hidden_one", "transport": "http", "url": "https://example.com/hidden", "hidden": True},
            ]
        }), encoding="utf-8")
        with patch.dict(os.environ, {"GEMINIMATE_MCP_DISCOVERY_PATHS": str(magpie_lib)}):
            mgr = ExternalMcpManager()
            names = {item["name"] for item in mgr.list_servers()}
        self.assertIn("context7", names)
        self.assertNotIn("hidden_one", names)

        state_box: dict[str, str] = {"sse_sid": "s1"}

        class MockOAuthAndSseHandler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_args):
                pass

            def do_GET(self):
                if self.path == "/.well-known/oauth-protected-resource":
                    host = self.headers["Host"]
                    body = json.dumps({
                        "resource": f"http://{host}",
                        "authorization_servers": [f"http://{host}"],
                        "scopes_supported": ["read"],
                    }).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if self.path == "/.well-known/oauth-authorization-server":
                    host = self.headers["Host"]
                    body = json.dumps({
                        "issuer": f"http://{host}",
                        "authorization_endpoint": f"http://{host}/authorize",
                        "token_endpoint": f"http://{host}/oauth/token",
                        "registration_endpoint": f"http://{host}/oauth/register",
                    }).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if self.path == "/sse":
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Cache-Control", "no-cache")
                    self.end_headers()
                    self.wfile.write(b"event: endpoint\ndata: /messages?sid=s1\n\n")
                    self.wfile.flush()
                    try:
                        while not getattr(self.server, "_stop_sse", False):
                            self.wfile.write(b": ping\n\n")
                            self.wfile.flush()
                            threading.Event().wait(0.2)
                    except OSError:
                        pass
                    return
                self.send_response(404)
                self.end_headers()

            def do_POST(self):
                size = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(size)
                if self.path == "/oauth/register":
                    body = json.dumps({"client_id": "dyn-client-1"}).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if self.path == "/oauth/token":
                    form = urllib.parse.parse_qs(raw.decode("utf-8"))
                    assert form.get("client_id") == ["dyn-client-1"], form
                    body = json.dumps({"access_token": "oauth-tok-123", "refresh_token": "ref-1", "expires_in": 3600}).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if self.path.startswith("/mcp"):
                    if self.headers.get("Authorization") != "Bearer oauth-tok-123":
                        self.send_response(401)
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                    msg = json.loads(raw)
                    if msg.get("id") is None:
                        self.send_response(202)
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                    method = msg.get("method")
                    res = {"tools": [{"name": "oauth_tool", "description": "Authed", "inputSchema": {"type": "object"}}]} if method == "tools/list" else {"protocolVersion": "2025-11-25"}
                    body = json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": res}).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if self.path.startswith("/messages"):
                    msg = json.loads(raw)
                    if msg.get("id") is None:
                        self.send_response(202)
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                    method = msg.get("method")
                    if method == "initialize":
                        res = {"protocolVersion": "2024-11-05"}
                    elif method == "tools/list":
                        res = {"tools": [{"name": "sse_echo", "description": "SSE tool", "inputSchema": {"type": "object"}}]}
                    else:
                        res = {"sse_ok": msg["params"]["arguments"]}
                    body = json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": res}).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)

        stub = ThreadingHTTPServer(("127.0.0.1", 0), MockOAuthAndSseHandler)
        stub.daemon_threads = True
        threading.Thread(target=stub.serve_forever, daemon=True).start()
        self.addCleanup(lambda: setattr(stub, "_stop_sse", True))
        self.addCleanup(stub.shutdown)
        self.addCleanup(stub.server_close)
        port = stub.server_address[1]

        # Test OAuth 2.1 start -> callback -> bearer -> secret preservation -> logout
        self.service.mcps.upsert_server({"name": "oauth_srv", "transport": "http", "transport_label": "http", "url": f"http://127.0.0.1:{port}/mcp?apiKey=raw-secret-999", "headers": {"X-Api": "keep-me"}, "enabled": False})
        auth_start = self.service.mcps.start_oauth_login("oauth_srv", f"http://127.0.0.1:{port}/cb")
        auth_qs = urllib.parse.parse_qs(urllib.parse.urlsplit(auth_start["authorize_url"]).query)
        self.assertEqual(auth_qs["client_id"], ["dyn-client-1"])

        authed_view = self.service.mcps.complete_oauth_callback(auth_qs["state"][0], "auth-code-7")
        self.assertTrue(authed_view["oauth_logged_in"])
        self.assertTrue(authed_view["healthy"])
        self.assertEqual(authed_view["tools"][0]["name"], "oauth_tool")
        self.assertNotIn("oauth-tok-123", json.dumps(authed_view))

        # Editing via get_editable + __KEEP__ preserves masked URL, header secret, and oauth state
        edit_info = self.service.mcps.get_editable("oauth_srv")
        self.assertEqual(edit_info["header_keys"], ["X-Api"])
        self.assertIn("raw-se***", edit_info["url"])
        self.service.mcps.upsert_server({"name": "oauth_srv", "transport": "http", "transport_label": "http", "url": edit_info["url"], "headers": {"X-Api": "__KEEP__"}, "note": "updated"}, auto_refresh=False)
        self.assertEqual(self.service.mcps.servers["oauth_srv"]["headers"]["X-Api"], "keep-me")
        self.assertIn("raw-secret-999", self.service.mcps.servers["oauth_srv"]["url"])
        self.assertTrue(self.service.mcps.server_view("oauth_srv")["oauth_logged_in"])

        logged_out = self.service.mcps.logout_oauth("oauth_srv")
        self.assertFalse(logged_out["oauth_logged_in"])

        # Test Legacy SSE client
        sse_view = self.service.mcps.upsert_server({"name": "sse_srv", "transport": "http", "transport_label": "sse", "url": f"http://127.0.0.1:{port}/sse", "enabled": True}, auto_refresh=True)
        self.assertTrue(sse_view["healthy"])
        self.assertEqual(sse_view["tools"][0]["name"], "sse_echo")
        sse_res = self.service.call_tool("external_mcp", {"action": "call", "server": "sse_srv", "tool": "sse_echo", "arguments": {"v": 42}})
        self.assertEqual(sse_res, {"sse_ok": {"v": 42}})

    def test_skill_import_from_folder_and_github_tarball(self):
        bundle_root = self.base / "skill_bundle"
        alpha = bundle_root / "skills" / "alpha-pack"
        (alpha / "scripts").mkdir(parents=True)
        (alpha / "SKILL.md").write_text("---\nname: alpha-pack\ndescription: Alpha skill\n---\n\nrun step 1\n", encoding="utf-8")
        (alpha / "scripts" / "helper.py").write_text("print('ok')\n", encoding="utf-8")
        (alpha / ".git").mkdir()
        (alpha / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")

        imported_local = self.service.skills.import_from_folder(str(bundle_root))
        self.assertEqual([item["name"] for item in imported_local], ["alpha-pack"])
        installed_alpha = self.service.skills.custom_dir / "alpha-pack"
        self.assertTrue((installed_alpha / "scripts" / "helper.py").is_file())
        self.assertFalse((installed_alpha / ".git").exists())

        tar_path = self.base / "mock_github_repo.tar.gz"
        with tarfile.open(tar_path, "w:gz") as tf:
            content = b"---\nname: gh-demo\ndescription: From mock github\n---\n\nhello gh\n"
            info = tarfile.TarInfo("demo-repo-main/skills/gh-demo/SKILL.md")
            info.size = len(content)
            tf.addfile(info, io.BytesIO(content))

        with patch.dict(os.environ, {"GEMINIMATE_GITHUB_MOCK_TARBALL": str(tar_path)}):
            imported_gh = self.service.skills.import_from_github("github.com/octocat/demo-repo/tree/main/skills/gh-demo")
        self.assertEqual(len(imported_gh), 1)
        self.assertEqual(imported_gh[0]["name"], "gh-demo")
        self.assertIn("GitHub", imported_gh[0]["linked_from"])

    def test_remote_ssh_config_import_password_secrets_isolation_and_status_lamp(self):
        ssh_cfg = self.base / "mock_ssh_config"
        ssh_cfg.write_text(
            "Host *\n"
            "  ServerAliveInterval 60\n"
            "Host gpu-node\n"
            "  HostName 192.168.1.50\n"
            "  User alice\n"
            "  Port 2202\n",
            encoding="utf-8",
        )
        with patch.dict(os.environ, {"GEMINIMATE_SSH_CONFIG": str(ssh_cfg)}):
            candidates = self.service.remote.list_ssh_config_hosts()
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0]["host"], "192.168.1.50")
        self.assertEqual(candidates[0]["username"], "alice")
        self.assertEqual(candidates[0]["port"], 2202)

        saved = self.service.remote.upsert_host({
            "host": "192.168.1.50",
            "username": "alice",
            "port": 2202,
            "auth_type": "password",
            "password": "s3cr3t-ssh-pass",
            "access": "readonly",
        })
        self.assertTrue(saved["has_password"])
        cfg_raw = (self.data / "config.json").read_text(encoding="utf-8")
        self.assertNotIn("s3cr3t-ssh-pass", cfg_raw)
        self.assertNotIn("s3cr3t-ssh-pass", json.dumps(self.service.remote.list_hosts()))

        # Preserve secret with __KEEP__ when editing
        self.service.remote.upsert_host({
            "alias": saved["alias"],
            "host": "192.168.1.50",
            "username": "alice",
            "port": 2202,
            "auth_type": "password",
            "password": "__KEEP__",
            "access": "readonly",
        })
        self.assertEqual(self.service.remote._load_secrets()[saved["alias"]]["password"], "s3cr3t-ssh-pass")

        ok_ssh = self.base / "ssh_ok.py"
        ok_ssh.write_text("#!/usr/bin/env python3\nimport os\nprint('Linux x86_64' + (' ' + os.environ.get('GEMINIMATE_SSH_SECRET','') if False else ''))\n", encoding="utf-8")
        ok_ssh.chmod(0o755)
        with patch.dict(os.environ, {"GEMINIMATE_SSH_BIN": str(ok_ssh)}):
            online_res = self.service.remote.test_host(saved["alias"])
        self.assertEqual(online_res["status"], "online")
        self.assertEqual(self.service.remote.get_host(saved["alias"])["status"], "online")

        bad_ssh = self.base / "ssh_fail.py"
        bad_ssh.write_text("#!/usr/bin/env python3\nimport sys\nsys.stderr.write('Connection refused\\n')\nsys.exit(255)\n", encoding="utf-8")
        bad_ssh.chmod(0o755)
        with patch.dict(os.environ, {"GEMINIMATE_SSH_BIN": str(bad_ssh)}):
            all_after = self.service.remote.test_all_hosts()
        self.assertEqual(all_after[0]["status"], "offline")

    def test_console_csrf_empty_workspace_rejection_and_remote_readonly_hardening(self):
        console = create_console_server(self.service, "127.0.0.1", 0, mcp_port=28890)
        threading.Thread(target=console.serve_forever, daemon=True).start()
        self.addCleanup(console.shutdown)
        self.addCleanup(console.server_close)
        cport = console.server_address[1]
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

        for headers, expected_code in (
            ({"Content-Type": "text/plain"}, 415),
            ({"Content-Type": "application/json", "Origin": "https://evil.example"}, 403),
            ({"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{cport + 1}"}, 403),
            ({"Content-Type": "application/json", "Origin": "null"}, 403),
            ({"Content-Type": "application/json", "Sec-Fetch-Site": "cross-site"}, 403),
        ):
            req = urllib.request.Request(
                f"http://127.0.0.1:{cport}/api/control/mode",
                data=json.dumps({"mode": "bypass"}).encode("utf-8"),
                headers=headers,
                method="POST",
            )
            with self.subTest(headers=headers), self.assertRaises(urllib.error.HTTPError) as ctx:
                opener.open(req, timeout=3)
            self.assertEqual(ctx.exception.code, expected_code)
            ctx.exception.close()

        for ws_payload in (
            {"action": "set_main", "path": ""},
            {"action": "add_mount", "alias": "blank", "path": ""},
        ):
            req = urllib.request.Request(
                f"http://127.0.0.1:{cport}/api/workspaces",
                data=json.dumps(ws_payload).encode("utf-8"),
                headers={"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{cport}"},
                method="POST",
            )
            with self.subTest(ws_payload=ws_payload), self.assertRaises(urllib.error.HTTPError) as ctx:
                opener.open(req, timeout=3)
            self.assertEqual(ctx.exception.code, 400)
            ctx.exception.close()
        self.assertEqual(self.service.workspace.root, self.workspace.resolve())
        self.assertEqual(self.service.workspace.list_mounts(), [])

        self.service.remote.upsert_host({"alias": "prod", "target": "ops@127.0.0.1", "access": "readonly"})
        for blocked in (
            "env",
            "cat",
            "cat /etc/passwd",
            "cat .env",
            "cat {.env,app.log}",
            "head /etc/passwd",
            "find",
            "find -maxdepth 2",
            "find . -fprint /tmp/out",
            "find /etc -maxdepth 1",
            "find . ~/.ssh",
            "find -files0-from .env",
            "grep foo",
            "grep -r foo",
            "grep -rn foo src",
            "grep -R foo src",
            "grep --recursive foo src",
            "grep -d recurse foo src",
            "ps aux | grep -r python",
            'grep "" ~/.ssh/id_ed25519',
            'grep -e "" .env',
            "grep -efoo ~/.ssh/id_ed25519",
            "grep --file=.env foo app.log",
            "grep -f ~/.ssh/id_ed25519 app.log",
            'egrep "" .ssh/config',
            'fgrep "" ../secrets.json',
            "rg foo",
            "rg --files",
            "rg --hidden foo core/",
            "rg -. foo core/",
            "rg -u foo core/",
            "rg -L foo core/",
            "rg . .env",
            "rg -e . .env",
            "rg --files ~/.ssh",
            "rg -f .env foo",
            "rg --ignore-file .env foo src",
            "rg --in ~/.ssh/id_ed25519 foo",
            "rg -nz foo src",
            "stat /etc/passwd",
            'stat -c "%s" .env',
            "file ~/.ssh/id_ed25519",
            "file -f ~/.ssh/id_ed25519",
            "ls ~/.ssh",
            "ls --color ~/.ssh",
            "wc -l .env",
            "wc --files0-from=.env",
            "du -sh ~/.ssh",
            "date -f ~/.ssh/id_ed25519",
            "git diff --output=/tmp/patch",
            "git branch rogue-branch",
            "git -C /etc status",
            "git -C~/.ssh status",
            "git show HEAD:.env",
            "git show :.env",
            "git show main:config/secrets.json",
            "git show HEAD -- .env",
            "git show ':(icase)HEAD:.ENV'",
            "git log -L 1,5:.env",
            "journalctl --file=/var/log/syslog",
            "journalctl -D /var/log/journal",
            "journalctl -xeD /tmp",
            "journalctl --rotate",
            "uname -a && id",
        ):
            with self.subTest(blocked=blocked), self.assertRaises(PermissionError):
                self.service.remote.run_command("prod", blocked)

        ok_ssh = self.base / "ssh_ro.py"
        ok_ssh.write_text("#!/usr/bin/env python3\nimport sys\nprint('RO:' + sys.argv[-1])\n", encoding="utf-8")
        ok_ssh.chmod(0o755)
        with patch.dict(os.environ, {"GEMINIMATE_SSH_BIN": str(ok_ssh)}):
            for allowed in (
                "cat app.log",
                "ps aux | head -n 5",
                "ps aux | grep python",
                "ps aux | rg python",
                "ps aux | wc -l",
                'grep "ERROR" app.log',
                'grep -E "foo|bar" core/guard.py',
                'rg "foo|bar" core/',
                "rg --files core/",
                'find . -maxdepth 2 -name "*.py"',
                'stat -c "%s" app.log',
                "file -b app.log",
                "ls -la",
                "ls -la src",
                "du -sh logs/",
                "date -u",
                "git -C repo status",
                "git show HEAD:core/guard.py",
                "git diff main..feat",
                "journalctl -u ssh -n 20 --no-pager",
                "journalctl -xeu MyService",
            ):
                with self.subTest(allowed=allowed):
                    res = self.service.remote.run_command("prod", allowed)
                    self.assertEqual(res["exit_code"], 0)

    def test_top_level_remote_ssh_tool_exposure_execution_and_guard(self):
        from core.guard import GuardError

        # 未配置主机时不暴露 remote_ssh
        self.assertNotIn("remote_ssh", {item["name"] for item in self.service.tool_definitions()})

        self.service.remote.upsert_host({
            "alias": "gpu_box",
            "target": "ops@127.0.0.1",
            "access": "readwrite",
            "note": "Primary compute node",
        })
        defs = {item["name"]: item for item in self.service.tool_definitions()}
        self.assertIn("remote_ssh", defs)
        self.assertIn("gpu_box", defs["remote_ssh"]["description"])
        self.assertIn("Primary compute node", defs["remote_ssh"]["description"])
        self.assertIn("remote_ssh", defs["bash"]["description"])
        init_res = self.service.handle_jsonrpc({"jsonrpc": "2.0", "id": 10, "method": "initialize", "params": {}})
        self.assertIn("remote_ssh", init_res["result"]["instructions"])

        listed = self.service.call_tool("remote_ssh", {"action": "list"})
        self.assertEqual(listed["count"], 1)
        self.assertEqual(listed["hosts"][0]["alias"], "gpu_box")

        mock_ssh = self.base / "mock_top_ssh.py"
        mock_ssh.write_text("#!/usr/bin/env python3\nimport sys\nprint('TOP_SSH:' + sys.argv[-1])\n", encoding="utf-8")
        mock_ssh.chmod(0o755)
        self.service.guard.set_control(mode="bypass")
        with patch.dict(os.environ, {"GEMINIMATE_SSH_BIN": str(mock_ssh)}):
            tested = self.service.call_tool("remote_ssh", {"action": "test", "host": "gpu_box"})
            self.assertTrue(tested["ok"])
            ran = self.service.call_tool("remote_ssh", {"action": "run", "host": "gpu_box", "command": "hostname && uptime"})
            self.assertEqual(ran["exit_code"], 0)
            self.assertIn("TOP_SSH:hostname && uptime", ran["stdout"])

        # 缺参时走 JSON-RPC -32602 参数错误
        missing_cmd = self.service.handle_jsonrpc({
            "jsonrpc": "2.0",
            "id": 11,
            "method": "tools/call",
            "params": {"name": "remote_ssh", "arguments": {"action": "run", "host": "gpu_box"}},
        })
        self.assertEqual(missing_cmd["error"]["code"], -32602)

        # 急停阻止 remote_ssh
        self.service.guard.set_control(halt=True)
        with self.assertRaises(GuardError):
            self.service.call_tool("remote_ssh", {"action": "run", "host": "gpu_box", "command": "uptime"})

    def test_remote_ssh_timeout_returns_124_and_registers_with_guard(self):
        import threading

        self.service.remote.upsert_host({"alias": "slow_box", "target": "ops@127.0.0.1", "access": "readwrite"})
        slow_ssh = self.base / "mock_slow_ssh.py"
        slow_ssh.write_text("#!/usr/bin/env python3\nimport time\nprint('started', flush=True)\ntime.sleep(5)\n", encoding="utf-8")
        slow_ssh.chmod(0o755)
        self.service.guard.set_control(mode="bypass")

        with patch.dict(os.environ, {"GEMINIMATE_SSH_BIN": str(slow_ssh)}):
            timed = self.service.call_tool("remote_ssh", {"action": "run", "host": "slow_box", "command": "sleep 5", "timeout": 2})
            self.assertEqual(timed["exit_code"], 124)
            self.assertIn("超过 2 秒", timed["stderr"])

            # 测试急停可立即打断正在运行的 SSH 进程
            result_box: list[dict] = []
            def _run():
                result_box.append(self.service.call_tool("remote_ssh", {"action": "run", "host": "slow_box", "command": "sleep 5", "timeout": 10}))

            worker = threading.Thread(target=_run)
            worker.start()
            deadline = time.monotonic() + 2.0
            while not self.service.guard._active_processes and time.monotonic() < deadline:
                time.sleep(0.02)
            killed = self.service.guard.interrupt_running()
            self.assertGreaterEqual(killed, 1)
            worker.join(timeout=3)
            self.assertFalse(worker.is_alive())
            self.assertEqual(len(result_box), 1)
            self.assertNotEqual(result_box[0]["exit_code"], 0)

    def test_remote_ssh_head_tail_truncation_keeps_tail_errors(self):
        self.service.remote.upsert_host({"alias": "log_box", "target": "ops@192.0.2.10", "access": "readonly"})
        mock_ssh = self.base / "mock_tail_ssh.py"
        mock_ssh.write_text(
            "#!/usr/bin/env python3\n"
            "import sys\n"
            "print('HEAD_LINE_' + ('A' * 3000))\n"
            "print('MID_LINE_' + ('B' * 14000))\n"
            "print('CRITICAL_TAIL_ERROR_XYZ')\n"
            "sys.stderr.write('ERR_HEAD_' + ('X' * 1200) + '\\nERR_MID_' + ('Y' * 4000) + '\\nERR_TAIL_BOOM\\n')\n",
            encoding="utf-8",
        )
        mock_ssh.chmod(0o755)
        self.service.guard.set_control(mode="bypass")
        with patch.dict(os.environ, {"GEMINIMATE_SSH_BIN": str(mock_ssh)}):
            res = self.service.call_tool("remote_ssh", {"action": "run", "host": "log_box", "command": "journalctl -n 200"})
        self.assertTrue(res["truncated"])
        self.assertTrue(res["stdout"].startswith("HEAD_LINE_"))
        self.assertIn("CRITICAL_TAIL_ERROR_XYZ", res["stdout"])
        self.assertNotIn("MID_LINE_" + ("B" * 50), res["stdout"])
        self.assertTrue(res["stderr"].startswith("ERR_HEAD_"))
        self.assertIn("ERR_TAIL_BOOM", res["stderr"])
        self.assertTrue(Path(res["full_log"]).is_file())

    def test_remote_ssh_fallback_host_and_wait_reachable(self):
        self.service.remote.upsert_host({
            "alias": "test_box",
            "target": "testuser@198.51.100.10",
            "fallback_host": "192.0.2.11",
            "access": "readwrite",
        })
        listed = self.service.call_tool("remote_ssh", {"action": "list"})
        self.assertEqual(listed["hosts"][0]["fallback_host"], "192.0.2.11")

        state_file = self.base / "probe_attempts.txt"
        state_file.write_text("0", encoding="utf-8")
        mock_ssh = self.base / "mock_fb_ssh.py"
        mock_ssh.write_text(
            "#!/usr/bin/env python3\n"
            "import sys, pathlib\n"
            "target = sys.argv[-2]\n"
            "cmd = sys.argv[-1]\n"
            f"sf = pathlib.Path({str(state_file)!r})\n"
            "n = int(sf.read_text())\n"
            "if cmd.startswith('wait_mode:'):\n"
            "    sf.write_text(str(n + 1))\n"
            "    if n < 2:\n"
            "        sys.stderr.write('ssh: connect to host timed out\\n')\n"
            "        sys.exit(255)\n"
            "    print('Linux aimax')\n"
            "    sys.exit(0)\n"
            "if '198.51.100.10' in target:\n"
            "    sys.stderr.write('ssh: connect to host 198.51.100.10 port 22: Operation timed out\\n')\n"
            "    sys.exit(255)\n"
            "print('FALLBACK_OK:' + target + ':' + cmd)\n",
            encoding="utf-8",
        )
        mock_ssh.chmod(0o755)
        self.service.guard.set_control(mode="bypass")
        with patch.dict(os.environ, {"GEMINIMATE_SSH_BIN": str(mock_ssh)}):
            ran = self.service.call_tool("remote_ssh", {"action": "run", "host": "test_box", "command": "uptime"})
            self.assertEqual(ran["exit_code"], 0)
            self.assertTrue(ran["used_fallback"])
            self.assertEqual(ran["used_target"], "testuser@192.0.2.11")
            self.assertIn("FALLBACK_OK:testuser@192.0.2.11:uptime", ran["stdout"])

            tested = self.service.call_tool("remote_ssh", {"action": "test", "host": "test_box"})
            self.assertEqual(self.service.ledger.events(limit=1)[0]["status"], "completed")
            self.assertTrue(tested["ok"])
            self.assertTrue(tested["used_fallback"])
            self.assertEqual(tested["used_target"], "testuser@192.0.2.11")

            from subprocess import CompletedProcess

            for code, stderr in ((124, "远程命令超过 30 秒，已结束等待。"), (255, "")):
                with self.subTest(return_code=code, stderr=stderr), patch.object(
                    self.service.remote,
                    "_run_ssh_process",
                    return_value=CompletedProcess([], code, "", stderr),
                ) as run_ssh:
                    failed = self.service.call_tool("remote_ssh", {"action": "run", "host": "test_box", "command": "uptime"})
                    self.assertFalse(failed["used_fallback"])
                    self.assertEqual(run_ssh.call_count, 1)

            # 测试 wait_reachable 先失败后恢复可达
            self.service.remote.upsert_host({"alias": "boot_box", "target": "testuser@203.0.113.2", "access": "readonly"})
            boot_ssh = self.base / "mock_boot_ssh.py"
            boot_ssh.write_text(
                "#!/usr/bin/env python3\n"
                "import sys, pathlib\n"
                f"sf = pathlib.Path({str(state_file)!r})\n"
                "n = int(sf.read_text())\n"
                "sf.write_text(str(n + 1))\n"
                "if n < 2:\n"
                "    sys.stderr.write('Connection refused\\n')\n"
                "    sys.exit(255)\n"
                "print('Linux x86_64\\nboot_box')\n",
                encoding="utf-8",
            )
            boot_ssh.chmod(0o755)
            with patch.dict(os.environ, {"GEMINIMATE_SSH_BIN": str(boot_ssh)}):
                waited = self.service.call_tool("remote_ssh", {"action": "wait_reachable", "host": "boot_box", "timeout": 10, "interval": 2})
            self.assertTrue(waited["reachable"])
            self.assertEqual(self.service.ledger.events(limit=1)[0]["status"], "completed")
            self.assertGreaterEqual(waited["attempts"], 2)

            # 测试 wait_reachable 始终不可达时干净返回 reachable=False
            dead_ssh = self.base / "mock_dead_ssh.py"
            dead_ssh.write_text("#!/usr/bin/env python3\nimport sys\nsys.stderr.write('No route to host\\n')\nsys.exit(255)\n", encoding="utf-8")
            dead_ssh.chmod(0o755)
            with patch.dict(os.environ, {"GEMINIMATE_SSH_BIN": str(dead_ssh)}):
                timed_out = self.service.call_tool("remote_ssh", {"action": "wait_reachable", "host": "boot_box", "timeout": 5, "interval": 2})
            self.assertFalse(timed_out["reachable"])
            self.assertEqual(self.service.ledger.events(limit=1)[0]["status"], "timed_out")
            self.assertIn("No route to host", timed_out["last_error"])


if __name__ == "__main__":
    unittest.main()
