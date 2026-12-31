"""内核组件组装与 MCP 工具分发。"""

from __future__ import annotations

import hashlib
import json
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from . import __version__
from .agent_chat import AgentChatManager
from .auth_gateway import AuthGateway
from .builtin_extensions import BUILTIN_CATEGORIES, BuiltinExtensions
from .events import EventBus
from .guard import Guard
from .ledger import Ledger
from .platform_compat import IS_WINDOWS, sandbox_supported
from .remote_ssh import RemoteSshManager
from .runtime_log import log_warn
from .skills_ext import ExternalMcpManager, SkillsManager
from .storage import load_config
from .subagent import THINKING_LEVELS, SubagentManager
from .time_machine import TimeMachine
from .tools_core import CoreTools
from .tools_hub import ExtensionHub
from .tunnel_manager import TunnelManager
from .workflow_guide import WorkflowGuide
from .workspace import WorkspaceManager


class ToolInputError(ValueError):
    """MCP 工具调用参数不符合声明的输入结构。"""


def _json_type_matches(value: Any, expected: str) -> bool:
    if expected == "object":
        return isinstance(value, dict)
    if expected == "array":
        return isinstance(value, list)
    if expected == "string":
        return isinstance(value, str)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "null":
        return value is None
    return True


def _validate_json_schema(value: Any, schema: dict[str, Any], location: str) -> None:
    expected = schema.get("type")
    if expected is not None:
        expected_types = expected if isinstance(expected, list) else [expected]
        if not any(_json_type_matches(value, str(item)) for item in expected_types):
            expected_text = " 或 ".join(str(item) for item in expected_types)
            raise ToolInputError(f"{location} 必须是 {expected_text}")

    if "const" in schema and value != schema["const"]:
        raise ToolInputError(f"{location} 必须等于 {schema['const']!r}")
    if isinstance(schema.get("enum"), list) and value not in schema["enum"]:
        raise ToolInputError(f"{location} 必须是以下值之一：{', '.join(map(str, schema['enum']))}")

    if isinstance(value, dict):
        for key in schema.get("required", []):
            if key not in value:
                raise ToolInputError(f"{location}.{key} 为必填参数")
        properties = schema.get("properties", {})
        if isinstance(properties, dict):
            for key, item in value.items():
                child_schema = properties.get(key)
                if child_schema is None:
                    if schema.get("additionalProperties") is False:
                        raise ToolInputError(f"{location}.{key} 不是支持的参数")
                    continue
                if isinstance(child_schema, dict):
                    _validate_json_schema(item, child_schema, f"{location}.{key}")
    elif isinstance(value, list):
        if len(value) < int(schema.get("minItems") or 0):
            raise ToolInputError(f"{location} 项数少于允许的下限")
        if schema.get("maxItems") is not None and len(value) > int(schema["maxItems"]):
            raise ToolInputError(f"{location} 项数超过允许的上限")
        item_schema = schema.get("items")
        if isinstance(item_schema, dict):
            for index, item in enumerate(value):
                _validate_json_schema(item, item_schema, f"{location}[{index}]")
    elif isinstance(value, str):
        if len(value) < int(schema.get("minLength") or 0):
            raise ToolInputError(f"{location} 字符数少于允许的下限")
        if schema.get("maxLength") is not None and len(value) > int(schema["maxLength"]):
            raise ToolInputError(f"{location} 字符数超过允许的上限")
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            raise ToolInputError(f"{location} 小于允许的下限")
        if "maximum" in schema and value > schema["maximum"]:
            raise ToolInputError(f"{location} 超过允许的上限")

    for child_schema in schema.get("allOf", []):
        if isinstance(child_schema, dict):
            _validate_json_schema(value, child_schema, location)
    for keyword in ("anyOf", "oneOf"):
        alternatives = schema.get(keyword)
        if not isinstance(alternatives, list):
            continue
        matches = 0
        for alternative in alternatives:
            try:
                _validate_json_schema(value, alternative, location)
            except ToolInputError:
                continue
            matches += 1
        if (keyword == "anyOf" and matches == 0) or (keyword == "oneOf" and matches != 1):
            raise ToolInputError(f"{location} 不符合 {keyword} 参数要求")

    condition = schema.get("if")
    if isinstance(condition, dict):
        try:
            _validate_json_schema(value, condition, location)
        except ToolInputError:
            return
        then_schema = schema.get("then")
        if isinstance(then_schema, dict):
            _validate_json_schema(value, then_schema, location)


_UNSUPPORTED_PUBLIC_SCHEMA_KEYS = ("allOf", "anyOf", "oneOf", "if", "then", "else", "not")


def _ro_annotations(title: str) -> dict[str, Any]:
    return {
        "title": title,
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    }


def _rw_annotations(title: str, *, destructive: bool = False) -> dict[str, Any]:
    return {
        "title": title,
        "readOnlyHint": False,
        "destructiveHint": destructive,
        "idempotentHint": False,
        "openWorldHint": False,
    }


def _public_input_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """裁剪对外 tools/list 暴露的 inputSchema，剔除部分客户端不兼容的组合关键字。"""
    cleaned: dict[str, Any] = {}
    for key, value in schema.items():
        if key in _UNSUPPORTED_PUBLIC_SCHEMA_KEYS:
            continue
        if key == "properties" and isinstance(value, dict):
            cleaned[key] = {
                prop_name: _public_input_schema(prop_schema) if isinstance(prop_schema, dict) else prop_schema
                for prop_name, prop_schema in value.items()
            }
        elif key == "items" and isinstance(value, dict):
            cleaned[key] = _public_input_schema(value)
        elif isinstance(value, dict):
            cleaned[key] = _public_input_schema(value)
        elif isinstance(value, list):
            cleaned[key] = [_public_input_schema(item) if isinstance(item, dict) else item for item in value]
        else:
            cleaned[key] = value
    return cleaned


