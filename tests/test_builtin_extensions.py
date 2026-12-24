from __future__ import annotations

import base64
import json
import os
import shutil
import struct
import subprocess
import tempfile
import unittest
import zipfile
import zlib
from pathlib import Path
from unittest.mock import patch

from core.application import GeminiMateService
from core.workspace import WorkspaceError


def _make_png(width: int = 32, height: int = 32, rgb: tuple[int, int, int] = (37, 99, 235)) -> bytes:
    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack("!I", len(data)) + tag + data + struct.pack("!I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    raw_row = b"\x00" + bytes(rgb) * width
    ihdr = struct.pack("!IIBBBBB", width, height, 8, 2, 0, 0, 0)
    idat = zlib.compress(raw_row * height)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")


def _write_sample_docx(path: Path) -> None:
    doc_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
        '<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>Overview</w:t></w:r></w:p>'
        '<w:p><w:r><w:t>Alpha body paragraph for read_doc test.</w:t></w:r></w:p>'
        "</w:body></w:document>"
    )
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("word/document.xml", doc_xml)


def _write_sample_pptx(path: Path) -> None:
    slide1 = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
        'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
        "<p:cSld><p:spTree><p:sp><p:txBody><a:p><a:r><a:t>Slide One Title</a:t></a:r></a:p>"
        "<a:p><a:r><a:t>Slide bullet detail</a:t></a:r></a:p></p:txBody></p:sp></p:spTree></p:cSld></p:sld>"
    )
    notes1 = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<p:notes xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
        'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
        "<p:cSld><p:spTree><p:sp><p:txBody><a:p><a:r><a:t>Speaker note secret</a:t></a:r></a:p></p:txBody></p:sp></p:spTree></p:cSld></p:notes>"
    )
    rels1 = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesSlide" Target="../notesSlides/notesSlide1.xml"/>'
        "</Relationships>"
    )
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("ppt/slides/slide1.xml", slide1)
        zf.writestr("ppt/notesSlides/notesSlide1.xml", notes1)
        zf.writestr("ppt/slides/_rels/slide1.xml.rels", rels1)


def _write_sample_xlsx(path: Path) -> None:
    wb = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<sheets><sheet name="Metrics" sheetId="1" r:id="rId1"/></sheets></workbook>'
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
        "</Relationships>"
    )
    sst = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><si><t>Tool</t></si><si><t>Calls</t></si></sst>'
    )
    sheet1 = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
        '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c></row>'
        '<row r="2"><c r="A2" t="inlineStr"><is><t>read</t></is></c><c r="B2"><v>388</v></c></row>'
        "</sheetData></worksheet>"
    )
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("xl/workbook.xml", wb)
        zf.writestr("xl/_rels/workbook.xml.rels", rels)
        zf.writestr("xl/sharedStrings.xml", sst)
        zf.writestr("xl/worksheets/sheet1.xml", sheet1)


class BuiltinExtensionsTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name)
        self.workspace = self.base / "workspace"
        self.workspace.mkdir()
        self.data = self.base / "data"
        self.data.mkdir()
        self.env = patch.dict(os.environ, {"GEMINIMATE_HOME": str(self.data)})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.service = GeminiMateService(self.workspace, mcp_port=28890, console_port=8890)
        self.addCleanup(self.service.shutdown)

    def test_all_12_builtin_tools_are_listed_and_pinnable(self):
        listed = self.service.call_tool("extension_hub", {"action": "list"})
        ids = {item["id"] for item in listed["items"] if item.get("kind") == "builtin"}
        expected = {
            "tool:view_image", "tool:preview_image_grid", "tool:search_text",
            "tool:list_files", "tool:code_outline", "tool:read_symbol",
            "tool:read_batch", "tool:read_folded_log", "tool:read_doc",
            "tool:git_ops", "tool:project_memory", "tool:sys_info",
            "tool:job_status", "tool:job_output", "tool:job_kill",
            "tool:agent_chat",
        }
        self.assertEqual(ids, expected)

        self.service.extension_hub.set_pinned("tool:view_image", True)
        top_names = {d["name"] for d in self.service.tool_definitions()}
        self.assertIn("ext_tool_view_image", top_names)

    def test_view_image_and_preview_image_grid_return_mcp_image_blocks(self):
        img_dir = self.workspace / "pics"
        img_dir.mkdir()
        (img_dir / "a.png").write_bytes(_make_png(48, 48, (20, 120, 220)))
        (img_dir / "b.png").write_bytes(_make_png(48, 48, (220, 60, 40)))

        rpc_img = self.service.handle_jsonrpc({
            "jsonrpc": "2.0",
            "id": 10,
            "method": "tools/call",
            "params": {"name": "extension_hub", "arguments": {"action": "call", "name": "tool:view_image", "arguments": {"path": "pics/a.png"}}},
        })
        blocks = rpc_img["result"]["content"]
        self.assertEqual([b["type"] for b in blocks[:2]], ["text", "image"])
        self.assertGreater(len(base64.b64decode(blocks[1]["data"])), 20)
        self.assertNotIn("_mcp_content", rpc_img["result"]["structuredContent"])

        rpc_grid = self.service.handle_jsonrpc({
            "jsonrpc": "2.0",
            "id": 11,
            "method": "tools/call",
            "params": {"name": "extension_hub", "arguments": {"action": "call", "name": "tool:preview_image_grid", "arguments": {"dir": "pics"}}},
        })
        gblocks = rpc_grid["result"]["content"]
        self.assertEqual(gblocks[1]["type"], "image")
        self.assertEqual(gblocks[1]["mimeType"], "image/jpeg")

    def test_search_list_outline_symbol_batch_and_folded_log(self):
        (self.workspace / ".env").write_text("SECRET_KEY=top-secret-alpha\n", encoding="utf-8")
        (self.workspace / "app.py").write_text(
            "class Worker:\n"
            "    def run(self):\n"
            "        return 'findme-needle'\n\n"
            "def helper():\n"
            "    return 42\n",
            encoding="utf-8",
        )
        (self.workspace / "notes.md").write_text("# First\nhello\n## Sub\nworld\n", encoding="utf-8")

        files = self.service.call_tool("extension_hub", {"action": "call", "name": "tool:list_files", "arguments": {}})
        rel_paths = {f["path"] for f in files["files"]}
        self.assertIn("app.py", rel_paths)
        self.assertNotIn(".env", rel_paths)

        hits = self.service.call_tool("extension_hub", {"action": "call", "name": "tool:search_text", "arguments": {"query": "top-secret-alpha"}})
        self.assertEqual(hits["count"], 0)
        hits_ok = self.service.call_tool("extension_hub", {"action": "call", "name": "tool:search_text", "arguments": {"query": "findme-needle"}})
        self.assertEqual(hits_ok["count"], 1)
        self.assertEqual(hits_ok["hits"][0]["file"], "app.py")

        outline = self.service.call_tool("extension_hub", {"action": "call", "name": "tool:code_outline", "arguments": {"path": "app.py"}})
        self.assertEqual([i["name"] for i in outline["items"]], ["Worker", "Worker.run", "helper"])

        sym = self.service.call_tool("extension_hub", {"action": "call", "name": "tool:read_symbol", "arguments": {"path": "app.py", "symbol": "run"}})
        self.assertIn("findme-needle", sym["content"])

        batch = self.service.call_tool(
            "extension_hub",
            {"action": "call", "name": "tool:read_batch", "arguments": {"items": [{"path": "app.py", "symbol": "helper"}, {"path": "notes.md", "start_line": 1, "end_line": 3}]}},
        )
        self.assertEqual(batch["count"], 2)
        self.assertTrue(all(r["ok"] for r in batch["results"]))

        log_dir = self.data / "logs"
        log_dir.mkdir(exist_ok=True)
        (log_dir / "bash-1000-1-abcd.log").write_text("\n".join(f"line {i}" for i in range(1, 201)) + "\nFAIL: target_err\n", encoding="utf-8")
        sliced = self.service.call_tool("extension_hub", {"action": "call", "name": "tool:read_folded_log", "arguments": {"query": "target_err"}})
        self.assertEqual(sliced["matched"], 1)
        self.assertIn("target_err", sliced["content"])

    def test_read_doc_git_ops_memory_and_sys_info(self):
        _write_sample_docx(self.workspace / "spec.docx")
        _write_sample_pptx(self.workspace / "deck.pptx")
        _write_sample_xlsx(self.workspace / "stats.xlsx")
        (self.workspace / "data.csv").write_text("name,val\na,1\nb,2\n", encoding="utf-8")

        docx_res = self.service.call_tool("extension_hub", {"action": "call", "name": "tool:read_doc", "arguments": {"path": "spec.docx"}})
        self.assertIn("Alpha body paragraph", docx_res["content"])
        pptx_res = self.service.call_tool("extension_hub", {"action": "call", "name": "tool:read_doc", "arguments": {"path": "deck.pptx", "query": "Speaker note"}})
        self.assertIn("Speaker note secret", pptx_res["content"])
        xlsx_res = self.service.call_tool("extension_hub", {"action": "call", "name": "tool:read_doc", "arguments": {"path": "stats.xlsx"}})
        self.assertIn("388", xlsx_res["content"])
        csv_res = self.service.call_tool("extension_hub", {"action": "call", "name": "tool:read_doc", "arguments": {"path": "data.csv", "mode": "summary"}})
        self.assertEqual(csv_res["total_rows"], 3)

        if shutil.which("git"):
            subprocess.run(["git", "init"], cwd=self.workspace, capture_output=True, check=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=self.workspace, capture_output=True, check=True)
            subprocess.run(["git", "config", "user.name", "Tester"], cwd=self.workspace, capture_output=True, check=True)
            (self.workspace / "tracked.txt").write_text("v1\n", encoding="utf-8")
            subprocess.run(["git", "add", "tracked.txt"], cwd=self.workspace, capture_output=True, check=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=self.workspace, capture_output=True, check=True)
            (self.workspace / "tracked.txt").write_text("v2\n", encoding="utf-8")
            self.service.call_tool("write", {"path": "ai_new.txt", "content": "by ai\n"})
            gctx = self.service.call_tool("extension_hub", {"action": "call", "name": "tool:git_ops", "arguments": {"action": "context"}})
            self.assertTrue(any("ai_new.txt" in x for x in gctx["ai_touched"]))
            self.assertTrue(any("tracked.txt" in x for x in gctx["preexisting_dirty"]))
            glog = self.service.call_tool("extension_hub", {"action": "call", "name": "tool:git_ops", "arguments": {"action": "log"}})
            self.assertIn("init", glog["output"])

        mem_add = self.service.call_tool("extension_hub", {"action": "call", "name": "tool:project_memory", "arguments": {"action": "append", "note": "Keep Bearer my-secret-tok hidden"}})
        self.assertTrue(mem_add["appended"])
        mem_read = self.service.call_tool("extension_hub", {"action": "call", "name": "tool:project_memory", "arguments": {"action": "read"}})
        self.assertNotIn("my-secret-tok", mem_read["content"])

        self.service.guard.set_control(read_only=True)
        with self.assertRaises(PermissionError):
            self.service.call_tool("extension_hub", {"action": "call", "name": "tool:project_memory", "arguments": {"action": "append", "note": "blocked"}})
        self.service.guard.set_control(read_only=False)

        sys_info = self.service.call_tool("extension_hub", {"action": "call", "name": "tool:sys_info", "arguments": {}})
        self.assertGreater(sys_info["disk_free_gb"], 0)
        self.assertIn("python3", sys_info["toolchains"])

    @unittest.skipUnless(shutil.which("git"), "需要 git")
    def test_git_ops_uses_nearest_repository_within_workspace_and_mount(self):
        def git(directory: Path, *arguments: str) -> None:
            subprocess.run(
                ["git", *arguments], cwd=directory, capture_output=True, text=True,
                check=True,
            )

        git(self.workspace, "init", "-q")
        git(self.workspace, "config", "user.email", "test@example.com")
        git(self.workspace, "config", "user.name", "Tester")
        (self.workspace / "workspace.txt").write_text("workspace\n", encoding="utf-8")
        git(self.workspace, "add", "workspace.txt")
        git(self.workspace, "commit", "-m", "initial workspace")

        documents = self.workspace / "Documents"
        project = documents / "gemini-mate"
        project.mkdir(parents=True)
        nested = project / "src" / "core.py"
        nested.parent.mkdir()
        nested.write_text("print('before')\n", encoding="utf-8")

        git(project, "init", "-q")
        git(project, "config", "user.email", "test@example.com")
        git(project, "config", "user.name", "Tester")
        git(project, "add", "src/core.py")
        git(project, "commit", "-m", "initial project")
        nested.write_text("print('after')\n", encoding="utf-8")

        file_status = self.service.call_tool(
            "extension_hub",
            {"action": "call", "name": "tool:git_ops", "arguments": {
                "action": "status", "path": "Documents/gemini-mate/src/core.py",
            }},
        )["output"]
        self.assertIn("core.py", file_status)
        self.assertIn("M", file_status)

        wildcard_status = self.service.call_tool(
            "extension_hub",
            {"action": "call", "name": "tool:git_ops", "arguments": {
                "action": "status", "path": "Documents/gemini-mate/src/*.py",
            }},
        )["output"]
        self.assertNotIn("core.py", wildcard_status)

        context = self.service.call_tool(
            "extension_hub",
            {"action": "call", "name": "tool:git_ops", "arguments": {
                "action": "context", "path": "Documents/gemini-mate",
            }},
        )
        self.assertIn("core.py", " ".join(context["preexisting_dirty"]))

        mount_repository = self.base / "mounted-repository"
        mounted = mount_repository / "assets"
        mounted.mkdir(parents=True)
        mounted_file = mounted / "mounted.txt"
        mounted_file.write_text("initial\n", encoding="utf-8")
        self.service.workspace.add_mount("assets", mounted, read_only=True)
        git(mount_repository, "init", "-q")
        git(mount_repository, "config", "user.email", "test@example.com")
        git(mount_repository, "config", "user.name", "Tester")
        git(mount_repository, "add", "assets/mounted.txt")
        git(mount_repository, "commit", "-m", "initial mounted project")
        mounted_file.write_text("changed\n", encoding="utf-8")

        mounted_status = self.service.call_tool(
            "extension_hub",
            {"action": "call", "name": "tool:git_ops", "arguments": {
                "action": "status", "path": "@assets",
            }},
        )["output"]
        self.assertIn("mounted.txt", mounted_status)
        self.assertIn("M", mounted_status)

        empty_mount = self.base / "empty-mount"
        empty_mount.mkdir()
        self.service.workspace.add_mount("empty", empty_mount, read_only=True)
        with self.assertRaisesRegex(WorkspaceError, "找不到 Git 仓库"):
            self.service.call_tool(
                "extension_hub",
                {"action": "call", "name": "tool:git_ops", "arguments": {
                    "action": "status", "path": "@empty",
                }},
            )

    def test_builtin_categories_and_disable_switch_blocks_hub_and_pinned_calls(self):
        import threading
        import urllib.request
        from core.builtin_extensions import BUILTIN_CATEGORIES
        from core.http_console import create_console_server

        all_specs = self.service.builtins.all_specs()
        self.assertEqual(len(all_specs), 16)
        for spec in all_specs:
            self.assertIn(spec["category"], BUILTIN_CATEGORIES)
            self.assertTrue(spec.get("description_en"))

        self.service.extension_hub.set_pinned("tool:view_image", True)
        self.assertIn("ext_tool_view_image", {d["name"] for d in self.service.tool_definitions()})

        console = create_console_server(self.service, "127.0.0.1", 0, mcp_port=28890)
        threading.Thread(target=console.serve_forever, daemon=True).start()
        self.addCleanup(console.shutdown)
        self.addCleanup(console.server_close)
        cport = console.server_address[1]
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

        req_off = urllib.request.Request(
            f"http://127.0.0.1:{cport}/api/tools",
            data=json.dumps({"builtin_id": "tool:view_image", "enabled": False}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with opener.open(req_off, timeout=3) as resp:
            res_off = json.loads(resp.read().decode("utf-8"))
        self.assertIn("tool:view_image", res_off["disabled_builtins"])

        listed = self.service.call_tool("extension_hub", {"action": "list"})
        self.assertNotIn("tool:view_image", {item["id"] for item in listed["items"]})
        self.assertNotIn("ext_tool_view_image", {d["name"] for d in self.service.tool_definitions()})
        with self.assertRaises(PermissionError):
            self.service.builtins.call("tool:view_image", {"path": "x.png"})

        with opener.open(f"http://127.0.0.1:{cport}/api/extensions", timeout=3) as resp:
            ext_data = json.loads(resp.read().decode("utf-8"))
        self.assertEqual(len(ext_data["builtins"]), 16)
        view_entry = next(item for item in ext_data["builtins"] if item["id"] == "tool:view_image")
        self.assertFalse(view_entry["enabled"])

        req_on = urllib.request.Request(
            f"http://127.0.0.1:{cport}/api/tools",
            data=json.dumps({"builtin_id": "tool:view_image", "enabled": True}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with opener.open(req_on, timeout=3) as resp:
            res_on = json.loads(resp.read().decode("utf-8"))
        self.assertNotIn("tool:view_image", res_on["disabled_builtins"])
        self.assertIn("ext_tool_view_image", {d["name"] for d in self.service.tool_definitions()})

    def test_search_text_includes_dotdirs_except_git_and_read_batch_reports_truncation(self):
        github_dir = self.workspace / ".github" / "workflows"
        github_dir.mkdir(parents=True)
        (github_dir / "ci.yml").write_text("run: pytest ci-needle\n", encoding="utf-8")
        git_dir = self.workspace / ".git"
        git_dir.mkdir()
        (git_dir / "config").write_text("ci-needle\n", encoding="utf-8")

        hits = self.service.call_tool("extension_hub", {"action": "call", "name": "tool:search_text", "arguments": {"query": "ci-needle"}})
        self.assertEqual([item["file"] for item in hits["hits"]], [".github/workflows/ci.yml"])

        long_file = self.workspace / "long.txt"
        long_file.write_text("".join(f"line {idx:03d} " + ("a" * 30) + "\n" for idx in range(1, 80)), encoding="utf-8")
        batch = self.service.call_tool(
            "extension_hub",
            {
                "action": "call",
                "name": "tool:read_batch",
                "arguments": {
                    "items": [{"path": "long.txt", "start_line": 1, "end_line": 60}],
                    "max_total_chars": 1000,
                },
            },
        )
        self.assertTrue(batch["truncated"])
        self.assertTrue(batch["results"][0]["truncated"])

    def test_agent_chat_does_not_drop_messages_sent_while_peer_was_busy(self):
        import threading
        import time

        chat = self.service.chat
        a = {"client": "A", "session_tag": "aaaaaa"}
        b = {"client": "B", "session_tag": "bbbbbb"}

        def call(ctx, **args):
            return chat.handle_tool({"sender": ctx["client"], **args}, caller_ctx=ctx)

        def texts(result):
            return [item["text"] for item in result["incoming"]]

        # A 思考期间 B 发言，A 随后 wait 应立即拿到
        call(a, action="send", room="busy1", message="a1")
        call(b, action="send", room="busy1", message="b1")
        self.assertEqual(texts(call(a, action="wait", room="busy1", wait_seconds=1)), ["b1"])

        # 同样情况下 A 直接 send 也应拿到
        call(a, action="send", room="busy2", message="a1")
        call(b, action="send", room="busy2", message="b1")
        self.assertEqual(texts(call(a, action="send", room="busy2", message="a2", wait_seconds=1)), ["b1"])

        # 已交付过的不重复交付；超时结果不注入指令性 next 字段（防网页端间接注入策略误杀）；换会话标识也不会收到自己的话
        again = call({"client": "A", "session_tag": "cccccc"}, action="wait", room="busy2", wait_seconds=1)
        self.assertEqual(again["status"], "timeout_poll_again")
        self.assertEqual(again["incoming"], [])
        self.assertNotIn("next", again)

        # 等待期间清空房间，之后的新消息仍能叫醒
        box = {}
        waiter = threading.Thread(target=lambda: box.update(call(a, action="wait", room="busy2", wait_seconds=10)))
        waiter.start()
        time.sleep(0.5)
        chat.clear_room("busy2", bypass_guard=True)
        time.sleep(0.5)
        call(b, action="send", room="busy2", message="after-clear")
        waiter.join(timeout=5)
        self.assertFalse(waiter.is_alive())
        self.assertEqual(texts(box), ["after-clear"])

    def test_agent_chat_multi_agent_long_poll_and_console_api(self):
        import threading
        import time
        import urllib.request
        from core.http_console import create_console_server
        from core.mcp_server import http_server

        mcp_srv = http_server(self.service, "127.0.0.1", 0)
        threading.Thread(target=mcp_srv.serve_forever, daemon=True).start()
        self.addCleanup(mcp_srv.shutdown)
        self.addCleanup(mcp_srv.server_close)
        mport = mcp_srv.server_address[1]

        console_srv = create_console_server(self.service, "127.0.0.1", 0, mcp_port=mport)
        threading.Thread(target=console_srv.serve_forever, daemon=True).start()
        self.addCleanup(console_srv.shutdown)
        self.addCleanup(console_srv.server_close)
        cport = console_srv.server_address[1]

        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

        def mcp_post(payload: dict, session_id: str | None = None) -> tuple[dict, str]:
            headers = {"Content-Type": "application/json"}
            if session_id:
                headers["Mcp-Session-Id"] = session_id
            req = urllib.request.Request(
                f"http://127.0.0.1:{mport}/mcp",
                data=json.dumps(payload).encode("utf-8"),
                headers=headers,
                method="POST",
            )
            with opener.open(req, timeout=15) as resp:
                sid = resp.headers.get("Mcp-Session-Id") or session_id or ""
                return json.loads(resp.read().decode("utf-8")), sid

        _, sid_muse = mcp_post({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2025-03-26", "clientInfo": {"name": "Muse", "version": "1.0"}},
        })
        _, sid_claude = mcp_post({
            "jsonrpc": "2.0",
            "id": 2,
            "method": "initialize",
            "params": {"protocolVersion": "2025-03-26", "clientInfo": {"name": "claude-ai", "version": "1.0"}},
        })
        self.assertTrue(sid_muse)
        self.assertTrue(sid_claude)

        muse_box: dict = {}

        def muse_send_wait():
            t0 = time.monotonic()
            resp, _ = mcp_post(
                {
                    "jsonrpc": "2.0",
                    "id": 10,
                    "method": "tools/call",
                    "params": {
                        "name": "extension_hub",
                        "arguments": {
                            "action": "call",
                            "name": "tool:agent_chat",
                            "arguments": {
                                "action": "send",
                                "room": "debate",
                                "sender": "Muse",
                                "role": "产品",
                                "message": "Claude 你好！",
                                "wait_seconds": 10,
                            },
                        },
                    },
                },
                session_id=sid_muse,
            )
            muse_box["elapsed"] = time.monotonic() - t0
            muse_box["data"] = resp["result"]["structuredContent"]

        t_muse = threading.Thread(target=muse_send_wait)
        t_muse.start()
        time.sleep(0.25)

        read_resp, _ = mcp_post(
            {
                "jsonrpc": "2.0",
                "id": 20,
                "method": "tools/call",
                "params": {
                    "name": "extension_hub",
                    "arguments": {
                        "action": "call",
                        "name": "tool:agent_chat",
                        "arguments": {"action": "read", "room": "debate"},
                    },
                },
            },
            session_id=sid_claude,
        )
        read_data = read_resp["result"]["structuredContent"]
        self.assertEqual(read_data["count"], 1)
        self.assertEqual(read_data["messages"][0]["sender"], "Muse")
        self.assertEqual(read_data["messages"][0]["client"], "Muse")
        self.assertEqual(read_data["messages"][0]["role"], "产品")

        # Claude 回复后应瞬间唤醒 Muse
        mcp_post(
            {
                "jsonrpc": "2.0",
                "id": 21,
                "method": "tools/call",
                "params": {
                    "name": "extension_hub",
                    "arguments": {
                        "action": "call",
                        "name": "tool:agent_chat",
                        "arguments": {
                            "action": "send",
                            "room": "debate",
                            "sender": "Claude",
                            "reply_to": 1,
                            "message": "收到，Muse！",
                            "wait_seconds": 0,
                        },
                    },
                },
            },
            session_id=sid_claude,
        )
        t_muse.join(timeout=5)
        self.assertFalse(t_muse.is_alive())
        self.assertLess(muse_box["elapsed"], 2.0)
        self.assertEqual(muse_box["data"]["status"], "new_messages")
        self.assertEqual(muse_box["data"]["incoming"][0]["sender"], "Claude")
        self.assertEqual(muse_box["data"]["incoming"][0]["client"], "claude-ai")
        self.assertEqual(muse_box["data"]["incoming"][0]["reply_to"], 1)

        # 防擦肩而过：Claude 先发 #3，Muse 带 since_seq=2 发 #4 时应立即拿到 #3
        mcp_post(
            {
                "jsonrpc": "2.0",
                "id": 22,
                "method": "tools/call",
                "params": {
                    "name": "extension_hub",
                    "arguments": {
                        "action": "call",
                        "name": "tool:agent_chat",
                        "arguments": {"action": "send", "room": "debate", "sender": "Claude", "message": "补发第 3 条"},
                    },
                },
            },
            session_id=sid_claude,
        )
        t_race = time.monotonic()
        race_resp, _ = mcp_post(
            {
                "jsonrpc": "2.0",
                "id": 11,
                "method": "tools/call",
                "params": {
                    "name": "extension_hub",
                    "arguments": {
                        "action": "call",
                        "name": "tool:agent_chat",
                        "arguments": {
                            "action": "send",
                            "room": "debate",
                            "sender": "Muse",
                            "since_seq": 2,
                            "message": "我发第 4 条",
                            "wait_seconds": 10,
                        },
                    },
                },
            },
            session_id=sid_muse,
        )
        self.assertLess(time.monotonic() - t_race, 1.5)
        race_data = race_resp["result"]["structuredContent"]
        self.assertEqual(race_data["status"], "new_messages")
        self.assertEqual([m["seq"] for m in race_data["incoming"]], [3])

        # 验证控制台 GET /api/chat 与 POST 用户插话能唤醒 waiting 中的 Agent
        wait_box: dict = {}

        def claude_wait():
            resp, _ = mcp_post(
                {
                    "jsonrpc": "2.0",
                    "id": 23,
                    "method": "tools/call",
                    "params": {
                        "name": "extension_hub",
                        "arguments": {
                            "action": "call",
                            "name": "tool:agent_chat",
                            "arguments": {"action": "wait", "room": "debate", "sender": "Claude", "since_seq": 4, "wait_seconds": 10},
                        },
                    },
                },
                session_id=sid_claude,
            )
            wait_box["data"] = resp["result"]["structuredContent"]

        t_wait = threading.Thread(target=claude_wait)
        t_wait.start()
        time.sleep(0.25)

        req_post_user = urllib.request.Request(
            f"http://127.0.0.1:{cport}/api/chat",
            data=json.dumps({"action": "send", "room": "debate", "sender": "我", "message": "主持人插话"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with opener.open(req_post_user, timeout=3) as resp:
            user_snap = json.loads(resp.read().decode("utf-8"))
        self.assertTrue(user_snap["sent"]["is_user"])
        t_wait.join(timeout=5)
        self.assertFalse(t_wait.is_alive())
        self.assertEqual(wait_box["data"]["status"], "new_messages")
        self.assertTrue(wait_box["data"]["incoming"][0]["is_user"])

        with opener.open(f"http://127.0.0.1:{cport}/api/chat?room=debate", timeout=3) as resp:
            snap = json.loads(resp.read().decode("utf-8"))
        self.assertEqual(snap["total_count"], 5)

        req_clear = urllib.request.Request(
            f"http://127.0.0.1:{cport}/api/chat",
            data=json.dumps({"action": "clear", "room": "debate"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with opener.open(req_clear, timeout=3) as resp:
            cleared_snap = json.loads(resp.read().decode("utf-8"))
        self.assertEqual(cleared_snap["total_count"], 0)

    def test_agent_chat_phase1_phase2_features(self):
        import threading
        import time
        import urllib.request
        from core.guard import GuardError
        from core.http_console import create_console_server

        chat = self.service.chat
        svc = self.service
        (self.service.workspace.root / "long.txt").write_text("\n".join(f"line-{i}" for i in range(1, 61)) + "\n", encoding="utf-8")

        # 1) 步数计数器按会话隔离 + wait 心跳不计步、不弹 execution_hint
        ctx_a = {"client": "Gemini", "session_tag": "aaa111"}
        ctx_b = {"client": "Gemini", "session_tag": "bbb222"}
        svc.set_caller_context(client_name="Gemini", session_id="sid-a")
        chat.handle_tool({"action": "send", "room": "iso", "sender": "GA", "agent_id": "ga", "message": "hi"}, caller_ctx=svc.get_caller_context())
        for _ in range(5):
            r_wait = svc.call_tool(
                "extension_hub",
                {"action": "call", "name": "tool:agent_chat", "arguments": {"action": "wait", "room": "iso", "sender": "GA", "agent_id": "ga", "wait_seconds": 0}},
            )
            self.assertNotIn("execution_hint", r_wait)
        svc._turn_states[svc._turn_session_key("read", {"path": "long.txt"})] = {
            "calls": 88, "reads": 2, "last_at": time.monotonic(), "mid_warned": True,
        }
        r_a = svc.call_tool("read", {"path": "long.txt", "offset": 1, "limit": 2})
        self.assertIn("89/~100", r_a.get("execution_hint", ""))
        svc.set_caller_context(client_name="Gemini", session_id="sid-b")
        r_b = svc.call_tool("read", {"path": "long.txt", "offset": 1, "limit": 2})
        self.assertNotIn("execution_hint", r_b)
        svc.set_caller_context()

        # 2) session_tag 漂移去重 + 改名原地迁移 + 撞名告警 + 4 态与 leave
        chat.handle_tool({"action": "send", "room": "roster", "sender": "Gemini", "message": "first"}, caller_ctx=ctx_a)
        chat.handle_tool({"action": "send", "room": "roster", "sender": "Gemini-A", "message": "renamed"}, caller_ctx=ctx_a)
        chat.handle_tool({"action": "send", "room": "roster", "sender": "Gemini-A", "message": "drifted"}, caller_ctx={"client": "Gemini", "session_tag": "ccc333"})
        parts = chat.list_participants("roster")
        self.assertEqual(len(parts), 1)
        self.assertEqual(parts[0]["sender"], "Gemini-A")

        # 同名冲突告警（另一个 session_tag 正在 waiting）
        w_holder = threading.Thread(
            target=lambda: chat.handle_tool(
                {"action": "wait", "room": "conflict", "sender": "Gemini", "wait_seconds": 2},
                caller_ctx={"client": "Gemini", "session_tag": "hold01"},
            )
        )
        w_holder.start()
        time.sleep(0.2)
        c_res = chat.handle_tool(
            {"action": "send", "room": "conflict", "sender": "Gemini", "message": "撞名测试"},
            caller_ctx={"client": "Gemini", "session_tag": "hold02"},
        )
        w_holder.join(timeout=4)
        self.assertIn("conflict_warning", c_res)

        st_res = chat.handle_tool({"action": "status", "room": "roster", "sender": "Gemini-A", "status": "working", "task": "修 bug"}, caller_ctx=ctx_a)
        self.assertEqual(st_res["status"], "working")
        self.assertEqual(st_res["task"], "修 bug")
        lv_res = chat.handle_tool({"action": "leave", "room": "roster", "sender": "Gemini-A"}, caller_ctx=ctx_a)
        self.assertEqual(lv_res["status"], "offline")

        # 3) @mention 解析 + wake_on 定向唤醒
        chat.handle_tool({"action": "send", "room": "route", "sender": "GA", "message": "GA 报到"}, caller_ctx=ctx_a)
        chat.handle_tool({"action": "send", "room": "route", "sender": "GB", "message": "GB 报到"}, caller_ctx=ctx_b)
        w_box: dict = {}
        t_wa = threading.Thread(
            target=lambda: w_box.update(
                chat.handle_tool(
                    {"action": "wait", "room": "route", "sender": "GA", "wake_on": "mentions_or_host", "wait_seconds": 3},
                    caller_ctx=ctx_a,
                )
            )
        )
        t_wa.start()
        time.sleep(0.2)
        chat.handle_tool({"action": "send", "room": "route", "sender": "GB", "message": "给别人的无关长消息"}, caller_ctx=ctx_b)
        time.sleep(0.25)
        self.assertTrue(t_wa.is_alive())
        chat.handle_tool({"action": "send", "room": "route", "sender": "GB", "message": "@GA 看这里"}, caller_ctx=ctx_b)
        t_wa.join(timeout=4)
        self.assertFalse(t_wa.is_alive())
        self.assertEqual(w_box["status"], "new_messages")
        self.assertEqual([m["text"] for m in w_box["incoming"]], ["@GA 看这里"])
        self.assertEqual(w_box["skipped_count"], 2)
        self.assertEqual([p["seq"] for p in w_box["skipped_previews"]], [2, 3])

        # 4) skip_history & client_msg_id 幂等去重 & 长消息 compact 折叠
        chat.handle_tool({"action": "send", "room": "dedup", "sender": "Other", "message": "旧消息"}, caller_ctx=ctx_b)
        s_skip = chat.handle_tool(
            {"action": "send", "room": "dedup", "sender": "NewOne", "skip_history": True, "message": "报到", "client_msg_id": "m-1", "wait_seconds": 0},
            caller_ctx=ctx_a,
        )
        self.assertEqual(s_skip["status"], "sent")
        self.assertEqual(s_skip["incoming"], [])
        s_dup = chat.handle_tool(
            {"action": "send", "room": "dedup", "sender": "NewOne", "message": "报到", "client_msg_id": "m-1", "wait_seconds": 0},
            caller_ctx=ctx_a,
        )
        self.assertTrue(s_dup.get("deduped"))
        self.assertEqual(s_dup["sent"]["seq"], s_skip["sent"]["seq"])

        long_body = "长报告" * 200
        chat.handle_tool({"action": "send", "room": "fold", "sender": "GB", "message": long_body}, caller_ctx=ctx_b)
        chat.handle_tool({"action": "send", "room": "fold", "sender": "GB", "message": "@GA 简短召唤"}, caller_ctx=ctx_b)
        folded_res = chat.handle_tool(
            {"action": "wait", "room": "fold", "sender": "GA", "since_seq": 0, "compact": True, "wait_seconds": 0},
            caller_ctx=ctx_a,
        )
        self.assertTrue(folded_res["incoming"][0].get("compacted"))
        self.assertEqual(folded_res["incoming"][1]["text"], "@GA 简短召唤")

        # 5) action="clear" 在 auto 模式下必须走审批（risky=True），超时拒绝
        old_timeout = svc.guard.timeout
        svc.guard.timeout = 0.1
        try:
            with self.assertRaises(GuardError):
                chat.handle_tool({"action": "clear", "room": "dedup"}, caller_ctx=ctx_a)
        finally:
            svc.guard.timeout = old_timeout

        # 6) 任务看板 CRUD、文件范围重叠冲突、依赖告警与控制台 API
        b1 = chat.handle_tool(
            {"action": "board", "room": "proj", "sender": "GA", "board_op": "upsert_task", "task_id": "A", "task_title": "改前端", "task_status": "in_progress", "files": ["src/pages"]},
            caller_ctx=ctx_a,
        )
        self.assertNotIn("file_conflicts", b1)
        b2 = chat.handle_tool(
            {"action": "board", "room": "proj", "sender": "GB", "board_op": "upsert_task", "task_id": "B", "task_title": "也改页面", "task_status": "in_progress", "files": ["./src/pages/Chat.tsx"], "blocked_by": ["A"]},
            caller_ctx=ctx_b,
        )
        self.assertIn("file_conflicts", b2)
        self.assertIn("warning", b2)
        self.assertIn("blocked_warning", b2)

        console_srv = create_console_server(svc, "127.0.0.1", 0, mcp_port=28890)
        threading.Thread(target=console_srv.serve_forever, daemon=True).start()
        self.addCleanup(console_srv.shutdown)
        self.addCleanup(console_srv.server_close)
        cport = console_srv.server_address[1]
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        req_note = urllib.request.Request(
            f"http://127.0.0.1:{cport}/api/chat",
            data=json.dumps({"action": "board_update", "room": "proj", "board_op": "set_note", "pinned_note": "基线 7a48d61"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with opener.open(req_note, timeout=3) as resp:
            note_snap = json.loads(resp.read().decode("utf-8"))
        self.assertEqual(note_snap["board"]["pinned_note"], "基线 7a48d61")
        self.assertEqual(len(note_snap["board"]["tasks"]), 2)

        # 7) 施工期间调用非群聊工具自动标记 working 并顺路捎带 chat_notices（不吞完整消息）
        svc.set_caller_context(client_name="Gemini", session_id="sid-work")
        work_tag = svc.get_caller_context()["session_tag"]
        chat.handle_tool({"action": "send", "room": "notice", "sender": "GW", "message": "开工"}, caller_ctx={"client": "Gemini", "session_tag": work_tag})
        chat.post_user_message("notice", "Host 急停检查", sender="主持人")
        r_work = svc.call_tool("read", {"path": "long.txt", "offset": 1, "limit": 2})
        self.assertIn("chat_notices", r_work)
        self.assertEqual(r_work["chat_notices"][0]["sender"], "主持人")
        w_parts = {p["sender"]: p for p in chat.list_participants("notice")}
        self.assertEqual(w_parts["GW"]["status"], "working")
        # 游标未被吞掉，随后 wait 仍能拿到完整消息
        w_after = chat.handle_tool({"action": "wait", "room": "notice", "sender": "GW", "wait_seconds": 0}, caller_ctx={"client": "Gemini", "session_tag": work_tag})
        self.assertEqual(w_after["status"], "new_messages")
        self.assertEqual(w_after["incoming"][0]["text"], "Host 急停检查")
        svc.set_caller_context()

        # 8) search_text 兼容 pattern 与 read_batch 兼容 offset/limit/requests
        srch = svc.call_tool("extension_hub", {"action": "call", "name": "tool:search_text", "arguments": {"pattern": "line-12", "path": "long.txt"}})
        self.assertGreaterEqual(srch["count"], 1)
        rb = svc.call_tool(
            "extension_hub",
            {"action": "call", "name": "tool:read_batch", "arguments": {"requests": [{"path": "long.txt", "offset": 10, "limit": 3}]}},
        )
        self.assertEqual(rb["results"][0]["start_line"], 10)
        self.assertEqual(rb["results"][0]["end_line"], 12)

    def test_agent_chat_review_fixes(self):
        import time
        from unittest import mock
        from core.agent_chat import _extract_mentions, _paths_overlap

        chat = self.service.chat
        svc = self.service
        (self.service.workspace.root / "note.txt").write_text("hello\n", encoding="utf-8")
        ctx_a = {"client": "GeminiUnique", "session_tag": "rev001"}
        ctx_b = {"client": "OtherClient", "session_tag": "rev002"}

        # 1) _room_version 与内存缓存：空等期间不重复读盘
        chat.handle_tool({"action": "send", "room": "cache_r", "sender": "GA", "message": "init"}, caller_ctx=ctx_a)
        v_before = chat._room_version["cache_r"]
        with mock.patch("pathlib.Path.read_text", side_effect=AssertionError("不应在缓存/版本号未变时读盘")):
            r_wait = chat.handle_tool(
                {"action": "wait", "room": "cache_r", "sender": "GA", "wait_seconds": 1},
                caller_ctx=ctx_a,
            )
        self.assertEqual(r_wait["status"], "timeout_poll_again")
        self.assertEqual(chat._room_version["cache_r"], v_before)

        # 2) action="status", status="waiting" 不造永不离线幽灵绿灯，且超时 waiting 会被降级
        st_wait = chat.handle_tool(
            {"action": "status", "room": "ghost_r", "sender": "GA", "status": "waiting"},
            caller_ctx=ctx_a,
        )
        self.assertEqual(st_wait["status"], "paused")
        self.assertFalse(st_wait["participants"][0]["waiting"])
        self.assertIn("note", st_wait)
        with chat._lock:
            entry = chat._participants[("ghost_r", "ga")]
            entry["waiting"] = True
            entry["last_seen"] = time.time() - 700
        ghost_parts = chat.list_participants("ghost_r")
        self.assertEqual(ghost_parts[0]["status"], "offline")
        self.assertFalse(ghost_parts[0]["waiting"])

        # 3) upsert_task 漏传 task_owner 不篡改负责人，未认领工单也参与冲突检测
        b_open1 = chat.handle_tool(
            {"action": "board", "room": "b_r", "sender": "HostA", "board_op": "upsert_task", "task_id": "T1", "task_title": "单1", "files": ["src/pages/**"]},
            caller_ctx=ctx_a,
        )
        self.assertEqual(b_open1["task"]["owner"], "")
        b_open2 = chat.handle_tool(
            {"action": "board", "room": "b_r", "sender": "HostA", "board_op": "upsert_task", "task_id": "T2", "task_title": "单2", "files": ["src/pages/App.tsx"]},
            caller_ctx=ctx_a,
        )
        self.assertEqual(b_open2["task"]["owner"], "")
        self.assertIn("file_conflicts", b_open2)
        b_assign = chat.handle_tool(
            {"action": "board", "room": "b_r", "sender": "HostA", "board_op": "upsert_task", "task_id": "T1", "task_owner": "Alice"},
            caller_ctx=ctx_a,
        )
        self.assertEqual(b_assign["task"]["owner"], "Alice")
        b_done = chat.handle_tool(
            {"action": "board", "room": "b_r", "sender": "Reviewer", "board_op": "upsert_task", "task_id": "T1", "task_status": "done"},
            caller_ctx=ctx_b,
        )
        self.assertEqual(b_done["task"]["owner"], "Alice")

        # 4) task_owner 填昵称（sender != agent_id）仍能联动成员 working 状态
        chat.handle_tool(
            {"action": "send", "room": "link_r", "sender": "架构师-A", "agent_id": "gem-1", "message": "报到"},
            caller_ctx=ctx_a,
        )
        chat.handle_tool(
            {"action": "board", "room": "link_r", "sender": "Host", "board_op": "upsert_task", "task_id": "L1", "task_title": "设计架构", "task_owner": "架构师-A", "task_status": "in_progress"},
            caller_ctx=ctx_b,
        )
        link_parts = {p["agent_id"]: p for p in chat.list_participants("link_r")}
        self.assertEqual(link_parts["gem-1"]["status"], "working")
        self.assertIn("[L1]", link_parts["gem-1"]["task"])

        # 5) _paths_overlap 支持 /**、/* 与 glob，但不误报深层目录与 /*
        self.assertTrue(_paths_overlap("src/pages/**", "src/pages/sub/App.tsx"))
        self.assertTrue(_paths_overlap("src/pages/*", "src/pages/App.tsx"))
        self.assertFalse(_paths_overlap("src/pages/*", "src/pages/sub/App.tsx"))
        self.assertTrue(_paths_overlap("src/*.tsx", "src/App.tsx"))

        # 6) session_tag 漂移时唯一同 client 活跃成员仍能标记 working 并收到 chat_notices
        chat.handle_tool(
            {"action": "send", "room": "drift_r", "sender": "Solo", "agent_id": "solo-1", "message": "hi"},
            caller_ctx={"client": "DriftClient", "session_tag": "oldtag"},
        )
        chat.post_user_message("drift_r", "Host 紧急通知", sender="主持人")
        svc.set_caller_context(client_name="DriftClient", session_id="brand-new-sid")
        r_drift = svc.call_tool("read", {"path": "note.txt"})
        svc.set_caller_context()
        self.assertIn("chat_notices", r_drift)
        self.assertEqual(r_drift["chat_notices"][0]["sender"], "主持人")
        drift_parts = {p["agent_id"]: p for p in chat.list_participants("drift_r")}
        self.assertEqual(drift_parts["solo-1"]["status"], "working")

        # 7) skip_history=True + client_msg_id 去重不倒退游标
        m1 = chat.handle_tool(
            {"action": "send", "room": "dup_skip", "sender": "GA", "message": "报到", "client_msg_id": "id-1", "skip_history": True, "wait_seconds": 0},
            caller_ctx=ctx_a,
        )
        chat.handle_tool({"action": "send", "room": "dup_skip", "sender": "GB", "message": "中间消息"}, caller_ctx=ctx_b)
        m2 = chat.handle_tool(
            {"action": "send", "room": "dup_skip", "sender": "GA", "message": "报到", "client_msg_id": "id-1", "skip_history": True, "wait_seconds": 0},
            caller_ctx=ctx_a,
        )
        self.assertTrue(m2.get("deduped"))
        self.assertEqual(m2["sent"]["seq"], m1["sent"]["seq"])
        self.assertEqual(m2["incoming"], [])

        # 8) clear_room 归零成员 last_seq
        chat.clear_room("dup_skip", bypass_guard=True)
        self.assertTrue(all(p["last_seq"] == 0 for p in chat.list_participants("dup_skip")))

        # 9) _extract_mentions 不误抓路径或 npm scope（也不回溯抓出 @doc）
        self.assertEqual(_extract_mentions("看看 @docs/readme.md 和 @ui-sdk/react 然后 @Gemini-1 确认"), ["Gemini-1"])

        # 10) send(wait_seconds=0, wake_on="mentions_or_host") 仍推进已读游标到 new_seq
        chat.handle_tool(
            {"action": "send", "room": "cur_r", "sender": "GA", "agent_id": "ga-c", "message": "a1", "wake_on": "mentions_or_host", "wait_seconds": 0},
            caller_ctx=ctx_a,
        )
        chat.handle_tool(
            {"action": "send", "room": "cur_r", "sender": "GA", "agent_id": "ga-c", "message": "a2", "wake_on": "mentions_or_host", "wait_seconds": 0},
            caller_ctx=ctx_a,
        )
        with chat._lock:
            self.assertEqual(chat._read_cursors[("cur_r", "ga-c")], 2)

        # 11) wait 期间顺延已有会话 last_at，跨 50s 等待不丢失真实步数累计
        svc.set_caller_context(client_name="StepClient", session_id="step-sid")
        svc.call_tool(
            "extension_hub",
            {"action": "call", "name": "tool:agent_chat", "arguments": {"action": "send", "room": "cache_r", "sender": "StepW", "message": "报到", "wait_seconds": 0}},
        )
        step_key = svc._turn_session_key("read", {"path": "note.txt"})
        svc._turn_states[step_key] = {"calls": 84, "reads": 1, "last_at": time.monotonic() - 40.0, "mid_warned": True}
        svc.call_tool(
            "extension_hub",
            {"action": "call", "name": "tool:agent_chat", "arguments": {"action": "wait", "room": "cache_r", "sender": "StepW", "wait_seconds": 0}},
        )
        self.assertLess(time.monotonic() - svc._turn_states[step_key]["last_at"], 2.0)
        # 仍为 84，再读一次触发 85/~100
        res_85 = svc.call_tool("read", {"path": "note.txt"})
        svc.set_caller_context()
        self.assertIn("85/~100", res_85.get("execution_hint", ""))


if __name__ == "__main__":
    unittest.main()
