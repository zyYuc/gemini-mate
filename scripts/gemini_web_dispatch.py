#!/usr/bin/env python3
"""多账号 Gemini 网页派单。Git 状态增量只用于事后核对，不是写入沙盒。"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
import uuid
from dataclasses import asdict, dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, TextIO
from urllib.parse import quote, urlsplit

if os.name == "posix":
    import fcntl


DEFAULT_URL = "http://127.0.0.1:8890"
DEFAULT_LOCK_DIR = Path.home() / ".cache" / "gemini-web-dispatch" / "locks"
NO_PROXY = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class DispatchMode(Enum):
    READONLY = "readonly"
    ALLOWLIST = "allowlist"
    WORKSPACE = "workspace"


@dataclass(frozen=True)
class DispatchConfig:
    task_id: str
    instruction: str
    workdir: Path
    mode: DispatchMode
    allow_files: tuple[str, ...]
    preferred_browser: str | None
    exclude_browsers: tuple[str, ...]
    gm_base_url: str
    browse_bin: str
    lock_dir: Path
    wait_slot_seconds: int
    timeout_seconds: int
    keep_tab: bool
    keep_room: bool
    auto_launch_profile: str | None = None
    launch_wait_seconds: int = 25


@dataclass
class BrowserSlot:
    browser_id: str
    lock_path: Path
    file_handle: TextIO

    def release(self) -> None:
        if not self.file_handle.closed:
            try:
                fcntl.flock(self.file_handle, fcntl.LOCK_UN)
            finally:
                self.file_handle.close()


@dataclass
class DispatchOutcome:
    task_id: str
    room: str
    workdir: str
    ok: bool = False
    status: str = "error"
    browser_id: str | None = None
    dispatch: dict[str, Any] = field(default_factory=dict)
    deliverable_note: str = ""
    last_message: str = ""
    git_checked: bool = False
    new_changed_files: list[str] = field(default_factory=list)
    boundary_ok: bool = True
    dispatch_wall_s: float = 0.0
    exec_wait_s: float = 0.0
    total_s: float = 0.0
    tab_closed: bool = False
    room_deleted: bool = False
    slot_released: bool = False
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def fail(self, error: Exception) -> None:
        message = f"{type(error).__name__}: {error}"
        self.error = f"{self.error}; {message}" if self.error else message
        self.ok = False
        self.status = "error"


def browse(binary: str, *args: str, timeout: int = 15) -> dict[str, Any]:
    result = subprocess.run([binary, *args], capture_output=True, text=True, timeout=timeout)
    if result.returncode:
        raise RuntimeError(f"browse {args[0]} 失败：{result.stderr.strip() or result.stdout.strip()}")
    output = result.stdout.strip()
    decoder = json.JSONDecoder()
    for match in re.finditer(r"(?m)^[ \t]*(?=\{)", output):
        try:
            data, _ = decoder.raw_decode(output, match.end())
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict):
            break
    else:
        if args[0] == "tabs" and not output.startswith("{"):
            return {}
        raise RuntimeError(f"browse {args[0]} 未返回有效的 JSON 对象")
    if data.get("ok") is False or data.get("error"):
        raise RuntimeError(str(data.get("error") or f"browse {args[0]} 失败"))
    return data


def online_browsers(binary: str) -> list[str]:
    entries = browse(binary, "status", "--json").get("extension", {}).get("browsers", [])
    return [str(entry["id"]) for entry in entries if entry.get("connected") and entry.get("id")]


def try_slot(lock_dir: Path, browser_id: str, task_id: str | None) -> BrowserSlot | None:
    lock_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = lock_dir / (quote(browser_id, safe="") + ".lock")
    descriptor = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    handle = os.fdopen(descriptor, "r+", encoding="utf-8")
    try:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            handle.close()
            return None
        if task_id is not None:
            handle.truncate(0)
            json.dump({"pid": os.getpid(), "task_id": task_id, "browser_id": browser_id, "ts": time.time()}, handle)
            handle.flush()
        return BrowserSlot(browser_id, path, handle)
    except BaseException:
        handle.close()
        raise


def inventory(binary: str, lock_dir: Path) -> list[dict[str, Any]]:
    rows = []
    for browser_id in online_browsers(binary):
        slot = try_slot(lock_dir, browser_id, None)
        if slot:
            slot.release()
        rows.append({"id": browser_id, "locked": slot is None})
    return rows


def launch_chrome_profile(profile_directory: str) -> bool:
    """在 macOS 下安全地后台拉起指定 Chrome Profile（严禁强杀已有 Chrome 进程）。"""
    profile = str(profile_directory or "").strip()
    if not profile or any(ch in profile for ch in ("\r", "\n", "\0")):
        return False
    if sys.platform != "darwin":
        return False
    res = subprocess.run(
        [
            "open",
            "-na",
            "Google Chrome",
            "--args",
            f"--profile-directory={profile}",
            "--no-first-run",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
        timeout=10,
    )
    return res.returncode == 0


def acquire_browser_slot(config: DispatchConfig) -> BrowserSlot:
    deadline = time.monotonic() + config.wait_slot_seconds
    launched = False
    while True:
        for browser_id in online_browsers(config.browse_bin):
            if browser_id in config.exclude_browsers or config.preferred_browser not in (None, browser_id):
                continue
            slot = try_slot(config.lock_dir, browser_id, config.task_id)
            if slot:
                return slot
        if not launched and config.auto_launch_profile:
            launched = True
            launch_chrome_profile(config.auto_launch_profile)
            deadline = max(deadline, time.monotonic() + config.launch_wait_seconds)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("没有空闲且符合条件的在线浏览器")
        time.sleep(min(1, remaining))


def chat(base: str, room: str, **payload: Any) -> dict[str, Any]:
    url = base + "/api/chat"
    if payload:
        request = urllib.request.Request(
            url, data=json.dumps({"room": room, **payload}).encode(),
            headers={"Content-Type": "application/json", "Origin": base},
        )
    else:
        request = urllib.request.Request(url + "?room=" + quote(room))
    with NO_PROXY.open(request, timeout=8) as response:
        snapshot = json.load(response)
    if snapshot.get("ok") is False or snapshot.get("error"):
        raise RuntimeError(snapshot.get("error") or "GeminiMate 操作失败")
    return snapshot


def wait_for_completion(config: DispatchConfig, room: str, sender: str, after_seq: int) -> tuple[dict, str]:
    deadline = time.monotonic() + config.timeout_seconds
    while True:
        snapshot = chat(config.gm_base_url, room)
        tasks = snapshot.get("board", {}).get("tasks", [])
        task = next((item for item in tasks if item.get("id") == config.task_id), None)
        if task and task.get("status") in {"review", "done"}:
            for message in reversed(snapshot.get("messages", [])):
                text = str(message.get("text") or "").strip()
                if (int(message.get("seq", 0)) > after_seq and message.get("sender") == sender
                        and text and not text.startswith(("[工单认领]", "[工单派发]"))):
                    return task, text
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError(f"等待工单 {config.task_id} 状态及新回执超时")
        time.sleep(min(2, remaining))


def git_status(workdir: Path) -> dict[str, str] | None:
    command = ["git", "-C", str(workdir)]
    root = subprocess.run(command + ["rev-parse", "--show-toplevel"], capture_output=True, timeout=15)
    if root.returncode:
        return None
    base = Path(os.fsdecode(root.stdout.rstrip(b"\n")))
    output = subprocess.check_output(
        command + ["status", "--porcelain", "-z", "--untracked-files=all", "--no-renames"], timeout=15,
    )
    return {os.path.relpath(base / os.fsdecode(entry[3:]), workdir): entry[:2].decode()
            for entry in output.split(b"\0") if entry}


def check_boundary(config: DispatchConfig, before: dict[str, str], outcome: DispatchOutcome) -> None:
    after = git_status(config.workdir)
    if after is None:
        raise RuntimeError("派单后无法读取原 Git 仓库")
    outcome.git_checked = True
    changed = sorted(path for path in before.keys() | after.keys() if before.get(path) != after.get(path))
    outcome.new_changed_files = changed
    if config.mode is DispatchMode.READONLY:
        outside = changed
    elif config.mode is DispatchMode.ALLOWLIST:
        outside = [path for path in changed if path not in config.allow_files]
    else:
        outside = [path for path in changed if Path(path).parts[0] == ".."]
    if outside:
        outcome.boundary_ok = False
        outcome.ok = False
        outcome.status = "boundary_error"
        outcome.error = f"检测到越界改动：{outside}"


DISPATCH_JS = """
const t0 = Date.now();
await page.waitForTimeout(1000);

