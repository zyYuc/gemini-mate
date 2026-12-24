"""多网页/跨客户端 AI 实时群聊桥接器（支持稳定身份、定向唤醒、任务看板与长轮询）。"""

from __future__ import annotations

import fnmatch
import json
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from .events import EventBus
from .guard import Guard
from .ledger import Ledger
from .platform_compat import safe_chmod
from .storage import data_root


DEFAULT_ROOM = "general"
MAX_ROOM_MESSAGES = 2000
TRIM_KEEP_MESSAGES = 1000
MAX_MESSAGE_CHARS = 8000
MAX_WAIT_SECONDS = 600
DEFAULT_WAIT_SECONDS = 50
PARTICIPANT_IDLE_SECONDS = 90
PARTICIPANT_OFFLINE_SECONDS = 600
PARTICIPANT_STALE_SECONDS = 1800
MAX_INCOMING_MESSAGES = 50

COMPACT_MIN_CHARS = 360
COMPACT_PREVIEW_CHARS = 200
COMPACT_AUTO_THRESHOLD = 4
MAX_DEDUP_IDS = 500
MAX_BOARD_TASKS = 80
MAX_SKIPPED_PREVIEWS = 10
MAX_WORK_NOTICES = 3

VALID_WAKE_MODES = {"all", "mentions_or_host", "mentions_only"}
VALID_MEMBER_STATUSES = {"waiting", "working", "paused", "offline"}
VALID_TASK_STATUSES = {"open", "in_progress", "done", "blocked"}

_ROOM_RE = re.compile(r"^[A-Za-z0-9_\-\u4e00-\u9fff]{1,40}$")
_MENTION_RE = re.compile(r"(?<![A-Za-z0-9_.\-])@([A-Za-z0-9_\-\u4e00-\u9fff]{1,40})(?![A-Za-z0-9_\-\u4e00-\u9fff/\\])")
_BROADCAST_MENTIONS = {"all", "所有人", "全体"}
_STATUS_ORDER = {"waiting": 0, "working": 1, "paused": 2, "offline": 3}


def normalize_room(room: str | None) -> str:
    cleaned = str(room or "").strip()
    if not cleaned:
        return DEFAULT_ROOM
    if not _ROOM_RE.match(cleaned):
        raise ValueError("房间名仅允许 1-40 位中英文、数字、下划线或连字符")
    return cleaned


def _clean_text(value: Any, max_len: int) -> str:
    return str(value or "").strip()[:max_len]


def _parse_optional_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise ValueError("整数参数不能是布尔值")
    return int(value)


def _parse_since_seq(value: Any) -> tuple[int | None, bool]:
    """解析 since_seq：支持整数、空值，以及字符串 'latest'（跳过历史）。"""
    if value is None or value == "":
        return None, False
    if isinstance(value, str) and value.strip().lower() == "latest":
        return None, True
    return _parse_optional_int(value), False


def _normalize_member_id(agent_id: str, sender: str) -> str:
    base = str(agent_id or sender or "agent").strip().lower()
    return base[:48] or "agent"


def _extract_mentions(text: str, explicit_mentions: Any = None) -> list[str]:
    items: list[str] = []
    seen: set[str] = set()

    def _add(raw: str) -> None:
        cleaned = str(raw or "").strip().lstrip("@").strip()[:40]
        if not cleaned:
            return
        key = cleaned.lower()
        if key in seen:
            return
        seen.add(key)
        items.append(cleaned)

    if isinstance(explicit_mentions, (list, tuple, set)):
        for entry in explicit_mentions:
            _add(str(entry))
    elif isinstance(explicit_mentions, str) and explicit_mentions.strip():
        for part in re.split(r"[,，\s]+", explicit_mentions.strip()):
            _add(part)

    for match in _MENTION_RE.finditer(text or ""):
        _add(match.group(1))
        if len(items) >= 20:
            break
    return items[:20]


def _normalize_str_list(value: Any, max_items: int = 30, max_len: int = 200) -> list[str]:
    if value is None or value == "":
        return []
    raw_items: list[str]
    if isinstance(value, (list, tuple, set)):
        raw_items = [str(item) for item in value]
    elif isinstance(value, str):
        raw_items = re.split(r"[,，\n]+", value)
    else:
        return []
    result: list[str] = []
    seen: set[str] = set()
    for raw in raw_items:
        cleaned = raw.strip()[:max_len]
        if not cleaned:
            continue
        key = cleaned.lower()
        if key in seen:
            continue
        seen.add(key)
        result.append(cleaned)
        if len(result) >= max_items:
            break
    return result


def _norm_lease_path(path: str) -> str:
    cleaned = str(path or "").strip().replace("\\", "/")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    cleaned = re.sub(r"/{2,}", "/", cleaned)
    return cleaned.rstrip("/")


def _paths_overlap(a: str, b: str) -> bool:
    na = _norm_lease_path(a)
    nb = _norm_lease_path(b)
    if not na or not nb:
        return False

    def _strip_glob_dir(p: str) -> str:
        if p.endswith("/**"):
            return p[:-3].rstrip("/")
        if p.endswith("/*"):
            return p[:-2].rstrip("/")
        return p

    ba = _strip_glob_dir(na)
    bb = _strip_glob_dir(nb)
    if ba and bb and (ba == bb or ba.startswith(bb + "/") or bb.startswith(ba + "/")):
        # 仅当至少一方不是精确文件路径且包含单层 /* 时，需要排除深层子目录误撞
        if (na.endswith("/*") and not nb.endswith(("/*", "/**")) and "/" in nb[len(ba) + 1 :]):
            return False
        if (nb.endswith("/*") and not na.endswith(("/*", "/**")) and "/" in na[len(bb) + 1 :]):
            return False
        return True
    if any(ch in na for ch in "*?[]") and fnmatch.fnmatchcase(nb, na):
        return True
    if any(ch in nb for ch in "*?[]") and fnmatch.fnmatchcase(na, nb):
        return True
    return False


def _empty_board() -> dict[str, Any]:
    return {
        "pinned_note": "",
        "updated_at": 0.0,
        "updated_by": "",
        "tasks": [],
    }


def _short_preview(text: str, limit: int = 120) -> str:
    flat = " ".join(str(text or "").split())
    if len(flat) <= limit:
        return flat
    return flat[:limit] + "…"


