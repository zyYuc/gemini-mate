from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from ui.dashboard import render_dashboard
from ui.i18n import TRANSLATIONS
from ui.themes import THEMES


class UiContractTests(unittest.TestCase):
    def test_i18n_keys_match_across_languages(self):
        zh_keys = set(TRANSLATIONS["zh-CN"].keys())
        en_keys = set(TRANSLATIONS["en-US"].keys())
        self.assertEqual(zh_keys, en_keys)
        self.assertGreaterEqual(len(zh_keys), 70)
        for lang, mapping in TRANSLATIONS.items():
            for key, value in mapping.items():
                self.assertTrue(value.strip(), f"{lang}.{key} 不能为空")

    def test_four_themes_have_required_tokens(self):
        self.assertEqual(set(THEMES.keys()), {"cupertino-light", "warm-paper", "nordic-mist", "native-dark", "liquid-glass"})
        required = {"bg-canvas", "bg-card", "ink-primary", "ink-muted", "accent", "border"}
        for theme_id, tokens in THEMES.items():
            self.assertTrue(required.issubset(tokens.keys()), f"主题 {theme_id} 缺少关键颜色变量")

    def test_dashboard_is_offline_nonblocking_and_covers_all_12_modules(self):
        html_doc = render_dashboard("zh-CN", "cupertino-light")
        self.assertNotIn("http://", html_doc)
        self.assertNotIn("https://", html_doc)
        self.assertNotIn("transition:all", html_doc.replace(" ", ""))
        self.assertIn("backdrop-filter:blur(", html_doc)
        self.assertIn("gm-switch", html_doc)
        self.assertIn("window.__gmPickedPath", html_doc)
        self.assertIn("tools_builtin", html_doc)
        self.assertIn("btnFoldBuiltins", html_doc)
        self.assertIn("cat_media_docs", html_doc)
        for token in (
            "skillSearchInp", "skillAgentSel", "skillGroupSeg", "segCatalogMode",
            "mcpSearchInp", "mcpSortSeg", "btnOpenAddMcp", "openAddMcpModal",
            "openMcpModal", "openExternalUrl", ".icon-box svg", "globe:", "edit:", "file:",
            "openAddSkillModal", "openSshModal", "modalHelpBtn", ".host-grid",
            ".lamp-dot.online", ".lamp-dot.offline", "btnSkillsHelp", "btnMcpsHelp",
            "btn-hero", "is-disabled", "tunnelTutorialCard", "latency-pill",
            "localAccessCard", "publicAccessCard", "btnCopyLocalUrl", "btnCopyPubUrl", "btnCheckPub",
            "chkSandbox", "chkNetwork", "chkRestrictWs", "chkHideSec",
            "qSandbox", "qNetwork", "PERM_PRESETS", "permissions_preview", "remote_direct_tip",
            "sidebarVersion", "btnRepoGithub", "sidebar-footer",
            "subagentCard", "chkSubagentEnabled", "chkSubagentWrite", "btnSaveSubagent",
            "chatStreamBox", "chatMsgInput", "btnCopyChatPrompt", "chat-avatar", "chat-bubble",
            "logRetentionCard", "chkLogRetEnabled", "selLogRetMode", "btnLogRetPreview", "btnLogRetRun",
        ):
            self.assertIn(token, html_doc)
        self.assertNotIn("oauth_srv_active", html_doc)
        self.assertNotIn('"active"', html_doc)
        for forbidden in ("window.alert(", "window.confirm(", "window.prompt("):
            self.assertNotIn(forbidden, html_doc)
        self.assertNotRegex(html_doc, r"(?<![.\w])(alert|confirm|prompt)\(")

        for module_id in (
            "activity", "chat", "ledger", "timemachine", "workspaces", "rules",
            "tunnel", "permissions", "tools", "skills", "mcps", "remote", "preferences",
        ):
            self.assertIn(f'"{module_id}"', html_doc)

        for endpoint in (
            "/api/state", "/api/events", "/api/events/stream", "/api/approvals/",
            "/api/control/mode", "/api/control/steer", "/api/snapshots",
            "/api/snapshots/diff", "/api/snapshots/restore", "/api/ledger",
            "/api/report", "/api/workspaces", "/api/agent-rules", "/api/tunnel",
            "/api/tunnel/snippet", "/api/tools", "/api/extensions", "/api/skills",
            "/api/mcps", "/api/remote", "/api/subagent", "/api/chat", "/api/preferences", "/api/logs/retention", "/api/diagnostics",
        ):
            self.assertIn(endpoint, html_doc)

        script_match = re.search(r"<script>(.*)</script>", html_doc, re.S)
        self.assertIsNotNone(script_match)
        node_bin = shutil.which("node")
        if node_bin:
            with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8") as handle:
                handle.write(script_match.group(1))
                handle.flush()
                check = subprocess.run([node_bin, "--check", handle.name], capture_output=True, text=True, check=False)
                self.assertEqual(check.returncode, 0, check.stderr)


if __name__ == "__main__":
    unittest.main()