for (let retry = 0; retry < 3; retry++) {
  const backdrop = page.locator('.cdk-overlay-backdrop-showing').first();
  if (await backdrop.isVisible().catch(() => false)) {
    await backdrop.click({ position: { x: 20, y: 20 }, force: true }).catch(() => {});
    await page.waitForTimeout(450);
  } else {
    break;
  }
}

let switchedTask = false;
for (const name of ['任务', 'Tasks']) {
  const btn = page.getByRole('button', { name, exact: true });
  if (await btn.isVisible().catch(() => false)) {
    const pressed = await btn.getAttribute('aria-pressed').catch(() => null);
    if (pressed !== 'true') {
      await btn.click();
      await page.waitForTimeout(1000);
    }
    switchedTask = true;
    break;
  }
}

if (!switchedTask) throw new Error('未找到任务模式');
const menuItem = page.getByRole('menuitem', { name: 'GeminiMate' });
let hasConnector = false;
let lastBoxText = '';
for (let attempt = 0; attempt < 2 && !hasConnector; attempt++) {
  const box = page.getByRole('textbox').first();
  await box.waitFor({ state: 'visible', timeout: 8000 });
  await box.click({ force: true });
  await page.waitForTimeout(250);
  await page.keyboard.press('Meta+A');
  await page.keyboard.press('Backspace');
  await page.waitForTimeout(150);
  await page.keyboard.type('@geminimate', { delay: 35 });
  lastBoxText = await box.innerText().catch(() => '');
  hasConnector = await menuItem.waitFor({ state: 'visible', timeout: 5000 }).then(() => true).catch(() => false);
}
if (!hasConnector) {
  const allMenus = await page.getByRole('menuitem').allTextContents().catch(() => []);
  throw new Error('未弹出 GeminiMate 关联应用菜单 (boxText=' + JSON.stringify(lastBoxText) + ', menus=' + JSON.stringify(allMenus) + ')');
}
await menuItem.click();
await page.waitForTimeout(450);

