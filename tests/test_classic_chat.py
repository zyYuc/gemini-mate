from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from ui.dashboard import render_dashboard
from ui.i18n import TRANSLATIONS


ROOT = Path(__file__).resolve().parents[1]


class ClassicChatBoardTests(unittest.TestCase):
    def test_web_worker_stops_between_assignments(self) -> None:
        source = (ROOT / "ui" / "dashboard.py").read_text(encoding="utf-8")
        prompt = source[source.index("function buildChatInvitePrompt"):source.index("function buildChatResumePrompt")]
        for token in ('wait_seconds=0', 'board_op="inbox"', 'board_op="claim"', 'board_op="submit"', 'review_note'):
            self.assertEqual(prompt.count(token), 2, token)
        self.assertNotIn('action="wait"', prompt)
        self.assertIn("结束本轮", prompt)
        self.assertIn("Do not poll", prompt)

    def test_classic_board_and_workflow_copy_are_present_and_bilingual(self) -> None:
        source = (ROOT / "ui" / "dashboard.py").read_text(encoding="utf-8")
        for token in (
            "function buildChatBoardHtml(data)",
            "board_op:\"assign\"",
            "expected_version:0",
            "board_op:reject",
            "expected_version:Number(task.version || 1)",
            "buildChatResumePrompt",
            "currentChatContext",
            "agent_id",
            "board_op=\"inbox\"",
            "board_op=\"submit\"",
            "esc(task.acceptance)",
            "esc(task.deliverable",
        ):
            with self.subTest(token=token):
                self.assertIn(token, source)

        keys = (
            "chat_board", "chat_task_assign", "chat_task_acceptance", "chat_task_owner",
            "chat_task_reviewer", "chat_task_accept", "chat_task_reject", "chat_task_resume",
        )
        for language in ("zh-CN", "en-US"):
            for key in keys:
                with self.subTest(language=language, key=key):
                    self.assertTrue(TRANSLATIONS[language].get(key))

    def test_rendered_classic_dashboard_javascript_syntax(self) -> None:
        node = shutil.which("node")
        if not node:
            self.fail("验收需要 Node.js 运行 node --check；当前环境未找到 node。")
        html = render_dashboard(language="zh-CN")
        scripts = re.findall(r"<script>(.*?)</script>", html, flags=re.DOTALL)
        self.assertEqual(len(scripts), 1)
        with tempfile.TemporaryDirectory(prefix="geminimate-classic-chat-") as temp_dir:
            script_path = Path(temp_dir) / "dashboard.js"
            script_path.write_text(scripts[0], encoding="utf-8")
            result = subprocess.run(
                [node, "--check", str(script_path)],
                cwd=ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)

    def test_board_render_escapes_server_supplied_text(self) -> None:
        node = shutil.which("node")
        if not node:
            self.fail("验收需要 Node.js 运行隔离渲染用例；当前环境未找到 node。")
        source = (ROOT / "ui" / "dashboard.py").read_text(encoding="utf-8")
        start = source.index("function chatTaskStatus(status){")
        end = source.index("\nfunction updateChatBoard(data){", start)
        functions = source[start:end]
        harness = r'''const STATE = {chatBoardExpanded:false, chatBoardCollapsed:false};
const t = (key) => ({chat_task_open:"Open",chat_task_owner:"Owner",chat_task_reviewer:"Reviewer",chat_task_acceptance:"Acceptance",chat_task_review_note:"Review",chat_task_public:"Open claim",chat_board:"Board",chat_board_toggle:"Toggle",chat_board_hint:"Hint",chat_task_assign:"Assign",chat_board_empty:"Empty",chat_task_delivery:"Delivery",chat_task_resume:"Resume"}[key] || key);
const esc = (value) => String(value == null ? "" : value).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;").replace(/'/g,"&#39;");
'''
        harness += functions + r'''
const html = buildChatBoardHtml({board:{pinned_note:"<svg onload=alert(1)>",tasks:[{id:"A",title:"<img src=x onerror=alert(2)>",status:"open",version:1,acceptance:"<script>bad()</script>"} ]}});
if (html.includes("<img src=x") || html.includes("<script>bad()") || html.includes("<svg onload")) process.exit(1);
if (!html.includes("&lt;img") || !html.includes("&lt;script&gt;")) process.exit(2);
'''
        result = subprocess.run([node, "-e", harness], cwd=ROOT, capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout or f"node exited {result.returncode}")


if __name__ == "__main__":
    unittest.main()
