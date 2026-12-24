"""Pi 子代理执行器：将受限子任务交给本机 Pi CLI 执行并结构化回传。"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from .guard import Guard
from .ledger import Ledger
from .platform_compat import (
    IS_WINDOWS,
    kill_process_group,
    popen_group_kwargs,
    real_home_dir,
    safe_chmod,
    terminate_process_tree,
)
from .storage import data_root, load_config, update_config
from .workspace import WorkspaceError, WorkspaceManager


SUPPORTED_BACKENDS = ("pi",)
THINKING_LEVELS = ("off", "minimal", "low", "medium", "high", "xhigh", "max")
READONLY_TOOLS = "read,grep,find,ls"
READWRITE_TOOLS = "read,grep,find,ls,edit,write,bash"
MAX_TASK_CHARS = 20_000
MAX_RESULT_CHARS = 16_000
MAX_ERROR_CHARS = 2_000
MAX_LOG_BYTES = 5 * 1024 * 1024
MAX_FINISHED_JOBS = 50
MAX_TOOL_CALL_RECORDS = 40

_MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,119}$")
_EXTRA_SECRET_PATTERNS = (
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"\b(sk-[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|AIza[0-9A-Za-z_-]{30,}|AKIA[0-9A-Z]{16}|tvly-[A-Za-z0-9_-]{24,})\b"),
)

_SYSTEM_PROMPT_SUFFIX_ZH = (
    "你当前作为 GeminiMate 调度的受限子代理运行，完成后结果会直接回传给上层 AI。"
    "请严格遵守：1) 仅在当前工作目录内开展分析或已授权修改；"
    "2) 禁止读取或输出 .env、*.key、*.pem、*.pass、~/.ssh、auth.json 等凭据文件内容；"
    "3) 直接输出简洁、可核验的结论，并尽量附上 文件路径:行号 依据。"
)

_SYSTEM_PROMPT_SUFFIX_EN = (
    "You are running as a delegated subagent via GeminiMate; your final answer returns directly to the parent AI. "
    "Follow these rules: 1) Stay strictly inside the current working directory; "
    "2) Never read or print credentials (.env, *.key, *.pem, *.pass, ~/.ssh, auth.json); "
    "3) Return concise, verifiable findings with exact file:line references."
)


def sanitize_output(text: str) -> str:
    cleaned = str(Ledger._sanitize(text))
    for pattern in _EXTRA_SECRET_PATTERNS:
        cleaned = pattern.sub("[已隐藏]", cleaned)
    return cleaned


def _truncate_head_tail(text: str, head_chars: int, tail_chars: int) -> tuple[str, int]:
    if len(text) <= head_chars + tail_chars:
        return text, 0
    omitted = len(text) - head_chars - tail_chars
    return f"{text[:head_chars]}\n... [中间省略 {omitted} 字符] ...\n{text[-tail_chars:]}", omitted


def _extract_assistant_text(message: dict[str, Any]) -> str:
    content = message.get("content")
    if isinstance(content, str):
        return content.strip()
    if not isinstance(content, list):
        return ""
    parts: list[str] = []
    for block in content:
        if isinstance(block, dict) and block.get("type") == "text":
            text = block.get("text")
            if isinstance(text, str) and text:
                parts.append(text)
    return "\n".join(parts).strip()


def parse_pi_jsonl(raw_stdout: str) -> dict[str, Any]:
    """按 LF 切分解析 Pi --mode json 输出，避免误切 JSON 字符串中的 Unicode 行分隔符。"""
    final_message: dict[str, Any] | None = None
    last_assistant_text = ""
    model = ""
    provider = ""
    stop_reason = ""
    error_message = ""
    turns = 0
    aborted = False
    usage_totals: dict[str, float] = {
        "input": 0.0,
        "output": 0.0,
        "cache_read": 0.0,
        "cache_write": 0.0,
        "total_tokens": 0.0,
        "cost": 0.0,
    }
    saw_usage = False
    tool_calls: list[dict[str, Any]] = []
    valid_events = 0
    session_id = ""

    for raw_line in raw_stdout.split("\n"):
        line = raw_line[:-1] if raw_line.endswith("\r") else raw_line
        stripped = line.strip()
        if not stripped:
            continue
        try:
            event = json.loads(stripped)
        except json.JSONDecodeError:
            continue
        if not isinstance(event, dict):
            continue
        valid_events += 1
        event_type = str(event.get("type") or "")

        if event_type == "session" and isinstance(event.get("id"), str):
            session_id = event["id"]
        elif event_type == "turn_end":
            turns += 1
        elif event_type == "agent_settled":
            aborted = bool(event.get("aborted"))
        elif event_type == "tool_execution_end":
            if len(tool_calls) < MAX_TOOL_CALL_RECORDS:
                entry: dict[str, Any] = {
                    "tool": str(event.get("toolName") or ""),
                    "is_error": bool(event.get("isError")),
                }
                if event.get("durationMs") is not None:
                    try:
                        entry["duration_ms"] = int(event["durationMs"])
                    except (TypeError, ValueError):
                        pass
                tool_calls.append(entry)
        elif event_type == "message_end":
            message = event.get("message")
            if isinstance(message, dict) and message.get("role") == "assistant":
                final_message = message
                msg_text = _extract_assistant_text(message)
                if msg_text:
                    last_assistant_text = msg_text
                if isinstance(message.get("model"), str):
                    model = message["model"]
                if isinstance(message.get("provider"), str):
                    provider = message["provider"]
                if isinstance(message.get("stopReason"), str):
                    stop_reason = message["stopReason"]
                    if stop_reason not in {"error", "aborted"}:
                        error_message = ""
                if isinstance(message.get("errorMessage"), str) and message["errorMessage"].strip():
                    error_message = message["errorMessage"].strip()
                msg_usage = message.get("usage")
                if isinstance(msg_usage, dict):
                    saw_usage = True
                    usage_totals["input"] += float(msg_usage.get("input") or 0)
                    usage_totals["output"] += float(msg_usage.get("output") or 0)
                    usage_totals["cache_read"] += float(msg_usage.get("cacheRead") or 0)
                    usage_totals["cache_write"] += float(msg_usage.get("cacheWrite") or 0)
                    usage_totals["total_tokens"] += float(msg_usage.get("totalTokens") or 0)
                    cost_info = msg_usage.get("cost")
                    if isinstance(cost_info, dict):
                        usage_totals["cost"] += float(cost_info.get("total") or 0)
        elif event_type == "agent_end":
            messages = event.get("messages")
            if isinstance(messages, list):
                for message in messages:
                    if isinstance(message, dict) and message.get("role") == "assistant":
                        final_message = message
                        msg_text = _extract_assistant_text(message)
                        if msg_text:
                            last_assistant_text = msg_text
                        if isinstance(message.get("stopReason"), str):
                            stop_reason = message["stopReason"]
                            if stop_reason not in {"error", "aborted"}:
                                error_message = ""
                        if isinstance(message.get("errorMessage"), str) and message["errorMessage"].strip():
                            error_message = message["errorMessage"].strip()
                        if isinstance(message.get("model"), str):
                            model = message["model"]
                        if isinstance(message.get("provider"), str):
                            provider = message["provider"]

    if final_message is not None and not last_assistant_text:
        last_assistant_text = _extract_assistant_text(final_message)

    usage_payload: dict[str, Any] | None = None
    if saw_usage:
        usage_payload = {
            "input": int(usage_totals["input"]),
            "output": int(usage_totals["output"]),
            "cache_read": int(usage_totals["cache_read"]),
            "cache_write": int(usage_totals["cache_write"]),
            "total_tokens": int(usage_totals["total_tokens"]),
            "cost": round(usage_totals["cost"], 6),
        }

    return {
        "valid_events": valid_events,
        "session_id": session_id,
        "result_text": last_assistant_text,
        "model": model,
        "provider": provider,
        "stop_reason": stop_reason,
        "error_message": error_message,
        "aborted": aborted,
        "turns": turns,
        "tool_calls": tool_calls,
        "usage": usage_payload,
    }


class SubagentManager:
    """管理 Pi 等本地 CLI 子代理的探测、权限校验、并发执行、日志留存与取消。"""

    def __init__(self, workspace: WorkspaceManager, guard: Guard, ledger: Ledger) -> None:
        self.workspace = workspace
        self.guard = guard
        self.ledger = ledger
        self._jobs: dict[str, dict[str, Any]] = {}
        self._jobs_lock = threading.Lock()
        self._version_cache: tuple[str, int, str] | None = None

    @staticmethod
    def config() -> dict[str, Any]:
        raw = load_config().get("subagent")
        cfg = raw if isinstance(raw, dict) else {}
        backend = str(cfg.get("backend") or "pi").strip().lower()
        if backend not in SUPPORTED_BACKENDS:
            backend = "pi"
        model = str(cfg.get("model") or "").strip()
        if model and not _MODEL_RE.match(model):
            model = ""
        thinking = str(cfg.get("thinking") or "").strip().lower()
        if thinking not in THINKING_LEVELS:
            thinking = ""
        try:
            timeout = int(cfg.get("timeout", 180) or 180)
        except (TypeError, ValueError):
            timeout = 180
        try:
            max_concurrent = int(cfg.get("max_concurrent", 2) or 2)
        except (TypeError, ValueError):
            max_concurrent = 2
        return {
            "enabled": bool(cfg.get("enabled", False)),
            "backend": backend,
            "allow_write": bool(cfg.get("allow_write", False)),
            "model": model,
            "thinking": thinking,
            "timeout": max(10, min(timeout, 240)),
            "max_concurrent": max(1, min(max_concurrent, 4)),
        }

    @staticmethod
    def _validate_model(model: str) -> str:
        cleaned = str(model or "").strip()
        if not cleaned:
            return ""
        if cleaned.startswith("-") or not _MODEL_RE.match(cleaned):
            raise ValueError("模型标识格式不合法，仅允许字母、数字及 . _ : / @ + -")
        return cleaned

    @staticmethod
    def _validate_thinking(thinking: str) -> str:
        cleaned = str(thinking or "").strip().lower()
        if not cleaned:
            return ""
        if cleaned not in THINKING_LEVELS:
            raise ValueError(f"thinking 仅支持：{', '.join(THINKING_LEVELS)}")
        return cleaned

    def update_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        def _apply(config: dict[str, Any]) -> None:
            current = dict(config.get("subagent") or {})
            if "enabled" in patch:
                current["enabled"] = bool(patch["enabled"])
            if "backend" in patch:
                backend = str(patch["backend"] or "pi").strip().lower()
                if backend not in SUPPORTED_BACKENDS:
                    raise ValueError(f"暂仅支持子代理后端：{', '.join(SUPPORTED_BACKENDS)}")
                current["backend"] = backend
            if "allow_write" in patch:
                current["allow_write"] = bool(patch["allow_write"])
            if "model" in patch:
                current["model"] = self._validate_model(str(patch["model"] or ""))
            if "thinking" in patch:
                current["thinking"] = self._validate_thinking(str(patch["thinking"] or ""))
            if "timeout" in patch:
                current["timeout"] = max(10, min(int(patch["timeout"]), 240))
            if "max_concurrent" in patch:
                current["max_concurrent"] = max(1, min(int(patch["max_concurrent"]), 4))
            config["subagent"] = current

        update_config(_apply)
        return self.status()

    @staticmethod
    def find_executable() -> str | None:
        override = (os.environ.get("GEMINIMATE_PI_BIN") or "").strip()
        if override:
            candidate = Path(override).expanduser()
            if candidate.is_file() and (IS_WINDOWS or os.access(candidate, os.X_OK)):
                return str(candidate.resolve(strict=False))
            return None

        found = shutil.which("pi")
        if found:
            return found

        home = Path(real_home_dir())
        candidates: list[Path] = []
        if IS_WINDOWS:
            appdata = os.environ.get("APPDATA")
            if appdata:
                candidates.extend([Path(appdata) / "npm" / "pi.cmd", Path(appdata) / "npm" / "pi.exe"])
            candidates.extend([home / ".local" / "bin" / "pi.exe", home / ".local" / "bin" / "pi.cmd"])
        else:
            candidates.extend([
                home / ".local" / "share" / "npm-global" / "bin" / "pi",
                home / ".npm-global" / "bin" / "pi",
                home / ".local" / "bin" / "pi",
                home / ".volta" / "bin" / "pi",
                home / ".asdf" / "shims" / "pi",
                Path("/opt/homebrew/bin/pi"),
                Path("/usr/local/bin/pi"),
            ])
            nvm_root = home / ".nvm" / "versions" / "node"
            if nvm_root.is_dir():
                for item in sorted(nvm_root.glob("*/bin/pi"), reverse=True):
                    candidates.append(item)
        for candidate in candidates:
            if candidate.is_file() and (IS_WINDOWS or os.access(candidate, os.X_OK)):
                return str(candidate)
        return None

    @staticmethod
    def _build_env(executable: str) -> dict[str, str]:
        env = os.environ.copy()
        exe_dir = str(Path(executable).parent)
        home = Path(real_home_dir())
        extra_dirs: list[str] = [exe_dir]
        if not IS_WINDOWS:
            for candidate in (
                "/opt/homebrew/bin",
                "/usr/local/bin",
                "/usr/bin",
                "/bin",
                "/usr/sbin",
                "/sbin",
                str(home / ".local" / "share" / "node" / "current" / "bin"),
            ):
                if Path(candidate).exists():
                    extra_dirs.append(candidate)
            env.setdefault("LANG", "en_US.UTF-8")
        else:
            env.setdefault("PYTHONIOENCODING", "utf-8")
        existing = [part for part in env.get("PATH", "").split(os.pathsep) if part]
        env["PATH"] = os.pathsep.join(dict.fromkeys([*extra_dirs, *existing]))
        env["NO_COLOR"] = "1"
        return env

    @staticmethod
    def _wrap_command(executable: str, args: list[str]) -> list[str]:
        if IS_WINDOWS and executable.lower().endswith((".cmd", ".bat")):
            return [os.environ.get("COMSPEC") or "cmd.exe", "/d", "/c", executable, *args]
        return [executable, *args]

    def probe_version(self, executable: str | None = None) -> str:
        exe = executable or self.find_executable()
        if not exe:
            return ""
        try:
            mtime_ns = Path(exe).stat().st_mtime_ns
        except OSError:
            return ""
        with self._jobs_lock:
            if self._version_cache and self._version_cache[0] == exe and self._version_cache[1] == mtime_ns:
                return self._version_cache[2]
        try:
            completed = subprocess.run(
                self._wrap_command(exe, ["--version"]),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=self._build_env(exe),
                timeout=8,
                check=False,
            )
            version = (completed.stdout or completed.stderr or "").strip().splitlines()
            parsed = version[0].strip()[:64] if version else ""
        except (OSError, subprocess.SubprocessError):
            parsed = ""
        with self._jobs_lock:
            self._version_cache = (exe, mtime_ns, parsed)
        return parsed

    def status(self) -> dict[str, Any]:
        cfg = self.config()
        exe = self.find_executable()
        version = self.probe_version(exe) if exe else ""
        with self._jobs_lock:
            running = sum(1 for item in self._jobs.values() if item.get("status") == "running")
            total_jobs = len(self._jobs)
        return {
            **cfg,
            "available": bool(exe),
            "executable": exe or "",
            "version": version,
            "running_count": running,
            "job_count": total_jobs,
        }

    def _resolve_cwd(self, cwd: str | None) -> Path:
        if cwd and str(cwd).strip():
            target = self.workspace.resolve(str(cwd).strip())
            if not target.is_dir():
                raise WorkspaceError(f"子代理工作目录不是文件夹：{cwd}")
            return target
        root = self.workspace.root
        if root is None:
            raise WorkspaceError("请先在控制台选择一个项目文件夹")
        return root

    def _prune_finished_jobs_locked(self) -> None:
        finished = [jid for jid, rec in self._jobs.items() if rec.get("status") != "running"]
        if len(finished) <= MAX_FINISHED_JOBS:
            return
        finished.sort(key=lambda jid: float(self._jobs[jid].get("finished_at") or 0.0))
        for jid in finished[:-MAX_FINISHED_JOBS]:
            self._jobs.pop(jid, None)

    @staticmethod
    def _build_pi_argv(
        executable: str,
        *,
        mode: str,
        model: str,
        thinking: str,
        language: str,
    ) -> list[str]:
        tools = READWRITE_TOOLS if mode == "readwrite" else READONLY_TOOLS
        prompt_note = _SYSTEM_PROMPT_SUFFIX_EN if language == "en-US" else _SYSTEM_PROMPT_SUFFIX_ZH
        args = [
            "--mode",
            "json",
            "-p",
            "--no-session",
            "--no-mcp",
            "--no-extensions",
            "--no-skills",
            "--no-prompt-templates",
            "--no-themes",
            "--no-approve",
            "--tools",
            tools,
            "--append-system-prompt",
            prompt_note,
        ]
        if model:
            args.extend(["--model", model])
        if thinking:
            args.extend(["--thinking", thinking])
        return SubagentManager._wrap_command(executable, args)

    def _format_job_snapshot(self, rec: dict[str, Any], *, include_result: bool = True) -> dict[str, Any]:
        status = str(rec["status"])
        elapsed = int(rec["duration_ms"]) if status != "running" else int((time.time() - float(rec["started_at"])) * 1000)
        payload: dict[str, Any] = {
            "job_id": rec["job_id"],
            "backend": rec["backend"],
            "mode": rec["mode"],
            "status": status,
            "exit_code": rec["exit_code"],
            "pid": rec["pid"],
            "cwd": rec["cwd"],
            "model": rec["model"],
            "thinking": rec["thinking"],
            "task_preview": rec["task_preview"],
            "duration_ms": elapsed,
            "log_file": rec["log_file"],
        }
        if include_result and status != "running":
            for key in ("result", "truncated", "omitted_chars", "error", "stop_reason", "turns", "tool_calls", "usage", "provider", "session_id"):
                if rec.get(key) is not None and rec.get(key) != "":
                    payload[key] = rec[key]
            if rec.get("truncated") and rec.get("log_file"):
                payload["truncation_hint"] = (
                    f"结果超过上限已折叠中间部分，完整输出日志保存在 {rec['log_file']}"
                    "（可用 extension_hub 调用 tool:read_folded_log 查看）。"
                )
        return payload

    def _write_log(self, log_path: Path, raw_stdout: str, raw_stderr: str) -> None:
        combined = raw_stdout if not raw_stderr else (
            f"{raw_stdout}\n[stderr]\n{raw_stderr}" if raw_stdout else f"[stderr]\n{raw_stderr}"
        )
        encoded = combined.encode("utf-8", errors="replace")
        if len(encoded) > MAX_LOG_BYTES:
            marker = "\n[日志超过 5MB 上限，已截断尾部]\n".encode("utf-8")
            encoded = encoded[: MAX_LOG_BYTES - len(marker)] + marker
        log_path.write_bytes(encoded)
        safe_chmod(log_path, 0o600)

    def _finalize_result(
        self,
        raw_stdout: str,
        raw_stderr: str,
        exit_code: int,
        *,
        timed_out: bool,
        cancelled: bool,
        kill_requested: bool,
        timeout_seconds: int,
        default_model: str,
    ) -> dict[str, Any]:
        parsed = parse_pi_jsonl(raw_stdout)
        safe_stderr = sanitize_output(raw_stderr.strip())
        safe_err_msg = sanitize_output(str(parsed["error_message"] or ""))
        raw_text = parsed["result_text"]
        if not raw_text and parsed["valid_events"] == 0 and raw_stdout.strip():
            raw_text = raw_stdout.strip()
        safe_text = sanitize_output(raw_text)
        folded_text, omitted_chars = _truncate_head_tail(safe_text, 6000, 10000)

        if kill_requested or cancelled:
            status = "cancelled"
            error = "任务已取消或客户端已断开连接"
        elif timed_out:
            status = "timed_out"
            error = f"Pi 子代理超过 {timeout_seconds} 秒上限，已终止"
        elif parsed["aborted"] or parsed["stop_reason"] == "aborted":
            status = "cancelled"
            error = safe_err_msg or "Pi 子代理运行已中止"
        elif parsed["stop_reason"] == "error":
            status = "failed"
            error = safe_err_msg or safe_stderr[:MAX_ERROR_CHARS] or "Pi 模型返回错误"
        elif exit_code != 0:
            status = "failed"
            error = safe_err_msg or safe_stderr[:MAX_ERROR_CHARS] or f"Pi 进程退出码 {exit_code}"
        elif not folded_text and safe_stderr:
            status = "failed"
            error = safe_stderr[:MAX_ERROR_CHARS]
        else:
            status = "completed"
            error = ""

        return {
            "status": status,
            "exit_code": exit_code,
            "result": folded_text,
            "truncated": omitted_chars > 0,
            "omitted_chars": omitted_chars,
            "error": error[:MAX_ERROR_CHARS],
            "model": parsed["model"] or default_model,
            "provider": parsed["provider"],
            "stop_reason": parsed["stop_reason"],
            "turns": parsed["turns"],
            "tool_calls": parsed["tool_calls"],
            "usage": parsed["usage"],
            "session_id": parsed["session_id"],
        }

    def _spawn_pi(
        self,
        *,
        executable: str,
        cwd: Path,
        task: str,
        mode: str,
        model: str,
        thinking: str,
        timeout_seconds: int,
        background: bool,
    ) -> dict[str, Any]:
        app_cfg = load_config()
        language = str(app_cfg.get("language") or "zh-CN")
        argv = self._build_pi_argv(executable, mode=mode, model=model, thinking=thinking, language=language)
        env = self._build_env(executable)

        log_dir = Path(os.environ.get("GEMINIMATE_LOG_DIR", str(data_root() / "logs"))).expanduser()
        log_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        job_id = f"pi-{int(time.time())}-{uuid.uuid4().hex[:6]}"
        log_path = log_dir / f"subagent-{job_id}.log"
        log_path.write_text("", encoding="utf-8")
        safe_chmod(log_path, 0o600)

        process = subprocess.Popen(
            argv,
            cwd=cwd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            **popen_group_kwargs(),
        )
        self.guard.register_process(process)
        stdin_thread: threading.Thread | None = None
        if process.stdin is not None:
            def _feed_stdin() -> None:
                try:
                    assert process.stdin is not None
                    process.stdin.write(task)
                    process.stdin.flush()
                except OSError:
                    pass
                finally:
                    try:
                        if process.stdin is not None:
                            process.stdin.close()
                    except OSError:
                        pass

            stdin_thread = threading.Thread(target=_feed_stdin, name=f"gm-{job_id}-in", daemon=True)
            stdin_thread.start()

        started_wall = time.time()
        started_mono = time.monotonic()
        record: dict[str, Any] = {
            "job_id": job_id,
            "backend": "pi",
            "mode": mode,
            "status": "running",
            "exit_code": None,
            "pid": process.pid,
            "cwd": str(cwd),
            "model": model,
            "thinking": thinking,
            "task_preview": " ".join(task.split())[:160],
            "started_at": started_wall,
            "finished_at": None,
            "duration_ms": 0,
            "log_file": log_path.name,
            "log_path": str(log_path),
            "process": process,
            "kill_requested": False,
        }
        with self._jobs_lock:
            self._prune_finished_jobs_locked()
            self._jobs[job_id] = record

        def _collect(cancel_event: threading.Event | None) -> dict[str, Any]:
            out_chunks: list[str] = []
            err_chunks: list[str] = []

            def _drain(stream: Any, bucket: list[str]) -> None:
                if stream is None:
                    return
                total = 0
                for part in iter(lambda: stream.read(4096), ""):
                    if total < MAX_LOG_BYTES:
                        remain = MAX_LOG_BYTES - total
                        piece = part[:remain]
                        bucket.append(piece)
                        total += len(piece)

            t_out = threading.Thread(target=_drain, args=(process.stdout, out_chunks), name=f"gm-{job_id}-out", daemon=True)
            t_err = threading.Thread(target=_drain, args=(process.stderr, err_chunks), name=f"gm-{job_id}-err", daemon=True)
            t_out.start()
            t_err.start()

            timed_out = False
            cancelled = False
            deadline = started_mono + timeout_seconds
            try:
                while process.poll() is None:
                    with self._jobs_lock:
                        if record.get("kill_requested"):
                            cancelled = True
                    if cancelled or (cancel_event is not None and cancel_event.is_set()):
                        cancelled = True
                        terminate_process_tree(process, force=True)
                        break
                    if time.monotonic() >= deadline:
                        timed_out = True
                        terminate_process_tree(process, force=True)
                        break
                    time.sleep(0.1)
                t_out.join(timeout=2.0)
                t_err.join(timeout=2.0)
                if stdin_thread is not None:
                    stdin_thread.join(timeout=1.0)
                rc = process.wait(timeout=2.0) if process.poll() is None else int(process.returncode or 0)
                if cancelled:
                    rc = 130
                elif timed_out:
                    rc = 124
            finally:
                for stream in (process.stdout, process.stderr):
                    if stream is not None:
                        try:
                            stream.close()
                        except OSError:
                            pass
                self.guard.unregister_process(process)
                kill_process_group(process.pid)

            raw_stdout = "".join(out_chunks)
            raw_stderr = "".join(err_chunks)
            self._write_log(log_path, raw_stdout, raw_stderr)
            duration_ms = max(0, int((time.monotonic() - started_mono) * 1000))
            with self._jobs_lock:
                kill_req = bool(record.get("kill_requested"))
            finalized = self._finalize_result(
                raw_stdout,
                raw_stderr,
                rc,
                timed_out=timed_out,
                cancelled=cancelled,
                kill_requested=kill_req,
                timeout_seconds=timeout_seconds,
                default_model=model,
            )
            with self._jobs_lock:
                record.update(finalized)
                record["finished_at"] = time.time()
                record["duration_ms"] = duration_ms
                record["process"] = None
                snapshot = self._format_job_snapshot(record, include_result=True)
            return snapshot

        if background:
            def _bg_worker() -> None:
                try:
                    _collect(None)
                except Exception as error:
                    with self._jobs_lock:
                        record["status"] = "failed"
                        record["exit_code"] = 1
                        record["error"] = sanitize_output(str(error))[:MAX_ERROR_CHARS]
                        record["finished_at"] = time.time()
                        record["duration_ms"] = max(0, int((time.monotonic() - started_mono) * 1000))
                        record["process"] = None

            threading.Thread(target=_bg_worker, name=f"gm-{job_id}", daemon=True).start()
            event = self.ledger.record({
                "tool": "subagent",
                "target": f"[background:{mode}] {record['task_preview']}",
                "workspace": str(cwd),
                "duration_ms": 0,
                "denied": False,
            })
            return {
                "job_id": job_id,
                "backend": "pi",
                "mode": mode,
                "status": "running",
                "background": True,
                "pid": process.pid,
                "cwd": str(cwd),
                "log_file": log_path.name,
                "event": event,
                "hint": "Pi 子代理已在后台启动，请使用 subagent(action='get', job_id=...) 查询进度与结果，或 subagent(action='cancel', job_id=...) 取消。",
            }

        cancel_event = self.guard.get_request_cancel_event()
        snapshot = _collect(cancel_event)
        event = self.ledger.record({
            "tool": "subagent",
            "target": f"[{mode}] {record['task_preview']}",
            "workspace": str(cwd),
            "duration_ms": snapshot["duration_ms"],
            "denied": False,
        })
        snapshot["event"] = event
        return snapshot

    def run_task(
        self,
        task: str,
        *,
        mode: str = "readonly",
        background: bool = False,
        timeout: int | None = None,
        model: str | None = None,
        thinking: str | None = None,
        cwd: str | None = None,
    ) -> dict[str, Any]:
        cfg = self.config()
        if not cfg["enabled"]:
            raise PermissionError("Pi 子代理尚未启用，请先在控制台「工具」页开启")
        cleaned_task = str(task or "").strip()
        if not cleaned_task:
            raise ValueError("task 不能为空")
        if len(cleaned_task) > MAX_TASK_CHARS:
            raise ValueError(f"task 长度不能超过 {MAX_TASK_CHARS} 个字符")

        resolved_mode = str(mode or "readonly").strip().lower()
        if resolved_mode not in {"readonly", "readwrite"}:
            raise ValueError("mode 仅支持 readonly 或 readwrite")
        if resolved_mode == "readwrite" and not cfg["allow_write"]:
            raise PermissionError("当前未开启 Pi 子代理写入权限，仅允许 readonly 模式；如需修改文件请在控制台「工具 → Pi 子代理」打开允许写入开关")

        executable = self.find_executable()
        if not executable:
            raise RuntimeError("未在本机找到 Pi CLI（可执行文件 pi），请先安装 @earendil-works/pi-coding-agent")

        target_cwd = self._resolve_cwd(cwd)
        chosen_model = self._validate_model(model if model is not None else cfg["model"])
        chosen_thinking = self._validate_thinking(thinking if thinking is not None else cfg["thinking"])

        if resolved_mode == "readwrite":
            self.guard.authorize("extension_write", f"subagent:pi(readwrite): {cleaned_task[:160]}", risky=True)
        else:
            self.guard.authorize("extension_read", f"subagent:pi(readonly): {cleaned_task[:160]}", risky=False)

        with self._jobs_lock:
            running = sum(1 for item in self._jobs.values() if item.get("status") == "running")
            if running >= cfg["max_concurrent"]:
                raise RuntimeError(f"Pi 子代理并发任务已达上限（{cfg['max_concurrent']}），请等待现有任务结束或先取消")

        if background:
            raw_timeout = int(timeout if timeout is not None else max(cfg["timeout"], 600))
            timeout_seconds = max(10, min(raw_timeout, 1800))
        else:
            raw_timeout = int(timeout if timeout is not None else cfg["timeout"])
            timeout_seconds = max(10, min(raw_timeout, 240))

        return self._spawn_pi(
            executable=executable,
            cwd=target_cwd,
            task=cleaned_task,
            mode=resolved_mode,
            model=chosen_model,
            thinking=chosen_thinking,
            timeout_seconds=timeout_seconds,
            background=bool(background),
        )

    def list_jobs(self) -> dict[str, Any]:
        with self._jobs_lock:
            items = [
                self._format_job_snapshot(rec, include_result=False)
                for rec in sorted(self._jobs.values(), key=lambda x: float(x["started_at"]), reverse=True)
            ]
        return {"jobs": items, "count": len(items)}

    def get_job(self, job_id: str) -> dict[str, Any]:
        jid = str(job_id or "").strip()
        if not jid:
            raise ValueError("job_id 不能为空")
        with self._jobs_lock:
            rec = self._jobs.get(jid)
            if rec is None:
                raise FileNotFoundError(f"找不到子代理任务：{jid}")
            return self._format_job_snapshot(rec, include_result=True)

    def cancel_job(self, job_id: str) -> dict[str, Any]:
        jid = str(job_id or "").strip()
        if not jid:
            raise ValueError("job_id 不能为空")
        with self._jobs_lock:
            rec = self._jobs.get(jid)
            if rec is None:
                raise FileNotFoundError(f"找不到子代理任务：{jid}")
            process = rec.get("process")
            cur_status = str(rec["status"])
            was_running = cur_status == "running" and process is not None
            if was_running:
                rec["kill_requested"] = True
        if was_running and process is not None:
            terminate_process_tree(process, force=True)
            kill_process_group(process.pid)
            self.ledger.record({"tool": "subagent", "target": f"cancel:{jid}", "duration_ms": 0, "denied": False})
        return {"job_id": jid, "cancelled": was_running, "status": "cancelled" if was_running else cur_status}
