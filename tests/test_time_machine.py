from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.application import GeminiMateService


class TimeMachineTests(unittest.TestCase):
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

    def test_restore_previous_file_contents_and_make_fork_note(self):
        target = self.workspace_path / "draft.txt"
        target.write_text("before\n")
        snapshot = self.service.time_machine.before_write(target)
        target.write_text("after\n")
        restored = self.service.time_machine.restore(snapshot["id"], fork=True)
        self.assertEqual(target.read_text(), "before\n")
        self.assertIn("方案 B 交接单", restored["handoff"])

    def test_new_file_snapshot_restore_removes_file(self):
        target = self.workspace_path / "new.txt"
        snapshot = self.service.time_machine.before_write(target)
        target.write_text("new")
        self.service.time_machine.restore(snapshot["id"])
        self.assertFalse(target.exists())

    def test_diff_shows_text_changes(self):
        target = self.workspace_path / "draft.txt"
        target.write_text("before\n")
        snapshot = self.service.time_machine.before_write(target)
        target.write_text("after\n")
        result = self.service.time_machine.diff(snapshot["id"])
        self.assertIn("-before", result["diff"])
        self.assertIn("+after", result["diff"])

    def test_manual_checkpoint_and_workflow_hints(self):
        (self.workspace_path / "AGENTS.md").write_text("# Rules\nAlways test.\n")
        (self.workspace_path / "app.txt").write_text("v1")
        checkpoint = self.service.time_machine.create_checkpoint(label="v1-save")
        first_read = self.service.call_tool("read", {"path": "app.txt"})
        self.assertIn("Always test", first_read["project_rules"])
        self.assertIsNone(first_read.get("workflow_hint"))
        second_read = self.service.call_tool("read", {"path": "app.txt"})
        self.assertNotIn("project_rules", second_read)
        written = self.service.call_tool("write", {"path": "app.txt", "content": "v2"})
        self.assertIn("tasks/todo.md", written["workflow_hint"])
        self.service.time_machine.restore(checkpoint["id"])
        self.assertEqual((self.workspace_path / "app.txt").read_text(), "v1")

    def test_automatic_prune_preserves_blobs_used_by_manual_checkpoints(self):
        from core.time_machine import MAX_AUTO_SNAPSHOTS

        target = self.workspace_path / "important.txt"
        target.write_text("manual-checkpoint-content", encoding="utf-8")
        checkpoint = self.service.time_machine.create_checkpoint(label="keep-me")
        shared_digest = checkpoint["files"][0]["digest"]

        self.service.time_machine.before_write(target)
        target.write_text("mutated-content", encoding="utf-8")
        for index in range(MAX_AUTO_SNAPSHOTS + 5):
            scratch_file = self.workspace_path / f"auto_{index % 3}.txt"
            scratch_file.write_text(f"step-{index}", encoding="utf-8")
            self.service.time_machine.before_write(scratch_file)

        self.assertTrue((self.service.time_machine.blobs / f"{shared_digest}.z").is_file())
        self.service.time_machine.restore(checkpoint["id"])
        self.assertEqual(target.read_text(encoding="utf-8"), "manual-checkpoint-content")

    def test_restore_oldest_snapshot_at_capacity_remains_undoable(self):
        from core.time_machine import MAX_AUTO_SNAPSHOTS

        target = self.workspace_path / "capacity.txt"
        first_snapshot = None
        for index in range(MAX_AUTO_SNAPSHOTS):
            target.write_text(f"version-{index}", encoding="utf-8")
            snapshot = self.service.time_machine.before_write(target)
            if index == 0:
                first_snapshot = snapshot
        self.assertIsNotNone(first_snapshot)
        current_contents = target.read_text(encoding="utf-8")

        self.service.time_machine.restore(first_snapshot["id"])
        self.assertEqual(target.read_text(encoding="utf-8"), "version-0")
        entries = self.service.time_machine._entries()
        self.assertEqual(len([item for item in entries if item.get("kind") == "automatic"]), MAX_AUTO_SNAPSHOTS)
        undo_snapshot = entries[-1]
        self.assertEqual(undo_snapshot["path"], str(target.resolve()))
        self.service.time_machine.restore(undo_snapshot["id"])
        self.assertEqual(target.read_text(encoding="utf-8"), current_contents)

    def test_invalid_snapshot_does_not_evict_automatic_history(self):
        from core.time_machine import MAX_AUTO_SNAPSHOTS

        target = self.workspace_path / "invalid.txt"
        target.write_text("original", encoding="utf-8")
        invalid_snapshot = self.service.time_machine.before_write(target)
        for index in range(MAX_AUTO_SNAPSHOTS - 1):
            other = self.workspace_path / f"filler-{index}.txt"
            other.write_text(f"filler-{index}", encoding="utf-8")
            self.service.time_machine.before_write(other)
        blob = self.service.time_machine.blobs / f"{invalid_snapshot['digest']}.z"
        blob.unlink()
        target.write_text("current", encoding="utf-8")
        before_ids = [item["id"] for item in self.service.time_machine._entries()]

        with self.assertRaises(FileNotFoundError):
            self.service.time_machine.restore(invalid_snapshot["id"])

        self.assertEqual(target.read_text(encoding="utf-8"), "current")
        self.assertEqual([item["id"] for item in self.service.time_machine._entries()], before_ids)
        self.assertEqual(len(before_ids), MAX_AUTO_SNAPSHOTS)

    def test_workflow_guide_prefers_status_md_when_configured(self):
        (self.workspace_path / "AGENTS.md").write_text("# 规则\n收工同步更新 `tasks/STATUS.md`。\n", encoding="utf-8")
        hint = self.service.workflow.after_change()
        self.assertIsNotNone(hint)
        self.assertIn("tasks/STATUS.md", hint)
        self.assertNotIn("tasks/summary.md", hint)

        # 清空状态并移除 AGENTS.md，未约定 STATUS.md 时保持兼容 summary.md
        (self.workspace_path / "AGENTS.md").unlink()
        self.service.workflow._first_change_seen.clear()
        compat_hint = self.service.workflow.after_change()
        self.assertIsNotNone(compat_hint)
        self.assertIn("tasks/summary.md", compat_hint)


if __name__ == "__main__":
    unittest.main()