await page.keyboard.insertText(__PROMPT__);
await page.waitForTimeout(400);
let sent = false;
for (const label of ['发送', 'Send']) {
  const sbtn = page.getByRole('button', { name: label });
  if (await sbtn.isVisible().catch(() => false)) {
    await sbtn.click();
    sent = true;
    break;
  }
}
if (!sent) {
  await page.keyboard.press('Enter');
  sent = true;
}
const tSent = Date.now();
await page.waitForTimeout(1800);
const acct = await page.evaluate(() => {
  const el = document.querySelector('a[aria-label*="Google 账号"], a[aria-label*="Google Account"], button[aria-label*="Google 账号"], button[aria-label*="Google Account"]');
  return el ? el.getAttribute('aria-label') : '';
});
return {
  switchedTask,
  hasConnector,
  sent,
  dispatchMs: tSent - t0,
  urlAfterSend: page.url(),
  account: acct
};
"""


def build_prompt(config: DispatchConfig, room: str, sender: str) -> str:
    scope = {
        DispatchMode.READONLY: "严格只读，禁止修改、创建或删除任何文件。",
        DispatchMode.ALLOWLIST: "只允许修改以下文件：" + json.dumps(config.allow_files, ensure_ascii=False),
        DispatchMode.WORKSPACE: "严禁修改工作目录以外的文件。",
    }[config.mode]
    return (
        f' 请通过 GeminiMate 的 extension_hub 调用 tool:agent_chat。每次使用 room="{room}", '
        f'sender="{sender}", agent_id="{sender.lower()}"。'
        f'先用 action="board", board_op="get" 核对工单 {config.task_id}。'
        f'工作目录为 {config.workdir}。{scope} 具体任务：{config.instruction}。'
        f'完成后调用 action="board", board_op="upsert_task", task_id="{config.task_id}", '
        f'task_status="done", task_owner="{sender}", task_note="简明交付结论"。'
        '再用 action="send", message="具体完工回执", wait_seconds=0 发回结果，直接结束，不要循环等待。'
    )


def run_dispatch(config: DispatchConfig) -> DispatchOutcome:
    started = time.monotonic()
    unique = uuid.uuid4().hex[:20]
    room = f"wp-{unique}"
    alias = f"gm-{unique}"
    sender = f"Web-{unique}"
    result = DispatchOutcome(config.task_id, room, str(config.workdir))
    slot = None
    room_created = tab_opened = False
    try:
        slot = acquire_browser_slot(config)
        result.browser_id = slot.browser_id
        before = git_status(config.workdir)
        created = chat(config.gm_base_url, room, action="create_room")
        room_created = True
        board = chat(
            config.gm_base_url, room, action="board_update", board_op="upsert_task",
            task_id=config.task_id, title=config.instruction[:120], owner=sender, status="open",
            note=f"workdir={config.workdir}; mode={config.mode.value}",
        )
        after_seq = max(int(snap.get("last_seq", 0)) for snap in (created, board))
        tab = {"action": "new", "id": alias, "browser": slot.browser_id,
               "url": "https://gemini.google.com/app", "keepVisible": True}
        browse(config.browse_bin, "tabs", "--json", json.dumps(tab), timeout=45)
        tab_opened = True
        prompt = build_prompt(config, room, sender)
        code = DISPATCH_JS.replace("__PROMPT__", json.dumps(prompt, ensure_ascii=False))
        sent_at = time.monotonic()
        result.dispatch = browse(config.browse_bin, "execute", "--tab", alias, "--timeoutMs", "45000",
                                 "--code", code, timeout=55)
        result.dispatch_wall_s = round(time.monotonic() - sent_at, 2)
        if result.dispatch.get("sent") is False:
            raise RuntimeError("网页未发出工单")
        waiting = time.monotonic()
        try:
            task, result.last_message = wait_for_completion(config, room, sender, after_seq)
        finally:
            result.exec_wait_s = round(time.monotonic() - waiting, 2)
        result.status = task["status"]
        result.deliverable_note = task.get("deliverable") or task.get("note") or ""
        result.ok = True
        if before is not None:
            check_boundary(config, before, result)
    except Exception as error:
        result.fail(error)
    finally:
        if tab_opened and not config.keep_tab:
            try:
                browse(config.browse_bin, "tabs", "--json", json.dumps({"action": "close", "tab": alias}))
                result.tab_closed = True
            except Exception as error:
                result.fail(error)
        if room_created and not config.keep_room:
            try:
                chat(config.gm_base_url, room, action="delete_room")
                result.room_deleted = True
            except Exception as error:
                result.fail(error)
        if slot:
            try:
                slot.release()
                result.slot_released = True
            except Exception as error:
                result.fail(error)
        result.total_s = round(time.monotonic() - started, 2)
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="通过 Gemini 网页派单并等待 GeminiMate 回执（macOS/Linux）")
    parser.add_argument("--list-browsers", action="store_true", help="仅查看在线浏览器及占用情况")
    parser.add_argument("--task-id", help="工单编号，最多 32 个字符")
    parser.add_argument("--instruction", help="任务内容")
    parser.add_argument("--workdir", type=Path, help="目标工作目录，默认仅允许改动此目录内文件")
    parser.add_argument("--browser", help="指定浏览器编号")
    parser.add_argument("--exclude-browser", action="append", default=[], help="排除浏览器，可重复指定")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--readonly", action="store_true", help="只读，任何新增 Git 改动均判越界")
    modes.add_argument("--allow-file", action="append", default=[], help="允许修改的相对文件路径，可重复指定")
    parser.add_argument("--browse-bin", help="browse 可执行文件，默认读取 BROWSE_BIN")
    parser.add_argument("--gm-url", help="本机 GeminiMate 地址，默认读取 GEMINIMATE_URL")
    parser.add_argument("--lock-dir", type=Path, default=DEFAULT_LOCK_DIR, help="浏览器锁目录")
    parser.add_argument("--wait-slot-seconds", type=int, default=60, help="等待空闲浏览器的秒数")
    parser.add_argument("--timeout-seconds", type=int, default=240, help="等待回执的秒数")
    parser.add_argument("--auto-launch-profile", help="离线无空闲浏览器时在 macOS 自动后台拉起的 Chrome Profile 目录名（如 Default 或 Profile 2）")
    parser.add_argument("--launch-wait-seconds", type=int, default=25, help="自动拉起 Chrome 后等待其连接 browse 扩展的秒数，默认 25")
    parser.add_argument("--keep-tab", action="store_true", help="保留临时标签页")
    parser.add_argument("--keep-room", action="store_true", help="保留临时房间")
    args = parser.parse_args(argv)
    if os.name != "posix":
        parser.error("浏览器锁需要支持 fcntl.flock 的系统")
    binary = (args.browse_bin or os.getenv("BROWSE_BIN") or shutil.which("browse")
              or str(Path.home() / ".local" / "bin" / "browse"))
    lock_dir = args.lock_dir.expanduser().resolve()
    if args.list_browsers:
        try:
            rows = inventory(binary, lock_dir)
        except Exception as error:
            print(json.dumps({"error": str(error)}, ensure_ascii=False))
            return 1
        print(json.dumps({"browsers": rows}, ensure_ascii=False))
        return 0
    if not (args.task_id and args.instruction and args.instruction.strip() and args.workdir):
        parser.error("派单需要 --task-id、--instruction 和 --workdir")
    if len(args.task_id) > 32 or not args.task_id.strip() or args.task_id.strip() != args.task_id:
        parser.error("工单编号不能超过 32 个字符或包含首尾空白")
    if args.browser in args.exclude_browser:
        parser.error("指定的浏览器不能同时排除")
    if min(args.wait_slot_seconds, args.timeout_seconds, args.launch_wait_seconds) < 0:
        parser.error("等待秒数不能为负数")
    auto_launch_profile = None
    if args.auto_launch_profile is not None:
        cleaned_profile = args.auto_launch_profile.strip()
        if not cleaned_profile or any(ch in cleaned_profile for ch in ("\r", "\n", "\0")):
            parser.error("--auto-launch-profile 不能为空或包含控制字符")
        auto_launch_profile = cleaned_profile
    workdir = args.workdir.expanduser().resolve()
    if not workdir.is_dir():
        parser.error("目标工作目录不存在")
    allowed = tuple(Path(name) for name in args.allow_file)
    for path in allowed:
        if (path.is_absolute() or ".." in path.parts or (workdir / path).is_dir()
                or not (workdir / path).resolve().is_relative_to(workdir)):
            parser.error("--allow-file 必须是工作目录内的相对文件路径")
    base = (args.gm_url or os.getenv("GEMINIMATE_URL") or DEFAULT_URL).rstrip("/")
    url = urlsplit(base)
    if url.scheme not in ("http", "https") or not url.hostname or url.path or url.query or url.fragment or url.username:
        parser.error("--gm-url 必须为不带路径和凭据的 HTTP 或 HTTPS 地址")
    mode = DispatchMode.ALLOWLIST if allowed else DispatchMode.WORKSPACE
    config = DispatchConfig(
        task_id=args.task_id, instruction=args.instruction, workdir=workdir,
        mode=DispatchMode.READONLY if args.readonly else mode, allow_files=tuple(map(str, allowed)),
        preferred_browser=args.browser, exclude_browsers=tuple(args.exclude_browser), gm_base_url=base,
        browse_bin=binary, lock_dir=lock_dir, wait_slot_seconds=args.wait_slot_seconds,
        timeout_seconds=args.timeout_seconds, keep_tab=args.keep_tab, keep_room=args.keep_room,
        auto_launch_profile=auto_launch_profile, launch_wait_seconds=args.launch_wait_seconds,
    )
    outcome = run_dispatch(config)
    print(json.dumps(outcome.to_dict(), ensure_ascii=False, indent=2))
    return 0 if outcome.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
