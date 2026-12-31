from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from scripts import gemini_web_dispatch as dispatch


FAKE_BROWSE = """
import json
import os
import sys
from pathlib import Path

args = sys.argv[1:]
with Path('calls.jsonl').open('a') as log:
    print(json.dumps(args), file=log)
if args == ['status', '--json']:
    print(json.dumps({'extension': {'browsers': [
        {'id': 'one', 'connected': True}, {'id': 'offline', 'connected': False},
        {'id': 'two', 'connected': True},
    ]}}))
elif args[:2] == ['tabs', '--json']:
    if json.loads(args[2])['action'] == 'close' and os.getenv('FAIL_CLOSE'):
        sys.exit('close failed')
    print('{}')
elif args[0] == 'execute':
    if os.getenv('FAIL_SEND'):
        sys.exit('send failed')
    if os.getenv('CHANGE'):
        target = Path('work') / os.environ['CHANGE']
        target.parent.mkdir(exist_ok=True, parents=True)
        target.write_text('改动', encoding='utf-8')
    print('模拟 browse 输出')
    print(json.dumps({'sent': True, 'account': 'Google Account: Example'}))
else:
    sys.exit('unexpected command')
"""


@unittest.skipUnless(os.name == "posix", "需要 fcntl.flock")
class WebDispatchTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.work = self.root / "work"
        self.work.mkdir()
        self.locks = self.root / "locks"
        self.binary = self.root / "browse"
        self.binary.write_text(f"#!{sys.executable}\n" + FAKE_BROWSE, encoding="utf-8")
        self.binary.chmod(0o700)
        self.posts = []
        self.reads = []
        self.status = "done"
        self.receipt = True
        self.fail_delete = False
        self.base = "http://127.0.0.1:1"

    def start_server(self) -> None:
        case = self

        class ChatHandler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def respond(self, **fields):
                data = json.dumps(fields).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self):
                if self.path != "/api/chat" or self.headers.get("Origin") != case.base:
                    self.send_error(403)
                    return
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                case.posts.append(body)
                if case.fail_delete and body["action"] == "delete_room":
                    self.respond(ok=False, error="delete failed")
                else:
                    self.respond(ok=True, last_seq=4)

            def do_GET(self):
                url = urlsplit(self.path)
                if url.path != "/api/chat":
                    self.send_error(404)
                    return
                case.reads.append(parse_qs(url.query)["room"][0])
                owner = case.posts[-1]["owner"]
                tasks = [{"id": "other", "status": "done"},
                         {"id": "T1", "status": case.status, "note": "旧版结论",
                          "deliverable": "新版交付" if case.status == "review" else ""}]
                messages = [{"seq": 4, "sender": owner, "text": "旧回执"}]
                if case.receipt:
                    messages.append({"seq": 5, "sender": owner, "text": "新回执"})
                messages.append({"seq": 6, "sender": "Host", "text": "其他消息"})
                self.respond(board={"tasks": tasks}, messages=messages)

        server = HTTPServer(("127.0.0.1", 0), ChatHandler)
        self.base = f"http://127.0.0.1:{server.server_port}"
        thread = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)

    def cli(self, *args, **environment):
        env = {"PATH": str(self.root) + os.pathsep + os.environ["PATH"], "HOME": str(self.root),
               "BROWSE_BIN": str(self.binary), "GEMINIMATE_URL": self.base,
               "http_proxy": "http://127.0.0.1:1", "no_proxy": "", **environment}
        command = [sys.executable, "-B", str(Path(dispatch.__file__).resolve()), "--lock-dir", str(self.locks)]
        if "--list-browsers" not in args:
            command += ["--task-id", "T1", "--instruction", "核对工单", "--workdir", str(self.work),
                        "--timeout-seconds", "0", "--wait-slot-seconds", "0"]
        return subprocess.run(command + list(args), env=env, cwd=self.root, text=True,
                              capture_output=True, timeout=12, encoding="utf-8")

    def invoke(self, *args, expected=0, **environment):
        process = self.cli(*args, **environment)
        self.assertEqual(process.returncode, expected, process.stderr or process.stdout)
        return json.loads(process.stdout)

    def calls(self):
        return [json.loads(line) for line in (self.root / "calls.jsonl").read_text().splitlines()]

    def hold(self, browser_id):
        slot = dispatch.try_slot(self.locks, browser_id, "held")
        self.assertIsNotNone(slot)
        self.addCleanup(slot.release)
        return slot

    def test_conflicting_scope_and_outside_paths_rejected_before_browse(self):
        for args in [("--readonly", "--allow-file", "ok"), ("--allow-file", "../outside"),
                     ("--browser", "one", "--exclude-browser", "one")]:
            with self.subTest(args=args):
                self.assertEqual(self.cli(*args).returncode, 2)
        self.assertFalse((self.root / "calls.jsonl").exists())

    def test_inventory_checks_live_locks_not_stale_metadata(self):
        held = self.hold("one")
        metadata = json.loads(held.lock_path.read_text())
        self.assertEqual(metadata["task_id"], "held")
        self.assertEqual(metadata["pid"], os.getpid())
        self.assertEqual(metadata["browser_id"], "one")
        self.assertGreater(metadata["ts"], 0)
        result = self.invoke("--list-browsers", "--browse-bin", str(self.binary), BROWSE_BIN="missing")
        self.assertEqual(result["browsers"], [{"id": "one", "locked": True}, {"id": "two", "locked": False}])
        held.release()
        result = self.invoke("--list-browsers", BROWSE_BIN="")
        self.assertFalse(result["browsers"][0]["locked"])
        self.assertEqual(self.calls(), [["status", "--json"]] * 2)

    def test_concurrent_fallback_release_reuse_and_exclusion(self):
        self.start_server()
        held = self.hold("one")
        self.assertEqual(self.invoke()["browser_id"], "two")
        self.assertFalse(self.invoke("--browser", "one", expected=1)["ok"])
        held.release()
        self.assertEqual(self.invoke()["browser_id"], "one")
        self.assertEqual(self.invoke("--exclude-browser", "one")["browser_id"], "two")
        self.assertEqual(len({post["room"] for post in self.posts}), 3)
        tabs = [json.loads(call[2]) for call in self.calls() if call[0] == "tabs"]
        self.assertEqual(len({tab["id"] for tab in tabs if tab["action"] == "new"}), 3)

    def test_done_non_git_one_send_and_cleanup(self):
        self.start_server()
        result = self.invoke("--readonly", "--gm-url", self.base + "/", GEMINIMATE_URL="http://127.0.0.1:1")
        self.assertTrue(result["ok"])
        self.assertEqual(result["status"], "done")
        self.assertEqual(result["deliverable_note"], "旧版结论")
        self.assertEqual(result["last_message"], "新回执")
        self.assertEqual(result["dispatch"]["account"], "Google Account: Example")
        self.assertFalse(result["git_checked"])
        self.assertTrue(result["boundary_ok"])
        self.assertEqual([post["action"] for post in self.posts], ["create_room", "board_update", "delete_room"])
        self.assertEqual(self.posts[1]["task_id"], "T1")
        self.assertEqual(self.posts[1]["board_op"], "upsert_task")
        self.assertEqual({post["room"] for post in self.posts}, {result["room"]})
        self.assertEqual(self.reads, [result["room"]])
        calls = self.calls()
        self.assertEqual([call[0] for call in calls], ["status", "tabs", "execute", "tabs"])
        tab = json.loads(calls[1][2])
        self.assertTrue(tab["keepVisible"])
        self.assertEqual(tab["browser"], "one")
        self.assertEqual(calls[2][2], tab["id"])
        self.assertIn(result["room"], calls[2][-1])
        self.assertIn("严格只读", calls[2][-1])
        self.assertEqual(json.loads(calls[-1][2]), {"action": "close", "tab": tab["id"]})
        self.assertTrue(result["tab_closed"] and result["room_deleted"] and result["slot_released"])
        self.hold("one")

    def test_execute_extracts_result_between_tab_and_navigation_logs(self):
        url = "https://gemini.google.com/app/example"
        expected = {"switchedTask": True, "hasConnector": True, "sent": True, "dispatchMs": 8000,
                    "urlAfterSend": url, "account": "Google Account: Example"}
        output = f"tab: 1234\n\n{json.dumps(expected)}\n\nPage: moved from https://gemini.google.com/app to {url}\n"
        with patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 0, output)) as run:
            self.assertEqual(dispatch.browse(str(self.binary), "execute"), expected)
            run.assert_called_once()

    def test_review_and_keep_options(self):
        self.start_server()
        self.status = "review"
        result = self.invoke("--keep-room", "--keep-tab")
        self.assertEqual(result["status"], "review")
        self.assertEqual(result["deliverable_note"], "新版交付")
        self.assertFalse(result["tab_closed"] or result["room_deleted"])
        self.assertEqual(self.posts[-1]["action"], "board_update")
        self.assertEqual(self.calls()[-1][0], "execute")
        self.hold("one")

    def test_requires_target_status_and_new_receipt(self):
        self.start_server()
        for self.status, self.receipt in [("open", True), ("done", False), ("review", False)]:
            with self.subTest(status=self.status):
                result = self.invoke(expected=1)
                self.assertIn("TimeoutError", result["error"])
                self.assertTrue(result["tab_closed"] and result["room_deleted"] and result["slot_released"])

    def test_send_exception_cleans_tab_room_and_lock(self):
        self.start_server()
        result = self.invoke(expected=1, FAIL_SEND="1")
        self.assertIn("send failed", result["error"])
        self.assertEqual(self.reads, [])
        self.assertEqual(json.loads(self.calls()[-1][2])["action"], "close")
        self.assertEqual(self.posts[-1]["action"], "delete_room")
        self.hold("one")

    def test_cleanup_errors_still_release_lock(self):
        self.start_server()
        self.fail_delete = True
        result = self.invoke(expected=1, FAIL_CLOSE="1")
        self.assertFalse(result["tab_closed"] or result["room_deleted"] or result["ok"])
        self.assertIn("close failed", result["error"])
        self.assertIn("delete failed", result["error"])
        self.hold("one")

    def test_git_boundary_compares_only_incremental_paths(self):
        self.start_server()
        subprocess.run(["git", "init", "-q", str(self.work)], check=True, cwd=self.root,
                       env={"HOME": str(self.root), "PATH": os.environ["PATH"]})
        (self.work / "existing").touch()
        for args, change, valid in [
            (("--readonly",), "new.txt", False),
            (("--allow-file", "./子目录/含 空格.txt"), "子目录/含 空格.txt", True),
            (("--allow-file", "ok"), ".ok", False),
        ]:
            with self.subTest(change=change):
                result = self.invoke(*args, CHANGE=change, expected=0 if valid else 1)
                self.assertTrue(result["git_checked"])
                self.assertEqual(result["new_changed_files"], [change])
                self.assertEqual(result["boundary_ok"], valid)
                self.assertEqual(result["ok"], valid)

    def test_auto_launch_profile_skips_when_online_browser_available(self):
        cfg = dispatch.DispatchConfig(
            task_id="T-ONLINE",
            instruction="test",
            workdir=self.work,
            mode=dispatch.DispatchMode.READONLY,
            allow_files=(),
            preferred_browser=None,
            exclude_browsers=(),
            gm_base_url=self.base,
            browse_bin=str(self.binary),
            lock_dir=self.locks,
            wait_slot_seconds=0,
            timeout_seconds=0,
            keep_tab=False,
            keep_room=False,
            auto_launch_profile="Profile 2",
            launch_wait_seconds=5,
        )
        with patch.object(dispatch, "online_browsers", return_value=["one"]), \
                patch.object(dispatch, "launch_chrome_profile") as launcher:
            slot = dispatch.acquire_browser_slot(cfg)
            self.addCleanup(slot.release)
        self.assertEqual(slot.browser_id, "one")
        launcher.assert_not_called()

    def test_auto_launch_profile_launches_once_and_acquires_after_reconnect(self):
        cfg = dispatch.DispatchConfig(
            task_id="T-LAUNCH",
            instruction="test",
            workdir=self.work,
            mode=dispatch.DispatchMode.READONLY,
            allow_files=(),
            preferred_browser=None,
            exclude_browsers=(),
            gm_base_url=self.base,
            browse_bin=str(self.binary),
            lock_dir=self.locks,
            wait_slot_seconds=0,
            timeout_seconds=0,
            keep_tab=False,
            keep_room=False,
            auto_launch_profile="Profile 2",
            launch_wait_seconds=5,
        )
        states = iter([[], [], ["two"]])
        with patch.object(dispatch, "online_browsers", side_effect=lambda _b: next(states)), \
                patch.object(dispatch.sys, "platform", "darwin"), \
                patch.object(dispatch.subprocess, "run", return_value=subprocess.CompletedProcess([], 0)) as sp_run, \
                patch.object(dispatch.time, "sleep"):
            slot = dispatch.acquire_browser_slot(cfg)
            self.addCleanup(slot.release)
        self.assertEqual(slot.browser_id, "two")
        sp_run.assert_called_once()
        cmd = sp_run.call_args[0][0]
        self.assertEqual(cmd, [
            "open", "-na", "Google Chrome", "--args",
            "--profile-directory=Profile 2", "--no-first-run",
        ])

    def test_auto_launch_profile_timeout_does_not_relaunch(self):
        cfg = dispatch.DispatchConfig(
            task_id="T-TIMEOUT",
            instruction="test",
            workdir=self.work,
            mode=dispatch.DispatchMode.READONLY,
            allow_files=(),
            preferred_browser=None,
            exclude_browsers=(),
            gm_base_url=self.base,
            browse_bin=str(self.binary),
            lock_dir=self.locks,
            wait_slot_seconds=0,
            timeout_seconds=0,
            keep_tab=False,
            keep_room=False,
            auto_launch_profile="Default",
            launch_wait_seconds=2,
        )
        clock = iter([100.0, 100.0, 100.5, 101.0, 102.5])
        with patch.object(dispatch, "online_browsers", return_value=[]), \
                patch.object(dispatch, "launch_chrome_profile", return_value=True) as launcher, \
                patch.object(dispatch.time, "monotonic", side_effect=lambda: next(clock, 200.0)), \
                patch.object(dispatch.time, "sleep"):
            with self.assertRaises(TimeoutError):
                dispatch.acquire_browser_slot(cfg)
        launcher.assert_called_once_with("Default")


if __name__ == "__main__":
    unittest.main()