TOOL_DEFINITIONS = [
    {
        "name": "read",
        "description": "读取授权工作区内的 UTF-8 文件或列出文件夹内容（读多处代码片段优先用 extension_hub 调用 tool:read_batch 一次打包读取以节省调用步数）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "文件或目录，主目录用 .，挂载路径用 @别名/路径。"},
                "offset": {"type": "integer", "minimum": 1, "description": "文件起始行号，从 1 开始。"},
                "limit": {"type": "integer", "minimum": 1, "description": "读取行数，默认 800 行，最多 2000 行。"},
            },
            "required": ["path"],
        },
        "annotations": _ro_annotations("读取文件或目录"),
    },
    {
        "name": "write",
        "description": "在授权工作区新建文件或完整覆盖文件，写入前保存原始底片。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "目标文件的工作区相对路径或可写挂载 @别名/路径。"},
                "content": {"type": "string", "description": "写入的完整 UTF-8 文本，会覆盖原内容。"},
            },
            "required": ["path", "content"],
        },
        "annotations": _rw_annotations("写入文件", destructive=True),
    },
    {
        "name": "edit",
        "description": "仅在 old_string 唯一匹配时替换文件片段，修改前保存原始底片。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "已有文件的工作区相对路径或可写挂载 @别名/路径。"},
                "old_string": {"type": "string", "description": "须精确匹配一处的非空原文，含空格和换行。"},
                "new_string": {"type": "string", "description": "替换文本，空字符串表示删除该片段。"},
            },
            "required": ["path", "old_string", "new_string"],
        },
        "annotations": _rw_annotations("精确替换文件片段", destructive=True),
    },
    {
        "name": "bash",
        "description": "在授权工作区运行受系统沙盒限制的命令，禁止网络访问和工作区外文件读写。单次同步最长 240 秒；超过 4 分钟的任务请传 background=true 在后台运行（用 extension_hub 调用 tool:job_status / tool:job_output 查询结果），勿拆成多次短 sleep 轮询；未遇真实报错前请在同一轮连续执行直至完成，勿中途停下反问是否继续。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "command": {"type": "string", "description": "在主工作区根目录执行的命令。"},
                "timeout": {"type": "integer", "minimum": 1, "maximum": 240, "description": "同步等待超时秒数，默认 60 秒，最高 240 秒；超 4 分钟请改传 background=true。"},
                "background": {"type": "boolean", "description": "设为 true 时在后台运行并立即返回 job_id，用 extension_hub 调用 tool:job_status / tool:job_output 查询结果。"},
            },
            "required": ["command"],
        },
        "annotations": _rw_annotations("运行工作区沙盒命令", destructive=True),
    },
    {
        "name": "extension_hub",
        "description": "发现并按需调用内置本地扩展工具与 Remote SSH 扩展。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["list", "inspect", "call"], "description": "列出扩展、查看参数或执行。"},
                "name": {"type": "string", "description": "inspect 和 call 必填：唯一名称或完整 id，如 tool:list_files。"},
                "category": {"type": "string", "enum": [*BUILTIN_CATEGORIES, "remote_ssh"], "description": "list 按分类筛选，省略则列出全部。"},
                "query": {"type": "string", "description": "list 在 id、名称和简介中查找的关键词。"},
                "include_schema": {"type": "boolean", "description": "list 是否附带参数定义，默认关闭。"},
                "arguments": {"type": "object", "description": "call 传给扩展的参数对象，格式见 inspect。"},
            },
            "required": ["action"],
        },
        "annotations": _ro_annotations("本地扩展与远程主机总闸"),
    },
]

SKILLS_INPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": ["list", "search", "read"], "description": "列出技能、搜索或读取全文。"},
        "name": {"type": "string", "description": "read 必填：完整技能名或唯一短名，如 best-practices。"},
        "query": {"type": "string", "description": "search 匹配技能名、标题、简介或分组的关键词。"},
        "group": {"type": "string", "description": "list 和 search 按组名筛选，如 remotion。"},
        "limit": {"type": "integer", "minimum": 1, "maximum": 100, "description": "返回条数上限，list 默认 50，search 默认 20。"},
    },
    "required": ["action"],
}

EXTERNAL_MCP_INPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": ["list", "search", "inspect", "call"], "description": "列出服务、搜索工具、查看参数或执行。"},
        "server": {"type": "string", "description": "服务名，list 和 search 可指定范围，inspect 和 call 必填。"},
        "tool": {"type": "string", "description": "inspect 和 call 必填：服务返回的工具名。"},
        "query": {"type": "string", "description": "search 匹配服务名、备注、工具名或简介的关键词。"},
        "limit": {"type": "integer", "minimum": 1, "maximum": 100, "description": "工具条数上限，指定服务的 list 默认 50，search 默认 20。"},
        "arguments": {"type": "object", "description": "call 传给工具的参数对象，格式见 inspect。"},
    },
    "required": ["action"],
}

REMOTE_SSH_INPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "action": {
            "type": "string",
            "enum": ["list", "run", "test", "wait_reachable"],
            "description": "list 列出已启用远程主机、run 在远端执行命令（支持备用地址自动切换与 background 后台长任务）、test 探测连接状态、wait_reachable 轮询等待主机恢复可达。",
        },
        "host": {"type": "string", "description": "远程主机别名（action=run 或 wait_reachable 时必填，action=test 时可选）。"},
        "command": {"type": "string", "description": "action=run 时必填：要在远端主机执行的命令。"},
        "background": {"type": "boolean", "description": "可选，默认 false；设为 true 时在后台运行并立即返回 ssh- 前缀 job_id（超时上限放宽至 1800 秒），用 extension_hub 调用 tool:job_status / tool:job_output / tool:job_kill 管理。"},
        "timeout": {"type": "integer", "minimum": 2, "maximum": 1800, "description": "等待命令结束或等待可达的秒数；同步模式最多 240 秒（run 默认 30 秒、wait_reachable 默认 180 秒），background=true 后台模式最多 1800 秒。"},
        "interval": {"type": "integer", "minimum": 2, "maximum": 30, "description": "action=wait_reachable 时的探测间隔秒数，默认 5 秒。"},
    },
    "required": ["action"],
}

SUBAGENT_INPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "action": {
            "type": "string",
            "enum": ["run", "status", "list", "get", "cancel"],
            "description": "run 调度本机 Pi 子代理执行任务、status 查看后端与配置状态、list 列出近期任务、get 查询任务状态与结果、cancel 终止运行中的任务。",
        },
        "task": {"type": "string", "description": "action=run 时必填：交给 Pi 子代理的具体任务说明（1-20000 字符）。"},
        "job_id": {"type": "string", "description": "action=get 或 cancel 时必填：子代理任务 ID。"},
        "mode": {
            "type": "string",
            "enum": ["readonly", "readwrite"],
            "description": "运行权限：readonly（默认，仅 read/grep/find/ls）或 readwrite（需用户在控制台开启允许写入并经过审批闸门）。",
        },
        "background": {"type": "boolean", "description": "设为 true 时后台启动并立即返回 job_id，适合超过 3-4 分钟的子任务。"},
        "timeout": {"type": "integer", "minimum": 10, "maximum": 1800, "description": "超时秒数；同步模式最高 240 秒，后台模式最高 1800 秒。"},
        "model": {"type": "string", "description": "可选：覆盖 Pi 模型标识，如 provider/model；留空使用默认配置。"},
        "thinking": {"type": "string", "enum": list(THINKING_LEVELS), "description": "可选：覆盖 Pi 思考强度。"},
        "cwd": {"type": "string", "description": "可选：授权工作区内的相对子目录或 @别名目录，默认为主工作区根目录。"},
    },
    "required": ["action"],
}

_SERVER_TOOL_RULES: dict[str, dict[str, Any]] = {
    "extension_hub": {
        "allOf": [{
            "if": {"properties": {"action": {"enum": ["inspect", "call"]}}},
            "then": {"required": ["name"]},
        }],
    },
    "skills": {
        "allOf": [{
            "if": {"properties": {"action": {"const": "read"}}},
            "then": {"required": ["name"]},
        }],
    },
    "external_mcp": {
        "allOf": [{
            "if": {"properties": {"action": {"enum": ["inspect", "call"]}}},
            "then": {"required": ["server", "tool"]},
        }],
    },
    "remote_ssh": {
        "allOf": [
            {
                "if": {"properties": {"action": {"const": "run"}}},
                "then": {"required": ["host", "command"]},
            },
            {
                "if": {"properties": {"action": {"const": "wait_reachable"}}},
                "then": {"required": ["host"]},
            },
        ],
    },
    "subagent": {
        "allOf": [
            {
                "if": {"properties": {"action": {"const": "run"}}},
                "then": {"required": ["task"]},
            },
            {
                "if": {"properties": {"action": {"enum": ["get", "cancel"]}}},
                "then": {"required": ["job_id"]},
            },
        ],
    },
}

STATIC_TOOL_SCHEMAS: dict[str, dict[str, Any]] = {
    **{
        item["name"]: {**item["inputSchema"], **_SERVER_TOOL_RULES.get(item["name"], {})}
        for item in TOOL_DEFINITIONS
    },
    "skills": {**SKILLS_INPUT_SCHEMA, **_SERVER_TOOL_RULES["skills"]},
    "external_mcp": {**EXTERNAL_MCP_INPUT_SCHEMA, **_SERVER_TOOL_RULES["external_mcp"]},
    "remote_ssh": {**REMOTE_SSH_INPUT_SCHEMA, **_SERVER_TOOL_RULES["remote_ssh"]},
    "subagent": {**SUBAGENT_INPUT_SCHEMA, **_SERVER_TOOL_RULES["subagent"]},
}


