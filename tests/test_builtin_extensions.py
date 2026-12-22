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
        self.assertEqual(len(all_specs), 15)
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
        self.assertEqual(len(ext_data["builtins"]), 15)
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


if __name__ == "__main__":
    unittest.main()
