"""轻量运行日志：零第三方依赖，自动脱敏并带 core.log 5MB 自截断保护。"""

from __future__ import annotations

import os
import re
import sys
import threading
import time
from pathlib import Path

from .storage import data_root


CORE_LOG_MAX_BYTES = 5 * 1024 * 1024
CORE_LOG_KEEP_BYTES = 1 * 1024 * 1024

_LOG_LOCK = threading.Lock()
_SECRET_PATTERNS = (
    re.compile(r"""(?i)((?:authorization\s*[:=]\s*)?bearer\s+)(?:"[^"\r\n]*"|'[^'\r\n]*'|[^\s,;"'&]+)"""),
    re.compile(
        r"""(?i)(["']?(?:api[_-]?key|token|secret|password|passwd|access[_-]?token|refresh[_-]?token)["']?\s*[=:]\s*)(?:"[^"\r\n]*"|'[^'\r\n]*'|[^\s,;"'&}\]]+)"""
    ),
    re.compile(r"(/mcp/)([A-Za-z0-9._~-]{8,})"),
)


def sanitize_log_text(text: str) -> str:
    cleaned = str(text or "")
    for pattern in _SECRET_PATTERNS:
        cleaned = pattern.sub(r"\1[REDACTED]", cleaned)
    return cleaned


def _core_log_path() -> Path:
    log_dir = Path(os.environ.get("GEMINIMATE_LOG_DIR", str(data_root() / "logs"))).expanduser()
    return log_dir / "core.log"


def truncate_core_log_if_needed(*, max_bytes: int | None = None, log_path: Path | None = None) -> bool:
    """若 core.log 超过阈值，原地保留尾部内容并截断旧日志（兼容已打开的文件句柄）。"""
    limit = CORE_LOG_MAX_BYTES if max_bytes is None else max(1024, int(max_bytes))
    target = log_path if log_path is not None else _core_log_path()
    try:
        if target.is_symlink() or not target.is_file():
            return False
        size = target.stat().st_size
        if size <= limit:
            return False
        keep = min(CORE_LOG_KEEP_BYTES, max(512, limit // 2))
        with target.open("r+b") as handle:
            handle.seek(max(0, size - keep))
            tail = handle.read()
            newline_pos = tail.find(b"\n")
            if newline_pos != -1 and newline_pos + 1 < len(tail):
                tail = tail[newline_pos + 1 :]
            stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime())
            notice = f"[{stamp}] [INFO] [runtime_log] core.log 超过 {limit} 字节上限，已自动截断旧日志\n".encode("utf-8")
            handle.seek(0)
            handle.write(notice)
            handle.write(tail)
            handle.truncate()
            handle.flush()
        return True
    except OSError:
        return False


def log_event(
    module: str,
    message: str,
    *,
    level: str = "INFO",
    error: BaseException | None = None,
) -> str:
    """输出结构化单行日志到 stderr（ProcessSupervisor 托管时直接落盘到 core.log）。"""
    stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime())
    lvl = str(level or "INFO").strip().upper()
    mod = str(module or "core").strip() or "core"
    body = sanitize_log_text(message).replace("\r", " ").replace("\n", " ").strip()
    if error is not None:
        err_text = sanitize_log_text(f"{type(error).__name__}: {error}").replace("\r", " ").replace("\n", " ").strip()
        body = f"{body} | {err_text}" if body else err_text
    line = f"[{stamp}] [{lvl}] [{mod}] {body}"
    with _LOG_LOCK:
        truncate_core_log_if_needed()
        try:
            sys.stderr.write(line + "\n")
            sys.stderr.flush()
        except Exception:
            pass
    return line


def log_info(module: str, message: str) -> str:
    return log_event(module, message, level="INFO")


def log_warn(module: str, message: str, *, error: BaseException | None = None) -> str:
    return log_event(module, message, level="WARN", error=error)


def log_error(module: str, message: str, *, error: BaseException | None = None) -> str:
    return log_event(module, message, level="ERROR", error=error)
