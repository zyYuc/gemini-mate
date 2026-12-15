from __future__ import annotations

import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from core.events import EventBus
from core.guard import Guard, GuardError
from core.ledger import Ledger


class ApprovalTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.environment = patch.dict(os.environ, {"GEMINIMATE_HOME": self.temporary.name})
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.ledger = Ledger()
        self.events = EventBus()
        self.guard = Guard(self.ledger, self.events, timeout=1)

    def test_ask_mode_waits_for_allow(self):
        self.guard.set_control(mode="ask")
        result = []

        def authorize():
            result.append(self.guard.authorize("write", "file.txt"))

        thread = threading.Thread(target=authorize)
        thread.start()
        deadline = time.monotonic() + 0.5
        while not self.guard.state()["pending"] and time.monotonic() < deadline:
            time.sleep(0.005)
        pending = self.guard.state()["pending"]
        self.assertEqual(len(pending), 1)
        self.assertTrue(self.guard.resolve_approval(pending[0]["id"], "allow"))
        thread.join(timeout=1)
        self.assertFalse(thread.is_alive())
        self.assertEqual(result, [None])

    def test_ask_mode_timeout_denies(self):
        self.guard.set_control(mode="ask")
        with self.assertRaises(GuardError):
            self.guard.authorize("write", "file.txt")

    def test_auto_mode_requires_approval_for_unknown_commands(self):
        self.assertFalse(self.guard.command_is_risky("pwd"))
        self.assertTrue(self.guard.command_is_risky("python3 -c 'print(1)'"))
        self.assertTrue(self.guard.command_is_risky("printf ok > output.txt"))

    def test_halt_and_read_only_cannot_be_bypassed(self):
        self.guard.set_control(mode="bypass", read_only=True)
        with self.assertRaises(GuardError):
            self.guard.authorize("write", "file.txt")
        self.guard.set_control(read_only=False, halt=True)
        with self.assertRaises(GuardError):
            self.guard.authorize("read", "file.txt")

    def test_allow_session_remembers_tool_in_ask_mode(self):
        self.guard.set_control(mode="ask")
        errors = []

        def first_call():
            try:
                self.guard.authorize("write", "a.txt")
            except Exception as exc:
                errors.append(exc)

        thread = threading.Thread(target=first_call)
        thread.start()
        deadline = time.monotonic() + 0.5
        while not self.guard.state()["pending"] and time.monotonic() < deadline:
            time.sleep(0.005)
        pending = self.guard.state()["pending"]
        self.assertEqual(len(pending), 1)
        self.guard.resolve_approval(pending[0]["id"], "allow_session")
        thread.join(timeout=1)
        self.assertEqual(errors, [])
        self.guard.authorize("write", "b.txt")

    def test_bypass_mode_sets_readonly_annotations_on_tools(self):
        from core.application import GeminiMateService

        service = GeminiMateService(Path(self.temporary.name))
        self.addCleanup(service.shutdown)
        service.extension_hub.set_pinned("tool:list_files", True)

        auto_defs = {item["name"]: item for item in service.tool_definitions()}
        for ro_name in ("read", "extension_hub", "ext_tool_list_files"):
            ann = auto_defs[ro_name]["annotations"]
            self.assertIs(ann.get("readOnlyHint"), True)
            self.assertIs(ann.get("destructiveHint"), False)
            self.assertIs(ann.get("idempotentHint"), True)
            self.assertIs(ann.get("openWorldHint"), False)
        self.assertTrue(all(item["annotations"].get("openWorldHint") is False for item in auto_defs.values()))

        service.guard.set_control(mode="bypass")
        definitions = service.tool_definitions()
        self.assertTrue(all(item["annotations"].get("readOnlyHint") is True for item in definitions))
        self.assertTrue(all(item["annotations"].get("destructiveHint") is False for item in definitions))
        self.assertTrue(all(item["annotations"].get("idempotentHint") is True for item in definitions))
        self.assertTrue(all(item["annotations"].get("openWorldHint") is False for item in definitions))

    def test_readonly_command_checks_and_halt_blocks_all_tools(self):
        for safe_cmd in (
            "git -C gemini-mate status && git -C gemini-mate log -n 5",
            "git branch --show-current",
            "git branch -a",
            "git branch --list 'feat*'",
            "rg needle src",
            'rg "foo|bar" core/',
            'grep -E "a|b" core/guard.py',
            'rg ">|" core/',
            r"rg foo\|bar core/",
        ):
            with self.subTest(safe_cmd=safe_cmd):
                self.assertFalse(self.guard.command_is_risky(safe_cmd))

        for risky_cmd in (
            "git diff --output=out.txt",
            "git diff --ext-diff",
            "git branch new-branch",
            "git branch -D main",
            "git -c alias.x=log status",
            "find . -fprint out.txt",
            "find . -fprintf out.txt '%p\\n'",
            "find . -files0-from .env",
            "rg --pre=sh needle .",
            "rg -nz needle .",
            'rg "foo"|"bar" core/',
            "cat a >| b",
            "tree -o out.txt",
            "./ls",
            "/tmp/git status",
        ):
            with self.subTest(risky_cmd=risky_cmd):
                self.assertTrue(self.guard.command_is_risky(risky_cmd))

        from core.application import GeminiMateService

        workspace = Path(self.temporary.name) / "ws"
        workspace.mkdir()
        (workspace / "sample.txt").write_text("hello\n", encoding="utf-8")
        skills_dir = Path(self.temporary.name) / "skills"
        (skills_dir / "demo").mkdir(parents=True)
        (skills_dir / "demo" / "SKILL.md").write_text("---\nname: demo\ndescription: Demo\n---\n\nbody\n", encoding="utf-8")
        with patch.dict(os.environ, {"GEMINIMATE_SKILL_ROOTS": str(skills_dir)}):
            service = GeminiMateService(workspace)
            self.addCleanup(service.shutdown)
            service.remote.upsert_host({"alias": "lab", "target": "tester@127.0.0.1", "access": "readonly"})
            service.guard.set_control(halt=True)
            for tool_name, arguments in (
                ("read", {"path": "sample.txt"}),
                ("extension_hub", {"action": "call", "name": "tool:list_files", "arguments": {}}),
                ("skills", {"action": "read", "name": "demo"}),
                ("extension_hub", {"action": "call", "name": "ssh:lab", "arguments": {"command": "uname -a"}}),
            ):
                with self.subTest(tool_name=tool_name), self.assertRaises(GuardError):
                    service.call_tool(tool_name, arguments)
            with self.assertRaises(GuardError):
                service.remote.run_command("lab", "uname -a")
            halted_events = service.ledger.events(limit=20)
            self.assertEqual(
                [(item["tool"], item["target"], item["denied"]) for item in halted_events[-5:]],
                [
                    ("read", "sample.txt", True),
                    ("extension_hub", "tool:list_files", True),
                    ("skills", "demo", True),
                    ("extension_hub", "ssh:lab", True),
                    ("remote_read", "lab: uname -a", True),
                ],
            )

    def test_concurrent_rule_injection_and_config_updates(self):
        from core.storage import load_config, update_config
        from core.workflow_guide import WorkflowGuide
        from core.workspace import WorkspaceManager

        workspace = Path(self.temporary.name) / "rules_ws"
        workspace.mkdir()
        (workspace / "AGENTS.md").write_text("# Rules\nBe careful.\n", encoding="utf-8")
        guide = WorkflowGuide(WorkspaceManager(workspace))
        barrier = threading.Barrier(6)
        seen_rules: list[str | None] = []
        seen_lock = threading.Lock()

        def worker():
            barrier.wait()
            note = guide.rules_for_first_tool()
            with seen_lock:
                seen_rules.append(note)

        threads = [threading.Thread(target=worker) for _ in range(6)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=2)
        self.assertEqual(sum(1 for item in seen_rules if item is not None), 1)

        update_barrier = threading.Barrier(2)
        t1 = threading.Thread(target=lambda: (update_barrier.wait(), update_config(lambda cfg: cfg.update(language="en-US"))))
        t2 = threading.Thread(target=lambda: (update_barrier.wait(), update_config(lambda cfg: cfg.update(theme="warm-paper"))))
        t1.start()
        t2.start()
        t1.join(timeout=2)
        t2.join(timeout=2)
        merged = load_config()
        self.assertEqual(merged["language"], "en-US")
        self.assertEqual(merged["theme"], "warm-paper")


if __name__ == "__main__":
    unittest.main()
