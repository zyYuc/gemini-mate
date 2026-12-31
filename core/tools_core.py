"""受工作区、安全审批与文件底片保护的五项核心能力。"""

from __future__ import annotations

import difflib
import gzip
import json
import os
import platform
import shutil
import signal
import stat
import subprocess
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from .guard import Guard
from .ledger import Ledger
from .log_retention import LogRetention, find_managed_log
from .platform_compat import (
    IS_MACOS,
    IS_WINDOWS,
    kill_process_group,
    popen_group_kwargs,
    resolve_shell_argv,
    safe_chmod,
    sandbox_supported,
    terminate_process_tree,
)
from .runtime_log import log_warn
from .time_machine import TimeMachine
from .workflow_guide import WorkflowGuide
from .storage import data_root, load_config
from .workspace import WorkspaceError, WorkspaceManager


DEFAULT_OUTPUT_LINES = 120
STREAMED_READ_THRESHOLD = 1_000_000
MAX_READ_CHARS = 64_000


class CoreTools:
    def __init__(self, workspace: WorkspaceManager, guard: Guard, time_machine: TimeMachine, ledger: Ledger, workflow: WorkflowGuide):
        self.workspace = workspace
        self.guard = guard
        self.time_machine = time_machine
        self.ledger = ledger
        self.workflow = workflow
        self._jobs: dict[str, dict[str, Any]] = {}
        self._jobs_lock = threading.Lock()
        log_dir = Path(os.environ.get("GEMINIMATE_LOG_DIR", str(data_root() / "logs"))).expanduser()
        self.log_retention = LogRetention.resolve_active(log_dir)
        if self.log_retention is not None:
            self.log_retention.schedule()

    def reload_log_retention(self) -> LogRetention | None:
        log_dir = Path(os.environ.get("GEMINIMATE_LOG_DIR", str(data_root() / "logs"))).expanduser()
        self.log_retention = LogRetention.resolve_active(log_dir)
        return self.log_retention

    def read(self, path: str, offset: int = 1, limit: int = 800) -> dict[str, Any]:
        self.guard.authorize("read", path, risky=False)
        started = time.monotonic()
        target = self.workspace.resolve(path)
        if target.is_dir():
            result: Any = self.workspace.visible_entries(path)
        else:
            with target.open("rb") as raw_handle:
                if b"\0" in raw_handle.read(4096):
                    raise ValueError("不支持读取二进制文件，请改用 extension_hub 调用 tool:view_image 或 tool:read_doc")
            start = max(0, int(offset) - 1)
            line_limit = max(1, min(int(limit), 2000))
            selected: list[str] = []
            selected_chars = 0
            large_file = target.stat().st_size > STREAMED_READ_THRESHOLD
            scan_through = start + line_limit
            total_lines = 0
            has_more = False
            truncated = False
            stopped_early = False
            with target.open("r", encoding="utf-8") as handle:
                line_number = 0
                while True:
                    line = handle.readline(MAX_READ_CHARS + 1)
                    if not line:
                        break
                    line_was_cut = len(line) > MAX_READ_CHARS and not line.endswith(("\n", "\r"))
                    if line_was_cut:
                        while True:
                            rest = handle.readline(MAX_READ_CHARS + 1)
                            if not rest or rest.endswith(("\n", "\r")):
                                break
                    line_number += 1
                    if large_file and line_number > scan_through:
                        has_more = True
                        stopped_early = True
                        break
                    total_lines = line_number
                    if start < line_number <= scan_through:
                        if line_was_cut:
                            content_line = line[:MAX_READ_CHARS]
                            truncated = True
                        else:
                            content_line = line.removesuffix("\n").removesuffix("\r")
                        formatted = f"{line_number}: {content_line}"
                        if selected and selected_chars + len(formatted) + 1 > MAX_READ_CHARS:
                            truncated = True
                            has_more = True
                            stopped_early = True
                            break
                        if not selected and len(formatted) > MAX_READ_CHARS:
                            selected.append(formatted[:MAX_READ_CHARS])
                            truncated = True
                            if handle.readline(1):
                                has_more = True
                                stopped_early = True
                            break
                        selected.append(formatted)
                        selected_chars += len(formatted) + 1
                if not large_file and total_lines > scan_through:
                    has_more = True
            result = {
                "path": str(target),
                "offset": start + 1,
                "content": "\n".join(selected),
                "total_lines": None if stopped_early else total_lines,
                "has_more": has_more,
                "truncated": truncated,
            }
        event = {"tool": "read", "target": path, "duration_ms": int((time.monotonic() - started) * 1000), "workspace": str(self.workspace.root) if self.workspace.root else None, "status": "completed"}
        self.ledger.record(event)
        return {"result": result}

    def write(self, path: str, content: str) -> dict[str, Any]:
        started = time.monotonic()
        target = self.workspace.resolve(path, write=True)
        self.guard.authorize("write", path)
        before = target.read_text(encoding="utf-8") if target.exists() else ""
        snapshot = self.time_machine.before_write(target)
        self._atomic_write(target, content.encode("utf-8"))
        added, removed = self._line_delta(before, content)
        duration_ms = int((time.monotonic() - started) * 1000)
        event = self.ledger.record({"tool": "write", "target": path, "workspace": str(self.workspace.root) if self.workspace.root else None, "added": added, "removed": removed, "snapshot_id": snapshot["id"], "duration_ms": duration_ms, "status": "completed"})
        return {"path": str(target), "bytes": len(content.encode("utf-8")), "snapshot_id": snapshot["id"], "workflow_hint": self.workflow.after_change(), "event": event}

    def edit(self, path: str, old_string: str, new_string: str) -> dict[str, Any]:
        started = time.monotonic()
        if not old_string:
            raise ValueError("old_string 不能为空")
        target = self.workspace.resolve(path, write=True)
        current = target.read_text(encoding="utf-8")
        occurrences = current.count(old_string)
        if occurrences != 1:
            raise ValueError(f"old_string 必须唯一匹配，当前匹配 {occurrences} 处")
        self.guard.authorize("edit", path)
        updated = current.replace(old_string, new_string, 1)
        snapshot = self.time_machine.before_write(target)
        self._atomic_write(target, updated.encode("utf-8"))
        added, removed = self._line_delta(current, updated)
        diff = "".join(difflib.unified_diff(current.splitlines(keepends=True), updated.splitlines(keepends=True), fromfile="修改前", tofile="修改后"))
        duration_ms = int((time.monotonic() - started) * 1000)
        event = self.ledger.record({"tool": "edit", "target": path, "workspace": str(self.workspace.root) if self.workspace.root else None, "added": added, "removed": removed, "snapshot_id": snapshot["id"], "duration_ms": duration_ms, "status": "completed"})
        return {"path": str(target), "snapshot_id": snapshot["id"], "diff": diff, "workflow_hint": self.workflow.after_change(), "event": event}

    @staticmethod
    def _line_delta(before: str, after: str) -> tuple[int, int]:
        before_lines = before.splitlines()
        after_lines = after.splitlines()
        matcher = difflib.SequenceMatcher(a=before_lines, b=after_lines)
        added = removed = 0
        for operation, before_start, before_end, after_start, after_end in matcher.get_opcodes():
            if operation in {"replace", "delete"}:
                removed += before_end - before_start
            if operation in {"replace", "insert"}:
                added += after_end - after_start
        return added, removed

    def _build_bash_exec(self, command: str, root: Path, scratch: Path | None = None) -> tuple[list[str], dict[str, str]]:
        security_rules = load_config().get("security_rules", {})
        sandbox_enabled = bool(security_rules.get("sandbox_enabled", True))
        allow_network = bool(security_rules.get("allow_network", False))
        use_sandbox = sandbox_enabled and (IS_MACOS or sandbox_supported())
        if use_sandbox:
            if scratch is None:
                raise RuntimeError("沙盒执行缺少临时目录")
            sandbox = self._sandbox_command(
                command,
                root,
                scratch,
                self.workspace,
                allow_network=allow_network,
            )
            env = {
                "PATH": os.pathsep.join(
                    path for path in ("/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin", "/usr/sbin", "/sbin")
                    if Path(path).exists()
                ),
                "HOME": str(scratch),
                "PWD": str(root),
                "TMPDIR": str(scratch),
                "LANG": "en_US.UTF-8",
            }
            return sandbox, env
        env = os.environ.copy()
        if not IS_WINDOWS:
            base_bins = [
                path for path in ("/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin", "/usr/sbin", "/sbin")
                if Path(path).exists()
            ]
            existing_bins = [item for item in env.get("PATH", "").split(os.pathsep) if item]
            merged_bins = list(dict.fromkeys([*base_bins, *existing_bins]))
            env["PATH"] = os.pathsep.join(merged_bins)
            env.setdefault("LANG", "en_US.UTF-8")
        else:
            env.setdefault("PYTHONIOENCODING", "utf-8")
        env["PWD"] = str(root)
        return resolve_shell_argv(command), env

    def _prune_finished_jobs(self) -> None:
        finished_ids = [
            jid for jid, info in self._jobs.items()
            if info.get("status") != "running"
        ]
        if len(finished_ids) <= 50:
            return
        finished_ids.sort(key=lambda jid: float(self._jobs[jid].get("finished_at") or 0.0))
        for jid in finished_ids[:-50]:
            self._jobs.pop(jid, None)

    def _start_background_bash(self, command: str, root: Path, risky: bool, max_seconds: int) -> dict[str, Any]:
        security_rules = load_config().get("security_rules", {})
        use_sandbox = bool(security_rules.get("sandbox_enabled", True)) and (IS_MACOS or sandbox_supported())
        scratch_ctx: tempfile.TemporaryDirectory[str] | None = (
            tempfile.TemporaryDirectory(prefix="geminimate-bg-sandbox-") if use_sandbox else None
        )
        scratch_path = Path(scratch_ctx.name).resolve() if scratch_ctx is not None else None
        try:
            argv, env = self._build_bash_exec(command, root, scratch_path)
            log_dir = Path(os.environ.get("GEMINIMATE_LOG_DIR", str(data_root() / "logs"))).expanduser()
            log_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
            job_id = f"job-{int(time.time())}-{uuid.uuid4().hex[:6]}"
            event_id = uuid.uuid4().hex
            log_path = log_dir / f"{job_id}.log"
            log_path.write_text("", encoding="utf-8")
            safe_chmod(log_path, 0o600)
            process = subprocess.Popen(
                argv,
                cwd=root,
                text=True,
                encoding="utf-8",
                errors="replace",
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                env=env,
                **popen_group_kwargs(),
            )
        except Exception:
            if scratch_ctx is not None:
                scratch_ctx.cleanup()
            raise

        self.guard.register_process(process)
        started_wall = time.time()
        started_mono = time.monotonic()
        with self._jobs_lock:
            self._prune_finished_jobs()
            self._jobs[job_id] = {
                "job_id": job_id,
                "command": command,
                "workspace": str(root),
                "pid": process.pid,
                "status": "running",
                "exit_code": None,
                "started_at": started_wall,
                "finished_at": None,
                "duration_ms": 0,
                "log_file": log_path.name,
                "log_path": str(log_path),
                "max_seconds": max_seconds,
                "process": process,
                "kill_requested": False,
            }

        def _worker() -> None:
            timed_out = False
            try:
                def _pump_output() -> None:
                    if process.stdout is None:
                        return
                    with log_path.open("a", encoding="utf-8", errors="replace") as handle:
                        for chunk in iter(lambda: process.stdout.readline(), ""):
                            handle.write(chunk)
                            handle.flush()

                pump_thread = threading.Thread(target=_pump_output, name=f"gm-{job_id}-io", daemon=True)
                pump_thread.start()
                deadline = started_mono + max_seconds
                while process.poll() is None:
                    if time.monotonic() >= deadline:
                        timed_out = True
                        terminate_process_tree(process, force=True)
                        break
                    time.sleep(0.2)
                pump_thread.join(timeout=2.0)
                if process.stdout is not None:
                    process.stdout.close()
                rc = process.wait(timeout=2.0) if process.poll() is None else int(process.returncode or 0)
                if timed_out:
                    with log_path.open("a", encoding="utf-8", errors="replace") as handle:
                        handle.write(f"\n后台任务超过上限 {max_seconds} 秒，已终止。\n")
                    rc = 124
            except Exception as err:
                rc = 1
                try:
                    with log_path.open("a", encoding="utf-8", errors="replace") as handle:
                        handle.write(f"\n[后台任务异常] {err}\n")
                except OSError:
                    pass
            finally:
                self.guard.unregister_process(process)
                self._terminate_remaining_group(process.pid)
                if scratch_ctx is not None:
                    try:
                        scratch_ctx.cleanup()
                    except OSError:
                        pass
                finished_wall = time.time()
                duration_ms = int((time.monotonic() - started_mono) * 1000)
                final_status = "exited"
                with self._jobs_lock:
                    rec = self._jobs.get(job_id)
                    if rec is not None:
                        if rec.get("kill_requested"):
                            final_status = "killed"
                        elif timed_out:
                            final_status = "timed_out"
                        else:
                            final_status = "exited"
                        rec["process"] = None
                # 先完成记账，再向查询者发布终态。写盘期间不占用其他任务共用的锁。
                try:
                    self.ledger.update(event_id, {
                        "duration_ms": max(1, duration_ms),
                        "exit_code": rc,
                        "timed_out": timed_out,
                        "status": ("completed" if rc == 0 else "failed") if final_status == "exited" else final_status,
                        "denied": False,
                    })
                except Exception as err:
                    log_warn("tools_core", f"更新后台 bash 任务账本失败 ({job_id})", error=err)
                finally:
                    with self._jobs_lock:
                        if rec is not None:
                            rec.update(status=final_status, exit_code=rc, finished_at=finished_wall, duration_ms=duration_ms)

        event = self.ledger.record({
            "event_id": event_id,
            "tool": "bash",
            "target": f"[background:{job_id}] {command}",
            "workspace": str(root),
            "duration_ms": 0,
            "status": "running",
            "full_log": log_path.name,
            "denied": False,
        })
        threading.Thread(target=_worker, name=f"gm-{job_id}", daemon=True).start()
        return {
            "job_id": job_id,
            "status": "running",
            "background": True,
            "pid": process.pid,
            "command": command,
            "log_file": log_path.name,
            "event": event,
            "workflow_hint": self.workflow.after_change() if risky else None,
            "hint": "任务已在后台启动。请通过 extension_hub 调用 tool:job_status 或 tool:job_output 查询进度与输出，或 tool:job_kill 终止。",
        }

    def job_status(self, job_id: str | None = None) -> dict[str, Any]:
        with self._jobs_lock:
            if job_id:
                rec = self._jobs.get(str(job_id).strip())
                if rec is None:
                    raise FileNotFoundError(f"找不到后台任务：{job_id}")
                elapsed = rec["duration_ms"] if rec["status"] != "running" else int((time.time() - rec["started_at"]) * 1000)
                return {
                    "job_id": rec["job_id"],
                    "status": rec["status"],
                    "exit_code": rec["exit_code"],
                    "pid": rec["pid"],
                    "command": rec["command"],
                    "log_file": rec["log_file"],
                    "duration_ms": elapsed,
                }
            items = []
            for rec in sorted(self._jobs.values(), key=lambda x: float(x["started_at"]), reverse=True):
                elapsed = rec["duration_ms"] if rec["status"] != "running" else int((time.time() - rec["started_at"]) * 1000)
                items.append({
                    "job_id": rec["job_id"],
                    "status": rec["status"],
                    "exit_code": rec["exit_code"],
                    "pid": rec["pid"],
                    "command": rec["command"][:160],
                    "log_file": rec["log_file"],
                    "duration_ms": elapsed,
                })
            return {"jobs": items, "count": len(items)}

    def job_output(self, job_id: str, tail_lines: int = 80, offset: int | None = None, limit: int | None = None) -> dict[str, Any]:
        jid = str(job_id or "").strip()
        if not jid:
            raise ValueError("job_id 不能为空")
        with self._jobs_lock:
            rec = self._jobs.get(jid)
            if rec is None:
                raise FileNotFoundError(f"找不到后台任务：{jid}")
            status = rec["status"]
            exit_code = rec["exit_code"]
            log_path = Path(rec["log_path"])
            elapsed = rec["duration_ms"] if status != "running" else int((time.time() - rec["started_at"]) * 1000)
        text = log_path.read_text(encoding="utf-8", errors="replace") if log_path.is_file() else ""
        lines = text.splitlines()
        total = len(lines)
        if offset is not None:
            start = max(1, int(offset))
            lim = max(1, min(300, int(limit or 120)))
            end = min(total, start + lim - 1)
        else:
            tail = max(1, min(300, int(tail_lines or 80)))
            start = max(1, total - tail + 1) if total else 1
            end = total
        content = "\n".join(f"{n}: {lines[n - 1]}" for n in range(start, end + 1)) if total else ""
        return {
            "job_id": jid,
            "status": status,
            "exit_code": exit_code,
            "duration_ms": elapsed,
            "total_lines": total,
            "start_line": start if total else 0,
            "end_line": end,
            "output": content,
        }

    def job_kill(self, job_id: str) -> dict[str, Any]:
        jid = str(job_id or "").strip()
        if not jid:
            raise ValueError("job_id 不能为空")
        with self._jobs_lock:
            rec = self._jobs.get(jid)
            if rec is None:
                raise FileNotFoundError(f"找不到后台任务：{jid}")
            process = rec.get("process")
            cur_status = rec["status"]
            was_running = cur_status == "running" and process is not None
            if was_running:
                rec["kill_requested"] = True
        if was_running and process is not None:
            terminate_process_tree(process, force=True)
            self._terminate_remaining_group(process.pid)
        return {"job_id": jid, "killed": was_running, "status": "killed" if was_running else cur_status}

    def bash(self, command: str, timeout: int | None = None, background: bool = False) -> dict[str, Any]:
        root = self.workspace.root
        if root is None:
            raise WorkspaceError("请先在控制台选择一个项目文件夹")
        if not command.strip() or len(command) > 8000:
            raise ValueError("命令不能为空，且长度不得超过 8000 个字符")
        settings = load_config().get("tool_settings", {})
        security_rules = load_config().get("security_rules", {})
        sandbox_enabled = bool(security_rules.get("sandbox_enabled", True))
        default_timeout = int(settings.get("command_timeout", 60) or 60)
        effective_timeout = default_timeout if timeout is None else int(timeout)
        risky = self.guard.command_is_risky(command)
        self.guard.authorize("bash", command, risky=risky)
        if background:
            bg_max = max(30, min(int(timeout or 7200), 7200))
            return self._start_background_bash(command, root, risky, bg_max)
        timeout = max(1, min(effective_timeout, 240))
        started = time.monotonic()
        use_sandbox = sandbox_enabled and (IS_MACOS or sandbox_supported())
        if use_sandbox:
            with tempfile.TemporaryDirectory(prefix="geminimate-sandbox-") as temporary_directory:
                scratch = Path(temporary_directory).resolve()
                argv, env = self._build_bash_exec(command, root, scratch)
                output, return_code = self._run_bash_subprocess(argv, root, env, timeout)
        else:
            argv, env = self._build_bash_exec(command, root)
            output, return_code = self._run_bash_subprocess(argv, root, env, timeout)
        duration = int((time.monotonic() - started) * 1000)
        lines = output.splitlines()
        configured_limit = int(settings.get("log_fold_lines", DEFAULT_OUTPUT_LINES) or DEFAULT_OUTPUT_LINES)
        output_limit = int(os.environ.get("GEMINIMATE_OUTPUT_LINES", str(max(20, configured_limit))))
        full_log = None
        if len(lines) > output_limit:
            log_dir = Path(os.environ.get("GEMINIMATE_LOG_DIR", str(data_root() / "logs"))).expanduser()
            log_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
            full_log_path = log_dir / f"bash-{int(time.time())}-{os.getpid()}-{os.urandom(4).hex()}.log"
            full_log_path.write_text(output, encoding="utf-8")
            safe_chmod(full_log_path, 0o600)
            full_log = str(full_log_path)
            if self.log_retention is not None:
                self.log_retention.schedule()
            head_count = max(10, output_limit // 4)
            tail_count = max(10, output_limit - head_count)
            output = "\n".join(
                lines[:head_count]
                + [f"……中间省略 {len(lines) - head_count - tail_count} 行，完整日志已保存为 {full_log_path.name}（可用 extension_hub 调用 tool:read_folded_log 按关键词或行号切片读取）。"]
                + lines[-tail_count:]
            )
        timed_out = return_code == 124
        status = "timed_out" if timed_out else ("cancelled" if return_code == 130 else ("completed" if return_code == 0 else "failed"))
        event = self.ledger.record({
            "tool": "bash",
            "target": command,
            "workspace": str(root),
            "duration_ms": max(1, duration),
            "exit_code": return_code,
            "timed_out": timed_out,
            "status": status,
            "full_log": Path(full_log).name if full_log else None,
            "denied": False,
        })
        return {"exit_code": return_code, "output": output, "full_log": full_log, "duration_ms": duration, "event": event, "workflow_hint": self.workflow.after_change() if risky else None}

    def _run_bash_subprocess(self, argv: list[str], root: Path, env: dict[str, str], timeout: int) -> tuple[str, int]:
        process = subprocess.Popen(
            argv,
            cwd=root,
            text=True,
            encoding="utf-8",
            errors="replace",
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            env=env,
            **popen_group_kwargs(),
        )
        self.guard.register_process(process)
        chunks: list[str] = []

        def _drain() -> None:
            if process.stdout is None:
                return
            for part in iter(lambda: process.stdout.read(4096), ""):
                chunks.append(part)

        reader = threading.Thread(target=_drain, name=f"gm-bash-io-{process.pid}", daemon=True)
        reader.start()
        cancel_event = self.guard.get_request_cancel_event()
        deadline = time.monotonic() + timeout
        timed_out = False
        cancelled = False
        try:
            while process.poll() is None:
                if cancel_event is not None and cancel_event.is_set():
                    cancelled = True
                    terminate_process_tree(process, force=True)
                    break
                if time.monotonic() >= deadline:
                    timed_out = True
                    terminate_process_tree(process, force=True)
                    break
                time.sleep(0.1)
            reader.join(timeout=1.5)
            output = "".join(chunks)
            if cancelled:
                output = (output or "") + "\n客户端已断开连接，命令已中止。"
                return_code = 130
            elif timed_out:
                output = (output or "") + f"\n命令超过 {timeout} 秒，已结束等待。"
                return_code = 124
            else:
                return_code = int(process.returncode or 0)
        finally:
            if process.stdout is not None:
                try:
                    process.stdout.close()
                except OSError:
                    pass
            self.guard.unregister_process(process)
        self._terminate_remaining_group(process.pid)
        return output, return_code

    @staticmethod
    def read_full_log(name: str) -> str:
        log_dir = Path(os.environ.get("GEMINIMATE_LOG_DIR", str(data_root() / "logs"))).expanduser().resolve(strict=False)
        basename = Path(name).name
        raw = log_dir / basename
        if raw.is_symlink():
            raise FileNotFoundError("找不到指定的完整日志")
        candidate = raw.resolve(strict=False)
        if candidate.parent == log_dir and candidate.is_file() and not candidate.is_symlink():
            if candidate.suffix == ".gz":
                with gzip.open(candidate, "rt", encoding="utf-8", errors="replace") as handle:
                    return handle.read()
            return candidate.read_text(encoding="utf-8", errors="replace")
        archived = find_managed_log(log_dir, basename)
        if archived is None:
            raise FileNotFoundError("找不到指定的完整日志")
        if archived.suffix == ".gz":
            with gzip.open(archived, "rt", encoding="utf-8", errors="replace") as handle:
                return handle.read()
        return archived.read_text(encoding="utf-8", errors="replace")

    @staticmethod
    def _sandbox_command(
        command: str,
        workspace: Path,
        scratch: Path,
        workspace_manager: WorkspaceManager | None = None,
        *,
        allow_network: bool = False,
    ) -> list[str]:
        if platform.system() != "Darwin":
            raise RuntimeError("当前系统没有受支持的命令沙盒，bash 操作已安全停止")
        executable = shutil.which("sandbox-exec")
        if not executable:
            raise RuntimeError("找不到 macOS 命令沙盒 sandbox-exec，bash 操作已安全停止")
        canonical_workspace = workspace.resolve(strict=True)
        config = load_config()
        security_rules = config.get("security_rules", {})
        restrict_workspace = bool(security_rules.get("restrict_workspace", True))
        hide_secrets = bool(security_rules.get("hide_secrets", True))
        readable_roots = [
            "/System",
            "/usr",
            "/bin",
            "/sbin",
            "/Library/Apple",
            "/Library/Frameworks",
            "/Library/Developer/CommandLineTools",
            "/Applications/Xcode.app/Contents/Developer",
            "/opt/homebrew",
            "/usr/local",
        ]
        rules = [
            "(version 1)",
            "(deny default)",
            '(import "system.sb")',
            "(allow process*)",
            "(allow sysctl-read)",
            "(allow file-read-metadata)",
        ]
        literal = lambda path: json.dumps(str(path), ensure_ascii=False)
        for root in readable_roots:
            if Path(root).exists():
                rules.append(f"(allow file-read* (subpath {literal(root)}))")
                rules.append(f"(allow file-map-executable (subpath {literal(root)}))")
        if restrict_workspace:
            rules.extend([
                f"(allow file-read* (subpath {literal(canonical_workspace)}))",
                f"(allow file-write* (subpath {literal(canonical_workspace)}))",
            ])
            if workspace_manager is not None:
                for ro_root in workspace_manager.readonly_mount_roots():
                    rules.append(f"(allow file-read* (subpath {literal(ro_root)}))")
                for rw_root in workspace_manager.writable_mount_roots():
                    rules.append(f"(allow file-read* (subpath {literal(rw_root)}))")
                    rules.append(f"(allow file-write* (subpath {literal(rw_root)}))")
        else:
            rules.extend(["(allow file-read*)", "(allow file-write*)"])
        rules.extend([
            f"(allow file-read* (subpath {literal(scratch)}))",
            f"(allow file-write* (subpath {literal(scratch)}))",
            '(allow file-read* file-write* (literal "/dev/null") (literal "/dev/zero") (literal "/dev/tty"))',
            '(allow file-read* (literal "/dev/urandom"))',
        ])
        if hide_secrets:
            rules.append(
                f'(deny file-read* file-write* (require-all (require-not (subpath {literal(scratch)})) (regex #"(/|^)\\.env($|\\.)" #"\\.(key|pem|pass|p12|pfx|secret)$" #"(/|^)\\.ssh(/|$)" #"(/|^)\\.netrc(/|$)" #"(/|^)\\.npmrc(/|$)" #"(/|^)secrets\\.json(/|$)" #"(/|^)(id_rsa|id_ed25519|id_ecdsa)(/|$)" #"(/|^)credentials(/|$)")))'
            )
        if allow_network:
            rules.extend([
                '(allow file-read* (literal "/private/etc/hosts") (literal "/private/etc/resolv.conf") (subpath "/private/etc/ssl") (subpath "/private/var/run"))',
                "(allow network*)",
            ])
        else:
            rules.append("(deny network*)")
        return [executable, "-p", " ".join(rules), "/bin/bash", "-c", command]

    @staticmethod
    def _terminate_remaining_group(process_id: int) -> None:
        kill_process_group(process_id)

    @staticmethod
    def _atomic_write(target: Path, content: bytes) -> None:
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            file_mode = stat.S_IMODE(target.stat().st_mode)
        except FileNotFoundError:
            file_mode = 0o644
        descriptor, temporary_name = tempfile.mkstemp(prefix=f".{target.name}.", dir=target.parent)
        temporary = Path(temporary_name)
        try:
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(content)
                handle.flush()
                os.fsync(handle.fileno())
            safe_chmod(temporary, file_mode)
            os.replace(temporary, target)
        finally:
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass
