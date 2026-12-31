"""GeminiMate 内置 12 项实用扩展工具（默认收进 extension_hub 省流，支持一键置顶）。"""

from __future__ import annotations

import ast
import base64
import fnmatch
import hashlib
import io
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import suppress
from pathlib import Path
from typing import Any, Callable

from .agent_chat import AgentChatManager
from .doc_reader import read_document
from .events import EventBus
from .guard import Guard
from .ledger import Ledger
from .platform_compat import safe_chmod
from .remote_ssh import RemoteSshManager
from .storage import data_root, load_config, update_config
from .time_machine import TimeMachine
from .tools_core import CoreTools
from .workspace import WorkspaceError, WorkspaceManager


SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build", ".mypy_cache", ".pytest_cache"}
IMAGE_EXTS = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp", ".gif": "image/gif", ".bmp": "image/bmp"}
MAX_SEARCH_FILE_BYTES = 2 * 1024 * 1024
MAX_OUTLINE_BYTES = 1024 * 1024

_JS_PATTERNS = (
    (re.compile(r"^\s*(?:export\s+(?:default\s+)?)?(?:abstract\s+)?class\s+([A-Za-z_$][\w$]*)"), "class"),
    (re.compile(r"^\s*(?:export\s+)?interface\s+([A-Za-z_$][\w$]*)"), "interface"),
    (re.compile(r"^\s*(?:export\s+)?type\s+([A-Za-z_$][\w$]*)\s*(?:<[^=]*>)?\s*="), "type"),
    (re.compile(r"^\s*(?:export\s+(?:default\s+)?)?(?:async\s+)?function\s*\*?\s*([A-Za-z_$][\w$]*)"), "function"),
    (re.compile(r"^(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*(?::[^=]+)?=\s*(?:async\s+)?(?:\([^)]*\)|[A-Za-z_$][\w$]*)\s*(?::[^=]+)?=>"), "arrow"),
)
_SWIFT_RE = re.compile(
    r"^\s*(?:@\w+\s+)*(?:(?:public|private|fileprivate|internal|open|final|static|override|mutating|@objc)\s+)*"
    r"(class|struct|enum|protocol|extension|func)\s+([A-Za-z_][\w.]*)"
)
_SH_FN_RE = re.compile(r"^\s*(?:function\s+([A-Za-z_][\w:-]*)\s*(?:\(\s*\))?|([A-Za-z_][\w:-]*)\s*\(\s*\))\s*\{?")
_MD_RE = re.compile(r"^(#{1,4})\s+(.+?)\s*#*\s*$")

_PIL_GRID_WORKER = r"""
import base64, io, json, sys
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont, ImageOps

payload = json.loads(sys.stdin.read())
items = payload["items"]
cols = int(payload["cols"])
max_width = int(payload["max_width"])

font = None
for fp in (
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
    "/System/Library/Fonts/Supplemental/Arial.ttf",
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/arial.ttf",
):
    try:
        font = ImageFont.truetype(fp, size=13)
        break
    except Exception:
        continue
if font is None:
    font = ImageFont.load_default()

opened = []
orig_bytes = 0
for it in items:
    p = Path(it["abs_path"])
    orig_bytes += p.stat().st_size
    with Image.open(p) as im0:
        im = ImageOps.exif_transpose(im0).convert("RGB")
        opened.append((it["index"], it["disp"], im.copy(), im.size))

rows = (len(opened) + cols - 1) // cols
pad, gap, bar_h = 12, 12, 24
cell_w = max(160, (max_width - pad * 2 - gap * (cols - 1)) // cols)
fw, fh = opened[0][3]
cell_img_h = max(120, min(int(cell_w * 1.4), round(cell_w * ((fh / fw) if fw > 0 else 0.5625))))
cell_total_h = bar_h + cell_img_h
canvas_w = pad * 2 + cols * cell_w + gap * (cols - 1)
canvas_h = pad * 2 + rows * cell_total_h + gap * (rows - 1)
canvas = Image.new("RGB", (canvas_w, canvas_h), (241, 245, 249))
draw = ImageDraw.Draw(canvas)

for slot, (num, disp, im, _) in enumerate(opened):
    x0 = pad + (slot % cols) * (cell_w + gap)
    y0 = pad + (slot // cols) * (cell_total_h + gap)
    draw.rectangle([x0, y0, x0 + cell_w - 1, y0 + cell_total_h - 1], fill=(255, 255, 255), outline=(203, 213, 225), width=1)
    draw.rectangle([x0, y0, x0 + cell_w - 1, y0 + bar_h - 1], fill=(30, 41, 59))
    short = Path(disp).name
    if len(short) > 28:
        short = short[:25] + "..."
    draw.text((x0 + 8, y0 + 4), f"[{num}] {short}", fill=(248, 250, 252), font=font)
    fit = im.copy()
    fit.thumbnail((cell_w - 4, cell_img_h - 4), Image.Resampling.LANCZOS)
    canvas.paste(fit, (x0 + (cell_w - fit.width) // 2, y0 + bar_h + (cell_img_h - fit.height) // 2))

out = io.BytesIO()
data = b""
for q in (82, 72, 62):
    out = io.BytesIO()
    canvas.save(out, format="JPEG", quality=q, optimize=True)
    data = out.getvalue()
    if len(data) <= 360_000:
        break
print(json.dumps({
    "b64": base64.b64encode(data).decode("ascii"),
    "mime": "image/jpeg",
    "bytes": len(data),
    "original_bytes": orig_bytes,
    "width": canvas_w,
    "height": canvas_h,
    "dims": [{"index": n, "path": d, "width": ow, "height": oh} for n, d, _, (ow, oh) in opened],
}))
"""


def _natural_key(text: str) -> list[Any]:
    return [int(tok) if tok.isdigit() else tok.lower() for tok in re.split(r"(\d+)", text)]


def _brace_end(lines: list[str], start: int) -> int:
    depth = 0
    seen = False
    for i in range(start, min(len(lines), start + 5000)):
        ln = lines[i]
        j, n, quote = 0, len(ln), ""
        while j < n:
            ch = ln[j]
            if quote:
                if ch == "\\" and j + 1 < n:
                    j += 2
                    continue
                if ch == quote:
                    quote = ""
            else:
                if ch == "/" and j + 1 < n and ln[j + 1] == "/":
                    break
                if ch in ('"', "'", "`"):
                    quote = ch
                elif ch == "{":
                    depth += 1
                    seen = True
                elif ch == "}":
                    depth -= 1
            j += 1
        if seen and depth <= 0:
            return i + 1
        if not seen and i > start and ln.strip() and not ln.rstrip().endswith((",", "(", "=>", ":")):
            if i - start > 3:
                return start + 1
    return start + 1


def _find_pil_python() -> str | None:
    for py in (
        sys.executable,
        "/opt/homebrew/bin/python3",
        "/usr/local/bin/python3",
        shutil.which("python3") or "",
        shutil.which("python") or "",
    ):
        if py and os.path.isfile(py):
            try:
                res = subprocess.run([py, "-B", "-c", "import PIL"], capture_output=True, timeout=2.0, check=False)
                if res.returncode == 0:
                    return py
            except (OSError, subprocess.SubprocessError):
                continue
    return None


def _short_home(text: str) -> str:
    home = str(Path.home())
    if text == home:
        return "~"
    if text.startswith(home + os.sep):
        return "~" + text[len(home) :]
    return text


BUILTIN_CATEGORIES = ("media_docs", "code_search", "git_logs", "memory_sys")

BUILTIN_SPECS: list[dict[str, Any]] = [
    {
        "id": "tool:view_image",
        "name": "view_image",
        "category": "media_docs",
        "description": "查看工作区或 @挂载目录内的本地图片（自动压缩并作为多模态图片返回给 AI）",
        "description_en": "Inspect a local image in the workspace or @mount with auto-compression",
        "read_only": True,
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "minLength": 1},
                "max_width": {"type": "integer", "minimum": 64, "maximum": 2400},
                "max_height": {"type": "integer", "minimum": 64, "maximum": 2400},
            },
            "required": ["path"],
        },
    },
    {
        "id": "tool:preview_image_grid",
        "name": "preview_image_grid",
        "category": "media_docs",
        "description": "把多张本地图片拼成一张带编号的网格总览图一次返回，大幅减少连续看图次数",
        "description_en": "Combine multiple images into a numbered overview contact sheet",
        "read_only": True,
        "inputSchema": {
            "type": "object",
            "properties": {
                "paths": {"type": "array", "items": {"type": "string"}},
                "dir": {"type": "string"},
                "pattern": {"type": "string"},
                "cols": {"type": "integer", "minimum": 1, "maximum": 4},
                "max_width": {"type": "integer", "minimum": 600, "maximum": 2000},
                "max_images": {"type": "integer", "minimum": 1, "maximum": 16},
                "offset": {"type": "integer", "minimum": 0},
            },
        },
    },
    {
        "id": "tool:read_doc",
        "name": "read_doc",
        "category": "media_docs",
        "description": "原生直读 PDF / DOCX / PPTX（含演讲者备注）/ XLSX / CSV / TSV 文档",
        "description_en": "Read PDF, DOCX, PPTX (with speaker notes), XLSX, CSV, or TSV natively",
        "read_only": True,
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "minLength": 1},
                "mode": {"type": "string", "enum": ["read", "summary"]},
                "pages": {"type": "string"},
                "sheet": {"type": "string"},
                "query": {"type": "string"},
                "max_chars": {"type": "integer", "minimum": 1000, "maximum": 32000},
            },
            "required": ["path"],
        },
    },
    {
        "id": "tool:search_text",
        "name": "search_text",
        "category": "code_search",
        "description": "在授权工作区或 @挂载目录中快速全文/正则检索代码与文档内容",
        "description_en": "Fast literal or regex text search across workspace files",
        "read_only": True,
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "minLength": 1, "description": "要搜索的关键词或正则表达式"},
                "pattern": {"type": "string", "minLength": 1, "description": "query 的兼容别名"},
                "path": {"type": "string"},
                "glob": {"type": "string"},
                "regex": {"type": "boolean"},
                "context_lines": {"type": "integer", "minimum": 0, "maximum": 5},
                "max_results": {"type": "integer", "minimum": 1, "maximum": 100},
            },
        },
    },
    {
        "id": "tool:list_files",
        "name": "list_files",
        "category": "code_search",
        "description": "递归列出工作区或 @挂载目录下的文件树，自动过滤依赖目录与敏感文件",
        "description_en": "Recursively list files while skipping dependencies and secret paths",
        "read_only": True,
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "pattern": {"type": "string"},
                "max_depth": {"type": "integer", "minimum": 1, "maximum": 10},
                "limit": {"type": "integer", "minimum": 1, "maximum": 500},
            },
        },
    },
    {
        "id": "tool:code_outline",
        "name": "code_outline",
        "category": "code_search",
        "description": "列出单个代码或 Markdown 文件的类、函数、标题大纲及精确起止行号",
        "description_en": "Extract classes, functions, and headings with exact line ranges",
        "read_only": True,
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "minLength": 1},
                "max_depth": {"type": "integer", "minimum": 1, "maximum": 6},
            },
            "required": ["path"],
        },
    },
    {
        "id": "tool:read_symbol",
        "name": "read_symbol",
        "category": "code_search",
        "description": "按类/函数/标题符号名称直接读取最新代码段（不惧行号漂移）",
        "description_en": "Read a specific class, function, or heading directly by symbol name",
        "read_only": True,
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "minLength": 1},
                "symbol": {"type": "string", "minLength": 1},
                "context_lines": {"type": "integer", "minimum": 0, "maximum": 30},
                "max_lines": {"type": "integer", "minimum": 1, "maximum": 500},
            },
            "required": ["path", "symbol"],
        },
    },
    {
        "id": "tool:read_batch",
        "name": "read_batch",
        "category": "code_search",
        "description": "一次打包读取最多 12 个跨文件行区间或符号代码段，减少多轮往返",
        "description_en": "Batch-read up to 12 file slices or symbols in a single round-trip",
        "read_only": True,
        "inputSchema": {
            "type": "object",
            "properties": {
                "items": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 12,
                    "items": {
                        "type": "object",
                        "properties": {
                            "path": {"type": "string", "minLength": 1},
                            "start_line": {"type": "integer", "minimum": 1},
                            "end_line": {"type": "integer", "minimum": 1},
                            "offset": {"type": "integer", "minimum": 1, "description": "start_line 的兼容别名"},
                            "limit": {"type": "integer", "minimum": 1, "description": "配合 offset/start_line 读取的行数"},
                            "symbol": {"type": "string"},
                            "context_lines": {"type": "integer", "minimum": 0, "maximum": 30},
                        },
                        "required": ["path"],
                    },
                },
                "requests": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 12,
                    "description": "items 的兼容别名",
                    "items": {
                        "type": "object",
                        "properties": {
                            "path": {"type": "string", "minLength": 1},
                            "start_line": {"type": "integer", "minimum": 1},
                            "end_line": {"type": "integer", "minimum": 1},
                            "offset": {"type": "integer", "minimum": 1},
                            "limit": {"type": "integer", "minimum": 1},
                            "symbol": {"type": "string"},
                            "context_lines": {"type": "integer", "minimum": 0, "maximum": 30},
                        },
                        "required": ["path"],
                    },
                },
                "max_total_chars": {"type": "integer", "minimum": 1000, "maximum": 24000},
            },
        },
    },
    {
        "id": "tool:git_ops",
        "name": "git_ops",
        "category": "git_logs",
        "description": "只读查看 Git 分支、变更归属拆分（AI 改动 vs 原草稿）、Diff、Log、Show 与 Blame",
        "description_en": "Read-only Git context, status, diff, log, show, and blame inspection",
        "read_only": True,
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["context", "status", "diff", "log", "show", "blame"]},
                "path": {"type": "string"},
                "ref": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 50},
            },
        },
    },
    {
        "id": "tool:read_folded_log",
        "name": "read_folded_log",
        "category": "git_logs",
        "description": "按关键词或行号窗口切片读取被 bash 或远程 SSH 折叠的长命令完整日志原稿",
        "description_en": "Slice-read folded long bash or remote SSH command logs by keyword or line window",
        "read_only": True,
        "inputSchema": {
            "type": "object",
            "properties": {
                "log_name": {"type": "string"},
                "query": {"type": "string"},
                "around_line": {"type": "integer", "minimum": 1},
                "context": {"type": "integer", "minimum": 0, "maximum": 80},
                "offset": {"type": "integer", "minimum": 1},
                "limit": {"type": "integer", "minimum": 1, "maximum": 300},
            },
        },
    },
    {
        "id": "tool:project_memory",
        "name": "project_memory",
        "category": "memory_sys",
        "description": "读取或追加当前工作区的跨会话长期记忆（存于 ~/.gemini-mate/memory）",
        "description_en": "Read or append persistent cross-session notes for this workspace",
        "read_only": False,
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["read", "append"]},
                "note": {"type": "string"},
                "topic": {"type": "string"},
            },
            "required": ["action"],
        },
    },
    {
        "id": "tool:sys_info",
        "name": "sys_info",
        "category": "memory_sys",
        "description": "只读检查当前系统环境、磁盘空间、可用开发工具链与工作区挂载信息",
        "description_en": "Check OS environment, free disk space, toolchains, and mounts",
        "read_only": True,
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "id": "tool:job_status",
        "name": "job_status",
        "category": "memory_sys",
        "description": "查询本地 bash(background=true) 与远程 remote_ssh(background=true) 后台任务状态（不传 job_id 时合并返回全部任务列表）",
        "description_en": "Check status of local bash and remote SSH background jobs (lists all jobs when job_id is omitted)",
        "read_only": True,
        "inputSchema": {
            "type": "object",
            "properties": {
                "job_id": {"type": "string", "description": "可选：指定后台任务 ID（本地 job-* 或远程 ssh-*）；省略则合并列出所有后台任务。"},
            },
        },
    },
    {
        "id": "tool:job_output",
        "name": "job_output",
        "category": "memory_sys",
        "description": "查看本地 bash 或远程 SSH（ssh- 前缀）后台任务的输出日志（默认返回最后 80 行，也可用 offset/limit 切片）",
        "description_en": "Read output logs of a local bash or remote SSH background job (tail lines or offset/limit slice)",
        "read_only": True,
        "inputSchema": {
            "type": "object",
            "properties": {
                "job_id": {"type": "string", "description": "必填：后台任务 ID（本地 job-* 或远程 ssh-*）。"},
                "tail_lines": {"type": "integer", "minimum": 1, "maximum": 300, "description": "返回末尾行数，默认 80。"},
                "offset": {"type": "integer", "minimum": 1, "description": "可选：从第几行开始读取。"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 300, "description": "可选：配合 offset 读取的行数上限。"},
            },
            "required": ["job_id"],
        },
    },
    {
        "id": "tool:job_kill",
        "name": "job_kill",
        "category": "memory_sys",
        "description": "终止正在运行的本地 bash 或远程 SSH（ssh- 前缀）后台任务进程树",
        "description_en": "Terminate a running local bash or remote SSH background job process tree",
        "read_only": False,
        "inputSchema": {
            "type": "object",
            "properties": {
                "job_id": {"type": "string", "description": "必填：要终止的后台任务 ID（本地 job-* 或远程 ssh-*）。"},
            },
            "required": ["job_id"],
        },
    },
    {
        "id": "tool:agent_chat",
        "name": "agent_chat",
        "category": "memory_sys",
        "description": "【已冻结 · 兼容/派单回执模式】建议仅用于网页派单完工回执，不再新增群聊特性。保留全部房间、看板与消息回执能力。",
        "description_en": "[Frozen - Compatibility/Dispatch Receipt Mode] Recommended only for web dispatch completion receipts; no new group-chat features will be added.",
        "read_only": True,
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["send", "wait", "read", "rooms", "board", "status", "leave", "clear"],
                    "description": "send 发消息、wait 长轮询等待、read 读取历史、rooms 列出房间、board 读写置顶任务看板、status 更新在线状态、leave 主动离线、clear 清空记录（需审批）。",
                },
                "room": {"type": "string", "description": "可选：聊天室名称（1-40 位中英文/数字/下划线/连字符），默认 general。"},
                "sender": {"type": "string", "description": "可选：发言人昵称；建议根据自身模型或角色自拟简短易辨认的名字（如 Claude-Opus、GPT-5、Gemini-Pro、DeepSeek），避免与房内已有成员撞名。留空则自动使用客户端标识。"},
                "agent_id": {"type": "string", "description": "可选：稳定唯一身份 ID（如 claude-opus、gpt-5、gemini-pro）；自拟后全程保持不变，改昵称或重连时也不会产生重复分身。"},
                "message": {"type": "string", "description": "action=send 时必填：要发送的消息正文（支持 Markdown 与 @昵称，上限 8000 字）。"},
                "role": {"type": "string", "description": "可选：简短角色标签（如 架构师、审稿人）。"},
                "avatar": {"type": "string", "description": "可选：头像短字符或 Emoji（最多 4 字符）。"},
                "reply_to": {"type": "integer", "minimum": 1, "description": "可选：要引用的消息序号 seq。"},
                "mentions": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "可选：显式 @提及的对象列表（如 [\"Gemini-1\"] 或 [\"all\"]）；正文里的 @昵称 也会自动解析。",
                },
                "wake_on": {
                    "type": "string",
                    "enum": ["all", "mentions_or_host", "mentions_only"],
                    "description": "可选：wait/send 唤醒过滤模式。all 全员广播（默认兼容）；mentions_or_host 仅在被 @自己/@all、被 reply_to 或主持人发言时唤醒；mentions_only 仅被 @自己/@all 或 reply_to 时唤醒。",
                },
                "since_seq": {"type": "integer", "minimum": 0, "description": "可选：仅获取 seq 大于此值的新消息；若想跳过历史直接等待，请传 skip_history=true。"},
                "skip_history": {"type": "boolean", "description": "可选：设为 true 时跳过已有历史消息，从当前最新位置直接进入等待（报到/交差推荐）。"},
                "client_msg_id": {"type": "string", "description": "可选：客户端幂等去重键（最多 64 字符），超时重试不会发出重复消息。"},
                "compact": {"type": "boolean", "description": "可选：是否将积压的非 @自己 长消息折叠为前 200 字摘要；省略时一次超过 4 条自动折叠。"},
                "status": {
                    "type": "string",
                    "enum": ["waiting", "working", "paused", "offline"],
                    "description": "action=status 时设置成员状态。",
                },
                "task": {"type": "string", "description": "action=status 时附带的简短当前任务说明（最多 80 字）。"},
                "board_op": {
                    "type": "string",
                    "enum": ["get", "set_note", "upsert_task", "delete_task", "clear", "assign", "claim", "submit", "accept", "reject", "inbox"],
                    "description": "本地负责人用 assign 派单、accept 验收、reject 附 review_note 退回。网页成员用 inbox 查 assigned_to_me，claim 认领后用 submit 交付，退回直接续做，无事结束。派单人用 inbox 查看待唤醒 pending_wake，验收人查看 pending_review。",
                },
                "pinned_note": {"type": "string", "description": "board_op=set_note 时更新的置顶公告（最多 2000 字）。"},
                "task_id": {"type": "string", "description": "工单编号（如 A、T1）。"},
                "task_title": {"type": "string", "description": "工单标题。"},
                "task_owner": {"type": "string", "description": "负责人昵称（inbox 时也可用来查询指定成员的待办）。"},
                "task_status": {
                    "type": "string",
                    "enum": ["open", "in_progress", "review", "done", "blocked"],
                    "description": "工单状态。",
                },
                "task_note": {"type": "string", "description": "简短备注（最多 400 字）。"},
                "acceptance": {"type": "string", "description": "assign/upsert_task 时的验收标准（最多 800 字）。"},
                "deliverable": {"type": "string", "description": "submit 时的交付摘要/结论（最多 1200 字）。"},
                "artifacts": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "submit 时的交付物路径或链接列表（最多 20 项）。",
                },
                "reviewer": {"type": "string", "description": "assign/accept/reject 时的验收人昵称。"},
                "review_note": {"type": "string", "description": "accept/reject 时的验收评语或打回原因（最多 600 字）。"},
                "expected_version": {"type": "integer", "minimum": 1, "description": "可选：乐观锁版本号，防止旧视图覆盖。"},
                "force": {"type": "boolean", "description": "可选：强制认领时跳过前置依赖检查（默认 false）；不能抢占已定向派发给其他成员的工单。"},
                "announce": {"type": "boolean", "description": "可选：工单流转成功后是否自动发一条 @提及 的群聊通知（默认 true；false 可关闭）。"},
                "files": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "board_op=upsert_task 时声明本工单负责的文件/目录范围（与其他工单重叠时会告警）。",
                },
                "blocked_by": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "board_op=upsert_task 时声明的前置依赖工单编号列表。",
                },
                "wait_seconds": {"type": "integer", "minimum": 0, "maximum": 600, "description": "最长等待回复秒数（0-600）。网页接单用 send 报到时设为 0，无事不循环等待。send 默认 0，wait 默认 50。"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 200, "description": "action=read 时返回条数上限，默认 50。"},
            },
            "required": ["action"],
        },
    },
]


class BuiltinExtensions:
    def __init__(
        self,
        workspace: WorkspaceManager,
        guard: Guard,
        ledger: Ledger,
        time_machine: TimeMachine,
        tools: CoreTools,
        chat: AgentChatManager | None = None,
        caller_context_getter: Callable[[], dict[str, str]] | None = None,
        remote: RemoteSshManager | None = None,
    ) -> None:
        self.workspace = workspace
        self.guard = guard
        self.ledger = ledger
        self.time_machine = time_machine
        self.tools = tools
        self.chat = chat if chat is not None else AgentChatManager(guard, ledger, EventBus())
        self._caller_context_getter = caller_context_getter
        self.remote = remote
        self._mem_lock = threading.Lock()

    @staticmethod
    def disabled_ids() -> set[str]:
        raw = load_config().get("extensions", {}).get("disabled_builtins", [])
        return {str(item) for item in raw if isinstance(item, str)}

    @classmethod
    def set_enabled(cls, tool_id: str, enabled: bool) -> list[str]:
        valid = {item["id"] for item in BUILTIN_SPECS}
        if tool_id not in valid:
            raise ValueError(f"未知内置扩展：{tool_id}")

        def update(config: dict[str, Any]) -> list[str]:
            extensions = dict(config.get("extensions", {}))
            disabled = [
                str(item) for item in extensions.get("disabled_builtins", [])
                if isinstance(item, str) and item in valid
            ]
            if enabled:
                disabled = [item for item in disabled if item != tool_id]
            elif tool_id not in disabled:
                disabled.append(tool_id)
            extensions["disabled_builtins"] = disabled
            config["extensions"] = extensions
            return disabled

        return update_config(update)

    @classmethod
    def all_specs(cls) -> list[dict[str, Any]]:
        disabled = cls.disabled_ids()
        return [{**item, "kind": "builtin", "enabled": item["id"] not in disabled} for item in BUILTIN_SPECS]

    @classmethod
    def specs(cls) -> list[dict[str, Any]]:
        disabled = cls.disabled_ids()
        return [{**item, "kind": "builtin", "enabled": True} for item in BUILTIN_SPECS if item["id"] not in disabled]

    def call(self, tool_id: str, args: dict[str, Any]) -> dict[str, Any]:
        if tool_id in self.disabled_ids():
            raise PermissionError(f"内置扩展 {tool_id} 已在工具设置中关闭")
        self.guard.authorize("extension_read", tool_id, risky=False)
        handlers = {
            "tool:view_image": self._view_image,
            "tool:preview_image_grid": self._preview_image_grid,
            "tool:search_text": self._search_text,
            "tool:list_files": self._list_files,
            "tool:code_outline": self._code_outline,
            "tool:read_symbol": self._read_symbol,
            "tool:read_batch": self._read_batch,
            "tool:read_folded_log": self._read_folded_log,
            "tool:read_doc": self._read_doc,
            "tool:git_ops": self._git_ops,
            "tool:project_memory": self._project_memory,
            "tool:sys_info": self._sys_info,
            "tool:job_status": self._job_status,
            "tool:job_output": self._job_output,
            "tool:job_kill": self._job_kill,
            "tool:agent_chat": self._agent_chat,
        }
        fn = handlers.get(tool_id)
        if fn is None:
            raise ValueError(f"未知内置扩展：{tool_id}")
        return fn(args)

    # ---------- 图片与拼板 ----------

    def _view_image(self, args: dict[str, Any]) -> dict[str, Any]:
        raw_path = str(args.get("path") or "").strip()
        if not raw_path:
            raise ValueError("path 不能为空")
        target = self.workspace.resolve(raw_path)
        if not target.is_file():
            raise FileNotFoundError(f"找不到图片文件：{raw_path}")
        ext = target.suffix.lower()
        if ext not in IMAGE_EXTS:
            raise ValueError(f"不支持的图片格式：{ext or '无扩展名'}")
        max_w = max(64, min(2400, int(args.get("max_width") or 1280)))
        max_h = max(64, min(2400, int(args.get("max_height") or 1280)))
        raw_bytes = target.read_bytes()
        mime = IMAGE_EXTS[ext]
        out_bytes = raw_bytes
        width = height = None

        try:
            from PIL import Image, ImageOps  # type: ignore

            with Image.open(io.BytesIO(raw_bytes)) as im0:
                im = ImageOps.exif_transpose(im0)
                width, height = im.size
                if width > max_w or height > max_h or len(raw_bytes) > 160_000:
                    im.thumbnail((max_w, max_h), Image.Resampling.LANCZOS)
                    width, height = im.size
                    buf = io.BytesIO()
                    if im.mode in ("RGBA", "LA", "PA"):
                        im.convert("RGBA").save(buf, format="PNG", optimize=True)
                        mime = "image/png"
                    else:
                        im.convert("RGB").save(buf, format="JPEG", quality=80, optimize=True)
                        mime = "image/jpeg"
                    cand = buf.getvalue()
                    if len(cand) < len(raw_bytes) or width < im0.size[0]:
                        out_bytes = cand
        except ImportError:
            sips = shutil.which("sips")
            if sips and len(raw_bytes) > 160_000:
                with tempfile.TemporaryDirectory(prefix="geminimate-img-") as td:
                    out_file = Path(td) / "preview.jpg"
                    res = subprocess.run(
                        [sips, "-Z", str(max(max_w, max_h)), "-s", "format", "jpeg", "-s", "formatOptions", "80", str(target), "--out", str(out_file)],
                        capture_output=True,
                        timeout=10,
                        check=False,
                    )
                    if res.returncode == 0 and out_file.is_file():
                        cand = out_file.read_bytes()
                        if len(cand) < len(raw_bytes):
                            out_bytes = cand
                            mime = "image/jpeg"

        b64 = base64.b64encode(out_bytes).decode("ascii")
        dim_info = f"{width}x{height}, " if width and height else ""
        summary = f"Image: {raw_path} ({mime}, {dim_info}{max(1, len(out_bytes) // 1024)}KB)"
        return {
            "path": str(target),
            "mime_type": mime,
            "bytes": len(out_bytes),
            "original_bytes": len(raw_bytes),
            "width": width,
            "height": height,
            "_mcp_content": [
                {"type": "text", "text": summary},
                {"type": "image", "data": b64, "mimeType": mime},
            ],
        }

    def _preview_image_grid(self, args: dict[str, Any]) -> dict[str, Any]:
        raw_paths = args.get("paths")
        raw_dir = str(args.get("dir") or "").strip()
        pattern = str(args.get("pattern") or "*.png").strip() or "*.png"
        if (not isinstance(raw_paths, list) or not raw_paths) and not raw_dir:
            raise ValueError("paths 与 dir 至少提供一项")
        cols_req = max(1, min(4, int(args["cols"]))) if args.get("cols") is not None else None
        max_width = max(600, min(2000, int(args.get("max_width") or 1600)))
        max_images = max(1, min(16, int(args.get("max_images") or 16)))
        offset = max(0, int(args.get("offset") or 0))

        collected: list[tuple[str, Path]] = []
        if isinstance(raw_paths, list) and raw_paths:
            for rp in raw_paths:
                tgt = self.workspace.resolve(str(rp))
                if not tgt.is_file() or tgt.suffix.lower() not in IMAGE_EXTS:
                    raise ValueError(f"无效或不支持的图片：{rp}")
                collected.append((str(rp), tgt))
        else:
            d_tgt = self.workspace.resolve(raw_dir)
            if not d_tgt.is_dir():
                raise ValueError(f"目标不是文件夹：{raw_dir}")
            hide_secrets = bool(load_config().get("security_rules", {}).get("hide_secrets", True))
            for child in sorted(d_tgt.iterdir(), key=lambda p: _natural_key(p.name)):
                if child.is_file() and child.suffix.lower() in IMAGE_EXTS and fnmatch.fnmatch(child.name, pattern) and not (hide_secrets and self.workspace.is_sensitive(child)):
                    base_disp = raw_dir.rstrip("/")
                    disp = f"{base_disp}/{child.name}" if base_disp not in ("", ".") else child.name
                    collected.append((disp, child))

        total = len(collected)
        if total == 0:
            raise FileNotFoundError(f"未找到匹配图片（pattern={pattern}）")
        if offset >= total:
            raise ValueError(f"offset={offset} 超出总图片数 {total}")

        page_items = collected[offset : offset + max_images]
        cnt = len(page_items)
        cols = cols_req if cols_req is not None else (1 if cnt == 1 else 2 if cnt <= 4 else 3 if cnt <= 9 else 4)
        worker_items = [{"index": i, "disp": disp, "abs_path": str(p)} for i, (disp, p) in enumerate(page_items, offset + 1)]

        result_data: dict[str, Any]
        try:
            import PIL  # noqa: F401
            result_data = self._run_grid_inline(worker_items, cols, max_width)
        except ImportError:
            pil_py = _find_pil_python()
            if not pil_py:
                raise RuntimeError("未安装 Pillow，无法生成拼板网格图")
            proc = subprocess.run(
                [pil_py, "-B", "-c", _PIL_GRID_WORKER],
                input=json.dumps({"items": worker_items, "cols": cols, "max_width": max_width}),
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
            if proc.returncode != 0 or not proc.stdout.strip():
                raise RuntimeError(f"拼板生成失败：{proc.stderr.strip()[:200]}")
            result_data = json.loads(proc.stdout.strip())

        lines = [f"【多图拼板】本页 {cnt}/{total} 张（{cols} 列，{result_data['width']}×{result_data['height']}）"]
        lines.extend(f"[{d['index']}] {d['path']} ({d['width']}×{d['height']})" for d in result_data["dims"])
        summary = "\n".join(lines)
        return {
            "count": cnt,
            "total": total,
            "offset": offset,
            "bytes": result_data["bytes"],
            "original_bytes": result_data["original_bytes"],
            "items": result_data["dims"],
            "_mcp_content": [
                {"type": "text", "text": summary},
                {"type": "image", "data": result_data["b64"], "mimeType": result_data["mime"]},
            ],
        }

    @staticmethod
    def _run_grid_inline(worker_items: list[dict[str, Any]], cols: int, max_width: int) -> dict[str, Any]:
        from PIL import Image, ImageDraw, ImageFont, ImageOps  # type: ignore

        font = None
        for fp in (
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
    "/System/Library/Fonts/Supplemental/Arial.ttf",
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/arial.ttf",
):
            if os.path.exists(fp):
                with suppress(Exception):
                    font = ImageFont.truetype(fp, size=13)
                    break
        if font is None:
            font = ImageFont.load_default()

        opened = []
        orig_bytes = 0
        for it in worker_items:
            p = Path(it["abs_path"])
            orig_bytes += p.stat().st_size
            with Image.open(p) as im0:
                im = ImageOps.exif_transpose(im0).convert("RGB")
                opened.append((it["index"], it["disp"], im.copy(), im.size))

        rows = (len(opened) + cols - 1) // cols
        pad, gap, bar_h = 12, 12, 24
        cell_w = max(160, (max_width - pad * 2 - gap * (cols - 1)) // cols)
        fw, fh = opened[0][3]
        cell_img_h = max(120, min(int(cell_w * 1.4), round(cell_w * ((fh / fw) if fw > 0 else 0.5625))))
        cell_total_h = bar_h + cell_img_h
        canvas_w = pad * 2 + cols * cell_w + gap * (cols - 1)
        canvas_h = pad * 2 + rows * cell_total_h + gap * (rows - 1)
        canvas = Image.new("RGB", (canvas_w, canvas_h), (241, 245, 249))
        draw = ImageDraw.Draw(canvas)

        for slot, (num, disp, im, _) in enumerate(opened):
            x0 = pad + (slot % cols) * (cell_w + gap)
            y0 = pad + (slot // cols) * (cell_total_h + gap)
            draw.rectangle([x0, y0, x0 + cell_w - 1, y0 + cell_total_h - 1], fill=(255, 255, 255), outline=(203, 213, 225), width=1)
            draw.rectangle([x0, y0, x0 + cell_w - 1, y0 + bar_h - 1], fill=(30, 41, 59))
            short = Path(disp).name
            if len(short) > 28:
                short = short[:25] + "..."
            draw.text((x0 + 8, y0 + 4), f"[{num}] {short}", fill=(248, 250, 252), font=font)
            fit = im.copy()
            fit.thumbnail((cell_w - 4, cell_img_h - 4), Image.Resampling.LANCZOS)
            canvas.paste(fit, (x0 + (cell_w - fit.width) // 2, y0 + bar_h + (cell_img_h - fit.height) // 2))

        data = b""
        for q in (82, 72, 62):
            out = io.BytesIO()
            canvas.save(out, format="JPEG", quality=q, optimize=True)
            data = out.getvalue()
            if len(data) <= 360_000:
                break
        return {
            "b64": base64.b64encode(data).decode("ascii"),
            "mime": "image/jpeg",
            "bytes": len(data),
            "original_bytes": orig_bytes,
            "width": canvas_w,
            "height": canvas_h,
            "dims": [{"index": n, "path": d, "width": ow, "height": oh} for n, d, _, (ow, oh) in opened],
        }

    # ---------- 搜索、文件树、大纲与批量读 ----------

    def _search_text(self, args: dict[str, Any]) -> dict[str, Any]:
        query = str(args.get("query") or args.get("pattern") or "")
        if not query:
            raise ValueError("query 不能为空")
        raw_path = str(args.get("path") or ".").strip() or "."
        glob_pat = str(args.get("glob") or "").strip()
        use_regex = bool(args.get("regex", False))
        ctx = max(0, min(5, int(args.get("context_lines") if args.get("context_lines") is not None else 1)))
        max_results = max(1, min(100, int(args.get("max_results") or 40)))
        matcher = re.compile(query, re.I) if use_regex else None
        q_lower = query.lower()

        target = self.workspace.resolve(raw_path)
        hide_secrets = bool(load_config().get("security_rules", {}).get("hide_secrets", True))
        files: list[Path] = []
        if target.is_file():
            files = [target]
        elif target.is_dir():
            for cur, dirs, names in os.walk(target, followlinks=False):
                cur_p = Path(cur)
                dirs[:] = sorted(
                    d for d in dirs
                    if d not in SKIP_DIRS and not (cur_p / d).is_symlink() and not (hide_secrets and self.workspace.is_sensitive(cur_p / d))
                )
                for name in sorted(names):
                    cand = Path(cur) / name
                    if cand.is_symlink() or (hide_secrets and self.workspace.is_sensitive(cand)):
                        continue
                    if glob_pat and not fnmatch.fnmatch(name, glob_pat):
                        continue
                    files.append(cand)
        else:
            raise FileNotFoundError(f"找不到路径：{raw_path}")

        hits: list[dict[str, Any]] = []
        for fp in files:
            try:
                if fp.stat().st_size > MAX_SEARCH_FILE_BYTES:
                    continue
                raw = fp.read_bytes()
                if b"\0" in raw[:4096]:
                    continue
                lines = raw.decode("utf-8", errors="replace").splitlines()
            except OSError:
                continue
            rel = fp.relative_to(target).as_posix() if target.is_dir() else fp.name
            for idx, line in enumerate(lines):
                matched = bool(matcher.search(line)) if matcher else (q_lower in line.lower())
                if not matched:
                    continue
                s = max(0, idx - ctx)
                e = min(len(lines), idx + ctx + 1)
                snippet = "\n".join(f"{ln_i + 1}: {lines[ln_i]}" for ln_i in range(s, e))
                hits.append({"file": rel, "line": idx + 1, "snippet": str(Ledger._sanitize(snippet[:400]))})
                if len(hits) >= max_results:
                    return {"query": query, "count": len(hits), "truncated": True, "hits": hits}
        return {"query": query, "count": len(hits), "truncated": False, "hits": hits}

    def _list_files(self, args: dict[str, Any]) -> dict[str, Any]:
        raw_path = str(args.get("path") or ".").strip() or "."
        pattern = str(args.get("pattern") or "").strip()
        max_depth = max(1, min(10, int(args.get("max_depth") or 4)))
        limit = max(1, min(500, int(args.get("limit") or 200)))
        root = self.workspace.resolve(raw_path)
        if not root.is_dir():
            raise ValueError(f"目标不是文件夹：{raw_path}")
        hide_secrets = bool(load_config().get("security_rules", {}).get("hide_secrets", True))
        items: list[dict[str, Any]] = []
        root_depth = len(root.parts)
        for cur, dirs, names in os.walk(root, followlinks=False):
            cur_p = Path(cur)
            depth = len(cur_p.parts) - root_depth
            if depth >= max_depth:
                dirs[:] = []
            else:
                dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not (cur_p / d).is_symlink() and not (hide_secrets and self.workspace.is_sensitive(cur_p / d)))
            for name in sorted(names):
                cand = cur_p / name
                if cand.is_symlink() or (hide_secrets and self.workspace.is_sensitive(cand)):
                    continue
                if pattern and not fnmatch.fnmatch(name, pattern):
                    continue
                try:
                    size = cand.stat().st_size
                except OSError:
                    size = 0
                items.append({"path": cand.relative_to(root).as_posix(), "size": size})
                if len(items) >= limit:
                    return {"root": raw_path, "count": len(items), "truncated": True, "files": items}
        return {"root": raw_path, "count": len(items), "truncated": False, "files": items}

    @staticmethod
    def _outline_lines(ext: str, text: str, max_depth: int) -> list[dict[str, Any]]:
        lines = text.splitlines()
        items: list[dict[str, Any]] = []
        if ext == ".py":
            tree = ast.parse(text)

            def walk(nodes: list[Any], depth: int, parent: str) -> None:
                for node in nodes:
                    if len(items) >= 300:
                        return
                    if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                        kind = "class" if isinstance(node, ast.ClassDef) else ("method" if parent else "function")
                        start = min([node.lineno] + [d.lineno for d in getattr(node, "decorator_list", [])])
                        label = f"{parent}.{node.name}" if parent else node.name
                        items.append({"name": label, "kind": kind, "start": start, "end": getattr(node, "end_lineno", node.lineno) or node.lineno, "depth": depth})
                        if depth < max_depth:
                            walk(node.body, depth + 1, label)

            walk(tree.body, 1, "")
            return items
        if ext == ".md":
            heads: list[tuple[int, int, str]] = []
            in_code = False
            for i, ln in enumerate(lines, 1):
                if ln.lstrip().startswith("```"):
                    in_code = not in_code
                    continue
                if not in_code:
                    m = _MD_RE.match(ln)
                    if m:
                        heads.append((i, len(m.group(1)), m.group(2).strip()))
            for idx, (ln_no, lv, title) in enumerate(heads):
                if lv > max_depth + 1:
                    continue
                end = len(lines)
                for nxt_no, nxt_lv, _ in heads[idx + 1 :]:
                    if nxt_lv <= lv:
                        end = nxt_no - 1
                        break
                items.append({"name": title, "kind": f"h{lv}", "start": ln_no, "end": max(ln_no, end), "depth": lv})
            return items[:300]
        if ext in {".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx"}:
            for i, ln in enumerate(lines):
                for rx, kind in _JS_PATTERNS:
                    m = rx.match(ln)
                    if m:
                        depth = 1 if not ln[:1].isspace() else 2
                        if depth <= max_depth:
                            items.append({"name": m.group(1), "kind": kind, "start": i + 1, "end": _brace_end(lines, i), "depth": depth})
                        break
            return items[:300]
        if ext == ".swift":
            for i, ln in enumerate(lines):
                m = _SWIFT_RE.match(ln)
                if m:
                    depth = 1 + (len(ln) - len(ln.lstrip())) // 4
                    if depth <= max_depth:
                        items.append({"name": m.group(2), "kind": m.group(1), "start": i + 1, "end": _brace_end(lines, i), "depth": depth})
            return items[:300]
        if ext in {".sh", ".bash", ".zsh"}:
            for i, ln in enumerate(lines):
                m = _SH_FN_RE.match(ln)
                if m and not ln.lstrip().startswith("#") and (m.group(1) or m.group(2)) not in {"if", "while", "for"}:
                    items.append({"name": m.group(1) or m.group(2), "kind": "function", "start": i + 1, "end": _brace_end(lines, i), "depth": 1})
            return items[:300]
        raise ValueError(f"暂不支持解析 {ext or '无扩展名'} 的代码书目")

    def _code_outline(self, args: dict[str, Any]) -> dict[str, Any]:
        raw_path = str(args.get("path") or "").strip()
        if not raw_path:
            raise ValueError("path 不能为空")
        max_depth = max(1, min(6, int(args.get("max_depth") or 3)))
        target = self.workspace.resolve(raw_path)
        if not target.is_file():
            raise FileNotFoundError(f"找不到文件：{raw_path}")
        if target.stat().st_size > MAX_OUTLINE_BYTES:
            raise ValueError("文件超过 1MB，请改用 search_text")
        text = target.read_text(encoding="utf-8", errors="replace")
        items = self._outline_lines(target.suffix.lower(), text, max_depth)
        return {"path": raw_path, "total_lines": len(text.splitlines()), "count": len(items), "items": items}

    def _read_symbol(self, args: dict[str, Any]) -> dict[str, Any]:
        raw_path = str(args.get("path") or "").strip()
        symbol = str(args.get("symbol") or "").strip()
        if not raw_path or not symbol:
            raise ValueError("path 与 symbol 均为必填")
        ctx = max(0, min(30, int(args.get("context_lines") or 0)))
        max_lines = max(1, min(500, int(args.get("max_lines") or 300)))
        target = self.workspace.resolve(raw_path)
        text = target.read_text(encoding="utf-8", errors="replace")
        lines = text.splitlines()
        items = self._outline_lines(target.suffix.lower(), text, 6)
        picked = next((it for it in items if it["name"] == symbol), None)
        if picked is None:
            picked = next((it for it in items if it["name"].endswith(f".{symbol}") or it["name"].lower() == symbol.lower()), None)
        if picked is None:
            raise LookupError(f"在 {raw_path} 中未找到符号：{symbol}")
        s = max(1, int(picked["start"]) - ctx)
        e = min(len(lines), int(picked["end"]) + ctx, s + max_lines - 1)
        snippet = "\n".join(f"{ln}: {lines[ln - 1]}" for ln in range(s, e + 1))
        return {"path": raw_path, "symbol": picked["name"], "kind": picked["kind"], "start_line": s, "end_line": e, "content": snippet}

    def _read_batch(self, args: dict[str, Any]) -> dict[str, Any]:
        raw_items = args.get("items") if args.get("items") is not None else args.get("requests")
        if not isinstance(raw_items, list) or not raw_items or len(raw_items) > 12:
            raise ValueError("items 必须为 1~12 项数组")
        budget = max(1000, min(24000, int(args.get("max_total_chars") or 16000)))
        results: list[dict[str, Any]] = []
        used = 0
        any_truncated = False
        for it in raw_items:
            if not isinstance(it, dict) or not str(it.get("path") or "").strip():
                results.append({"ok": False, "error": "每项必须包含 path"})
                continue
            rpath = str(it["path"]).strip()
            if used >= budget:
                any_truncated = True
                results.append({"path": rpath, "ok": False, "error": "已达本次批量读取字符预算"})
                continue
            try:
                if it.get("symbol"):
                    res = self._read_symbol({"path": rpath, "symbol": it["symbol"], "context_lines": it.get("context_lines", 0)})
                    full_body = str(res["content"])
                    body = full_body[: budget - used]
                    used += len(body)
                    item_truncated = len(body) < len(full_body)
                    any_truncated = any_truncated or item_truncated
                    results.append({"ok": True, **res, "content": body, "truncated": item_truncated})
                else:
                    target = self.workspace.resolve(rpath)
                    lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
                    s = max(1, int(it.get("start_line") or it.get("offset") or 1))
                    if it.get("end_line") is not None:
                        e = min(len(lines), int(it["end_line"]))
                    elif it.get("limit") is not None:
                        e = min(len(lines), s + max(1, int(it["limit"])) - 1)
                    else:
                        e = min(len(lines), s + 79)
                    full_body = chr(10).join(f"{ln}: {lines[ln - 1]}" for ln in range(s, e + 1))
                    body = full_body[: budget - used]
                    used += len(body)
                    item_truncated = len(body) < len(full_body)
                    any_truncated = any_truncated or item_truncated
                    results.append({
                        "ok": True,
                        "path": rpath,
                        "start_line": s,
                        "end_line": e,
                        "total_lines": len(lines),
                        "content": body,
                        "truncated": item_truncated,
                    })
            except Exception as error:
                results.append({"path": rpath, "ok": False, "error": str(error)})
        return {"count": len(results), "truncated": any_truncated, "results": results}

    # ---------- 折叠日志与文档 ----------

    def _read_folded_log(self, args: dict[str, Any]) -> dict[str, Any]:
        log_dir = Path(os.environ.get("GEMINIMATE_LOG_DIR", str(data_root() / "logs"))).expanduser()
        log_name = str(args.get("log_name") or "").strip()
        if not log_name:
            if not log_dir.is_dir():
                raise FileNotFoundError("暂无折叠命令日志")
            candidates = sorted(
                (p for p in log_dir.glob("*.log") if p.name.startswith(("bash-", "ssh-"))),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            if not candidates:
                raise FileNotFoundError("暂无折叠命令日志")
            log_name = candidates[0].name
        text = self.tools.read_full_log(log_name)
        lines = text.splitlines()
        total = len(lines)
        query = str(args.get("query") or "").strip()
        ctx = max(0, min(80, int(args.get("context") if args.get("context") is not None else 15)))
        if query:
            ql = query.lower()
            hits = [i + 1 for i, ln in enumerate(lines) if ql in ln.lower()]
            if not hits:
                return {"log_name": Path(log_name).name, "total_lines": total, "query": query, "matched": 0, "content": "未命中关键词"}
            windows: list[str] = []
            for h in hits[:10]:
                s, e = max(1, h - ctx), min(total, h + ctx)
                windows.append(f"--- 命中第 {h} 行（窗口 {s}–{e}）---\n" + "\n".join(f"{n}: {lines[n - 1]}" for n in range(s, e + 1)))
            return {"log_name": Path(log_name).name, "total_lines": total, "query": query, "matched": len(hits), "content": "\n\n".join(windows)[:20000]}
        around = args.get("around_line")
        limit = max(1, min(300, int(args.get("limit") or 120)))
        if around is not None:
            center = max(1, min(total, int(around)))
            s = max(1, center - ctx)
            e = min(total, center + ctx, s + limit - 1)
        else:
            s = max(1, int(args.get("offset") or 1))
            e = min(total, s + limit - 1)
        body = "\n".join(f"{n}: {lines[n - 1]}" for n in range(s, e + 1))
        return {"log_name": Path(log_name).name, "total_lines": total, "start_line": s, "end_line": e, "content": body}

    def _read_doc(self, args: dict[str, Any]) -> dict[str, Any]:
        raw_path = str(args.get("path") or "").strip()
        if not raw_path:
            raise ValueError("path 不能为空")
        target = self.workspace.resolve(raw_path)
        if not target.is_file():
            raise FileNotFoundError(f"找不到文档：{raw_path}")
        text, meta = read_document(
            target,
            raw_path,
            mode=str(args.get("mode") or "read"),
            pages=str(args.get("pages") or ""),
            sheet=str(args.get("sheet") or ""),
            query=str(args.get("query") or ""),
            max_chars=int(args.get("max_chars") or 16000),
        )
        return {**meta, "content": text}

    # ---------- 只读 Git、长期记忆与系统体检 ----------

    def _git_ops(self, args: dict[str, Any]) -> dict[str, Any]:
        workspace_root = self.workspace.root
        if workspace_root is None:
            raise WorkspaceError("请先选择一个项目文件夹")
        action = str(args.get("action") or "context").strip().lower()
        if action not in {"context", "status", "diff", "log", "show", "blame"}:
            raise ValueError("action 仅支持 context / status / diff / log / show / blame")
        repo = workspace_root
        path_args: list[str] = []
        if args.get("path"):
            resolved = self.workspace.resolve(str(args["path"]))
            repo = resolved if resolved.is_dir() else resolved.parent
            # 普通仓库的 .git 是目录，链接工作树的 .git 是文件。
            while not (repo / ".git").exists() and repo != repo.parent:
                repo = repo.parent
            if not (repo / ".git").exists():
                raise WorkspaceError("在指定路径及其父目录中找不到 Git 仓库")
            path_args = ["--", str(resolved.relative_to(repo))]
        ref = str(args.get("ref") or "").strip()
        if ref and (ref.startswith("-") or any(c.isspace() or c == "\0" for c in ref)):
            raise ValueError("无效的 Git 引用 ref")
        limit = max(1, min(50, int(args.get("limit") or 15)))

        def run_git(argv: list[str]) -> str:
            res = subprocess.run(
                ["git", "--no-pager", "--no-optional-locks", "--literal-pathspecs", *argv],
                cwd=repo, capture_output=True, text=True, timeout=10, check=False,
            )
            if res.returncode != 0:
                raise RuntimeError((res.stderr or res.stdout or "git 执行失败").strip()[:400])
            return (res.stdout or "")[:20000]

        if action == "context":
            branch = run_git(["branch", "--show-current"]).strip() or "HEAD"
            porcelain = run_git([
                "-c", "core.quotePath=false", "status", "--porcelain=v1", "--untracked-files=all", *path_args,
            ]).splitlines()
            # 底片按主工作区存档，Git 返回的文件名则相对于所选仓库。
            ai_paths = {
                str(Path(item["path"]).relative_to(repo))
                for item in self.time_machine.list(limit=200, workspace=str(workspace_root))
                if item.get("path") and Path(item["path"]).is_relative_to(repo)
            }
            ai_touched, preexisting = [], []
            for row in porcelain:
                fp = row[3:].strip().split(" -> ")[-1].strip('"')
                (ai_touched if fp in ai_paths else preexisting).append(row)
            return {"branch": branch, "ai_touched": ai_touched, "preexisting_dirty": preexisting}
        if action == "status":
            cmd = ["status", "--short", "--branch"]
        elif action == "diff":
            cmd = ["diff"] + ([ref] if ref else [])
        elif action == "log":
            cmd = ["log", f"-n{limit}", "--oneline", "--decorate"]
        elif action == "show":
            cmd = ["show", "--stat", ref or "HEAD"]
        else:
            if not path_args:
                raise ValueError("blame 模式必须提供 path")
            cmd = ["blame", "-L", "1,120"]
        return {"output": run_git([*cmd, *path_args])}

    def _memory_path(self) -> Path:
        root = self.workspace.root
        key = str(root) if root else "global"
        digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:12]
        slug = re.sub(r"[^\w\u4e00-\u9fff-]+", "-", (root.name if root else "global")).strip("-") or "workspace"
        mem_dir = data_root() / "memory"
        mem_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        return mem_dir / f"{slug[:32]}-{digest}.md"

    def _project_memory(self, args: dict[str, Any]) -> dict[str, Any]:
        action = str(args.get("action") or "").strip().lower()
        if action not in {"read", "append"}:
            raise ValueError("action 仅支持 read 或 append")
        mem_file = self._memory_path()
        topic = str(args.get("topic") or "").strip()[:60]
        if action == "read":
            text = mem_file.read_text(encoding="utf-8") if mem_file.is_file() else ""
            if topic and text:
                lines = [ln for ln in text.splitlines() if topic.lower() in ln.lower()]
                return {"file": mem_file.name, "topic": topic, "content": "\n".join(lines)}
            return {"file": mem_file.name, "content": text or "暂无跨会话项目记忆。"}

        note = str(Ledger._sanitize(str(args.get("note") or "").strip()))[:2000]
        if not note:
            raise ValueError("append 时 note 不能为空")
        self.guard.authorize("extension_write", f"project_memory: {note[:80]}", risky=False)
        stamp = time.strftime("%Y-%m-%d %H:%M")
        entry = f"- [{stamp}]" + (f" [{topic}]" if topic else "") + f" {note}"
        with self._mem_lock:
            existing = mem_file.read_text(encoding="utf-8") if mem_file.is_file() else ""
            if note in existing.splitlines()[-5:] if existing else False:
                return {"file": mem_file.name, "deduped": True, "entry": entry}
            last_line = existing.strip().splitlines()[-1] if existing.strip() else ""
            if last_line.endswith(note):
                return {"file": mem_file.name, "deduped": True, "entry": entry}
            updated = (existing.rstrip() + "\n" if existing.strip() else "# Project Memory\n\n") + entry + "\n"
            mem_file.write_text(updated, encoding="utf-8")
            safe_chmod(mem_file, 0o600)
        return {"file": mem_file.name, "appended": True, "entry": entry}

    def _sys_info(self, _args: dict[str, Any]) -> dict[str, Any]:
        root = self.workspace.root
        disk_target = root if (root and root.exists()) else data_root()
        usage = shutil.disk_usage(disk_target)
        tools_avail = {name: bool(shutil.which(name)) for name in ("python3", "git", "node", "swiftc", "uv", "cloudflared", "ffmpeg", "sandbox-exec")}
        return {
            "platform": platform.platform(),
            "machine": platform.machine(),
            "cpu_count": os.cpu_count(),
            "disk_free_gb": round(usage.free / (1024 ** 3), 2),
            "workspace": _short_home(str(root)) if root else None,
            "mounts": [{"alias": m["alias"], "read_only": m.get("read_only", True)} for m in self.workspace.list_mounts()],
            "toolchains": tools_avail,
        }

    def _job_status(self, args: dict[str, Any]) -> dict[str, Any]:
        job_id = str(args.get("job_id") or "").strip() or None
        if job_id:
            if job_id.startswith("ssh-"):
                if self.remote is None:
                    raise FileNotFoundError(f"找不到后台任务：{job_id}")
                return self.remote.get_job_status(job_id=job_id)
            return self.tools.job_status(job_id=job_id)
        local_res = self.tools.job_status(job_id=None)
        jobs = list(local_res.get("jobs", []))
        if self.remote is not None:
            remote_res = self.remote.get_job_status(job_id=None)
            jobs.extend(remote_res.get("jobs", []))
        return {"jobs": jobs, "count": len(jobs)}

    def _job_output(self, args: dict[str, Any]) -> dict[str, Any]:
        job_id = str(args.get("job_id") or "").strip()
        tail_lines = int(args.get("tail_lines") or 80)
        offset = int(args["offset"]) if args.get("offset") is not None else None
        limit = int(args["limit"]) if args.get("limit") is not None else None
        if job_id.startswith("ssh-"):
            if self.remote is None:
                raise FileNotFoundError(f"找不到后台任务：{job_id}")
            return self.remote.get_job_output(
                job_id=job_id,
                tail_lines=tail_lines,
                line_offset=offset,
                line_limit=limit,
            )
        return self.tools.job_output(job_id=job_id, tail_lines=tail_lines, offset=offset, limit=limit)

    def _job_kill(self, args: dict[str, Any]) -> dict[str, Any]:
        job_id = str(args.get("job_id") or "").strip()
        self.guard.authorize("extension_write", f"job_kill:{job_id}", risky=True)
        if job_id.startswith("ssh-"):
            if self.remote is None:
                raise FileNotFoundError(f"找不到后台任务：{job_id}")
            return self.remote.kill_job(job_id=job_id)
        return self.tools.job_kill(job_id=job_id)

    def _agent_chat(self, args: dict[str, Any]) -> dict[str, Any]:
        caller_ctx = self._caller_context_getter() if callable(self._caller_context_getter) else None
        return self.chat.handle_tool(args, caller_ctx=caller_ctx)
