from __future__ import annotations

import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from core.agent_chat import AgentChatManager
from core.events import EventBus
from core.guard import Guard
from core.ledger import Ledger
from core.storage import data_root


class ChatWorkflowTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="geminimate-chat-wf-")
        self._env = mock.patch.dict(os.environ, {"GEMINIMATE_HOME": self._tmp.name})
        self._env.start()
        self.chat = self._new_manager()

    def tearDown(self) -> None:
        self._env.stop()
        self._tmp.cleanup()

    @staticmethod
    def _new_manager() -> AgentChatManager:
        ledger = Ledger()
        events = EventBus()
        guard = Guard(ledger, events)
        return AgentChatManager(guard, ledger, events)

    def test_full_lifecycle_assign_claim_submit_reject_accept(self) -> None:
        r = "wf"
        assigned = self.chat.handle_tool({
            "action": "board",
            "room": r,
            "sender": "PM",
            "agent_id": "pm",
            "board_op": "assign",
            "task_id": "T1",
            "task_title": "实现工单状态机",
            "task_owner": "Alice",
            "reviewer": "PM",
            "acceptance": "通过全部单测并支持持久化",
            "files": ["core/agent_chat.py"],
            "announce": True,
        })
        self.assertTrue(assigned["ok"])
        self.assertTrue(assigned["assigned"])
        self.assertEqual(assigned["task"]["status"], "open")
        self.assertEqual(assigned["task"]["version"], 1)
        self.assertEqual(assigned["task"]["acceptance"], "通过全部单测并支持持久化")
        self.assertTrue(assigned["assignee_offline"])
        self.assertTrue(assigned["wake_needed"])
        self.assertEqual(assigned["wake_dedupe_key"], "wf+T1+1+alice")
        self.assertIn("announced_msg", assigned)
        self.assertIn("Alice", assigned["announced_msg"]["mentions"])

        premature = self.chat.handle_tool({
            "action": "board", "room": r, "sender": "Alice", "agent_id": "alice",
            "board_op": "submit", "task_id": "T1", "deliverable": "尚未认领",
        })
        self.assertFalse(premature["ok"])
        self.assertEqual(premature["reason"], "not_in_progress")
        claimed = self.chat.handle_tool({
            "action": "board",
            "room": r,
            "sender": "Alice",
            "agent_id": "alice",
            "board_op": "claim",
            "task_id": "T1",
            "expected_version": 1,
        })
        self.assertTrue(claimed["ok"])
        self.assertTrue(claimed["claimed"])
        self.assertEqual(claimed["task"]["status"], "in_progress")
        self.assertEqual(claimed["task"]["version"], 2)
        self.assertEqual(claimed["task"]["owner_agent_id"], "alice")
        seq_before_duplicate = self.chat.console_snapshot(r)["last_seq"]
        duplicate_claim = self.chat.handle_tool({
            "action": "board", "room": r, "sender": "Alice", "agent_id": "alice",
            "board_op": "claim", "task_id": "T1",
        })
        self.assertFalse(duplicate_claim["ok"])
        self.assertEqual(duplicate_claim["reason"], "already_claimed_by_you")
        self.assertEqual(self.chat.console_snapshot(r)["last_seq"], seq_before_duplicate)
        impostor = self.chat.handle_tool({
            "action": "board", "room": r, "sender": "Alice", "agent_id": "alice-other",
            "board_op": "submit", "task_id": "T1", "deliverable": "冒用同名",
        })
        self.assertFalse(impostor["ok"])
        self.assertEqual(impostor["reason"], "not_owner")

        # 非负责人提交被拒绝
        bad_submit = self.chat.handle_tool({
            "action": "board",
            "room": r,
            "sender": "Bob",
            "agent_id": "bob",
            "board_op": "submit",
            "task_id": "T1",
            "deliverable": "越权提交",
        })
        self.assertFalse(bad_submit["ok"])
        self.assertTrue(bad_submit["conflict"])
        self.assertEqual(bad_submit["reason"], "not_owner")

        submitted = self.chat.handle_tool({
            "action": "board",
            "room": r,
            "sender": "Alice",
            "agent_id": "alice",
            "board_op": "submit",
            "task_id": "T1",
            "deliverable": "已完成初版实现",
            "artifacts": ["core/agent_chat.py", "tests/test_chat_workflow.py"],
        })
        self.assertTrue(submitted["ok"])
        self.assertEqual(submitted["task"]["status"], "review")
        self.assertEqual(submitted["task"]["version"], 3)
        self.assertEqual(len(submitted["task"]["artifacts"]), 2)

        seq_before_reject = self.chat.console_snapshot(r)["last_seq"]
        no_reason = self.chat.handle_tool({
            "action": "board", "room": r, "sender": "PM", "agent_id": "pm",
            "board_op": "reject", "task_id": "T1",
        })
        self.assertFalse(no_reason["ok"])
        self.assertEqual(no_reason["reason"], "review_note_required")
        self.assertEqual(no_reason["task"]["version"], 3)
        self.assertEqual(self.chat.console_snapshot(r)["last_seq"], seq_before_reject)

        rejected = self.chat.handle_tool({
            "action": "board",
            "room": r,
            "sender": "PM",
            "agent_id": "pm",
            "board_op": "reject",
            "task_id": "T1",
            "review_note": "补充竞争认领用例",
        })
        self.assertTrue(rejected["ok"])
        self.assertTrue(rejected["rejected"])
        self.assertEqual(rejected["task"]["status"], "in_progress")
        self.assertEqual(rejected["task"]["reject_count"], 1)
        self.assertEqual(rejected["task"]["version"], 4)
        self.assertTrue(rejected["wake_needed"])
        self.assertEqual(rejected["wake_dedupe_key"], "wf+T1+4+alice")
        boss_inbox_after_reject = self.chat.handle_tool({"action": "board", "room": r, "sender": "PM", "agent_id": "pm", "board_op": "inbox"})
        self.assertEqual([task["id"] for task in boss_inbox_after_reject["pending_wake"]], ["T1"])

        self.assertEqual(rejected["task"]["artifacts"], ["core/agent_chat.py", "tests/test_chat_workflow.py"])
        resubmitted = self.chat.handle_tool({
            "action": "board", "room": r, "sender": "Alice", "agent_id": "alice",
            "board_op": "submit", "task_id": "T1", "deliverable": "已补充竞争认领用例",
        })
        self.assertTrue(resubmitted["ok"])
        self.assertEqual(resubmitted["task"]["status"], "review")
        self.assertEqual(resubmitted["task"]["artifacts"], [])

        # 自验与非指定人验收都必须失败，版本和状态保持不变。
        self_accept = self.chat.handle_tool({
            "action": "board", "room": r, "sender": "Alice", "agent_id": "alice",
            "board_op": "accept", "task_id": "T1", "expected_version": 5,
        })
        self.assertFalse(self_accept["ok"])
        self.assertEqual(self_accept["reason"], "not_reviewer")
        outsider = self.chat.handle_tool({
            "action": "board", "room": r, "sender": "Bob", "agent_id": "bob",
            "board_op": "accept", "task_id": "T1",
        })
        self.assertFalse(outsider["ok"])
        self.assertEqual(outsider["reason"], "not_reviewer")
        accepted = self.chat.handle_tool({
            "action": "board", "room": r, "sender": "PM", "agent_id": "pm",
            "board_op": "accept", "task_id": "T1", "expected_version": 5,
        })
        self.assertTrue(accepted["ok"])
        self.assertEqual(accepted["task"]["status"], "done")
        self.assertEqual(accepted["task"]["version"], 6)
        ops = [h["op"] for h in accepted["task"]["history"]]
        self.assertEqual(ops, ["assign", "claim", "submit", "reject", "submit", "accept"])

        # 无遗留 .tmp 文件
        chat_dir = data_root() / "chat"
        self.assertEqual(list(chat_dir.glob("*.tmp")), [])

    def test_concurrent_claim_only_one_wins(self) -> None:
        r = "race"
        self.chat.handle_tool({
            "action": "board",
            "room": r,
            "sender": "PM",
            "board_op": "assign",
            "task_id": "R1",
            "task_title": "抢单测试",
        })
        barrier = threading.Barrier(6)
        results: list[dict] = []
        lock = threading.Lock()

        def worker(idx: int) -> None:
            barrier.wait()
            res = self.chat.handle_tool({
                "action": "board",
                "room": r,
                "sender": f"Worker-{idx}",
                "agent_id": f"worker-{idx}",
                "board_op": "claim",
                "task_id": "R1",
                "expected_version": 1,
            })
            with lock:
                results.append(res)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        winners = [x for x in results if x.get("ok")]
        losers = [x for x in results if not x.get("ok")]
        self.assertEqual(len(winners), 1)
        self.assertEqual(len(losers), 5)
        for loser in losers:
            self.assertTrue(loser.get("conflict"))
            self.assertIn(loser.get("reason"), {"already_claimed", "version_mismatch"})

        board = self.chat.handle_tool({"action": "board", "room": r, "board_op": "get"})["board"]
        task = board["tasks"][0]
        self.assertEqual(task["status"], "in_progress")
        self.assertEqual(task["owner"], winners[0]["task"]["owner"])
        self.assertEqual(task["version"], 2)

    def test_dependency_blocking_and_inbox(self) -> None:
        r = "dep"
        self.chat.handle_tool({
            "action": "board",
            "room": r,
            "sender": "PM",
            "board_op": "assign",
            "task_id": "D1",
            "task_title": "前置设计",
            "task_owner": "Alice",
        })
        self.chat.handle_tool({
            "action": "board",
            "room": r,
            "sender": "PM",
            "board_op": "assign",
            "task_id": "D2",
            "task_title": "后端实现",
            "task_owner": "Bob",
            "blocked_by": ["D1"],
        })
        self.chat.handle_tool({
            "action": "board",
            "room": r,
            "sender": "PM",
            "board_op": "assign",
            "task_id": "D3",
            "task_title": "公共自由认领单",
        })

        boss = {"action": "board", "room": r, "sender": "PM", "board_op": "inbox"}
        self.assertEqual([t["id"] for t in self.chat.handle_tool(boss)["pending_wake"]], ["D1"])
        blocked_claim = self.chat.handle_tool({
            "action": "board",
            "room": r,
            "sender": "Bob",
            "agent_id": "bob",
            "board_op": "claim",
            "task_id": "D2",
            "blocked_by": [],
        })
        self.assertFalse(blocked_claim["ok"])
        self.assertEqual(blocked_claim["reason"], "blocked_by_deps")
        self.assertEqual(blocked_claim["unfinished_deps"], ["D1"])

        bob_inbox = self.chat.handle_tool({
            "action": "board",
            "room": r,
            "sender": "Bob",
            "agent_id": "bob",
            "board_op": "inbox",
        })
        self.assertEqual([t["id"] for t in bob_inbox["assigned_to_me"]], ["D2"])
        self.assertEqual([t["id"] for t in bob_inbox["blocked_on_deps"]], ["D2"])
        self.assertEqual([t["id"] for t in bob_inbox["claimable"]], ["D3"])

        # D1 经认领、提交、验收后，D2 才可认领。
        self.chat.handle_tool({"action": "board", "room": r, "sender": "Alice", "agent_id": "alice", "board_op": "claim", "task_id": "D1"})
        self.chat.handle_tool({"action": "board", "room": r, "sender": "Alice", "agent_id": "alice", "board_op": "submit", "task_id": "D1", "deliverable": "完成设计"})
        self.chat.handle_tool({"action": "board", "room": r, "sender": "PM", "agent_id": "pm", "board_op": "accept", "task_id": "D1"})
        self.assertEqual([t["id"] for t in self.chat.handle_tool(boss)["pending_wake"]], ["D2"])
        ok_claim = self.chat.handle_tool({
            "action": "board",
            "room": r,
            "sender": "Bob",
            "agent_id": "bob",
            "board_op": "claim",
            "task_id": "D2",
        })
        self.assertTrue(ok_claim["ok"])
        self.assertEqual(ok_claim["task"]["status"], "in_progress")

    def test_restart_persistence_cursors_and_idempotency(self) -> None:
        r = "persist"
        self.chat.handle_tool({
            "action": "send",
            "room": r,
            "sender": "Alice",
            "agent_id": "alice",
            "message": "第一条消息",
            "client_msg_id": "cid-001",
            "wait_seconds": 0,
        })
        self.chat.handle_tool({
            "action": "send",
            "room": r,
            "sender": "Bob",
            "agent_id": "bob",
            "message": "第二条消息",
            "wait_seconds": 0,
        })
        # Alice 已读到 seq=2
        self.chat.handle_tool({
            "action": "read",
            "room": r,
            "sender": "Alice",
            "agent_id": "alice",
        })
        # 离线期间 Bob 又发了 seq=3
        self.chat.handle_tool({
            "action": "send",
            "room": r,
            "sender": "Bob",
            "agent_id": "bob",
            "message": "离线期间的急件",
            "wait_seconds": 0,
        })
        self.chat.handle_tool({
            "action": "board", "room": r, "sender": "PM", "agent_id": "pm",
            "board_op": "assign", "task_id": "P1", "task_title": "重启后仍需保留",
            "task_owner": "Alice", "reviewer": "PM", "announce": False,
        })
        self.chat.handle_tool({"action": "board", "room": r, "sender": "Alice", "agent_id": "alice", "board_op": "claim", "task_id": "P1", "announce": False})
        self.chat.handle_tool({"action": "board", "room": r, "sender": "Alice", "agent_id": "alice", "board_op": "submit", "task_id": "P1", "deliverable": "重启后可验收", "announce": False})

        # 模拟重启：新建全新 AgentChatManager（内存状态全空）
        restarted = self._new_manager()

        # 1. 重启后幂等去重不发重复消息
        dup = restarted.handle_tool({
            "action": "send",
            "room": r,
            "sender": "Alice",
            "agent_id": "alice",
            "message": "第一条消息重试",
            "client_msg_id": "cid-001",
            "wait_seconds": 0,
        })
        self.assertTrue(dup["deduped"])
        self.assertEqual(dup["sent"]["seq"], 1)

        # 2. 重启后游标恢复，Alice inbox unread_count 恰好为 1（只有 seq=3）
        inbox = restarted.handle_tool({
            "action": "board",
            "room": r,
            "sender": "Alice",
            "agent_id": "alice",
            "board_op": "inbox",
        })
        self.assertEqual(inbox["unread_count"], 1)
        self.assertEqual(inbox["last_read_seq"], 2)
        self.assertEqual([t["id"] for t in inbox["assigned_to_me"]], ["P1"])
        # 3. 重启后 wait 立即只返回离线期间漏掉的 seq=3
        w = restarted.handle_tool({
            "action": "wait",
            "room": r,
            "sender": "Alice",
            "agent_id": "alice",
            "wait_seconds": 1,
        })
        self.assertEqual(w["status"], "new_messages")
        self.assertEqual([m["seq"] for m in w["incoming"]], [3])

        stale_submit = restarted.handle_tool({"action": "board", "room": r, "sender": "Alice", "agent_id": "alice", "board_op": "submit", "task_id": "P1", "expected_version": 2, "deliverable": "旧版本重试"})
        self.assertFalse(stale_submit["ok"])
        self.assertEqual(stale_submit["reason"], "version_mismatch")
        persisted = restarted.handle_tool({"action": "board", "room": r, "sender": "PM", "agent_id": "pm", "board_op": "accept", "task_id": "P1", "expected_version": 3})
        self.assertTrue(persisted["ok"])
        self.assertEqual(persisted["task"]["status"], "done")

    def test_reassign_and_upsert_cannot_reuse_or_bypass_flow(self) -> None:
        r = "reassign"
        self.chat.handle_tool({"action": "board", "room": r, "sender": "PM", "agent_id": "pm", "board_op": "assign", "task_id": "A1", "task_owner": "Alice", "reviewer": "PM"})
        forced_theft = self.chat.handle_tool({"action": "board", "room": r, "sender": "Bob", "agent_id": "bob", "board_op": "claim", "task_id": "A1", "force": True})
        self.assertFalse(forced_theft["ok"])
        self.assertEqual(forced_theft["reason"], "assigned_to_other")
        self.chat.handle_tool({"action": "board", "room": r, "sender": "Alice", "agent_id": "alice", "board_op": "claim", "task_id": "A1"})
        self.chat.handle_tool({"action": "board", "room": r, "sender": "Alice", "agent_id": "alice", "board_op": "submit", "task_id": "A1", "deliverable": "old", "artifacts": ["old.zip"]})
        blocked = self.chat.handle_tool({"action": "board", "room": r, "sender": "PM", "agent_id": "pm", "board_op": "upsert_task", "task_id": "A1", "task_status": "done"})
        self.assertFalse(blocked["ok"])
        self.assertEqual(blocked["reason"], "workflow_transition_required")
        reassigned = self.chat.handle_tool({"action": "board", "room": r, "sender": "PM", "agent_id": "pm", "board_op": "assign", "task_id": "A1", "task_owner": "Bob", "reviewer": "PM"})
        self.assertEqual(reassigned["task"]["status"], "open")
        self.assertEqual(reassigned["task"]["deliverable"], "")
        self.assertEqual(reassigned["task"]["artifacts"], [])

    def test_three_person_pm_assigns_cathy_as_reviewer(self) -> None:
        r = "three"
        assigned = self.chat.handle_tool({"action": "board", "room": r, "sender": "PM", "agent_id": "pm", "board_op": "assign", "task_id": "C1", "task_owner": "Alice", "reviewer": "Cathy", "announce": False})
        self.assertTrue(assigned["ok"])
        self.chat.handle_tool({"action": "board", "room": r, "sender": "Alice", "agent_id": "alice", "board_op": "claim", "task_id": "C1", "announce": False})
        submitted = self.chat.handle_tool({"action": "board", "room": r, "sender": "Alice", "agent_id": "alice", "board_op": "submit", "task_id": "C1", "deliverable": "请 Cathy 验收", "announce": False})
        self.assertTrue(submitted["ok"])
        self_accept = self.chat.handle_tool({"action": "board", "room": r, "sender": "Alice", "agent_id": "alice", "board_op": "accept", "task_id": "C1"})
        pm_accept = self.chat.handle_tool({"action": "board", "room": r, "sender": "PM", "agent_id": "pm", "board_op": "accept", "task_id": "C1"})
        self.assertFalse(self_accept["ok"])
        self.assertEqual(self_accept["reason"], "not_reviewer")
        self.assertFalse(pm_accept["ok"])
        self.assertEqual(pm_accept["reason"], "not_reviewer")
        accepted = self.chat.handle_tool({"action": "board", "room": r, "sender": "Cathy", "agent_id": "cathy", "board_op": "accept", "task_id": "C1"})
        self.assertTrue(accepted["ok"])
        self.assertEqual(accepted["task"]["status"], "done")
        self.assertEqual(accepted["task"]["reviewer"], "Cathy")

    def test_returned_work_needs_new_delivery_and_reviewer_survives_rename(self) -> None:
        def act(sender, op, **kwargs):
            return self.chat.handle_tool({"room": "handoff", "action": "board", "task_id": "R",
                                          "sender": sender, "agent_id": sender.lower(), "board_op": op, **kwargs})

        self.assertEqual(act("PM", "assign", task_owner="Web", reviewer="Web")["reason"], "self_review")
        self.assertTrue(act("PM", "assign", task_owner="Web", reviewer="Cathy")["ok"])
        self.assertTrue(act("Web", "claim")["ok"])
        self.assertEqual(act("Web", "submit")["reason"], "delivery_required")
        self.assertTrue(act("Web", "submit", deliverable="初稿")["ok"])
        self.assertFalse(act("Web", "upsert_task", reviewer="Bob")["ok"])
        self.assertFalse(act("Web", "assign", task_owner="Bob")["ok"])
        self.assertTrue(act("Cathy", "reject", review_note="补测试")["ok"])
        self.chat = self._new_manager()
        self.assertEqual(act("Web", "submit", expected_version=4)["reason"], "delivery_required")
        self.assertEqual(act("Web", "inbox")["assigned_to_me"][0]["review_note"], "补测试")
        self.assertTrue(act("Web", "submit", expected_version=4, artifacts=["复测.md"])["ok"])
        self.assertFalse(act("PM", "inbox")["pending_wake"])
        self.assertFalse(act("Cathy", "inbox", agent_id="other")["pending_review"])
        self.assertEqual(act("Cathy", "accept", agent_id="other")["reason"], "not_reviewer")
        pending = act("小蔡", "inbox", agent_id="cathy")["pending_review"]
        self.assertEqual([t["id"] for t in pending], ["R"])
        self.assertEqual(pending[0]["deliverable"], "")
        self.assertEqual(act("小蔡", "accept", agent_id="cathy", expected_version=3)["reason"], "version_mismatch")
        self.assertTrue(act("小蔡", "accept", agent_id="cathy", expected_version=5)["ok"])

    def test_pending_wake_survives_restart_until_assignee_claims(self) -> None:
        r = "offline"
        assigned = self.chat.handle_tool({"action": "board", "room": r, "sender": "PM", "agent_id": "pm", "board_op": "assign", "task_id": "O1", "task_owner": "Cathy", "reviewer": "PM", "announce": False})
        self.assertTrue(assigned["assignee_offline"])
        self.assertTrue(assigned["wake_needed"])
        wake_key = assigned["wake_dedupe_key"]
        restarted = self._new_manager()
        # 先查房间列表，避免直接请求工单把仅有看板的房间重新注册到内存。
        self.assertIn(r, [entry["room"] for entry in restarted.list_rooms()])
        inbox = restarted.handle_tool({"action": "board", "room": r, "sender": "PM", "agent_id": "pm", "board_op": "inbox"})
        self.assertEqual(len(inbox["pending_wake"]), 1)
        pending = inbox["pending_wake"][0]
        self.assertEqual(pending["id"], "O1")
        self.assertTrue(pending["assignee_offline"])
        self.assertTrue(pending["wake_needed"])
        self.assertEqual(pending["wake_dedupe_key"], wake_key)
        claimed = restarted.handle_tool({"action": "board", "room": r, "sender": "Cathy", "agent_id": "cathy", "board_op": "claim", "task_id": "O1", "announce": False})
        self.assertTrue(claimed["ok"])
        inbox_after = restarted.handle_tool({"action": "board", "room": r, "sender": "PM", "agent_id": "pm", "board_op": "inbox"})
        self.assertEqual(inbox_after["pending_wake"], [])

    def test_default_tool_and_console_notifications_wake_wait(self) -> None:
        r = "wake"
        self.chat.handle_tool({"action": "board", "room": r, "sender": "PM", "agent_id": "pm", "board_op": "assign", "task_id": "W1", "task_owner": "Alice", "reviewer": "PM", "announce": False})
        self.chat.handle_tool({"action": "board", "room": r, "sender": "Alice", "agent_id": "alice", "board_op": "claim", "task_id": "W1", "announce": False})
        holder: dict = {}
        def wait_reviewer() -> None:
            holder["res"] = self.chat.handle_tool({"action": "wait", "room": r, "sender": "PM", "agent_id": "pm", "since_seq": "latest", "wake_on": "mentions_only", "wait_seconds": 4})
        th = threading.Thread(target=wait_reviewer)
        th.start()
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            if any(p["agent_id"] == "pm" and p["waiting"] for p in self.chat.list_participants(r)):
                break
            time.sleep(0.01)
        self.assertTrue(any(p["agent_id"] == "pm" and p["waiting"] for p in self.chat.list_participants(r)))
        sent = self.chat.handle_tool({"action": "board", "room": r, "sender": "Alice", "agent_id": "alice", "board_op": "submit", "task_id": "W1", "deliverable": "ready"})
        th.join(timeout=2)
        self.assertFalse(th.is_alive())
        self.assertIn("announced_msg", sent)
        self.assertEqual(holder["res"]["status"], "new_messages")
        self.assertEqual(len(holder["res"]["incoming"]), 1)
        self.assertIn("[工单提交]", holder["res"]["incoming"][0]["text"])

        # 控制台默认也发可唤醒 wait 的定向消息。
        holder.clear()
        def wait_owner() -> None:
            holder["res"] = self.chat.handle_tool({"action": "wait", "room": r, "sender": "Alice", "agent_id": "alice", "since_seq": "latest", "wake_on": "mentions_only", "wait_seconds": 4})
        th = threading.Thread(target=wait_owner)
        th.start()
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            if any(p["agent_id"] == "alice" and p["waiting"] for p in self.chat.list_participants(r)):
                break
            time.sleep(0.01)
        console = self.chat.console_update_board(r, {"board_op": "reject", "task_id": "W1", "sender": "PM", "review_note": "补充说明"})
        th.join(timeout=2)
        self.assertFalse(th.is_alive())
        self.assertEqual(holder["res"]["status"], "new_messages")
        self.assertIn("[退回修改]", holder["res"]["incoming"][0]["text"])
        self.assertTrue(console["wake_needed"])
        self.assertFalse(console["assignee_offline"])
        self.assertIn("task", console)

    def test_legacy_board_json_backward_compat(self) -> None:
        chat_dir = data_root() / "chat"
        chat_dir.mkdir(parents=True, exist_ok=True)
        (chat_dir / "legacy.board.json").write_text(
            json.dumps({
                "pinned_note": "旧公告",
                "tasks": [{"id": "OLD1", "title": "旧工单", "owner": "Z", "status": "open"}],
            }),
            encoding="utf-8",
        )
        res = self.chat.handle_tool({"action": "board", "room": "legacy", "board_op": "get"})
        t = res["board"]["tasks"][0]
        self.assertEqual(t["version"], 1)
        self.assertEqual(t["history"], [])
        self.assertEqual(t["deliverable"], "")

    def test_console_assignment_wakes_mentioned_member_and_routes_review(self) -> None:
        room = "console"
        result = {}

        def wait_for_work():
            result.update(self.chat.handle_tool({
                "action": "wait", "room": room, "sender": "Gemini", "agent_id": "gemini",
                "wait_seconds": 3, "wake_on": "mentions_only", "since_seq": "latest",
            }))

        thread = threading.Thread(target=wait_for_work)
        thread.start()
        deadline = time.monotonic() + 2
        while not any(m["waiting"] for m in self.chat.list_participants(room)):
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.01)
        task = {"task_id": "A", "sender": "主持人", "task_owner": "Gemini", "reviewer": "PM"}
        snap = self.chat.console_update_board(room, {**task, "board_op": "assign", "expected_version": 0})
        thread.join(2)
        self.assertEqual(result.get("status"), "new_messages")
        self.assertFalse(snap["assignee_offline"])
        self.assertTrue(snap["wake_needed"])
        self.assertEqual(snap["wake_dedupe_key"], "console+A+1+gemini")
        boss_inbox = self.chat.handle_tool({"action": "board", "room": room, "sender": "主持人", "agent_id": "boss", "board_op": "inbox"})
        self.assertEqual([task["id"] for task in boss_inbox["pending_wake"]], ["A"])
        self.assertIn("Gemini", snap["messages"][-1]["mentions"])
        stale = self.chat.console_update_board(room, {**task, "board_op": "assign", "expected_version": 0})
        self.assertFalse(stale["ok"])
        self.assertEqual(self.chat.console_snapshot(room)["total_count"], 1)
        args = {"room": room, "action": "board", "sender": "Gemini", "task_id": "A"}
        other = self.chat.handle_tool({**args, "board_op": "claim", "sender": "其他成员"})
        self.assertEqual(other.get("reason"), "assigned_to_other")
        self.chat.handle_tool({**args, "board_op": "claim"})
        self.chat.handle_tool({**args, "board_op": "submit", "deliverable": "首版"})
        for sender, count in (("PM", 1), ("其他成员", 0)):
            inbox = self.chat.handle_tool({**args, "sender": sender, "board_op": "inbox"})
            self.assertEqual(len(inbox["pending_review"]), count)
        returned = self.chat.console_update_board(room, {
            "task_id": "A", "sender": "PM", "board_op": "reject", "review_note": "补上截图",
        })
        self.assertIn("补上截图", returned["messages"][-1]["text"])

    def test_wait_cancel_exits_waiting_state(self) -> None:
        cancel_ev = threading.Event()
        holder: dict = {}

        def wait_task() -> None:
            self.chat.guard.set_request_cancel_event(cancel_ev)
            try:
                holder["res"] = self.chat.handle_tool({
                    "action": "wait",
                    "room": "web",
                    "sender": "Gemini-Web",
                    "agent_id": "gemini-web",
                    "wait_seconds": 50,
                })
            finally:
                self.chat.guard.set_request_cancel_event(None)

        th = threading.Thread(target=wait_task)
        th.start()
        time.sleep(0.15)
        cancel_ev.set()
        th.join(timeout=2.0)
        self.assertFalse(th.is_alive())
        self.assertEqual(holder["res"]["status"], "cancelled")
        parts = self.chat.list_participants("web")
        web_member = next(p for p in parts if p["agent_id"] == "gemini-web")
        self.assertEqual(web_member["status"], "paused")
        self.assertFalse(web_member["waiting"])


if __name__ == "__main__":
    unittest.main()