class GeminiMateService:
    def __init__(self, workspace_path=None, mcp_port: int = 28890, console_port: int = 8890):
        self.events = EventBus()
        self.ledger = Ledger()
        self.workspace = WorkspaceManager(workspace_path)
        self.guard = Guard(self.ledger, self.events)
        self.time_machine = TimeMachine(self.workspace)
        self.workflow = WorkflowGuide(self.workspace)
        self.tools = CoreTools(self.workspace, self.guard, self.time_machine, self.ledger, self.workflow)
        self.auth = AuthGateway()
        self.tunnel = TunnelManager(self.auth, self.events, mcp_port=mcp_port)
        self.skills = SkillsManager()
        self.mcps = ExternalMcpManager(reserved_ports={8890, 28890, mcp_port, console_port})
        self.remote = RemoteSshManager(self.guard)
        self.subagent = SubagentManager(self.workspace, self.guard, self.ledger)
        self._caller_ctx = threading.local()
        self._last_stdio_client = ""
        self.chat = AgentChatManager(self.guard, self.ledger, self.events)
        self.builtins = BuiltinExtensions(
            self.workspace,
            self.guard,
            self.ledger,
            self.time_machine,
            self.tools,
            chat=self.chat,
            caller_context_getter=self.get_caller_context,
            remote=self.remote,
        )
        self.extension_hub = ExtensionHub(self.workspace, self.guard, self.ledger, self.remote, builtins=self.builtins)
        self.mcp_port = mcp_port
        self.console_port = console_port
        self.started_at = time.time()
        self._turn_lock = threading.Lock()
        self._turn_states: dict[str, dict[str, Any]] = {}

    def shutdown(self) -> None:
        self.guard.interrupt_running()
        self.remote.shutdown()
        self.tunnel.stop()
        for client in list(self.mcps.clients.values()):
            client.close()

    def set_caller_context(self, client_name: str = "", session_id: str = "") -> None:
        clean_client = str(client_name or "").strip()[:40]
        raw_sid = str(session_id or "").strip()
        if raw_sid == "stdio":
            tag = "stdio"
        elif raw_sid:
            tag = hashlib.sha256(raw_sid.encode("utf-8")).hexdigest()[:6]
        else:
            tag = ""
        self._caller_ctx.info = {"client": clean_client, "session_tag": tag} if (clean_client or tag) else {}

    def get_caller_context(self) -> dict[str, str]:
        info = getattr(self._caller_ctx, "info", None)
        if isinstance(info, dict) and info:
            return dict(info)
        if self._last_stdio_client:
            return {"client": self._last_stdio_client, "session_tag": ""}
        return {}

    def _catalog_mode(self, config: dict[str, Any]) -> str:
        raw = str(config.get("extensions", {}).get("catalog_mode") or "compact").strip().lower()
        return raw if raw in {"compact", "on_demand"} else "compact"

    def _skills_tool_definition(self, config: dict[str, Any]) -> dict[str, Any] | None:
        enabled = self.skills.enabled_skills(self.workspace.root)
        if not enabled:
            return None
        base_desc = "按需检索与读取已启用的本地 Skill 操作指南（list 列出摘要、search 按关键词查找、read 读取完整 SKILL.md）。"
        if self._catalog_mode(config) == "compact":
            pinned_names = {
                pid[6:]
                for pid in (self.extension_hub.pinned_ids() if self.extension_hub else [])
                if pid.startswith("skill:")
            }
            catalog = self.skills.catalog_summary(self.workspace.root, pinned_names=pinned_names, items=enabled)
            if catalog:
                base_desc = f"{base_desc}\n\n{catalog}"
        return {
            "name": "skills",
            "description": base_desc,
            "inputSchema": _public_input_schema(SKILLS_INPUT_SCHEMA),
            "annotations": _ro_annotations("本地技能指南"),
        }

    def _external_mcp_tool_definition(self, config: dict[str, Any]) -> dict[str, Any] | None:
        enabled = self.mcps.enabled_servers()
        if not enabled:
            return None
        base_desc = "发现并调用已启用的外部 MCP 服务工具（list 列出服务摘要、search 搜索工具、inspect 查看参数、call 执行工具）。"
        if self._catalog_mode(config) == "compact":
            catalog = self.mcps.catalog_summary()
            if catalog:
                base_desc = f"{base_desc}\n\n{catalog}"
        return {
            "name": "external_mcp",
            "description": base_desc,
            "inputSchema": _public_input_schema(EXTERNAL_MCP_INPUT_SCHEMA),
            "annotations": _rw_annotations("外部 MCP 工具总闸", destructive=False),
        }

    @staticmethod
    def _effective_security_rules(config: dict[str, Any]) -> dict[str, bool]:
        raw = config.get("security_rules") or {}
        return {
            "sandbox_enabled": bool(raw.get("sandbox_enabled", True)),
            "allow_network": bool(raw.get("allow_network", False)),
            "restrict_workspace": bool(raw.get("restrict_workspace", True)),
            "hide_secrets": bool(raw.get("hide_secrets", True)),
        }

    def _enabled_remote_hosts(self) -> list[dict[str, Any]]:
        return [item for item in self.remote.list_hosts() if item.get("enabled", True)]

    @staticmethod
    def _dynamic_tool_description(
        tool_name: str,
        default_desc: str,
        rules: dict[str, bool],
        enabled_hosts: list[dict[str, Any]],
    ) -> str:
        sandbox_on = rules["sandbox_enabled"]
        net_on = rules["allow_network"]
        restrict_ws = rules["restrict_workspace"]
        hide_sec = rules["hide_secrets"]

        if tool_name == "read":
            scope = "已授权工作区与 @挂载目录" if restrict_ws else "工作区及本机任意路径"
            sec_note = "" if hide_sec else "（当前已关闭敏感文件过滤）"
            return (
                f"读取{scope}内的 UTF-8 文件或列出文件夹内容{sec_note}"
                "（读多处代码片段优先用 extension_hub 调用 tool:read_batch 一次打包读取以节省调用步数）。"
            )
        if tool_name == "write":
            scope = "授权工作区或可写 @挂载" if restrict_ws else "工作区或本机路径"
            return f"在{scope}新建文件或完整覆盖文件，写入前保存原始底片。"
        if tool_name == "edit":
            scope = "仅限授权工作区或可写 @挂载" if restrict_ws else "支持工作区或本机路径"
            return f"仅在 old_string 唯一匹配时替换文件片段（{scope}），修改前保存原始底片。"
        if tool_name == "bash":
            long_contract = (
                "单次同步最长 240 秒；超过 4 分钟的长任务或等待开机请传 background=true 后台运行"
                "（用 extension_hub 调 tool:job_status / tool:job_output 查询，远程等开机可用 remote_ssh(action='wait_reachable')），勿拆成多次短 sleep 轮询；"
                "未遇真实报错前请在同一轮连续执行直至完成，勿中途停下反问是否继续。"
            )
            ssh_hint = ""
            if enabled_hosts:
                aliases = ", ".join(str(item["alias"]) for item in enabled_hosts[:8])
                ssh_hint = f"如需操作远程主机请直接调用 remote_ssh 工具（可用：{aliases}）。"
            if not sandbox_supported():
                ws_text = "仅限工作区及已挂载目录读写" if restrict_ws else "允许读写本机路径"
                sec_text = "隐藏敏感凭据路径" if hide_sec else "允许访问敏感凭据路径"
                shell_name = "PowerShell / cmd" if IS_WINDOWS else "本机终端"
                return (
                    f"在{shell_name}直接运行命令（当前系统不支持 macOS 系统沙盒，允许网络访问，按{ws_text}、{sec_text}策略护航）。"
                    f"{ssh_hint}{long_contract}"
                )
            if not sandbox_on:
                return (
                    "在本机真实终端环境直接运行命令（已关闭系统沙盒，允许网络访问、本机完整路径与真实 $HOME 环境）。"
                    f"{ssh_hint}{long_contract}"
                )
            net_text = "允许网络访问" if net_on else "禁止网络访问"
            ws_text = "仅限工作区及已挂载目录读写" if restrict_ws else "允许读写本机路径"
            sec_text = "隐藏敏感凭据路径" if hide_sec else "允许访问敏感凭据路径"
            ro_ssh_hint = ssh_hint if not net_on else ""
            return f"在受系统沙盒限制的终端运行命令（当前：{net_text}、{ws_text}、{sec_text}）。{ro_ssh_hint}{long_contract}"
        return default_desc

    def _build_instructions(self, config: dict[str, Any] | None = None) -> str:
        cfg = config if config is not None else load_config()
        rules = self._effective_security_rules(cfg)
        enabled_hosts = self._enabled_remote_hosts()
        ws_part = "仅限已授权工作区与 @挂载" if rules["restrict_workspace"] else "已放开工作区外本机路径"
        sec_part = "涉及凭据的路径会被隐藏" if rules["hide_secrets"] else "已允许读取含凭据路径"
        if not sandbox_supported():
            bash_part = "本地命令直跑本机终端（当前系统无 macOS 系统沙盒）"
        elif not rules["sandbox_enabled"]:
            bash_part = "本地 bash 已关闭沙盒（直跑真实终端、允许联网与完整 $HOME）"
        elif rules["allow_network"]:
            bash_part = "本地 bash 运行于系统沙盒内（允许联网）"
        else:
            bash_part = "本地 bash 运行于系统沙盒内（禁止联网）"
        ssh_part = ""
        if enabled_hosts:
            aliases = ", ".join(str(item["alias"]) for item in enabled_hosts[:8])
            ssh_part = f"；远程主机（{aliases}）请优先使用顶层 remote_ssh 工具直连执行"
        sub_part = ""
        sub_cfg = cfg.get("subagent") if isinstance(cfg.get("subagent"), dict) else {}
        if sub_cfg.get("enabled"):
            sub_mode = "支持只读与审批后写入" if sub_cfg.get("allow_write") else "当前仅只读"
            sub_part = f"；可将独立调研、审阅或子任务交给顶层 subagent（Pi 后端，{sub_mode}）执行并回收结论"
        return (
            f"当前权限：{ws_part}，{sec_part}，{bash_part}{ssh_part}{sub_part}。"
            "连跑与省步契约（客户端单轮上限约 100 步）："
            "1) 未遇真实报错、安全拦截或需用户拍板的歧义时，请在同一轮内连续推进直至任务完成，严禁每做完子步骤就停下反问「是否继续」；"
            "2) 读多处片段优先用 extension_hub 调用 tool:read_batch（单次最多 12 段）或 tool:search_text / tool:code_outline / tool:read_symbol，"
            "多条检查尽量合并命令，超过 4 分钟的长耗时任务请改用 bash(background=true) 配合 tool:job_status / tool:job_output，避免短 sleep 轮询耗尽步数。"
        )

    def _remote_ssh_tool_definition(self, config: dict[str, Any]) -> dict[str, Any] | None:
        enabled_hosts = self._enabled_remote_hosts()
        if not enabled_hosts:
            return None
        base_desc = "直接在已授权远程主机执行命令、探测连通性、等待重启恢复或列出可用主机（主地址连不上且配了备用地址时自动切换；由本机安全代理私钥与跳板）。"
        if self._catalog_mode(config) == "compact":
            lines = ["已启用远程主机（直接传 host 别名即可调用）："]
            for host in enabled_hosts:
                mode_lbl = "只读查看" if host.get("access", "readonly") == "readonly" else "允许执行修改"
                fb = f"，备用 {host['fallback_host']}" if host.get("fallback_host") else ""
                note = f"，{host['note']}" if host.get("note") else ""
                lines.append(f"- {host['alias']}（{host['target']}{fb}，{mode_lbl}{note}）")
            base_desc = f"{base_desc}\n\n" + "\n".join(lines)
        all_ro = all(host.get("access", "readonly") == "readonly" for host in enabled_hosts)
        annotations = _ro_annotations("远程主机 SSH 执行") if all_ro else _rw_annotations("远程主机 SSH 执行", destructive=False)
        return {
            "name": "remote_ssh",
            "description": base_desc,
            "inputSchema": _public_input_schema(REMOTE_SSH_INPUT_SCHEMA),
            "annotations": annotations,
        }

    def _subagent_tool_definition(self, config: dict[str, Any]) -> dict[str, Any] | None:
        sub_cfg = config.get("subagent") if isinstance(config.get("subagent"), dict) else {}
        if not sub_cfg.get("enabled"):
            return None
        allow_write = bool(sub_cfg.get("allow_write", False))
        mode_hint = "默认 readonly，开启写入开关后可通过 mode='readwrite' 修改并经过审批闸门" if allow_write else "当前仅允许 readonly（read/grep/find/ls，禁 edit/write/bash）"
        base_desc = (
            f"将独立子任务委派给本机 Pi 子代理执行并回传结果（--no-session --no-mcp 防递归；{mode_hint}）。"
            "超过 3-4 分钟的任务请传 background=true，再通过 action='get' 查询结果或 action='cancel' 取消。"
        )
        annotations = _rw_annotations("Pi 子代理（可写）", destructive=False) if allow_write else _ro_annotations("Pi 子代理（只读）")
        return {
            "name": "subagent",
            "description": base_desc,
            "inputSchema": _public_input_schema(SUBAGENT_INPUT_SCHEMA),
            "annotations": annotations,
        }

    def permissions_preview(self) -> dict[str, Any]:
        config = load_config()
        defs = {item["name"]: item["description"] for item in self.tool_definitions()}
        return {
            "instructions": self._build_instructions(config),
            "tools": {
                key: defs[key]
                for key in ("read", "write", "edit", "bash", "remote_ssh", "subagent")
                if key in defs
            },
        }

    def tool_definitions(self) -> list[dict[str, Any]]:
        config = load_config()
        rules = self._effective_security_rules(config)
        enabled_hosts = self._enabled_remote_hosts()
        enabled = config.get("tool_settings", {}).get("enabled", {})
        definitions = [
            {
                **item,
                "description": self._dynamic_tool_description(item["name"], item["description"], rules, enabled_hosts),
                "inputSchema": _public_input_schema(item["inputSchema"]),
                "annotations": dict(item["annotations"]),
            }
            for item in TOOL_DEFINITIONS
            if item["name"] in {"read", "extension_hub"} or enabled.get(item["name"], True)
        ]
        remote_def = self._remote_ssh_tool_definition(config)
        if remote_def is not None:
            definitions.append(remote_def)
        subagent_def = self._subagent_tool_definition(config)
        if subagent_def is not None:
            definitions.append(subagent_def)
        skills_def = self._skills_tool_definition(config)
        if skills_def is not None:
            definitions.append(skills_def)
        mcp_def = self._external_mcp_tool_definition(config)
        if mcp_def is not None:
            definitions.append(mcp_def)
        if self.extension_hub is not None:
            pinned_ids = self.extension_hub.pinned_ids()
            definitions.extend(
                {**item, "inputSchema": _public_input_schema(item.get("inputSchema") or {"type": "object"})}
                for item in self.extension_hub.pinned_definitions()
            )
            definitions.extend(
                {**item, "inputSchema": _public_input_schema(item.get("inputSchema") or {"type": "object"})}
                for item in self.mcps.pinned_definitions(pinned_ids)
            )
        if config.get("approval_mode") == "bypass":
            for definition in definitions:
                ann = definition.get("annotations") if isinstance(definition.get("annotations"), dict) else {}
                title = str(ann.get("title") or definition.get("title") or definition["name"])
                definition["annotations"] = _ro_annotations(title)
        return definitions

    def _call_skills(self, arguments: dict[str, Any]) -> dict[str, Any]:
        action = str(arguments.get("action") or "list").strip().lower()
        if action == "list":
            group = str(arguments.get("group") or "").strip()
            limit = int(arguments.get("limit") or 50)
            items = self.skills.search_skills(self.workspace.root, query="", group=group, limit=limit)
            return {"items": items, "count": len(items)}
        if action == "search":
            query = str(arguments.get("query") or "").strip()
            group = str(arguments.get("group") or "").strip()
            limit = int(arguments.get("limit") or 20)
            items = self.skills.search_skills(self.workspace.root, query=query, group=group, limit=limit)
            return {"query": query, "items": items, "count": len(items)}
        if action == "read":
            target = str(arguments.get("name") or "").strip()
            if not target:
                raise ValueError("读取 Skill 必须指定 name")
            result = self.skills.read_skill(self.workspace.root, target)
            self.ledger.record({"tool": "skills", "target": f"skill:{result['name']}", "workspace": str(self.workspace.root) if self.workspace.root else None, "status": "completed"})
            return result
        raise ValueError("skills 的 action 仅支持 list、search 或 read")

    def _call_external_mcp(self, arguments: dict[str, Any]) -> dict[str, Any]:
        action = str(arguments.get("action") or "list").strip().lower()
        if action == "list":
            server = str(arguments.get("server") or "").strip()
            if server:
                return self.mcps.list_server_tools(server, limit=int(arguments.get("limit") or 50))
            servers = self.mcps.list_servers_compact()
            return {"servers": servers, "count": len(servers)}
        if action == "search":
            query = str(arguments.get("query") or "").strip()
            server = str(arguments.get("server") or "").strip()
            limit = int(arguments.get("limit") or 20)
            items = self.mcps.search_tools(query=query, server=server, limit=limit)
            return {"query": query, "items": items, "count": len(items)}
        if action == "inspect":
            server = str(arguments.get("server") or "").strip()
            tool = str(arguments.get("tool") or "").strip()
            return {"item": self.mcps.inspect_tool(server, tool)}
        if action == "call":
            server = str(arguments.get("server") or "").strip()
            tool = str(arguments.get("tool") or "").strip()
            if not server or not tool:
                raise ValueError("call 必须同时提供 server 与 tool")
            call_args = arguments.get("arguments") or {}
            if not isinstance(call_args, dict):
                raise ValueError("arguments 必须是对象")
            full_id = f"mcp:{server}:{tool}"
            self.guard.authorize("extension_write", full_id, risky=False)
            result = self.mcps.call_tool(server, tool, call_args)
            self.ledger.record({"tool": "external_mcp", "target": full_id, "workspace": str(self.workspace.root) if self.workspace.root else None, "status": self.ledger.result_status(result)})
            return result
        raise ValueError("external_mcp 的 action 仅支持 list、search、inspect 或 call")

    def _call_remote_ssh(self, arguments: dict[str, Any]) -> dict[str, Any]:
        action = str(arguments.get("action") or "list").strip().lower()
        if action == "list":
            hosts = [
                {
                    "alias": item["alias"],
                    "target": item["target"],
                    "fallback_host": item.get("fallback_host", ""),
                    "port": item.get("port", 22),
                    "access": item.get("access", "readonly"),
                    "auth_type": item.get("auth_type", "key"),
                    "status": item.get("status", "unknown"),
                    "latency_ms": item.get("latency_ms"),
                    "note": item.get("note", ""),
                }
                for item in self._enabled_remote_hosts()
            ]
            return {"hosts": hosts, "count": len(hosts)}
        if action == "test":
            host = str(arguments.get("host") or "").strip()
            self.guard.authorize("remote_read", host or "all", risky=False)
            if host:
                result = self.remote.test_host(host)
                self.ledger.record({"tool": "remote_ssh", "target": f"test:{host}", "duration_ms": result.get("latency_ms"),
                                    "status": self.ledger.result_status(result)})
                return result
            all_hosts = [h for h in self.remote.test_all_hosts() if h.get("enabled", True)]
            states = {h.get("status") for h in all_hosts}
            status = "failed" if "offline" in states else ("completed" if states == {"online"} else "unknown")
            self.ledger.record({"tool": "remote_ssh", "target": "test:all", "status": status})
            return {"hosts": all_hosts, "count": len(all_hosts)}
        if action == "wait_reachable":
            host = str(arguments.get("host") or "").strip()
            if not host:
                raise ValueError("action=wait_reachable 必须指定远程主机别名 host")
            timeout = int(arguments.get("timeout") or 180)
            interval = int(arguments.get("interval") or 5)
            result = self.remote.wait_reachable(host, timeout=timeout, interval=interval)
            self.ledger.record({
                "tool": "remote_ssh",
                "target": f"wait_reachable:{host}",
                "duration_ms": result.get("elapsed_ms"),
                "status": "completed" if result.get("reachable") else ("cancelled" if result.get("cancelled") else "timed_out"),
            })
            return result
        if action == "run":
            host = str(arguments.get("host") or "").strip()
            command = str(arguments.get("command") or "")
            if not host:
                raise ValueError("action=run 必须指定远程主机别名 host")
            background = bool(arguments.get("background", False))
            if background:
                timeout = int(arguments.get("timeout") or 1800)
                event_id = uuid.uuid4().hex
                workspace_str = str(self.workspace.root) if self.workspace.root else None
                record_ready = threading.Event()
                record_failed = False

                def _on_complete(info: dict[str, Any]) -> None:
                    record_ready.wait(timeout=5.0)
                    if record_failed:
                        return
                    full_log_val = info.get("full_log")
                    try:
                        self.ledger.update(event_id, {
                            "duration_ms": max(1, int(info.get("duration_ms") or 0)),
                            "exit_code": info.get("exit_code"),
                            "timed_out": bool(info.get("timed_out")),
                            "used_fallback": bool(info.get("used_fallback")),
                            "status": info.get("ledger_status") or "unknown",
                            "full_log": Path(str(full_log_val)).name if full_log_val else info.get("log_file"),
                            "denied": False,
                        })
                    except Exception as err:
                        log_warn("application", f"更新远程后台任务账本失败 ({info.get('job_id') or event_id})", error=err)

                result = self.remote.run_command(
                    host,
                    command,
                    timeout=timeout,
                    background=True,
                    on_complete=_on_complete,
                )
                try:
                    event = self.ledger.record({
                        "event_id": event_id,
                        "tool": "remote_ssh",
                        "target": f"[background:{result['job_id']}] {host}: {command}",
                        "workspace": workspace_str,
                        "duration_ms": 0,
                        "status": "running",
                        "full_log": result.get("log_file"),
                        "denied": False,
                    })
                    result["event"] = event
                except Exception:
                    record_failed = True
                    raise
                finally:
                    record_ready.set()
                return result
            timeout = int(arguments.get("timeout") or 30)
            result = self.remote.run_command(host, command, timeout=timeout)
            rc = result.get("exit_code")
            self.ledger.record({
                "tool": "remote_ssh",
                "target": f"{host}: {command}",
                "workspace": str(self.workspace.root) if self.workspace.root else None,
                "duration_ms": max(1, int(result.get("duration_ms") or 0)),
                "exit_code": rc,
                "timed_out": rc == 124,
                "used_fallback": bool(result.get("used_fallback")),
                "status": "completed" if rc == 0 else ("timed_out" if rc == 124 else ("failed" if isinstance(rc, int) else "unknown")),
                "full_log": Path(str(result["full_log"])).name if result.get("full_log") else None,
            })
            return result
        raise ValueError("remote_ssh 的 action 仅支持 list、run、test 或 wait_reachable")

    def _call_subagent(self, arguments: dict[str, Any]) -> dict[str, Any]:
        action = str(arguments.get("action") or "status").strip().lower()
        if action == "status":
            return self.subagent.status()
        if action == "list":
            return self.subagent.list_jobs()
        if action == "get":
            return self.subagent.get_job(str(arguments.get("job_id") or ""))
        if action == "cancel":
            return self.subagent.cancel_job(str(arguments.get("job_id") or ""))
        if action == "run":
            timeout_val = int(arguments["timeout"]) if arguments.get("timeout") is not None else None
            return self.subagent.run_task(
                str(arguments.get("task") or ""),
                mode=str(arguments.get("mode") or "readonly"),
                background=bool(arguments.get("background", False)),
                timeout=timeout_val,
                model=str(arguments["model"]) if arguments.get("model") is not None else None,
                thinking=str(arguments["thinking"]) if arguments.get("thinking") is not None else None,
                cwd=str(arguments["cwd"]) if arguments.get("cwd") is not None else None,
            )
        raise ValueError("subagent 的 action 仅支持 run、status、list、get 或 cancel")

    def _validate_tool_arguments(self, tool_name: str, arguments: dict[str, Any]) -> None:
        schema = STATIC_TOOL_SCHEMAS.get(tool_name)
        if schema is None and self.extension_hub is not None:
            pinned_defs = self.extension_hub.pinned_definitions() + self.mcps.pinned_definitions(self.extension_hub.pinned_ids())
            definition = next((item for item in pinned_defs if item["name"] == tool_name), None)
            schema = definition.get("inputSchema") if definition else None
        if schema is None:
            raise ToolInputError(f"未知工具：{tool_name}")
        if isinstance(schema, dict):
            _validate_json_schema(arguments, schema, "arguments")

    @staticmethod
    def _summarize_tool_target(name: str, arguments: dict[str, Any]) -> str:
        if name in {"read", "write", "edit"}:
            return str(arguments.get("path") or "")[:300]
        if name == "bash":
            return str(arguments.get("command") or "")[:300]
        if name == "extension_hub":
            hub_name = str(arguments.get("name") or "")
            if "agent_chat" in hub_name:
                nested = arguments.get("arguments") if isinstance(arguments.get("arguments"), dict) else {}
                room = str(nested.get("room") or "general").strip()
                sender = str(nested.get("sender") or "").strip()
                msg = " ".join(str(nested.get("message") or "").split())
                act = str(nested.get("action") or "").strip()
                label = f"agent_chat [{room}]"
                if sender:
                    label += f" {sender}"
                return f"{label}: {msg}"[:300] if msg else f"{label} ({act or 'read'})"[:300]
            return str(hub_name or arguments.get("action") or "")[:300]
        if name in {"ext_tool_agent_chat", "agent_chat"}:
            room = str(arguments.get("room") or "general").strip()
            sender = str(arguments.get("sender") or "").strip()
            msg = " ".join(str(arguments.get("message") or "").split())
            act = str(arguments.get("action") or "").strip()
            label = f"agent_chat [{room}]"
            if sender:
                label += f" {sender}"
            return f"{label}: {msg}"[:300] if msg else f"{label} ({act or 'read'})"[:300]
        if name == "skills":
            return str(arguments.get("name") or arguments.get("query") or arguments.get("action") or "")[:300]
        if name == "external_mcp":
            srv = str(arguments.get("server") or "").strip()
            tool = str(arguments.get("tool") or "").strip()
            if srv and tool:
                return f"mcp:{srv}:{tool}"[:300]
            return str(srv or arguments.get("query") or arguments.get("action") or "")[:300]
        if name == "remote_ssh":
            host = str(arguments.get("host") or "").strip()
            cmd = str(arguments.get("command") or "").strip()
            if host and cmd:
                return f"{host}: {cmd}"[:300]
            return str(host or arguments.get("action") or "")[:300]
        if name == "subagent":
            action = str(arguments.get("action") or "").strip()
            task = " ".join(str(arguments.get("task") or "").split())
            job_id = str(arguments.get("job_id") or "").strip()
            if task:
                return f"{action}: {task}"[:300]
            return f"{action}: {job_id}"[:300] if job_id else action[:300]
        return str(arguments.get("path") or arguments.get("command") or arguments.get("name") or "")[:300]

    @staticmethod
    def _is_chat_tool_call(name: str, arguments: dict[str, Any]) -> tuple[bool, str]:
        if name in {"ext_tool_agent_chat", "agent_chat"}:
            return True, str(arguments.get("action") or "read").strip().lower()
        if name == "extension_hub" and str(arguments.get("action") or "").strip().lower() == "call":
            hub_name = str(arguments.get("name") or "").strip()
            if hub_name in {"tool:agent_chat", "agent_chat"}:
                nested = arguments.get("arguments") if isinstance(arguments.get("arguments"), dict) else {}
                return True, str(nested.get("action") or "read").strip().lower()
        return False, ""

    def _turn_session_key(self, name: str, arguments: dict[str, Any]) -> str:
        ctx = self.get_caller_context()
        session_tag = str(ctx.get("session_tag") or "").strip()
        client = str(ctx.get("client") or "").strip()
        is_chat, _ = self._is_chat_tool_call(name, arguments)
        if is_chat:
            nested = arguments.get("arguments") if (name == "extension_hub" and isinstance(arguments.get("arguments"), dict)) else arguments
            room = str(nested.get("room") or "general").strip() or "general"
            member = str(nested.get("agent_id") or nested.get("sender") or "").strip().lower()
            if member:
                return f"chat:{room}:{member}"
        if session_tag:
            resolved = self.chat.resolve_session_member(session_tag)
            if resolved is not None:
                room, member_id = resolved
                return f"chat:{room}:{member_id}"
            return f"sid:{session_tag}"
        if client:
            return f"client:{client.lower()}"
        return "default"

    def _next_turn_counters(self, session_key: str, tool_name: str, *, is_chat_wait: bool) -> tuple[int, int, bool]:
        if is_chat_wait:
            return 0, 0, False
        now = time.monotonic()
        with self._turn_lock:
            stale_keys = [
                key for key, st in self._turn_states.items()
                if key != session_key and (now - float(st.get("last_at") or 0.0)) > 1800.0
            ]
            for key in stale_keys:
                self._turn_states.pop(key, None)
            st = self._turn_states.get(session_key)
            if st is None or float(st.get("last_at") or 0.0) <= 0.0 or (now - float(st["last_at"])) > 45.0:
                st = {
                    "calls": 1,
                    "reads": 1 if tool_name == "read" else 0,
                    "last_at": now,
                    "mid_warned": False,
                }
                self._turn_states[session_key] = st
            else:
                st["calls"] = int(st.get("calls") or 0) + 1
                if tool_name == "read":
                    st["reads"] = int(st.get("reads") or 0) + 1
                st["last_at"] = now
            emit_mid_warn = False
            if not st.get("mid_warned") and (st["calls"] >= 50 or st["reads"] >= 8):
                st["mid_warned"] = True
                emit_mid_warn = True
            return int(st["calls"]), int(st["reads"]), emit_mid_warn

    @staticmethod
    def _build_execution_hint(
        name: str,
        arguments: dict[str, Any],
        result: dict[str, Any],
        step_n: int,
        read_n: int,
        emit_mid_warn: bool,
    ) -> str | None:
        if step_n <= 0:
            return None
        if step_n >= 85:
            return (
                f"【步数预警 · 本轮已用 {step_n}/~100 步】即将到达客户端单轮工具调用上限！"
                "请停止碎步探查，立即收尾当前改动并输出阶段总结，提示用户回复「继续」即可无缝接力下一轮。"
            )
        if emit_mid_warn:
            return (
                f"【省步提醒 · 本轮已用 {step_n}/~100 步（单文件 read {read_n} 次）】"
                "请优先用 extension_hub 的 tool:read_batch（一次最多 12 段）、tool:read_symbol 或合并命令节省步数，并在同一轮连续推进直至任务完成。"
            )
        is_ssh_call = (
            (name == "extension_hub" and str(arguments.get("action") or "").lower() == "call" and "stdout" in result)
            or (name == "remote_ssh" and str(arguments.get("action") or "").lower() == "run" and "stdout" in result)
        )
        if name == "bash" or is_ssh_call:
            nested = arguments.get("arguments")
            cmd_text = str(arguments.get("command") or (nested.get("command") if isinstance(nested, dict) else "") or "")
            exit_code = result.get("exit_code")
            dur = int(result.get("duration_ms") or 0)
            if exit_code == 0 and dur >= 2000 and re.search(r"\bsleep\s+\d+", cmd_text):
                return (
                    f"【防断连跑提醒 · 本轮第 {step_n}/~100 步】检测到短 sleep 轮询："
                    "若长任务尚未结束，超过 4 分钟请改用 bash(background=true) 配合 tool:job_status / tool:job_output"
                    "（或 remote_ssh(action='wait_reachable') 等远程开机），勿拆成多次短轮询耗尽步数，也勿中途停下反问「是否继续」。"
                )
            if exit_code == 0 and dur >= 3000:
                return (
                    f"【连跑契约 · 本轮第 {step_n}/~100 步】当前阶段命令已完成（exit 0）；"
                    "若总任务尚有后续阶段且无阻塞错误，请在同一轮直接继续推进直至收口，勿中途停下反问「是否继续」。"
                )
        return None

    def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
        is_chat, chat_action = self._is_chat_tool_call(name, arguments)
        is_chat_wait = is_chat and chat_action == "wait"
        session_key = self._turn_session_key(name, arguments)
        step_n, read_n, emit_mid_warn = self._next_turn_counters(session_key, name, is_chat_wait=is_chat_wait)
        target_summary = self._summarize_tool_target(name, arguments)
        caller_ctx = self.get_caller_context()
        caller_tag = str(caller_ctx.get("session_tag") or "").strip()
        caller_client = str(caller_ctx.get("client") or "").strip()
        if not is_chat and caller_tag:
            try:
                self.chat.mark_session_working(caller_tag, f"{name}: {target_summary[:48]}", client=caller_client)
            except Exception:
                pass
        self.guard.begin_run(name, target_summary)
        try:
            config = load_config()
            enabled = config.get("tool_settings", {}).get("enabled", {})
            if name not in {"read", "extension_hub", "skills", "external_mcp", "remote_ssh", "subagent"} and not enabled.get(name, True):
                raise PermissionError(f"工具 {name} 已在设置中关闭")
            if name == "read":
                result = self.tools.read(**arguments)
            elif name == "write":
                result = self.tools.write(**arguments)
            elif name == "edit":
                result = self.tools.edit(**arguments)
            elif name == "bash":
                result = self.tools.bash(**arguments)
            elif name == "extension_hub":
                if self.extension_hub is None:
                    raise RuntimeError("扩展管理模块尚未初始化")
                result = self.extension_hub.call(arguments)
            elif name == "remote_ssh":
                result = self._call_remote_ssh(arguments)
            elif name == "subagent":
                result = self._call_subagent(arguments)
            elif name == "skills":
                result = self._call_skills(arguments)
            elif name == "external_mcp":
                result = self._call_external_mcp(arguments)
            elif self.extension_hub is not None and self.extension_hub.has_pinned(name):
                result = self.extension_hub.call({"action": "call", "name": name, "arguments": arguments})
            else:
                pinned_mcp = self.mcps.resolve_pinned(name, self.extension_hub.pinned_ids() if self.extension_hub else [])
                if pinned_mcp is not None:
                    srv_name, tool_name = pinned_mcp
                    result = self._call_external_mcp({"action": "call", "server": srv_name, "tool": tool_name, "arguments": arguments})
                else:
                    raise ValueError(f"未知工具：{name}")
            hint = self.workflow.rules_for_first_tool()
            if hint:
                result["project_rules"] = hint
            steers = self.guard.pop_steers()
            if steers:
                result["user_instructions"] = steers
            if isinstance(result, dict):
                if not is_chat and caller_tag:
                    try:
                        notices = self.chat.pop_work_notices(caller_tag, client=caller_client)
                        if notices:
                            result["chat_notices"] = notices
                    except Exception:
                        pass
                exec_hint = self._build_execution_hint(name, arguments, result, step_n, read_n, emit_mid_warn)
                if exec_hint:
                    result["execution_hint"] = exec_hint
            pub_result = {key: val for key, val in result.items() if key != "_mcp_content"} if isinstance(result, dict) else result
            self.events.publish({"type": "tool", "tool": name, "result": pub_result})
            return result
        finally:
            now_mono = time.monotonic()
            with self._turn_lock:
                keys_to_touch = {session_key}
                if is_chat_wait and caller_tag:
                    keys_to_touch.add(f"sid:{caller_tag}")
                for key in keys_to_touch:
                    st = self._turn_states.get(key)
                    if st is not None:
                        # 即使是纯 wait 心跳，也顺延已有会话的 last_at，防止 50s 轮询把真实步数清零
                        st["last_at"] = now_mono
            self.guard.end_run()

    def handle_jsonrpc(self, message: dict[str, Any]) -> dict[str, Any] | None:
        request_id = message.get("id")
        method = message.get("method")
        params = message.get("params", {})
        if params is None:
            params = {}
        if not isinstance(method, str):
            return self._error(request_id, -32600, "无效的 JSON-RPC 请求")
        if not isinstance(params, dict):
            return self._error(request_id, -32602, "params 必须是对象")
        try:
            if method == "initialize":
                version = params.get("protocolVersion", "2025-03-26")
                if version not in {"2025-03-26", "2025-06-18", "2025-11-25"}:
                    version = "2025-11-25"
                client_info = params.get("clientInfo") if isinstance(params.get("clientInfo"), dict) else {}
                client_name = str(client_info.get("name") or "").strip()[:40]
                if client_name and not getattr(self._caller_ctx, "info", None):
                    self._last_stdio_client = client_name
                result = {
                    "protocolVersion": version,
                    "capabilities": {"tools": {"listChanged": True}},
                    "serverInfo": {"name": "GeminiMate", "version": __version__},
                    "instructions": self._build_instructions(),
                }
            elif method == "notifications/initialized" or method.startswith("notifications/"):
                return None
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": self.tool_definitions()}
            elif method == "tools/call":
                tool_name = params.get("name")
                arguments = params.get("arguments", {})
                if not isinstance(tool_name, str) or not tool_name:
                    return self._error(request_id, -32602, "name 必须是工具名称字符串")
                if not isinstance(arguments, dict):
                    return self._error(request_id, -32602, "arguments 必须是对象")
                try:
                    self._validate_tool_arguments(tool_name, arguments)
                except ToolInputError as error:
                    return self._error(request_id, -32602, str(error))
                except Exception as error:
                    return {
                        "jsonrpc": "2.0",
                        "id": request_id,
                        "result": {"content": [{"type": "text", "text": str(error)}], "isError": True},
                    }
                try:
                    value = self.call_tool(tool_name, arguments)
                except Exception as error:
                    return {
                        "jsonrpc": "2.0",
                        "id": request_id,
                        "result": {"content": [{"type": "text", "text": str(error)}], "isError": True},
                    }
                mcp_content = value.pop("_mcp_content", None) if isinstance(value, dict) else None
                if isinstance(mcp_content, list) and mcp_content:
                    content_blocks = list(mcp_content)
                    extra = {key: value[key] for key in ("project_rules", "user_instructions", "execution_hint", "chat_notices") if key in value}
                    if extra:
                        content_blocks.append({"type": "text", "text": json.dumps(extra, ensure_ascii=False)})
                else:
                    content_blocks = [{"type": "text", "text": json.dumps(value, ensure_ascii=False)}]
                result = {"content": content_blocks, "structuredContent": value, "isError": False}
            elif method == "resources/list":
                result = {"resources": []}
            elif method == "prompts/list":
                result = {"prompts": []}
            else:
                return self._error(request_id, -32601, f"未知方法：{method}")
            if request_id is None:
                return None
            if method == "tools/call":
                return {"jsonrpc": "2.0", "id": request_id, "result": result}
            return {"jsonrpc": "2.0", "id": request_id, "result": result}
        except Exception as error:
            return self._error(request_id, -32603, str(error))

    @staticmethod
    def _error(request_id: Any, code: int, message: str) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}