class AgentChatManager:
    """管理共享聊天室房间、持久化 JSONL、稳定成员状态、定向唤醒与任务看板。"""

    def __init__(self, guard: Guard, ledger: Ledger, events: EventBus | None = None) -> None:
        self.guard = guard
        self.ledger = ledger
        self.events = events if events is not None else EventBus()
        self._lock = threading.RLock()
        self._cond = threading.Condition(self._lock)
        # (room, member_id) -> 成员状态字典
        self._participants: dict[tuple[str, str], dict[str, Any]] = {}
        # (room, session_tag) -> member_id（用于同会话改名原地迁移）
        self._session_member: dict[tuple[str, str], str] = {}
        # session_tag -> (room, member_id)（供 application.py 自动标记施工态与顺路急停提醒）
        self._global_session_member: dict[str, tuple[str, str]] = {}
        # 记录已显式创建但可能暂时为空的房间
        self._created_rooms: set[str] = {DEFAULT_ROOM}
        # (room, member_id 或归一化昵称) -> 已读游标
        self._read_cursors: dict[tuple[str, str], int] = {}
        # (session_tag, room) -> 施工期已顺路提醒过的最新 seq（独立于 _read_cursors）
        self._session_notice_cursor: dict[tuple[str, str], int] = {}
        # (room, client_msg_id) -> 已发送消息（幂等去重）
        self._dedup_messages: dict[tuple[str, str], dict[str, Any]] = {}
        # 房间消息内存缓存：room -> ((st_mtime_ns, st_size) | None, messages)
        self._room_messages_cache: dict[str, tuple[tuple[int, int] | None, list[dict[str, Any]]]] = {}
        # 房间递增版本号：仅在写入/覆盖/清空消息时递增，避免长轮询空转读盘
        self._room_version: dict[str, int] = {}

    @staticmethod
    def _chat_dir() -> Path:
        folder = data_root() / "chat"
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        return folder

    def _room_path(self, room: str) -> Path:
        safe = normalize_room(room)
        return self._chat_dir() / f"{safe}.jsonl"

    def _board_path(self, room: str) -> Path:
        safe = normalize_room(room)
        return self._chat_dir() / f"{safe}.board.json"

    def _bump_room_version_locked(self, room: str) -> None:
        self._room_version[room] = self._room_version.get(room, 0) + 1

    def _read_room_messages_locked(self, room: str) -> list[dict[str, Any]]:
        path = self._room_path(room)
        try:
            st = path.stat()
            sig: tuple[int, int] | None = (st.st_mtime_ns, st.st_size)
        except OSError:
            sig = None
        cached = self._room_messages_cache.get(room)
        if cached is not None and cached[0] == sig:
            return list(cached[1])
        if sig is None:
            self._room_messages_cache[room] = (None, [])
            return []
        items: list[dict[str, Any]] = []
        try:
            raw_lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return []
        for line in raw_lines:
            stripped = line.strip()
            if not stripped:
                continue
            try:
                parsed = json.loads(stripped)
            except json.JSONDecodeError:
                continue
            if isinstance(parsed, dict) and isinstance(parsed.get("seq"), int):
                items.append(parsed)
        self._room_messages_cache[room] = (sig, items)
        return list(items)

    def _write_room_messages_locked(self, room: str, messages: list[dict[str, Any]]) -> None:
        path = self._room_path(room)
        payload = "".join(json.dumps(item, ensure_ascii=False) + "\n" for item in messages)
        path.write_text(payload, encoding="utf-8")
        safe_chmod(path, 0o600)
        try:
            st = path.stat()
            self._room_messages_cache[room] = ((st.st_mtime_ns, st.st_size), list(messages))
        except OSError:
            self._room_messages_cache.pop(room, None)
        self._bump_room_version_locked(room)

    def _append_message_locked(self, room: str, msg: dict[str, Any]) -> None:
        path = self._room_path(room)
        existing = self._read_room_messages_locked(room)
        if len(existing) >= MAX_ROOM_MESSAGES:
            kept = existing[-(TRIM_KEEP_MESSAGES - 1) :]
            kept.append(msg)
            self._write_room_messages_locked(room, kept)
            return
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(msg, ensure_ascii=False) + "\n")
        safe_chmod(path, 0o600)
        existing.append(msg)
        try:
            st = path.stat()
            self._room_messages_cache[room] = ((st.st_mtime_ns, st.st_size), existing)
        except OSError:
            self._room_messages_cache.pop(room, None)
        self._bump_room_version_locked(room)

    def _read_board_locked(self, room: str) -> dict[str, Any]:
        path = self._board_path(room)
        if not path.is_file():
            return _empty_board()
        try:
            data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        except (OSError, json.JSONDecodeError):
            return _empty_board()
        if not isinstance(data, dict):
            return _empty_board()
        tasks_raw = data.get("tasks")
        tasks = [t for t in tasks_raw if isinstance(t, dict) and t.get("id")] if isinstance(tasks_raw, list) else []
        return {
            "pinned_note": str(data.get("pinned_note") or ""),
            "updated_at": float(data.get("updated_at") or 0.0),
            "updated_by": str(data.get("updated_by") or ""),
            "tasks": tasks,
        }

    def _write_board_locked(self, room: str, board: dict[str, Any]) -> None:
        path = self._board_path(room)
        path.write_text(json.dumps(board, ensure_ascii=False, indent=2), encoding="utf-8")
        safe_chmod(path, 0o600)

    @staticmethod
    def _board_has_content(board: dict[str, Any]) -> bool:
        return bool(str(board.get("pinned_note") or "").strip() or board.get("tasks"))

    @staticmethod
    def _effective_status(item: dict[str, Any], now: float) -> str:
        age = now - float(item.get("last_seen") or 0.0)
        if item.get("waiting"):
            if age > (MAX_WAIT_SECONDS + 30):
                return "offline"
            return "waiting"
        raw_status = str(item.get("status") or "paused")
        if raw_status == "offline":
            return "offline"
        if item.get("is_user"):
            return raw_status if raw_status in VALID_MEMBER_STATUSES else "paused"
        if age > PARTICIPANT_OFFLINE_SECONDS:
            return "offline"
        if raw_status == "working" and age > PARTICIPANT_IDLE_SECONDS:
            return "paused"
        return raw_status if raw_status in VALID_MEMBER_STATUSES else "paused"

    def _touch_participant_locked(
        self,
        room: str,
        sender: str,
        *,
        agent_id: str = "",
        explicit_agent_id: bool = False,
        role: str = "",
        avatar: str = "",
        client: str = "",
        session_tag: str = "",
        is_user: bool = False,
        waiting: bool | None = None,
        status: str | None = None,
        task: str | None = None,
        last_seq: int | None = None,
    ) -> tuple[dict[str, Any], str]:
        """更新成员状态；支持同会话改名原地迁移与同名冲突告警。"""
        member_id = _normalize_member_id(agent_id, sender)
        now = time.time()
        conflict_warning = ""
        clean_tag = _clean_text(session_tag, 12)
        trackable_tag = bool(clean_tag and clean_tag != "console" and not is_user)

        # 同会话改名原地迁移：旧条目若是同一个 session_tag 留下的，则合并到新 member_id 并移除旧记录
        migrated_entry: dict[str, Any] | None = None
        if trackable_tag:
            old_member_id = self._session_member.get((room, clean_tag))
            if old_member_id and old_member_id != member_id:
                old_key = (room, old_member_id)
                old_entry = self._participants.get(old_key)
                if (
                    old_entry is not None
                    and not old_entry.get("is_user")
                    and str(old_entry.get("session_tag") or "") == clean_tag
                ):
                    migrated_entry = self._participants.pop(old_key)
                    old_cursor = self._read_cursors.pop((room, old_member_id), None)
                    if old_cursor is not None:
                        prev_new_cursor = self._read_cursors.get((room, member_id), 0)
                        self._read_cursors[(room, member_id)] = max(prev_new_cursor, old_cursor)

        key = (room, member_id)
        entry = self._participants.get(key)
        if entry is None:
            base = migrated_entry or {}
            entry = {
                "agent_id": member_id,
                "sender": sender,
                "role": role or str(base.get("role") or ""),
                "avatar": avatar or str(base.get("avatar") or ""),
                "client": client or str(base.get("client") or ""),
                "session_tag": clean_tag or str(base.get("session_tag") or ""),
                "is_user": bool(is_user),
                "last_seen": now,
                "waiting": bool(base.get("waiting", False)),
                "status": str(base.get("status") or "paused"),
                "task": str(base.get("task") or ""),
                "last_seq": max(int(last_seq or 0), int(base.get("last_seq") or 0)),
            }
            self._participants[key] = entry
        else:
            existing_tag = str(entry.get("session_tag") or "")
            if (
                not is_user
                and not entry.get("is_user")
                and not explicit_agent_id
                and entry.get("waiting")
                and existing_tag
                and clean_tag
                and existing_tag != clean_tag
            ):
                conflict_warning = (
                    f"检测到房间「{room}」内已有另一个在线会话使用同名「{sender}」"
                    f"（会话 {existing_tag}），建议改用专属 sender 或显式传 agent_id 以防撞名。"
                )
            entry["agent_id"] = member_id
            entry["sender"] = sender
            entry["last_seen"] = now
            if role:
                entry["role"] = role
            if avatar:
                entry["avatar"] = avatar
            if client:
                entry["client"] = client
            if clean_tag:
                entry["session_tag"] = clean_tag
            if is_user:
                entry["is_user"] = True
            if migrated_entry is not None:
                entry["last_seq"] = max(int(entry.get("last_seq") or 0), int(migrated_entry.get("last_seq") or 0))
                if not entry.get("task") and migrated_entry.get("task"):
                    entry["task"] = str(migrated_entry["task"])
            if last_seq is not None and last_seq > int(entry.get("last_seq") or 0):
                entry["last_seq"] = int(last_seq)

        if waiting is not None:
            entry["waiting"] = bool(waiting)
            if waiting:
                entry["status"] = "waiting"
        if status is not None and status in VALID_MEMBER_STATUSES:
            entry["status"] = status
            if status != "waiting":
                entry["waiting"] = False
        if task is not None:
            entry["task"] = _clean_text(task, 80)

        if trackable_tag:
            self._session_member[(room, clean_tag)] = member_id
            self._global_session_member[clean_tag] = (room, member_id)

        return dict(entry), conflict_warning

    def _list_participants_locked(self, room: str) -> list[dict[str, Any]]:
        now = time.time()
        result: list[dict[str, Any]] = []
        stale_keys: list[tuple[str, str]] = []
        for key, item in self._participants.items():
            if key[0] != room:
                continue
            age = now - float(item.get("last_seen") or 0.0)
            eff_status = self._effective_status(item, now)
            waiting_expired = bool(item.get("waiting")) and age > (MAX_WAIT_SECONDS + 30)
            if (not item.get("waiting") or waiting_expired) and age > PARTICIPANT_STALE_SECONDS:
                stale_keys.append(key)
                continue
            result.append({
                "agent_id": item.get("agent_id") or key[1],
                "sender": item["sender"],
                "role": item.get("role") or "",
                "avatar": item.get("avatar") or "",
                "client": item.get("client") or "",
                "session_tag": item.get("session_tag") or "",
                "is_user": bool(item.get("is_user")),
                "waiting": bool(item.get("waiting")) and not waiting_expired,
                "status": eff_status,
                "task": str(item.get("task") or ""),
                "last_seen": item.get("last_seen") or 0.0,
                "last_seq": int(item.get("last_seq") or 0),
            })
        for key in stale_keys:
            removed = self._participants.pop(key, None)
            if removed:
                rtag = str(removed.get("session_tag") or "")
                if rtag:
                    if self._session_member.get((room, rtag)) == key[1]:
                        self._session_member.pop((room, rtag), None)
                    if self._global_session_member.get(rtag) == key:
                        self._global_session_member.pop(rtag, None)
        result.sort(key=lambda x: (_STATUS_ORDER.get(str(x.get("status") or "offline"), 9), -(float(x["last_seen"]))))
        return result

    def list_participants(self, room: str = DEFAULT_ROOM) -> list[dict[str, Any]]:
        safe = normalize_room(room)
        with self._lock:
            return self._list_participants_locked(safe)

    def resolve_session_member(self, session_tag: str) -> tuple[str, str] | None:
        clean_tag = _clean_text(session_tag, 12)
        if not clean_tag or clean_tag == "console":
            return None
        with self._lock:
            return self._global_session_member.get(clean_tag)

    def _resolve_member_with_client_fallback_locked(self, clean_tag: str, client: str) -> tuple[str, str] | None:
        target = self._global_session_member.get(clean_tag)
        if target is not None:
            return target
        clean_client = str(client or "").strip().lower()
        if not clean_client:
            return None
        now = time.time()
        candidates: list[tuple[str, str]] = []
        for key, item in self._participants.items():
            if item.get("is_user") or item.get("waiting"):
                continue
            if str(item.get("client") or "").strip().lower() != clean_client:
                continue
            if (now - float(item.get("last_seen") or 0.0)) > 180.0:
                continue
            if self._effective_status(item, now) == "offline":
                continue
            candidates.append(key)
        return candidates[0] if len(candidates) == 1 else None

    def mark_session_working(self, session_tag: str, task_summary: str = "", *, client: str = "") -> None:
        """非群聊工具调用时，自动把对应成员标为 working 并刷新活跃时间。"""
        clean_tag = _clean_text(session_tag, 12)
        if not clean_tag or clean_tag == "console":
            return
        changed_room: str | None = None
        last_seq = 0
        with self._lock:
            target = self._resolve_member_with_client_fallback_locked(clean_tag, client)
            if target is None:
                return
            room, member_id = target
            entry = self._participants.get((room, member_id))
            if entry is None or entry.get("is_user") or entry.get("waiting"):
                return
            prev_status = self._effective_status(entry, time.time())
            entry["last_seen"] = time.time()
            entry["status"] = "working"
            if task_summary:
                entry["task"] = _clean_text(task_summary, 80)
            if prev_status != "working":
                changed_room = room
                last_seq = int(entry.get("last_seq") or 0)
        if changed_room is not None:
            self._publish_chat_event(changed_room, last_seq)

    def _publish_chat_event(self, room: str, last_seq: int) -> None:
        self.events.publish({"type": "chat", "room": room, "last_seq": int(last_seq)})

    @staticmethod
    def _msg_is_from_self(msg: dict[str, Any], *, sender: str, agent_id: str, session_tag: str) -> bool:
        msg_agent = str(msg.get("agent_id") or "").strip().lower()
        msg_sender = str(msg.get("sender") or "").strip().lower()
        me_agent = str(agent_id or "").strip().lower()
        me_sender = str(sender or "").strip().lower()
        if msg_agent and me_agent and msg_agent == me_agent:
            return True
        if not msg_agent and me_sender and msg_sender == me_sender:
            return True
        if me_sender and msg_sender == me_sender:
            msg_tag = str(msg.get("session_tag") or "")
            if not session_tag or not msg_tag or msg_tag == session_tag:
                return True
        return False

    @staticmethod
    def _message_targets_member(
        msg: dict[str, Any],
        *,
        sender: str,
        agent_id: str,
        msg_by_seq: dict[int, dict[str, Any]],
        include_host: bool,
    ) -> bool:
        if include_host and msg.get("is_user"):
            return True
        targets = {
            str(x).strip().lower()
            for x in (sender, agent_id)
            if str(x or "").strip()
        }
        mentions = msg.get("mentions")
        if isinstance(mentions, list):
            for raw in mentions:
                m = str(raw or "").strip().lower()
                if not m:
                    continue
                if m in _BROADCAST_MENTIONS or m in targets:
                    return True
        reply_to = msg.get("reply_to")
        if isinstance(reply_to, int) and reply_to in msg_by_seq:
            quoted = msg_by_seq[reply_to]
            q_sender = str(quoted.get("sender") or "").strip().lower()
            q_agent = str(quoted.get("agent_id") or "").strip().lower()
            if (q_agent and q_agent in targets) or (q_sender and q_sender in targets):
                return True
        return False

    def pop_work_notices(self, session_tag: str, *, client: str = "") -> list[dict[str, Any]]:
        """干活期间顺路检查未读的 Host 发言或 @自己 消息（不动 _read_cursors）。"""
        clean_tag = _clean_text(session_tag, 12)
        if not clean_tag or clean_tag == "console":
            return []
        with self._lock:
            target = self._resolve_member_with_client_fallback_locked(clean_tag, client)
            if target is None:
                # 多个同客户端并发且 session_tag 漂移时，仅回退投递最近 120s 内的 Host 急停发言
                now = time.time()
                clean_client = str(client or "").strip().lower()
                if not clean_client:
                    return []
                active_rooms = {
                    key[0] for key, item in self._participants.items()
                    if not item.get("is_user")
                    and str(item.get("client") or "").strip().lower() == clean_client
                    and (now - float(item.get("last_seen") or 0.0)) <= 180.0
                    and self._effective_status(item, now) != "offline"
                }
                host_notices: list[dict[str, Any]] = []
                for room in sorted(active_rooms):
                    messages = self._read_room_messages_locked(room)
                    if not messages:
                        continue
                    last_seq = int(messages[-1]["seq"])
                    notice_key = (clean_tag, room)
                    notice_cursor = self._session_notice_cursor.get(notice_key, 0)
                    if notice_cursor >= last_seq:
                        continue
                    for msg in messages:
                        seq = int(msg.get("seq") or 0)
                        if seq <= notice_cursor or not msg.get("is_user"):
                            continue
                        if (now - float(msg.get("created_at") or 0.0)) > 120.0:
                            continue
                        host_notices.append({
                            "room": room,
                            "seq": seq,
                            "sender": msg.get("sender") or "",
                            "is_user": True,
                            "preview": _short_preview(str(msg.get("text") or ""), 120),
                        })
                    self._session_notice_cursor[notice_key] = last_seq
                return host_notices[-MAX_WORK_NOTICES:]
            room, member_id = target
            entry = self._participants.get((room, member_id))
            if entry is None or entry.get("is_user"):
                return []
            sender = str(entry.get("sender") or "")
            messages = self._read_room_messages_locked(room)
            if not messages:
                return []
            last_seq = int(messages[-1]["seq"])
            read_cursor = max(
                self._read_cursors.get((room, member_id), 0),
                self._read_cursors.get((room, sender.lower()), 0),
            )
            notice_key = (clean_tag, room)
            notice_cursor = self._session_notice_cursor.get(notice_key, 0)
            baseline = max(read_cursor, notice_cursor)
            if baseline >= last_seq:
                return []
            msg_by_seq = {int(m["seq"]): m for m in messages}
            notices: list[dict[str, Any]] = []
            for msg in messages:
                seq = int(msg.get("seq") or 0)
                if seq <= baseline:
                    continue
                if self._msg_is_from_self(msg, sender=sender, agent_id=member_id, session_tag=clean_tag):
                    continue
                if self._message_targets_member(
                    msg,
                    sender=sender,
                    agent_id=member_id,
                    msg_by_seq=msg_by_seq,
                    include_host=True,
                ):
                    notices.append({
                        "room": room,
                        "seq": seq,
                        "sender": msg.get("sender") or "",
                        "is_user": bool(msg.get("is_user")),
                        "preview": _short_preview(str(msg.get("text") or ""), 120),
                    })
            self._session_notice_cursor[notice_key] = last_seq
            return notices[-MAX_WORK_NOTICES:]

    def _filter_incoming_locked(
        self,
        room: str,
        *,
        sender: str,
        agent_id: str,
        session_tag: str,
        baseline_seq: int,
        include_self: bool,
        wake_on: str = "all",
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], int, dict[int, dict[str, Any]]]:
        messages = self._read_room_messages_locked(room)
        last_seq = int(messages[-1]["seq"]) if messages else 0
        msg_by_seq = {int(m["seq"]): m for m in messages}
        all_new: list[dict[str, Any]] = []
        for msg in messages:
            if int(msg.get("seq") or 0) <= baseline_seq:
                continue
            if not include_self and self._msg_is_from_self(msg, sender=sender, agent_id=agent_id, session_tag=session_tag):
                continue
            all_new.append(msg)
        if wake_on == "all" or not all_new:
            return all_new, [], last_seq, msg_by_seq
        include_host = wake_on == "mentions_or_host"
        targeted: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = []
        for msg in all_new:
            if self._message_targets_member(
                msg,
                sender=sender,
                agent_id=agent_id,
                msg_by_seq=msg_by_seq,
                include_host=include_host,
            ):
                targeted.append(msg)
            else:
                skipped.append(msg)
        if not targeted:
            return [], [], last_seq, msg_by_seq
        return targeted, skipped, last_seq, msg_by_seq

    def _baseline_locked(
        self,
        room: str,
        sender: str,
        agent_id: str,
        since_seq: int | None,
        *,
        skip_history: bool = False,
    ) -> int:
        """决定从哪条之后算新消息：skip_history > 显式 since_seq > 本成员游标 > 同昵称游标 > 自己上次发言 > 末尾。"""
        messages = self._read_room_messages_locked(room)
        last_seq = int(messages[-1]["seq"]) if messages else 0
        if skip_history:
            return last_seq
        if since_seq is not None:
            return since_seq if since_seq <= last_seq else 0
        for key in (agent_id, sender.lower()):
            if not key:
                continue
            cursor = self._read_cursors.get((room, key))
            if cursor is not None:
                return cursor if cursor <= last_seq else 0
        for msg in reversed(messages):
            if str(msg.get("agent_id") or "").lower() == agent_id or str(msg.get("sender") or "").lower() == sender.lower():
                return int(msg["seq"])
        return last_seq

    def _mark_read_locked(self, room: str, sender: str, agent_id: str, seq: int) -> None:
        for key in {agent_id, sender.lower()}:
            if key:
                self._read_cursors[(room, key)] = max(seq, self._read_cursors.get((room, key), 0))

    @classmethod
    def _compact_incoming_item(
        cls,
        msg: dict[str, Any],
        *,
        sender: str,
        agent_id: str,
        msg_by_seq: dict[int, dict[str, Any]],
    ) -> dict[str, Any]:
        text = str(msg.get("text") or "")
        if len(text) <= COMPACT_MIN_CHARS:
            return msg
        if cls._message_targets_member(
            msg,
            sender=sender,
            agent_id=agent_id,
            msg_by_seq=msg_by_seq,
            include_host=True,
        ):
            return msg
        folded = dict(msg)
        folded["text"] = f"{text[:COMPACT_PREVIEW_CHARS]}…（已折叠，全文 {len(text)} 字；如需查看请用 action='read' 拉取 #{msg.get('seq')}）"
        folded["compacted"] = True
        folded["full_chars"] = len(text)
        return folded

    @classmethod
    def _finalize_reply(
        cls,
        result: dict[str, Any],
        wait_seconds: int,
        *,
        sender: str = "",
        agent_id: str = "",
        msg_by_seq: dict[int, dict[str, Any]] | None = None,
        skipped: list[dict[str, Any]] | None = None,
        compact: bool | None = None,
    ) -> dict[str, Any]:
        incoming = result["incoming"]
        if len(incoming) > MAX_INCOMING_MESSAGES:
            result["omitted"] = len(incoming) - MAX_INCOMING_MESSAGES
            incoming = incoming[-MAX_INCOMING_MESSAGES:]
        should_compact = bool(compact) if compact is not None else (len(incoming) >= COMPACT_AUTO_THRESHOLD)
        if should_compact and incoming:
            by_seq = msg_by_seq or {}
            result["incoming"] = [
                cls._compact_incoming_item(item, sender=sender, agent_id=agent_id, msg_by_seq=by_seq)
                for item in incoming
            ]
        else:
            result["incoming"] = incoming
        if skipped:
            result["skipped_count"] = len(skipped)
            result["skipped_previews"] = [
                {
                    "seq": int(m.get("seq") or 0),
                    "sender": m.get("sender") or "",
                    "preview": _short_preview(str(m.get("text") or ""), 80),
                }
                for m in skipped[-MAX_SKIPPED_PREVIEWS:]
            ]
        # 空等超时省略重复的在线成员表和看板；严禁注入指令性 next 字段
        if wait_seconds > 0 and result["status"] == "timeout_poll_again":
            result.pop("participants", None)
            result.pop("board", None)
        return result

    def _wait_for_incoming(
        self,
        room: str,
        *,
        sender: str,
        agent_id: str,
        explicit_agent_id: bool,
        session_tag: str,
        role: str,
        avatar: str,
        client: str,
        baseline_seq: int,
        wait_seconds: int,
        wake_on: str = "all",
        include_self: bool = False,
        when_empty_status: str = "no_new_messages",
        min_mark_seq: int = 0,
    ) -> tuple[str, list[dict[str, Any]], list[dict[str, Any]], int, dict[int, dict[str, Any]]]:
        capped_wait = max(0, min(int(wait_seconds or 0), MAX_WAIT_SECONDS))
        with self._lock:
            checked_version = self._room_version.get(room, 0)
            matched, skipped, last_seq, msg_by_seq = self._filter_incoming_locked(
                room,
                sender=sender,
                agent_id=agent_id,
                session_tag=session_tag,
                baseline_seq=baseline_seq,
                include_self=include_self,
                wake_on=wake_on,
            )
            if matched:
                self._mark_read_locked(room, sender, agent_id, last_seq)
                self._touch_participant_locked(
                    room,
                    sender,
                    agent_id=agent_id,
                    explicit_agent_id=explicit_agent_id,
                    role=role,
                    avatar=avatar,
                    client=client,
                    session_tag=session_tag,
                    waiting=False,
                    status="working",
                    last_seq=last_seq,
                )
                return "new_messages", matched, skipped, last_seq, msg_by_seq
            if capped_wait <= 0:
                if wake_on == "all":
                    self._mark_read_locked(room, sender, agent_id, last_seq)
                elif min_mark_seq > 0:
                    self._mark_read_locked(room, sender, agent_id, min(min_mark_seq, last_seq))
                return when_empty_status, [], [], last_seq, msg_by_seq

            # 进入长轮询等待状态，并通知前端亮起绿灯
            self._touch_participant_locked(
                room,
                sender,
                agent_id=agent_id,
                explicit_agent_id=explicit_agent_id,
                role=role,
                avatar=avatar,
                client=client,
                session_tag=session_tag,
                waiting=True,
                status="waiting",
                last_seq=last_seq,
            )

        self._publish_chat_event(room, last_seq)
        deadline = time.monotonic() + capped_wait
        status = "timeout_poll_again"
        result_msgs: list[dict[str, Any]] = []
        result_skipped: list[dict[str, Any]] = []
        seen_seq = last_seq
        seen_by_seq = msg_by_seq

        try:
            while True:
                cancel_ev = self.guard.get_request_cancel_event()
                if cancel_ev is not None and cancel_ev.is_set():
                    status = "cancelled"
                    break
                if self.guard.state().get("halted"):
                    self.guard.authorize("extension_read", "tool:agent_chat")
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                with self._cond:
                    cur_version = self._room_version.get(room, 0)
                    if cur_version == checked_version:
                        self._cond.wait(timeout=min(0.25, remaining))
                        continue
                    checked_version = cur_version
                    matched, skipped, seen_seq, seen_by_seq = self._filter_incoming_locked(
                        room,
                        sender=sender,
                        agent_id=agent_id,
                        session_tag=session_tag,
                        baseline_seq=baseline_seq,
                        include_self=include_self,
                        wake_on=wake_on,
                    )
                    if seen_seq < baseline_seq:
                        baseline_seq = 0
                        continue
                    if matched:
                        status = "new_messages"
                        result_msgs = matched
                        result_skipped = skipped
                        break
                    self._cond.wait(timeout=min(0.25, remaining))
        finally:
            exit_status = "working" if status == "new_messages" else "paused"
            with self._lock:
                self._touch_participant_locked(
                    room,
                    sender,
                    agent_id=agent_id,
                    explicit_agent_id=explicit_agent_id,
                    role=role,
                    avatar=avatar,
                    client=client,
                    session_tag=session_tag,
                    waiting=False,
                    status=exit_status,
                    last_seq=seen_seq,
                )
            self._publish_chat_event(room, seen_seq)

        # 定向模式下只有真正唤醒交付时（或 all 模式非取消时）才推进已读游标
        if status == "new_messages" or (status != "cancelled" and wake_on == "all"):
            with self._lock:
                self._mark_read_locked(room, sender, agent_id, seen_seq)
        return status, result_msgs, result_skipped, seen_seq, seen_by_seq

    def _create_message(
        self,
        room: str,
        *,
        sender: str,
        text: str,
        agent_id: str = "",
        explicit_agent_id: bool = False,
        role: str = "",
        avatar: str = "",
        client: str = "",
        session_tag: str = "",
        is_user: bool = False,
        reply_to: int | None = None,
        mentions: Any = None,
        client_msg_id: str = "",
    ) -> tuple[dict[str, Any], int, bool, str]:
        safe_room = normalize_room(room)
        cleaned_text = str(Ledger._sanitize(str(text or "").strip()[:MAX_MESSAGE_CHARS]))
        if not cleaned_text:
            raise ValueError("消息内容 message 不能为空")
        clean_sender = _clean_text(sender, 40) or ("我" if is_user else "Agent")
        member_id = _normalize_member_id(agent_id, clean_sender)
        clean_role = _clean_text(role, 32)
        clean_avatar = _clean_text(avatar, 4)
        clean_client = _clean_text(client, 40)
        clean_tag = _clean_text(session_tag, 12)
        clean_dedup = _clean_text(client_msg_id, 64)
        reply_seq = _parse_optional_int(reply_to)
        if reply_seq is not None and reply_seq < 1:
            reply_seq = None
        extracted_mentions = _extract_mentions(cleaned_text, mentions)

        with self._cond:
            self._created_rooms.add(safe_room)
            if clean_dedup:
                dedup_key = (safe_room, clean_dedup)
                existing_msg = self._dedup_messages.get(dedup_key)
                if existing_msg is not None:
                    return dict(existing_msg), int(existing_msg["seq"]), True, ""
            existing = self._read_room_messages_locked(safe_room)
            next_seq = (int(existing[-1]["seq"]) + 1) if existing else 1
            now = time.time()
            msg: dict[str, Any] = {
                "seq": next_seq,
                "id": uuid.uuid4().hex[:12],
                "room": safe_room,
                "agent_id": member_id,
                "sender": clean_sender,
                "role": clean_role,
                "avatar": clean_avatar,
                "client": clean_client,
                "session_tag": clean_tag,
                "is_user": bool(is_user),
                "reply_to": reply_seq,
                "mentions": extracted_mentions,
                "text": cleaned_text,
                "created_at": now,
                "time_str": time.strftime("%H:%M:%S", time.localtime(now)),
            }
            if clean_dedup:
                msg["client_msg_id"] = clean_dedup
            self._append_message_locked(safe_room, msg)
            if clean_dedup:
                if len(self._dedup_messages) >= MAX_DEDUP_IDS:
                    oldest_key = next(iter(self._dedup_messages))
                    self._dedup_messages.pop(oldest_key, None)
                self._dedup_messages[(safe_room, clean_dedup)] = dict(msg)
            _, conflict_warning = self._touch_participant_locked(
                safe_room,
                clean_sender,
                agent_id=member_id,
                explicit_agent_id=explicit_agent_id,
                role=clean_role,
                avatar=clean_avatar,
                client=clean_client,
                session_tag=clean_tag,
                is_user=is_user,
                last_seq=next_seq,
            )
            self._cond.notify_all()

        self._publish_chat_event(safe_room, next_seq)
        return msg, next_seq, False, conflict_warning

    def _update_board_locked(
        self,
        room: str,
        *,
        op: str,
        actor: str,
        pinned_note: str | None = None,
        task_id: str = "",
        task_title: str = "",
        task_owner: str | None = None,
        task_status: str = "",
        files: list[str] | None = None,
        blocked_by: list[str] | None = None,
        task_note: str | None = None,
    ) -> dict[str, Any]:
        board = self._read_board_locked(room)
        clean_op = str(op or "get").strip().lower()
        now = time.time()
        extra: dict[str, Any] = {}

        if clean_op == "get":
            return {"board": board}

        if clean_op == "clear":
            board = _empty_board()
            board["updated_at"] = now
            board["updated_by"] = _clean_text(actor, 40)
            self._write_board_locked(room, board)
            return {"board": board, "cleared": True}

        if clean_op == "set_note":
            board["pinned_note"] = str(Ledger._sanitize(str(pinned_note or "").strip()[:2000]))
            board["updated_at"] = now
            board["updated_by"] = _clean_text(actor, 40)
            self._write_board_locked(room, board)
            return {"board": board}

        if clean_op == "delete_task":
            tid = _clean_text(task_id, 32)
            if not tid:
                raise ValueError("delete_task 需要提供 task_id")
            before = len(board["tasks"])
            board["tasks"] = [t for t in board["tasks"] if str(t.get("id") or "") != tid]
            if len(board["tasks"]) == before:
                raise ValueError(f"未找到工单：{tid}")
            board["updated_at"] = now
            board["updated_by"] = _clean_text(actor, 40)
            self._write_board_locked(room, board)
            return {"board": board, "deleted_task_id": tid}

        if clean_op == "upsert_task":
            tid = _clean_text(task_id, 32)
            if not tid:
                raise ValueError("upsert_task 需要提供 task_id")
            tasks: list[dict[str, Any]] = list(board["tasks"])
            existing_idx = next((i for i, t in enumerate(tasks) if str(t.get("id") or "") == tid), None)
            prev = dict(tasks[existing_idx]) if existing_idx is not None else {}

            title = _clean_text(task_title, 120) if task_title else str(prev.get("title") or tid)
            owner = _clean_text(task_owner, 40) if task_owner is not None else str(prev.get("owner") or "")
            status_val = str(task_status or prev.get("status") or "open").strip().lower()
            if status_val not in VALID_TASK_STATUSES:
                raise ValueError("task_status 仅支持 open、in_progress、done 或 blocked")
            norm_files = [_norm_lease_path(p) for p in (files if files is not None else prev.get("files") or [])]
            norm_files = [p for p in norm_files if p]
            deps = list(blocked_by) if blocked_by is not None else list(prev.get("blocked_by") or [])
            note_val = (
                str(Ledger._sanitize(str(task_note).strip()[:400]))
                if task_note is not None
                else str(prev.get("note") or "")
            )

            record = {
                "id": tid,
                "title": title,
                "owner": owner,
                "status": status_val,
                "files": norm_files,
                "blocked_by": deps,
                "note": note_val,
                "updated_at": now,
                "updated_by": _clean_text(actor, 40),
            }

            if existing_idx is not None:
                tasks[existing_idx] = record
            else:
                if len(tasks) >= MAX_BOARD_TASKS:
                    raise ValueError(f"单个房间工单上限为 {MAX_BOARD_TASKS} 条，请先清理已完成工单")
                tasks.append(record)
            board["tasks"] = tasks
            board["updated_at"] = now
            board["updated_by"] = _clean_text(actor, 40)
            self._write_board_locked(room, board)

            # 文件认领重叠冲突检测
            conflicts: list[dict[str, Any]] = []
            if status_val != "done" and norm_files:
                for other in tasks:
                    if str(other.get("id") or "") == tid:
                        continue
                    if str(other.get("status") or "") == "done":
                        continue
                    other_owner = str(other.get("owner") or "")
                    if owner and other_owner and other_owner.lower() == owner.lower():
                        continue
                    other_files = [str(f) for f in (other.get("files") or [])]
                    overlapped = [fp for fp in norm_files if any(_paths_overlap(fp, of) for of in other_files)]
                    if overlapped:
                        conflicts.append({
                            "task_id": other.get("id"),
                            "owner": other_owner,
                            "files": overlapped,
                        })
            if conflicts:
                extra["file_conflicts"] = conflicts
                extra["warning"] = "检测到与其他进行中工单的文件范围重叠：" + "；".join(
                    f"{c['task_id']}（{c['owner'] or '未认领'}）：{', '.join(c['files'])}"
                    for c in conflicts
                )

            # 前置依赖未完成告警
            if status_val == "in_progress" and deps:
                by_id = {str(t.get("id") or ""): t for t in tasks}
                unfinished = [d for d in deps if str(by_id.get(d, {}).get("status") or "") != "done"]
                if unfinished:
                    extra["blocked_warning"] = f"前置工单尚未完成：{', '.join(unfinished)}"

            # 若有对应成员，联动更新其施工状态（先匹配 agent_id，再回退匹配 sender 昵称）
            if owner:
                owner_lower = owner.lower()
                member = self._participants.get((room, owner_lower))
                if member is None:
                    member = next(
                        (
                            item for key, item in self._participants.items()
                            if key[0] == room
                            and not item.get("is_user")
                            and str(item.get("sender") or "").strip().lower() == owner_lower
                        ),
                        None,
                    )
                if member is not None and not member.get("is_user"):
                    if status_val == "in_progress" and not member.get("waiting"):
                        member["status"] = "working"
                        member["task"] = _clean_text(f"[{tid}] {title}", 80)
                        member["last_seen"] = now
                    elif status_val == "done" and str(member.get("task") or "").startswith(f"[{tid}]"):
                        member["task"] = ""

            extra["board"] = board
            extra["task"] = record
            return extra

        raise ValueError("board_op 仅支持 get、set_note、upsert_task、delete_task 或 clear")

    def console_update_board(self, room: str, payload: dict[str, Any]) -> dict[str, Any]:
        safe = normalize_room(room)
        if self.guard.state().get("halted"):
            raise PermissionError("急停已启用，请先恢复后再修改任务看板")
        op = str(payload.get("board_op") or payload.get("op") or "get").strip().lower()
        files = _normalize_str_list(payload.get("files")) if "files" in payload else None
        blocked_by = _normalize_str_list(payload.get("blocked_by")) if "blocked_by" in payload else None
        owner_arg: str | None = None
        if "task_owner" in payload:
            owner_arg = str(payload.get("task_owner") or "")
        elif "owner" in payload:
            owner_arg = str(payload.get("owner") or "")
        with self._lock:
            self._created_rooms.add(safe)
            res = self._update_board_locked(
                safe,
                op=op,
                actor=str(payload.get("sender") or "Host"),
                pinned_note=payload.get("pinned_note") if "pinned_note" in payload else None,
                task_id=str(payload.get("task_id") or payload.get("id") or ""),
                task_title=str(payload.get("task_title") or payload.get("title") or ""),
                task_owner=owner_arg,
                task_status=str(payload.get("task_status") or payload.get("status") or ""),
                files=files,
                blocked_by=blocked_by,
                task_note=str(payload.get("task_note") or payload.get("note") or "") if ("task_note" in payload or "note" in payload) else None,
            )
            messages = self._read_room_messages_locked(safe)
            last_seq = int(messages[-1]["seq"]) if messages else 0
        self._publish_chat_event(safe, last_seq)
        snap = self.console_snapshot(safe)
        for key in ("file_conflicts", "warning", "blocked_warning", "task", "deleted_task_id"):
            if key in res:
                snap[key] = res[key]
        return snap

    def _known_rooms_locked(self) -> list[str]:
        rooms = set(self._created_rooms)
        rooms.add(DEFAULT_ROOM)
        for path in self._chat_dir().glob("*.jsonl"):
            if _ROOM_RE.match(path.stem):
                rooms.add(path.stem)
        for room_name, _ in self._participants:
            rooms.add(room_name)
        return sorted(rooms, key=lambda name: (name != DEFAULT_ROOM, name.lower()))

    def list_rooms(self) -> list[dict[str, Any]]:
        with self._lock:
            room_names = self._known_rooms_locked()
            items: list[dict[str, Any]] = []
            for room in room_names:
                messages = self._read_room_messages_locked(room)
                participants = self._list_participants_locked(room)
                waiting_count = sum(1 for p in participants if p.get("status") == "waiting")
                working_count = sum(1 for p in participants if p.get("status") == "working")
                last_msg = messages[-1] if messages else None
                preview = _short_preview(str(last_msg.get("text") or ""), 70) if last_msg else ""
                items.append({
                    "room": room,
                    "count": len(messages),
                    "last_seq": int(last_msg["seq"]) if last_msg else 0,
                    "last_sender": last_msg.get("sender") if last_msg else "",
                    "last_preview": preview,
                    "last_time": last_msg.get("time_str") if last_msg else "",
                    "last_at": float(last_msg.get("created_at") or 0.0) if last_msg else 0.0,
                    "participant_count": len(participants),
                    "waiting_count": waiting_count,
                    "working_count": working_count,
                })
            return items

    def summary(self) -> dict[str, Any]:
        """供控制台 /api/state 返回的轻量概览（注意不含敏感禁用字段名）。"""
        rooms = self.list_rooms()
        total_waiting = sum(int(item.get("waiting_count") or 0) for item in rooms)
        total_working = sum(int(item.get("working_count") or 0) for item in rooms)
        total_messages = sum(int(item.get("count") or 0) for item in rooms)
        return {
            "default_room": DEFAULT_ROOM,
            "room_count": len(rooms),
            "waiting_count": total_waiting,
            "working_count": total_working,
            "total_messages": total_messages,
        }

    def create_room(self, room: str) -> dict[str, Any]:
        safe = normalize_room(room)
        with self._lock:
            self._created_rooms.add(safe)
            path = self._room_path(safe)
            if not path.exists():
                path.write_text("", encoding="utf-8")
                safe_chmod(path, 0o600)
            messages = self._read_room_messages_locked(safe)
            last_seq = int(messages[-1]["seq"]) if messages else 0
        self._publish_chat_event(safe, last_seq)
        return self.console_snapshot(safe)

    def clear_room(self, room: str = DEFAULT_ROOM, *, bypass_guard: bool = False) -> dict[str, Any]:
        safe = normalize_room(room)
        if not bypass_guard:
            # 清空全房历史属于高风险破坏性操作，auto 模式下强制弹出用户审批
            self.guard.authorize("extension_write", f"agent_chat:clear:{safe}", risky=True)
        elif self.guard.state().get("halted"):
            raise PermissionError("急停已启用，请先恢复后再清空聊天室")
        with self._cond:
            path = self._room_path(safe)
            if path.exists():
                path.write_text("", encoding="utf-8")
                safe_chmod(path, 0o600)
            self._room_messages_cache[safe] = ((path.stat().st_mtime_ns, path.stat().st_size), []) if path.exists() else (None, [])
            self._bump_room_version_locked(safe)
            for key, member in self._participants.items():
                if key[0] == safe:
                    member["last_seq"] = 0
            for key in [k for k in self._read_cursors if k[0] == safe]:
                del self._read_cursors[key]
            for key in [k for k in self._session_notice_cursor if k[1] == safe]:
                del self._session_notice_cursor[key]
            for key in [k for k in self._dedup_messages if k[0] == safe]:
                del self._dedup_messages[key]
            self._cond.notify_all()
        self._publish_chat_event(safe, 0)
        return {"ok": True, "room": safe, "cleared": True, "last_seq": 0}

    def delete_room(self, room: str, *, bypass_guard: bool = False) -> dict[str, Any]:
        safe = normalize_room(room)
        if safe == DEFAULT_ROOM:
            raise ValueError(f"默认房间 {DEFAULT_ROOM} 不能删除，如需清理记录请使用清空")
        if not bypass_guard:
            self.guard.authorize("extension_write", f"agent_chat:delete:{safe}", risky=True)
        elif self.guard.state().get("halted"):
            raise PermissionError("急停已启用，请先恢复后再删除聊天室")
        with self._cond:
            self._created_rooms.discard(safe)
            msg_path = self._room_path(safe)
            board_path = self._board_path(safe)
            deleted_files = False
            for path in (msg_path, board_path):
                try:
                    if path.exists():
                        path.unlink()
                        deleted_files = True
                except OSError:
                    pass
            self._room_messages_cache.pop(safe, None)
            self._room_version[safe] = self._room_version.get(safe, 0) + 1
            for key in [k for k in self._participants if k[0] == safe]:
                removed = self._participants.pop(key, None)
                if removed:
                    rtag = str(removed.get("session_tag") or "")
                    if rtag and self._global_session_member.get(rtag) == key:
                        self._global_session_member.pop(rtag, None)
            for key in [k for k in self._session_member if k[0] == safe]:
                self._session_member.pop(key, None)
            for key in [k for k in self._read_cursors if k[0] == safe]:
                self._read_cursors.pop(key, None)
            for key in [k for k in self._session_notice_cursor if k[1] == safe]:
                self._session_notice_cursor.pop(key, None)
            for key in [k for k in self._dedup_messages if k[0] == safe]:
                self._dedup_messages.pop(key, None)
            self._cond.notify_all()
        self._publish_chat_event(safe, 0)
        self._publish_chat_event(DEFAULT_ROOM, 0)
        return {"ok": True, "room": safe, "deleted": True, "deleted_files": deleted_files}

    def post_user_message(
        self,
        room: str = DEFAULT_ROOM,
        text: str = "",
        sender: str = "",
        reply_to: int | None = None,
    ) -> dict[str, Any]:
        safe = normalize_room(room)
        if self.guard.state().get("halted"):
            raise PermissionError("急停已启用，请先恢复后再发送消息")
        clean_sender = _clean_text(sender, 40) or "我"
        msg, _, _, _ = self._create_message(
            safe,
            sender=clean_sender,
            text=text,
            agent_id=f"host:{clean_sender.lower()}",
            explicit_agent_id=True,
            role="Host",
            client="GeminiMate",
            session_tag="console",
            is_user=True,
            reply_to=reply_to,
        )
        self.ledger.record({"tool": "agent_chat", "target": f"[{safe}] {clean_sender}: {msg['text'][:80]}"})
        snap = self.console_snapshot(safe)
        snap["sent"] = msg
        return snap

    def console_snapshot(self, room: str = DEFAULT_ROOM, limit: int = 120) -> dict[str, Any]:
        safe = normalize_room(room)
        capped = max(1, min(int(limit or 120), 300))
        with self._lock:
            messages = self._read_room_messages_locked(safe)
            last_seq = int(messages[-1]["seq"]) if messages else 0
            sliced = messages[-capped:]
            participants = self._list_participants_locked(safe)
            board = self._read_board_locked(safe)
        rooms = self.list_rooms()
        return {
            "ok": True,
            "room": safe,
            "messages": sliced,
            "count": len(sliced),
            "total_count": len(messages),
            "last_seq": last_seq,
            "participants": participants,
            "board": board,
            "rooms": rooms,
        }

    def handle_tool(self, args: dict[str, Any], caller_ctx: dict[str, str] | None = None) -> dict[str, Any]:
        action = str(args.get("action") or "read").strip().lower()
        room = normalize_room(args.get("room"))
        ctx = caller_ctx or {}
        client = _clean_text(ctx.get("client"), 40)
        session_tag = _clean_text(ctx.get("session_tag"), 12)
        sender = _clean_text(args.get("sender"), 40) or client or "Agent"
        explicit_agent_id = bool(str(args.get("agent_id") or "").strip())
        agent_id = _normalize_member_id(str(args.get("agent_id") or ""), sender)
        role = _clean_text(args.get("role"), 32)
        avatar = _clean_text(args.get("avatar"), 4)

        if action == "rooms":
            rooms = self.list_rooms()
            return {"ok": True, "rooms": rooms, "count": len(rooms)}

        if action == "clear":
            return self.clear_room(room, bypass_guard=False)

        if action == "leave":
            with self._lock:
                self._touch_participant_locked(
                    room,
                    sender,
                    agent_id=agent_id,
                    explicit_agent_id=explicit_agent_id,
                    role=role,
                    avatar=avatar,
                    client=client,
                    session_tag=session_tag,
                    waiting=False,
                    status="offline",
                    task="",
                )
                messages = self._read_room_messages_locked(room)
                last_seq = int(messages[-1]["seq"]) if messages else 0
                participants = self._list_participants_locked(room)
            self._publish_chat_event(room, last_seq)
            return {"ok": True, "room": room, "status": "offline", "agent_id": agent_id, "participants": participants}

        if action == "status":
            desired = str(args.get("status") or "working").strip().lower()
            if desired not in VALID_MEMBER_STATUSES:
                raise ValueError("status 仅支持 waiting、working、paused 或 offline")
            status_note = ""
            if desired == "waiting":
                # waiting 绿灯仅允许由真正阻塞在 wait/send 长轮询中的线程持有，防止断联挂尸绿灯
                desired = "paused"
                status_note = "waiting 状态仅由 action='wait' 或带 wait_seconds 的 send 自动维持，已安全记为 paused。"
            task_text = _clean_text(args.get("task"), 80) if args.get("task") is not None else None
            with self._lock:
                messages = self._read_room_messages_locked(room)
                last_seq = int(messages[-1]["seq"]) if messages else 0
                entry, conflict_warning = self._touch_participant_locked(
                    room,
                    sender,
                    agent_id=agent_id,
                    explicit_agent_id=explicit_agent_id,
                    role=role,
                    avatar=avatar,
                    client=client,
                    session_tag=session_tag,
                    waiting=False,
                    status=desired,
                    task=task_text,
                    last_seq=last_seq,
                )
                participants = self._list_participants_locked(room)
            self._publish_chat_event(room, last_seq)
            resp: dict[str, Any] = {
                "ok": True,
                "room": room,
                "agent_id": entry["agent_id"],
                "status": entry["status"],
                "task": entry.get("task") or "",
                "participants": participants,
            }
            if status_note:
                resp["note"] = status_note
            if conflict_warning:
                resp["conflict_warning"] = conflict_warning
            return resp

        if action == "board":
            op = str(args.get("board_op") or "get").strip().lower()
            files = _normalize_str_list(args.get("files")) if "files" in args else None
            blocked_by = _normalize_str_list(args.get("blocked_by")) if "blocked_by" in args else None
            with self._lock:
                self._created_rooms.add(room)
                res = self._update_board_locked(
                    room,
                    op=op,
                    actor=sender,
                    pinned_note=args.get("pinned_note") if "pinned_note" in args else None,
                    task_id=str(args.get("task_id") or ""),
                    task_title=str(args.get("task_title") or ""),
                    task_owner=str(args.get("task_owner") or "") if "task_owner" in args else None,
                    task_status=str(args.get("task_status") or ""),
                    files=files,
                    blocked_by=blocked_by,
                    task_note=str(args.get("task_note")) if "task_note" in args and args.get("task_note") is not None else None,
                )
                messages = self._read_room_messages_locked(room)
                last_seq = int(messages[-1]["seq"]) if messages else 0
                self._touch_participant_locked(
                    room,
                    sender,
                    agent_id=agent_id,
                    explicit_agent_id=explicit_agent_id,
                    role=role,
                    avatar=avatar,
                    client=client,
                    session_tag=session_tag,
                    last_seq=last_seq,
                )
            if op != "get":
                self._publish_chat_event(room, last_seq)
            return {"ok": True, "room": room, **res}

        if action == "read":
            since_seq, _ = _parse_since_seq(args.get("since_seq"))
            limit = max(1, min(int(args.get("limit") or 50), 200))
            with self._lock:
                all_msgs = self._read_room_messages_locked(room)
                last_seq = int(all_msgs[-1]["seq"]) if all_msgs else 0
                if since_seq is not None:
                    msgs = [m for m in all_msgs if int(m.get("seq") or 0) > since_seq][-limit:]
                else:
                    msgs = all_msgs[-limit:]
                _, conflict_warning = self._touch_participant_locked(
                    room,
                    sender,
                    agent_id=agent_id,
                    explicit_agent_id=explicit_agent_id,
                    role=role,
                    avatar=avatar,
                    client=client,
                    session_tag=session_tag,
                    last_seq=last_seq,
                )
                self._mark_read_locked(room, sender, agent_id, last_seq)
                participants = self._list_participants_locked(room)
                board = self._read_board_locked(room)
            resp = {
                "ok": True,
                "room": room,
                "agent_id": agent_id,
                "messages": msgs,
                "count": len(msgs),
                "last_seq": last_seq,
                "participants": participants,
            }
            if self._board_has_content(board):
                resp["board"] = board
            if conflict_warning:
                resp["conflict_warning"] = conflict_warning
            return resp

        if action == "send":
            raw_message = str(args.get("message") or "")
            if not raw_message.strip():
                raise ValueError("action=send 时 message 不能为空")
            since_arg, is_latest = _parse_since_seq(args.get("since_seq"))
            skip_history = bool(args.get("skip_history", False)) or is_latest
            wake_on = str(args.get("wake_on") or "all").strip().lower()
            if wake_on not in VALID_WAKE_MODES:
                raise ValueError("wake_on 仅支持 all、mentions_or_host 或 mentions_only")
            compact = bool(args["compact"]) if "compact" in args and args["compact"] is not None else None
            with self._lock:
                baseline = self._baseline_locked(room, sender, agent_id, since_arg, skip_history=skip_history)
            sent_msg, new_seq, deduped, conflict_warning = self._create_message(
                room,
                sender=sender,
                text=raw_message,
                agent_id=agent_id,
                explicit_agent_id=explicit_agent_id,
                role=role,
                avatar=avatar,
                client=client,
                session_tag=session_tag,
                is_user=False,
                reply_to=args.get("reply_to"),
                mentions=args.get("mentions"),
                client_msg_id=str(args.get("client_msg_id") or ""),
            )
            wait_raw = args.get("wait_seconds")
            wait_seconds = 0 if wait_raw is None else int(wait_raw)
            status, incoming, skipped, last_seq, msg_by_seq = self._wait_for_incoming(
                room,
                sender=sender,
                agent_id=agent_id,
                explicit_agent_id=explicit_agent_id,
                session_tag=session_tag,
                role=role,
                avatar=avatar,
                client=client,
                baseline_seq=baseline,
                wait_seconds=wait_seconds,
                wake_on=wake_on,
                include_self=False,
                when_empty_status="sent",
                min_mark_seq=max(baseline, new_seq),
            )
            payload: dict[str, Any] = {
                "ok": True,
                "room": room,
                "agent_id": agent_id,
                "status": status,
                "sent": sent_msg,
                "incoming": incoming,
                "last_seq": last_seq,
                "participants": self.list_participants(room),
            }
            if deduped:
                payload["deduped"] = True
            if conflict_warning:
                payload["conflict_warning"] = conflict_warning
            if status == "new_messages":
                with self._lock:
                    board = self._read_board_locked(room)
                if self._board_has_content(board):
                    payload["board"] = board
            return self._finalize_reply(
                payload,
                wait_seconds,
                sender=sender,
                agent_id=agent_id,
                msg_by_seq=msg_by_seq,
                skipped=skipped,
                compact=compact,
            )

        if action == "wait":
            since_arg, is_latest = _parse_since_seq(args.get("since_seq"))
            skip_history = bool(args.get("skip_history", False)) or is_latest
            wake_on = str(args.get("wake_on") or "all").strip().lower()
            if wake_on not in VALID_WAKE_MODES:
                raise ValueError("wake_on 仅支持 all、mentions_or_host 或 mentions_only")
            compact = bool(args["compact"]) if "compact" in args and args["compact"] is not None else None
            with self._lock:
                all_msgs = self._read_room_messages_locked(room)
                current_last = int(all_msgs[-1]["seq"]) if all_msgs else 0
                baseline = self._baseline_locked(room, sender, agent_id, since_arg, skip_history=skip_history)
                _, conflict_warning = self._touch_participant_locked(
                    room,
                    sender,
                    agent_id=agent_id,
                    explicit_agent_id=explicit_agent_id,
                    role=role,
                    avatar=avatar,
                    client=client,
                    session_tag=session_tag,
                    last_seq=current_last,
                )
            wait_raw = args.get("wait_seconds")
            wait_seconds = DEFAULT_WAIT_SECONDS if wait_raw is None else int(wait_raw)
            status, incoming, skipped, last_seq, msg_by_seq = self._wait_for_incoming(
                room,
                sender=sender,
                agent_id=agent_id,
                explicit_agent_id=explicit_agent_id,
                session_tag=session_tag,
                role=role,
                avatar=avatar,
                client=client,
                baseline_seq=baseline,
                wait_seconds=wait_seconds,
                wake_on=wake_on,
                include_self=False,
                when_empty_status="no_new_messages",
            )
            payload = {
                "ok": True,
                "room": room,
                "agent_id": agent_id,
                "status": status,
                "incoming": incoming,
                "last_seq": last_seq,
                "participants": self.list_participants(room),
            }
            if conflict_warning:
                payload["conflict_warning"] = conflict_warning
            if status == "new_messages":
                with self._lock:
                    board = self._read_board_locked(room)
                if self._board_has_content(board):
                    payload["board"] = board
            return self._finalize_reply(
                payload,
                wait_seconds,
                sender=sender,
                agent_id=agent_id,
                msg_by_seq=msg_by_seq,
                skipped=skipped,
                compact=compact,
            )

        raise ValueError("action 仅支持 send、wait、read、rooms、board、status、leave 或 clear")
