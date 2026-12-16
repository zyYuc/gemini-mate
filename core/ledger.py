"""本地活动流水与账本聚合。"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from .platform_compat import safe_chmod
from .storage import data_root


SECRET_PATTERN = re.compile(r"(?i)(bearer\s+|token[=:]\s*|password[=:]\s*)([^\s,;]+)")


class Ledger:
    def __init__(self):
        self.path = data_root() / "events.jsonl"
        self._lock = threading.Lock()

    @staticmethod
    def _sanitize(value: Any) -> Any:
        if isinstance(value, str):
            return SECRET_PATTERN.sub(r"\1[已隐藏]", value)
        if isinstance(value, dict):
            return {key: Ledger._sanitize(item) for key, item in value.items()}
        if isinstance(value, list):
            return [Ledger._sanitize(item) for item in value]
        return value

    def record(self, event: dict[str, Any]) -> dict[str, Any]:
        item = self._sanitize({"timestamp": time.time(), **event})
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with self._lock, self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(item, ensure_ascii=False) + "\n")
            handle.flush()
        safe_chmod(self.path, 0o600)
        return item

    def events(self, limit: int = 1000, query: str = "", category: str = "all") -> list[dict[str, Any]]:
        try:
            with self.path.open("r", encoding="utf-8") as handle:
                lines = handle.readlines()
        except FileNotFoundError:
            return []
        term = (query or "").strip().lower()
        cat = (category or "all").strip().lower()
        output = []
        for line in lines:
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(item, dict):
                continue
            tool = str(item.get("tool") or "")
            if cat == "write" and tool not in {"write", "edit", "restore"}:
                continue
            if cat in {"bash", "read"} and tool != cat:
                continue
            if term:
                haystack = " ".join(
                    str(item.get(field) or "")
                    for field in ("tool", "target", "reason", "workspace")
                ).lower()
                if term not in haystack:
                    continue
            output.append(item)
        return output[-max(1, int(limit)) :]

    def export_markdown(self, period: str = "7d", limit: int = 80) -> str:
        summary = self.aggregate(period)
        recent = list(reversed(self.events(limit=limit)))
        lines = [
            "# GeminiMate 工作报告",
            "",
            f"- 统计周期：`{summary['period']}`",
            f"- 总调用次数：{summary['calls']}",
            f"- 净增删行数：{summary['net_lines']:+d}（+{summary['added']} / -{summary['removed']}）",
            f"- 累计耗时：{round(summary['duration_ms'] / 1000, 1)}s",
            f"- 安全拦截 / 还原：{summary['denied']} / {summary['rolled_back']}",
            "",
            "## 最近操作记录",
            "",
        ]
        if not recent:
            lines.append("暂无操作记录。")
        else:
            for item in recent:
                when = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(float(item.get("timestamp", 0))))
                tool = item.get("tool") or "system"
                target = str(item.get("target") or "").replace("\n", " ")[:120]
                status = "已拦截" if item.get("denied") else ("已还原" if item.get("rolled_back") else "成功")
                lines.append(f"- `{when}` · **{tool}** (`{status}`) · `{target}`")
        return "\n".join(lines) + "\n"

    def aggregate(self, period: str = "7d") -> dict[str, Any]:
        now = time.time()
        cutoff = {"7d": now - 7 * 86400, "30d": now - 30 * 86400}.get(period, 0)
        events = [item for item in self.events(limit=100000) if item.get("timestamp", 0) >= cutoff]
        calls = Counter(item.get("tool", "system") for item in events)
        daily: dict[str, int] = defaultdict(int)
        projects: Counter[str] = Counter()
        slow_commands = []
        added = removed = denied = rolled_back = total_duration = 0
        for item in events:
            stamp = float(item.get("timestamp", now))
            day = time.strftime("%Y-%m-%d", time.localtime(stamp))
            daily[day] += 1
            projects[item.get("workspace") or "未选择项目"] += int(item.get("added", 0)) + int(item.get("removed", 0))
            added += int(item.get("added", 0))
            removed += int(item.get("removed", 0))
            total_duration += int(item.get("duration_ms", 0))
            denied += int(bool(item.get("denied")))
            rolled_back += int(bool(item.get("rolled_back")))
            if item.get("tool") == "bash":
                slow_commands.append({"command": item.get("target", ""), "duration_ms": int(item.get("duration_ms", 0)), "timestamp": stamp})
        days = []
        for offset in range(13, -1, -1):
            day = time.strftime("%Y-%m-%d", time.localtime(now - offset * 86400))
            days.append({"date": day, "count": daily.get(day, 0)})
        return {
            "period": period,
            "calls": sum(calls.values()),
            "tools": dict(calls),
            "added": added,
            "removed": removed,
            "net_lines": added - removed,
            "duration_ms": total_duration,
            "denied": denied,
            "rolled_back": rolled_back,
            "daily": days,
            "projects": [{"workspace": name, "lines": count} for name, count in projects.most_common()],
            "slow_commands": sorted(slow_commands, key=lambda item: item["duration_ms"], reverse=True)[:10],
        }
