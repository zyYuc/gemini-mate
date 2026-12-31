"""扩展总闸（extension_hub）：统一调度 12 项内置本地扩展与 Remote SSH。"""

from __future__ import annotations

import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .guard import Guard
from .ledger import Ledger
from .remote_ssh import RemoteSshManager
from .storage import load_config, update_config
from .workspace import WorkspaceManager

if TYPE_CHECKING:
    from .builtin_extensions import BuiltinExtensions


class ExtensionHub:
    def __init__(
        self,
        workspace: WorkspaceManager,
        guard: Guard,
        ledger: Ledger,
        remote: RemoteSshManager,
        builtins: BuiltinExtensions | None = None,
    ) -> None:
        self.workspace = workspace
        self.guard = guard
        self.ledger = ledger
        self.remote = remote
        self.builtins = builtins

    def list_items(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        if self.builtins is not None:
            items.extend(self.builtins.specs())
        for host in self.remote.list_hosts():
            if not host.get("enabled", True):
                continue
            items.append({
                "id": f"ssh:{host['alias']}",
                "kind": "ssh",
                "category": "remote_ssh",
                "name": host["alias"],
                "description": f"在远程主机 {host['alias']} ({host['target']}) 执行命令（{host.get('access', 'readonly')}）",
                "read_only": host.get("access", "readonly") == "readonly",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "command": {"type": "string", "description": "远程主机上执行的命令，受主机只读或读写策略控制。"},
                        "timeout": {"type": "integer", "description": "等待远程命令结束的秒数，默认 20 秒，最多 240 秒。"},
                    },
                    "required": ["command"],
                },
            })
        return items

    def pinned_ids(self) -> list[str]:
        pinned = load_config().get("extensions", {}).get("pinned", [])
        return [str(item) for item in pinned if isinstance(item, str)]

    def set_pinned(self, item_id: str, pinned: bool) -> list[str]:
        def update(config: dict[str, Any]) -> list[str]:
            extensions = dict(config.get("extensions", {}))
            current = [str(item) for item in extensions.get("pinned", []) if isinstance(item, str)]
            if pinned and item_id not in current:
                current.append(item_id)
            if not pinned:
                current = [item for item in current if item != item_id]
            extensions["pinned"] = current
            config["extensions"] = extensions
            return current

        return update_config(update)

    @staticmethod
    def _pinned_tool_name(item_id: str) -> str:
        cleaned = "".join(ch if ch.isalnum() or ch == "_" else "_" for ch in item_id)
        return f"ext_{cleaned}"[:60]

    def pinned_definitions(self) -> list[dict[str, Any]]:
        pinned_set = set(self.pinned_ids())
        definitions = []
        for item in self.list_items():
            if item["id"] not in pinned_set:
                continue
            is_ro = bool(item["read_only"])
            definitions.append({
                "name": self._pinned_tool_name(item["id"]),
                "description": item["description"],
                "inputSchema": item["inputSchema"],
                "annotations": {
                    "title": item["name"],
                    "readOnlyHint": is_ro,
                    "destructiveHint": False,
                    "idempotentHint": is_ro,
                    "openWorldHint": False,
                },
            })
        return definitions

    def has_pinned(self, tool_name: str) -> bool:
        pinned_set = set(self.pinned_ids())
        return any(self._pinned_tool_name(item["id"]) == tool_name for item in self.list_items() if item["id"] in pinned_set)

    def _resolve_id(self, name: str) -> dict[str, Any]:
        matches = []
        for item in self.list_items():
            if item["id"] == name:
                return item
            if item["name"] == name or self._pinned_tool_name(item["id"]) == name:
                matches.append(item)
        if len(matches) == 1:
            return matches[0]
        if matches:
            ids = "、".join(item["id"] for item in matches)
            raise ValueError(f"扩展名称 {name} 不唯一，请使用带前缀的完整 id（{ids}）")
        if name.startswith("skill:"):
            raise ValueError(f"Skill 已独立解耦，请改用 skills 工具读取：{name[6:]}")
        if name.startswith("mcp:"):
            raise ValueError(f"外部 MCP 已独立解耦，请改用 external_mcp 工具调用：{name[4:]}")
        raise ValueError(f"找不到已启用的扩展能力：{name}")

    @staticmethod
    def _compact_item(item: dict[str, Any], pinned: set[str], include_schema: bool = False) -> dict[str, Any]:
        row: dict[str, Any] = {
            "id": item["id"],
            "kind": item["kind"],
            "name": item["name"],
            "description": item["description"],
            "read_only": bool(item.get("read_only", True)),
            "pinned": item["id"] in pinned,
        }
        if item.get("category"):
            row["category"] = item["category"]
        if include_schema:
            row["inputSchema"] = item["inputSchema"]
        return row

    def call(self, arguments: dict[str, Any]) -> dict[str, Any]:
        action = str(arguments.get("action") or "").strip().lower()
        if action == "list":
            items = self.list_items()
            pinned = set(self.pinned_ids())
            category = str(arguments.get("category") or "").strip().lower()
            query = str(arguments.get("query") or "").strip().lower()
            include_schema = bool(arguments.get("include_schema", False))
            filtered = []
            for item in items:
                if category and str(item.get("category") or item.get("kind") or "").lower() != category:
                    continue
                if query:
                    hay = f"{item['id']} {item['name']} {item['description']}".lower()
                    if query not in hay:
                        continue
                filtered.append(self._compact_item(item, pinned, include_schema=include_schema))
            return {
                "items": filtered,
                "count": len(filtered),
            }
        target_name = str(arguments.get("name") or "").strip()
        if not target_name:
            raise ValueError("请指定扩展名称 name")
        item = self._resolve_id(target_name)
        if action == "inspect":
            return {"item": item}
        if action != "call":
            raise ValueError("action 仅支持 list、inspect 或 call")
        call_args = arguments.get("arguments") or {}
        if not isinstance(call_args, dict):
            raise ValueError("arguments 必须是对象")

        kind = item["kind"]
        if kind == "builtin":
            if self.builtins is None:
                raise RuntimeError("内置扩展模块尚未初始化")
            started = time.monotonic()
            result = self.builtins.call(item["id"], call_args)
            duration_ms = int((time.monotonic() - started) * 1000)
            # 查询和终止返回目标任务的状态，不能把它再记成一次任务结果。
            outcome = result
            if item["id"] in {"tool:job_status", "tool:job_output", "tool:job_kill"} and isinstance(result, dict):
                outcome = {k: result[k] for k in ("ok", "error", "isError") if k in result}
            self.ledger.record({
                "tool": "extension_hub", "target": item["id"],
                "workspace": str(self.workspace.root) if self.workspace.root else None,
                "duration_ms": duration_ms, "status": self.ledger.result_status(outcome),
            })
            return result
        if kind == "ssh":
            command = str(call_args.get("command") or "")
            timeout = int(call_args.get("timeout") or 20)
            result = self.remote.run_command(item["name"], command, timeout=timeout)
            rc = result.get("exit_code")
            self.ledger.record({
                "tool": "extension_hub",
                "target": f"{item['id']} {command}",
                "workspace": str(self.workspace.root) if self.workspace.root else None,
                "duration_ms": max(1, int(result.get("duration_ms") or 0)),
                "exit_code": rc,
                "timed_out": rc == 124,
                "used_fallback": bool(result.get("used_fallback")),
                "status": "completed" if rc == 0 else ("timed_out" if rc == 124 else ("failed" if isinstance(rc, int) else "unknown")),
                "full_log": Path(str(result["full_log"])).name if result.get("full_log") else None,
            })
            return result
        raise ValueError(f"未知扩展类型：{kind}")
