"""本地活动流水与账本聚合。"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from collections import Counter, defaultdict
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from .platform_compat import safe_chmod
from .storage import data_root


SECRET_PATTERN = re.compile(r"(?i)(bearer\s+|token[=:]\s*|password[=:]\s*)([^\s,;]+)")


class Ledger:
    MAX_FILE_BYTES = 20 * 1024 * 1024

    def __init__(self, *, max_bytes: int | None = None):
        self.path = data_root() / "events.jsonl"
        self.max_bytes = max_bytes
        self._lock = threading.Lock()
        self._cache_sig: tuple[int, int] | None = None
        self._cache_items: list[dict[str, Any]] = []

    def _effective_max_bytes(self) -> int:
        if self.max_bytes is not None:
            return max(1, int(self.max_bytes))
        raw = os.environ.get("GEMINIMATE_LEDGER_MAX_BYTES", "").strip()
        if raw:
            try:
                parsed = int(raw)
                if parsed > 0:
                    return parsed
            except ValueError:
                pass
        return max(1, int(self.MAX_FILE_BYTES))

    def _rotate_locked(self) -> Path | None:
        if not self.path.exists():
            return None
        stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime())
        for _ in range(8):
            suffix = os.urandom(3).hex()
            archive_path = self.path.parent / f"events-{stamp}-{suffix}.jsonl"
            if not archive_path.exists():
                break
        os.replace(self.path, archive_path)
        safe_chmod(archive_path, 0o600)
        fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        os.close(fd)
        safe_chmod(self.path, 0o600)
        self._cache_sig = None
        self._cache_items = []
        return archive_path

    def _load_all_locked(self) -> list[dict[str, Any]]:
        try:
            st = self.path.stat()
        except FileNotFoundError:
            self._cache_sig = None
            self._cache_items = []
            return []
        sig = (st.st_mtime_ns, st.st_size)
        if self._cache_sig == sig:
            return self._cache_items
        items: list[dict[str, Any]] = []
        try:
            with self.path.open("r", encoding="utf-8", errors="replace") as handle:
                for line in handle:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        item = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(item, dict):
                        items.append(item)
        except FileNotFoundError:
            self._cache_sig = None
            self._cache_items = []
            return []
        self._cache_sig = sig
        self._cache_items = items
        return items

    @staticmethod
    def _is_failed(item: dict[str, Any]) -> bool:
        if item.get("denied") or item.get("rolled_back"):
            return False
        if item.get("isError") is True or bool(item.get("error")):
            return True
        if item.get("timed_out"):
            return True
        status = str(item.get("status") or "").strip().lower()
        if status in {"failed", "error", "timed_out", "killed", "cancelled"}:
            return True
        if item.get("ok") is False:
            return True
        exit_code = item.get("exit_code")
        if isinstance(exit_code, int) and exit_code != 0:
            return True
        return False

    @staticmethod
    def result_status(result: Any) -> str:
        if not isinstance(result, dict):
            return "completed"
        if Ledger._is_failed(result):
            return "failed"
        status = str(result.get("status") or "").strip().lower()
        if status in {"running", "pending", "unknown"}:
            return status
        return "completed"

    @staticmethod
    def _event_status(item: dict[str, Any]) -> str:
        if item.get("denied"):
            return "已拦截"
        if item.get("rolled_back"):
            return "已还原"
        if item.get("timed_out") or str(item.get("status") or "").lower() == "timed_out":
            return "超时"
        if Ledger._is_failed(item):
            exit_code = item.get("exit_code")
            return f"失败(退出码 {exit_code})" if isinstance(exit_code, int) else "失败"

        status = str(item.get("status") or "").strip().lower()
        if status in {"running", "pending"}:
            return "进行中"
        if status == "unknown":
            return "结果未知"
        if status in {"completed", "success", "succeeded", "ok"}:
            return "成功"
        if isinstance(item.get("exit_code"), int) or item.get("ok") is True:
            return "成功"

        tool = str(item.get("tool") or "")
        target = str(item.get("target") or "")
        if tool in {"read", "write", "edit", "restore", "skills"}:
            return "成功"
        return "结果未知"

    @staticmethod
    def _sanitize(value: Any) -> Any:
        if isinstance(value, str):
            return SECRET_PATTERN.sub(r"\1[已隐藏]", value)
        if isinstance(value, dict):
            return {key: Ledger._sanitize(item) for key, item in value.items()}
        if isinstance(value, list):
            return [Ledger._sanitize(item) for item in value]
        return value

    def _record_locked(self, event: dict[str, Any]) -> dict[str, Any]:
        item = self._sanitize({"timestamp": time.time(), **event})
        line = json.dumps(item, ensure_ascii=False) + "\n"
        line_bytes = len(line.encode("utf-8"))
        threshold = self._effective_max_bytes()
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            current_size = self.path.stat().st_size
        except FileNotFoundError:
            current_size = 0
        if current_size > 0 and current_size + line_bytes > threshold:
            self._rotate_locked()
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(line)
            handle.flush()
        self._cache_sig = None
        safe_chmod(self.path, 0o600)
        return item

    def record(self, event: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            return self._record_locked(event)

    def _find_in_latest_archive_locked(self, event_id: str) -> dict[str, Any] | None:
        candidates: list[tuple[int, str, Path]] = []
        try:
            for path in self.path.parent.glob("events-*.jsonl"):
                if path.is_symlink():
                    continue
                try:
                    st = path.stat()
                except OSError:
                    continue
                candidates.append((st.st_mtime_ns, path.name, path))
        except OSError:
            return None
        if not candidates:
            return None
        candidates.sort(key=lambda row: (row[0], row[1]), reverse=True)
        latest_archive = candidates[0][2]
        matched: dict[str, Any] | None = None
        try:
            with latest_archive.open("r", encoding="utf-8", errors="replace") as handle:
                for line in handle:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        item = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(item, dict) and item.get("event_id") == event_id:
                        matched = item
        except OSError:
            return None
        return matched

    def update(self, event_id: str, changes: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            history = list(self._load_all_locked())
            current = next((item for item in reversed(history) if item.get("event_id") == event_id), None)
            if current is None:
                current = self._find_in_latest_archive_locked(event_id)
            if current is None:
                payload = {**changes, "event_id": event_id}
            else:
                payload = {**current, **changes, "event_id": event_id, "timestamp": current.get("timestamp", time.time())}
            return self._record_locked(payload)

    def events(self, limit: int | None = 1000, query: str = "", category: str = "all") -> list[dict[str, Any]]:
        with self._lock:
            all_items = list(self._load_all_locked())
        merged = []
        event_positions: dict[str, int] = {}
        for item in all_items:
            event_id = item.get("event_id")
            if event_id:
                event_id = str(event_id)
                if event_id in event_positions:
                    merged[event_positions[event_id]] = item
                    continue
                event_positions[event_id] = len(merged)
            merged.append(item)
        term = (query or "").strip().lower()
        cat = (category or "all").strip().lower()
        output = []
        for item in merged:
            tool = str(item.get("tool") or "")
            if cat == "write" and tool not in {"write", "edit", "restore"}:
                continue
            elif cat == "failed" and not self._is_failed(item):
                continue
            elif cat not in {"all", "write", "failed"} and tool != cat:
                continue
            if term:
                haystack = " ".join(
                    str(item.get(field) or "")
                    for field in ("tool", "target", "reason", "workspace", "status")
                ).lower()
                if term not in haystack:
                    continue
            output.append(item)
        return output if limit is None else output[-max(1, int(limit)) :]

    def export_markdown(self, period: str = "7d", limit: int = 80) -> str:
        summary, events = self._period_snapshot(period)
        recent = events[-max(1, int(limit)) :]
        lines = [
            "# GeminiMate 工作报告",
            "",
            f"- 统计周期：`{summary['period']}`",
            f"- 总调用次数：{summary['calls']}",
            f"- 净增删行数：{summary['net_lines']:+d}（+{summary['added']} / -{summary['removed']}）",
            f"- 累计耗时：{round(summary['duration_ms'] / 1000, 1)}s",
            f"- 失败 / 超时：{summary['failed']}",
            f"- 安全拦截 / 还原：{summary['denied']} / {summary['rolled_back']}",
            "",
            "## 最近操作记录",
            "",
        ]
        if not recent:
            lines.append("暂无操作记录。")
        else:
            for item in reversed(recent):
                when = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(float(item.get("timestamp", 0))))
                tool = item.get("tool") or "system"
                target = str(item.get("target") or "").replace("\n", " ")[:120]
                status = self._event_status(item)
                lines.append(f"- `{when}` · **{tool}** (`{status}`) · `{target}`")
        return "\n".join(lines) + "\n"

    def aggregate(self, period: str = "7d") -> dict[str, Any]:
        return self._period_snapshot(period)[0]

    def _period_snapshot(self, period: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        # 总数和明细共用一次读取，避免导出时插入新记录导致两者不一致。
        history = self.events(limit=None)
        now = time.time()
        cutoff = {"7d": now - 7 * 86400, "30d": now - 30 * 86400}.get(period, 0)
        events = [item for item in history if item.get("timestamp", 0) >= cutoff]
        calls = Counter(item.get("tool", "system") for item in events)
        daily: dict[str, int] = defaultdict(int)
        projects: Counter[str] = Counter()
        slow_commands = []
        added = removed = denied = rolled_back = failed = total_duration = 0
        # 趋势图固定显示本地最近 14 个自然日，独立于上方统计周期。
        today = date.fromtimestamp(now)
        first_day = today - timedelta(days=13)
        for item in history:
            day = date.fromtimestamp(float(item.get("timestamp", 0)))
            if first_day <= day <= today:
                daily[day.isoformat()] += 1
        for item in events:
            stamp = float(item.get("timestamp", now))
            projects[item.get("workspace") or "未选择项目"] += int(item.get("added", 0)) + int(item.get("removed", 0))
            added += int(item.get("added", 0))
            removed += int(item.get("removed", 0))
            total_duration += int(item.get("duration_ms") or 0)
            denied += int(bool(item.get("denied")))
            rolled_back += int(bool(item.get("rolled_back")))
            failed += int(self._is_failed(item))
            if item.get("tool") in {"bash", "remote_ssh"}:
                entry: dict[str, Any] = {
                    "tool": item.get("tool"),
                    "command": item.get("target", ""),
                    "duration_ms": int(item.get("duration_ms") or 0),
                    "timestamp": stamp,
                }
                if isinstance(item.get("exit_code"), int):
                    entry["exit_code"] = item["exit_code"]
                slow_commands.append(entry)
        days = []
        for offset in range(13, -1, -1):
            day = (today - timedelta(days=offset)).isoformat()
            days.append({"date": day, "count": daily.get(day, 0)})
        return {
            "period": period,
            "calls": sum(calls.values()),
            "tools": dict(calls),
            "added": added,
            "removed": removed,
            "net_lines": added - removed,
            "duration_ms": total_duration,
            "failed": failed,
            "denied": denied,
            "rolled_back": rolled_back,
            "daily": days,
            "projects": [{"workspace": name, "lines": count} for name, count in projects.most_common()],
            "slow_commands": sorted(slow_commands, key=lambda item: item["duration_ms"], reverse=True)[:10],
        }, events
