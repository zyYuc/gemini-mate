"""通用 Remote SSH 受控执行模块（零硬编码主机，严格参数校验、密钥隔离与状态灯探测）。"""

from __future__ import annotations

import concurrent.futures
import glob
import os
import re
import shlex
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

from .guard import Guard
from .log_retention import LogRetention
from .platform_compat import IS_WINDOWS, current_username, popen_group_kwargs, safe_chmod, terminate_process_tree
from .storage import data_root, load_config, load_json, save_json, update_config


ALIAS_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
TARGET_RE = re.compile(r"^[A-Za-z0-9_.-]+@[A-Za-z0-9_.-]+$")
HOST_RE = re.compile(r"^[A-Za-z0-9_.:-]+$")
USER_RE = re.compile(r"^[A-Za-z0-9_.-]+$")

READONLY_ALLOWED_HEADS = {
    "uname", "uptime", "hostname", "whoami", "id", "pwd", "ls", "cat", "head", "tail",
    "wc", "grep", "egrep", "fgrep", "rg", "find", "stat", "file", "df", "du", "free",
    "ps", "pgrep", "top", "journalctl", "which", "date",
}


class RemoteSshError(ValueError):
    """远程主机配置或命令校验未通过。"""


def _shorten_home_str(path_str: str) -> str:
    if not path_str:
        return ""
    p = Path(path_str)
    home = Path.home()
    for base in (home, home.resolve(strict=False)):
        try:
            rel = p.relative_to(base)
            return "~" if str(rel) == "." else f"~/{rel.as_posix()}"
        except ValueError:
            pass
    return path_str


class RemoteSshManager:
    def __init__(self, guard: Guard) -> None:
        self.guard = guard
        self._lock = threading.RLock()
        self.secrets_path = data_root() / "remote_secrets.json"
        self._status_cache: dict[str, dict[str, Any]] = {}

    def _load_secrets(self) -> dict[str, dict[str, str]]:
        raw = load_json(self.secrets_path, {})
        if not isinstance(raw, dict):
            return {}
        return {str(k): dict(v) for k, v in raw.items() if isinstance(v, dict)}

    def _save_secrets(self, data: dict[str, dict[str, str]]) -> None:
        save_json(self.secrets_path, data)

    def list_hosts(self) -> list[dict[str, Any]]:
        with self._lock:
            hosts = load_config().get("remote_hosts", [])
            secrets_map = self._load_secrets()
            cache = {k: dict(v) for k, v in self._status_cache.items()}
        out: list[dict[str, Any]] = []
        for item in hosts:
            if not isinstance(item, dict):
                continue
            row = dict(item)
            alias = str(row.get("alias") or "")
            sec = secrets_map.get(alias) or {}
            enabled = bool(row.get("enabled", True))
            st = cache.get(alias)
            if not enabled:
                status = "disabled"
            elif st:
                status = st.get("status", "unknown")
            else:
                status = "unknown"
            row["auth_type"] = str(row.get("auth_type") or "key")
            row["has_password"] = bool(sec.get("password"))
            row["has_passphrase"] = bool(sec.get("passphrase"))
            row["key_path_display"] = _shorten_home_str(str(row.get("key_path") or ""))
            row["status"] = status
            row["latency_ms"] = st.get("latency_ms") if st and enabled else None
            row["summary"] = st.get("summary", "") if st and enabled else ""
            row["checked_at"] = st.get("checked_at") if st else None
            out.append(row)
        return out

    def get_host(self, alias: str) -> dict[str, Any] | None:
        for item in self.list_hosts():
            if item.get("alias") == alias:
                return item
        return None

    def get_editable(self, alias: str) -> dict[str, Any]:
        spec = self.get_host(alias)
        if not spec:
            raise RemoteSshError(f"找不到远程主机：{alias}")
        target = str(spec.get("target") or "")
        username, _, host = target.partition("@")
        return {
            "alias": spec["alias"],
            "host": host,
            "fallback_host": spec.get("fallback_host", ""),
            "fallback_port": int(spec.get("fallback_port") or 0),
            "username": username,
            "port": int(spec.get("port") or 22),
            "access": spec.get("access", "readonly"),
            "auth_type": spec.get("auth_type", "key"),
            "key_path": spec.get("key_path", ""),
            "proxy_command": spec.get("proxy_command", ""),
            "note": spec.get("note", ""),
            "enabled": bool(spec.get("enabled", True)),
            "has_password": bool(spec.get("has_password")),
            "has_passphrase": bool(spec.get("has_passphrase")),
        }

    @staticmethod
    def validate_host(raw: dict[str, Any]) -> dict[str, Any]:
        target = str(raw.get("target") or "").strip()
        host_part = str(raw.get("host") or "").strip()
        user_part = str(raw.get("username") or raw.get("user") or "").strip()
        if not target and host_part and user_part:
            if not USER_RE.match(user_part) or host_part.startswith("-") or not HOST_RE.match(host_part):
                raise RemoteSshError("主机地址或用户名格式不合法")
            target = f"{user_part}@{host_part}"
        if not TARGET_RE.match(target) or target.startswith("-"):
            raise RemoteSshError("主机地址必须形如 user@host，且不能包含空格或选项前缀")

        raw_alias = str(raw.get("alias") or "").strip()
        if not raw_alias:
            inferred = re.sub(r"[^A-Za-z0-9_-]+", "-", target.split("@", 1)[-1]).strip("-")[:32]
            raw_alias = inferred or "ssh-host"
        if not ALIAS_RE.match(raw_alias):
            raise RemoteSshError("主机别名只能包含 1-32 位字母、数字、下划线或短横线")

        try:
            port = int(raw.get("port") or 22)
        except (TypeError, ValueError) as error:
            raise RemoteSshError("SSH 端口必须是 1 到 65535 的整数") from error
        if not 1 <= port <= 65535:
            raise RemoteSshError("SSH 端口必须在 1 到 65535 之间")

        access = str(raw.get("access") or "readonly").strip().lower()
        if access not in {"readonly", "readwrite"}:
            raise RemoteSshError("权限级别只能是 readonly 或 readwrite")

        auth_type = str(raw.get("auth_type") or "key").strip().lower()
        if auth_type not in {"key", "password"}:
            auth_type = "key"

        key_path = str(raw.get("key_path") or "").strip()
        if key_path:
            resolved_key = Path(key_path).expanduser()
            if not resolved_key.is_file():
                raise RemoteSshError(f"找不到指定的私钥文件：{key_path}")
            key_path = str(resolved_key)

        proxy_command = str(raw.get("proxy_command") or "").strip()
        if any(char in proxy_command for char in ("\n", "\r", ";", "`", "$(")):
            raise RemoteSshError("代理命令包含不允许的控制字符")

        note = " ".join(str(raw.get("note") or "").splitlines()).strip()[:160]

        fallback_host = str(raw.get("fallback_host") or "").strip()
        if fallback_host:
            if fallback_host.startswith("-"):
                raise RemoteSshError("备用主机地址不能以短横线开头")
            if "@" in fallback_host:
                if not TARGET_RE.match(fallback_host):
                    raise RemoteSshError("备用主机地址格式不合法")
            elif not HOST_RE.match(fallback_host):
                raise RemoteSshError("备用主机地址格式不合法")

        raw_fb_port = raw.get("fallback_port")
        fallback_port = 0
        if raw_fb_port not in (None, "", 0, "0"):
            try:
                fallback_port = int(raw_fb_port)
            except (TypeError, ValueError) as error:
                raise RemoteSshError("备用 SSH 端口必须是 1 到 65535 的整数") from error
            if not 1 <= fallback_port <= 65535:
                raise RemoteSshError("备用 SSH 端口必须在 1 到 65535 之间")

        return {
            "alias": raw_alias,
            "target": target,
            "fallback_host": fallback_host,
            "fallback_port": fallback_port,
            "port": port,
            "auth_type": auth_type,
            "key_path": key_path,
            "access": access,
            "proxy_command": proxy_command[:240],
            "note": note,
            "enabled": bool(raw.get("enabled", True)),
        }

    def upsert_host(self, raw: dict[str, Any]) -> dict[str, Any]:
        host = self.validate_host(raw)
        alias = host["alias"]
        with self._lock:
            def update(config: dict[str, Any]) -> None:
                hosts = [
                    item for item in config.get("remote_hosts", [])
                    if isinstance(item, dict) and item.get("alias") != alias
                ]
                hosts.append(host)
                config["remote_hosts"] = hosts

            update_config(update)

            secrets_map = self._load_secrets()
            cur_sec = dict(secrets_map.get(alias) or {})
            if "password" in raw:
                pwd_val = str(raw.get("password") or "")
                if pwd_val != "__KEEP__":
                    if pwd_val:
                        cur_sec["password"] = pwd_val
                    else:
                        cur_sec.pop("password", None)
            if "passphrase" in raw:
                pp_val = str(raw.get("passphrase") or "")
                if pp_val != "__KEEP__":
                    if pp_val:
                        cur_sec["passphrase"] = pp_val
                    else:
                        cur_sec.pop("passphrase", None)
            if host["auth_type"] == "key":
                cur_sec.pop("password", None)
            if cur_sec:
                secrets_map[alias] = cur_sec
            else:
                secrets_map.pop(alias, None)
            self._save_secrets(secrets_map)
        return self.get_host(alias) or host

    def toggle_host(self, alias: str, enabled: bool) -> dict[str, Any]:
        with self._lock:
            def update(config: dict[str, Any]) -> dict[str, Any] | None:
                for item in config.get("remote_hosts", []):
                    if isinstance(item, dict) and item.get("alias") == alias:
                        item["enabled"] = bool(enabled)
                        return dict(item)
                return None

            updated = update_config(update)
            if updated is not None:
                return self.get_host(alias) or updated
        raise RemoteSshError(f"找不到远程主机：{alias}")

    def delete_host(self, alias: str) -> bool:
        with self._lock:
            def update(config: dict[str, Any]) -> bool:
                before = config.get("remote_hosts", [])
                after = [item for item in before if not isinstance(item, dict) or item.get("alias") != alias]
                if len(after) == len(before):
                    return False
                config["remote_hosts"] = after
                return True

            if not update_config(update):
                return False
            secrets_map = self._load_secrets()
            if alias in secrets_map:
                secrets_map.pop(alias, None)
                self._save_secrets(secrets_map)
            self._status_cache.pop(alias, None)
            return True

    def list_ssh_config_hosts(self, config_file: Path | None = None) -> list[dict[str, Any]]:
        env_cfg = os.environ.get("GEMINIMATE_SSH_CONFIG")
        root_cfg = config_file or (Path(env_cfg).expanduser() if env_cfg else (Path.home() / ".ssh" / "config"))
        if not root_cfg.is_file():
            return []
        default_user = current_username()

        results: list[dict[str, Any]] = []
        seen_hosts: set[str] = set()
        visited_files: set[Path] = set()

        def _parse_file(path: Path) -> None:
            try:
                resolved = path.resolve()
            except OSError:
                return
            if resolved in visited_files or not resolved.is_file():
                return
            visited_files.add(resolved)
            try:
                lines = resolved.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                return

            current_names: list[str] = []
            block: dict[str, Any] = {}

            def _flush() -> None:
                if not current_names:
                    return
                for raw_h in current_names:
                    if not raw_h or any(ch in raw_h for ch in "*?!") or raw_h in seen_hosts:
                        continue
                    seen_hosts.add(raw_h)
                    alias = re.sub(r"[^A-Za-z0-9_-]+", "-", raw_h).strip("-")[:32] or "ssh-host"
                    hostname = str(block.get("hostname") or raw_h).strip()
                    username = str(block.get("user") or default_user).strip()
                    try:
                        port = int(block.get("port") or 22)
                    except ValueError:
                        port = 22
                    key_path = ""
                    for id_cand in block.get("identityfiles", []):
                        expanded = Path(id_cand).expanduser()
                        if expanded.is_file():
                            key_path = str(expanded)
                            break
                    results.append({
                        "label": raw_h,
                        "alias": alias,
                        "host": hostname,
                        "username": username,
                        "port": port,
                        "auth_type": "key",
                        "key_path": key_path,
                        "key_path_display": _shorten_home_str(key_path),
                        "proxy_command": str(block.get("proxycommand") or "").strip(),
                    })

            for raw_line in lines:
                line = raw_line.strip()
                if not line or line.startswith("#"):
                    continue
                if " #" in line:
                    line = line.split(" #", 1)[0].strip()
                parts = line.split(None, 1)
                if len(parts) < 2:
                    continue
                kw = parts[0].lower()
                val = parts[1].strip().strip('"').strip("'")
                if kw == "include" and not current_names:
                    for inc_pat in shlex.split(parts[1]):
                        inc_path = Path(inc_pat).expanduser()
                        if not inc_path.is_absolute():
                            inc_path = path.parent / inc_path
                        for matched in sorted(glob.glob(str(inc_path))):
                            _parse_file(Path(matched))
                    continue
                if kw == "host":
                    _flush()
                    current_names = parts[1].split()
                    block = {"identityfiles": []}
                elif kw == "match":
                    _flush()
                    current_names = []
                    block = {}
                elif current_names:
                    if kw == "identityfile":
                        block.setdefault("identityfiles", []).append(val)
                    elif kw in {"hostname", "user", "port", "proxycommand"}:
                        block[kw] = val
            _flush()

        _parse_file(root_cfg)
        return results

    @staticmethod
    def is_readonly_safe(command: str) -> bool:
        if len(command) > 2000:
            return False
        return Guard.command_is_read_only(
            command,
            READONLY_ALLOWED_HEADS,
            remote=True,
            allow_systemctl=True,
            separators={"|"},
        )

    @staticmethod
    def _build_ssh_argv(
        spec: dict[str, Any],
        remote_command: str,
        *,
        batch_mode: bool = True,
        connect_timeout: int = 8,
    ) -> list[str]:
        ssh_bin = os.environ.get("GEMINIMATE_SSH_BIN", "ssh").strip() or "ssh"
        if IS_WINDOWS and ssh_bin.lower().endswith(".py"):
            argv = [sys.executable, ssh_bin]
        else:
            argv = [ssh_bin]
        argv.extend([
            "-o",
            f"BatchMode={'yes' if batch_mode else 'no'}",
            "-o",
            f"ConnectTimeout={connect_timeout}",
        ])
        for option, value in (("ServerAliveInterval", "15"), ("ServerAliveCountMax", "3")):
            if not RemoteSshManager._ssh_config_mentions_option(option):
                argv.extend(["-o", f"{option}={value}"])
        argv.extend(["-o", "StrictHostKeyChecking=accept-new", "-p", str(spec.get("port", 22))])
        if not batch_mode:
            argv.extend(["-o", "NumberOfPasswordPrompts=1"])
        if spec.get("auth_type") == "password":
            argv.extend(["-o", "PubkeyAuthentication=no"])
        elif spec.get("key_path"):
            argv.extend(["-i", str(spec["key_path"])])
        if spec.get("proxy_command"):
            argv.extend(["-o", f"ProxyCommand={spec['proxy_command']}"])
        argv.extend([str(spec["target"]), remote_command])
        return argv

    @staticmethod
    def _ssh_config_mentions_option(option: str) -> bool:
        """若用户 SSH 配置声明了该项，避免用命令行默认值覆盖它。"""
        env_config = os.environ.get("GEMINIMATE_SSH_CONFIG")
        roots = [Path(env_config).expanduser()] if env_config else [Path.home() / ".ssh" / "config"]
        system_config = Path("/etc/ssh/ssh_config")
        if system_config.is_file():
            roots.append(system_config)
        visited: set[Path] = set()
        wanted = option.lower()

        def scan(path: Path) -> bool:
            try:
                resolved = path.resolve()
                if resolved in visited or not resolved.is_file():
                    return False
                visited.add(resolved)
                lines = resolved.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                return False
            for raw_line in lines:
                line = raw_line.split("#", 1)[0].strip()
                parts = line.split(None, 1)
                if len(parts) == 1 and "=" in parts[0]:
                    parts = parts[0].split("=", 1)
                if len(parts) != 2:
                    continue
                key, value = parts[0].lower(), parts[1].strip()
                if key == wanted:
                    return True
                if key == "include":
                    for pattern in shlex.split(value):
                        include = Path(pattern).expanduser()
                        if not include.is_absolute():
                            include = resolved.parent / include
                        if any(scan(Path(match)) for match in sorted(glob.glob(str(include)))):
                            return True
            return False

        return any(scan(root) for root in roots)

    @staticmethod
    def _fallback_spec(spec: dict[str, Any]) -> dict[str, Any] | None:
        fb = str(spec.get("fallback_host") or "").strip()
        if not fb:
            return None
        if "@" in fb:
            fb_target = fb
        else:
            user, _, _ = str(spec.get("target") or "").partition("@")
            fb_target = f"{user}@{fb}" if user else fb
        fb_port = int(spec.get("fallback_port") or 0) or int(spec.get("port") or 22)
        if fb_target == spec.get("target") and fb_port == int(spec.get("port") or 22):
            return None
        return {**spec, "target": fb_target, "port": fb_port}

    @staticmethod
    def _is_connection_failure(completed: subprocess.CompletedProcess[str]) -> bool:
        if completed.returncode != 255:
            return False
        err_low = (completed.stderr or "").lower()
        conn_markers = (
            "timed out", "connection refused", "no route to host", "could not resolve",
            "network is unreachable", "connection reset", "broken pipe",
            "kex_exchange_identification", "connection closed by",
        )
        return any(marker in err_low for marker in conn_markers)

    @staticmethod
    def _truncate_head_tail(text: str, head_chars: int, tail_chars: int) -> tuple[str, int, int]:
        if len(text) <= head_chars + tail_chars:
            return text, 0, 0
        tail_start = len(text) - tail_chars if tail_chars > 0 else len(text)
        omitted_slice = text[head_chars:tail_start]
        omitted_chars = len(omitted_slice)
        omitted_bytes = len(omitted_slice.encode("utf-8", errors="replace"))
        tail_part = text[-tail_chars:] if tail_chars > 0 else ""
        return f"{text[:head_chars]}\n... [中间省略 {omitted_chars} 字符] ...\n{tail_part}", omitted_chars, omitted_bytes

    def _execute_ssh_popen(
        self,
        argv: list[str],
        *,
        env: dict[str, str] | None = None,
        timeout: int = 20,
    ) -> subprocess.CompletedProcess[str]:
        process = subprocess.Popen(
            argv,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            **popen_group_kwargs(),
        )
        self.guard.register_process(process)
        out_chunks: list[str] = []
        err_chunks: list[str] = []

        def _drain(stream: Any, bucket: list[str]) -> None:
            if stream is None:
                return
            for part in iter(lambda: stream.read(4096), ""):
                bucket.append(part)

        t_out = threading.Thread(target=_drain, args=(process.stdout, out_chunks), daemon=True)
        t_err = threading.Thread(target=_drain, args=(process.stderr, err_chunks), daemon=True)
        t_out.start()
        t_err.start()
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
            t_out.join(timeout=1.5)
            t_err.join(timeout=1.5)
            stdout = "".join(out_chunks)
            stderr = "".join(err_chunks)
            if cancelled:
                msg = "客户端已断开连接，远程命令已中止。"
                combined_err = f"{stderr.rstrip()}\n{msg}".lstrip() if stderr else msg
                return subprocess.CompletedProcess(argv, 130, stdout, combined_err)
            if timed_out:
                msg = f"远程命令超过 {timeout} 秒，已结束等待。"
                combined_err = f"{stderr.rstrip()}\n{msg}".lstrip() if stderr else msg
                return subprocess.CompletedProcess(argv, 124, stdout, combined_err)
            return subprocess.CompletedProcess(argv, int(process.returncode or 0), stdout, stderr)
        finally:
            for stream in (process.stdout, process.stderr):
                if stream is not None:
                    try:
                        stream.close()
                    except OSError:
                        pass
            self.guard.unregister_process(process)

    def _run_ssh_process(
        self,
        spec: dict[str, Any],
        remote_command: str,
        *,
        timeout: int = 20,
        connect_timeout: int = 8,
    ) -> subprocess.CompletedProcess[str]:
        alias = str(spec.get("alias") or "")
        with self._lock:
            sec = dict(self._load_secrets().get(alias) or {})
        auth_type = str(spec.get("auth_type") or "key")
        secret = sec.get("password", "") if auth_type == "password" else sec.get("passphrase", "")
        if not secret:
            argv = self._build_ssh_argv(spec, remote_command, batch_mode=True, connect_timeout=connect_timeout)
            return self._execute_ssh_popen(argv, timeout=timeout)

        argv = self._build_ssh_argv(spec, remote_command, batch_mode=False, connect_timeout=connect_timeout)
        with tempfile.TemporaryDirectory() as tmp_str:
            if IS_WINDOWS:
                askpass_path = Path(tmp_str) / "askpass.cmd"
                askpass_path.write_text("@echo off\r\necho %GEMINIMATE_SSH_SECRET%\r\n", encoding="utf-8")
            else:
                askpass_path = Path(tmp_str) / "askpass.sh"
                askpass_path.write_text("#!/bin/sh\nprintf '%s\\n' \"$GEMINIMATE_SSH_SECRET\"\n", encoding="utf-8")
                safe_chmod(askpass_path, 0o700)
            env = dict(os.environ)
            env["SSH_ASKPASS"] = str(askpass_path)
            env["SSH_ASKPASS_REQUIRE"] = "force"
            env["DISPLAY"] = env.get("DISPLAY") or "geminimate:0"
            env["GEMINIMATE_SSH_SECRET"] = secret
            return self._execute_ssh_popen(argv, env=env, timeout=timeout)

    def run_command(self, alias: str, command: str, timeout: int = 20) -> dict[str, Any]:
        spec = self.get_host(alias)
        if not spec or not spec.get("enabled", True):
            raise RemoteSshError(f"远程主机 {alias} 不存在或未启用")
        if not command.strip():
            raise RemoteSshError("远端命令不能为空")
        if spec.get("access", "readonly") == "readonly":
            if not self.is_readonly_safe(command):
                raise PermissionError(f"远程主机 {alias} 处于只读模式，已拦截非只读命令")
            self.guard.authorize("remote_read", f"{alias}: {command}", risky=False)
        else:
            self.guard.authorize("remote_write", f"{alias}: {command}", risky=True)
        timeout = max(2, min(int(timeout), 240))
        started = time.monotonic()
        completed = self._run_ssh_process(spec, command, timeout=timeout, connect_timeout=8)
        used_target = str(spec["target"])
        used_fallback = False
        primary_error = ""
        cancel_event = self.guard.get_request_cancel_event()
        if not (cancel_event is not None and cancel_event.is_set()) and self._is_connection_failure(completed):
            fb_spec = self._fallback_spec(spec)
            if fb_spec is not None:
                primary_error = (completed.stderr or "").strip()[:240]
                rem_budget = max(8, min(timeout, int(timeout - (time.monotonic() - started)) + 8))
                completed = self._run_ssh_process(fb_spec, command, timeout=rem_budget, connect_timeout=8)
                used_target = str(fb_spec["target"])
                used_fallback = True
        duration_ms = max(0, int((time.monotonic() - started) * 1000))
        raw_stdout = completed.stdout or ""
        raw_stderr = completed.stderr or ""
        out_text, stdout_omitted, stdout_omitted_bytes = self._truncate_head_tail(raw_stdout, 2000, 10000)
        err_text, stderr_omitted, stderr_omitted_bytes = self._truncate_head_tail(raw_stderr, 1000, 3000)
        omitted_chars = stdout_omitted + stderr_omitted
        omitted_bytes = stdout_omitted_bytes + stderr_omitted_bytes
        truncated = omitted_chars > 0
        payload: dict[str, Any] = {
            "alias": alias,
            "used_target": used_target,
            "used_fallback": used_fallback,
            "exit_code": completed.returncode,
            "stdout": out_text,
            "stderr": err_text,
            "duration_ms": duration_ms,
            "truncated": truncated,
        }
        if primary_error:
            payload["primary_error"] = primary_error
        if truncated:
            log_dir = Path(os.environ.get("GEMINIMATE_LOG_DIR", str(data_root() / "logs"))).expanduser()
            log_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
            full_log_path = log_dir / f"ssh-{int(time.time())}-{os.getpid()}-{os.urandom(4).hex()}.log"
            log_content = raw_stdout if not raw_stderr else (f"{raw_stdout}\n[stderr]\n{raw_stderr}" if raw_stdout else f"[stderr]\n{raw_stderr}")
            full_log_path.write_text(log_content, encoding="utf-8")
            safe_chmod(full_log_path, 0o600)
            retention = LogRetention.from_environment(log_dir)
            if retention is not None:
                retention.schedule()
            payload["omitted_chars"] = omitted_chars
            payload["omitted_bytes"] = omitted_bytes
            payload["full_log"] = str(full_log_path)
            payload["truncation_hint"] = (
                f"输出超过上限已折叠中间部分（保留开头与结尾，共省略 {omitted_chars} 字符），"
                f"完整输出已保存为 {full_log_path.name}（可用 extension_hub 调用 tool:read_folded_log 按关键词或行号切片读取）。"
            )
        return payload

    def test_host(self, alias: str) -> dict[str, Any]:
        spec = self.get_host(alias)
        if not spec:
            raise RemoteSshError(f"找不到远程主机：{alias}")
        started = time.monotonic()
        used_target = str(spec["target"])
        used_fallback = False
        try:
            completed = self._run_ssh_process(spec, "uname -sm && hostname", timeout=8, connect_timeout=5)
            if completed.returncode != 0 and self._is_connection_failure(completed):
                fb_spec = self._fallback_spec(spec)
                if fb_spec is not None:
                    fb_completed = self._run_ssh_process(fb_spec, "uname -sm && hostname", timeout=8, connect_timeout=5)
                    if fb_completed.returncode == 0:
                        completed = fb_completed
                        used_target = str(fb_spec["target"])
                        used_fallback = True
            elapsed_ms = max(1, int((time.monotonic() - started) * 1000))
            ok = completed.returncode == 0
            raw_out = (completed.stdout or completed.stderr or "").strip()
            summary = " · ".join(line.strip() for line in raw_out.splitlines() if line.strip())[:220]
            if not ok and not summary:
                summary = f"exit {completed.returncode}"
        except (OSError, subprocess.TimeoutExpired) as error:
            elapsed_ms = max(1, int((time.monotonic() - started) * 1000))
            ok = False
            summary = str(error)[:220]
        with self._lock:
            self._status_cache[alias] = {
                "status": "online" if ok else "offline",
                "ok": ok,
                "latency_ms": elapsed_ms,
                "summary": summary,
                "checked_at": time.time(),
            }
        return {
            "alias": alias,
            "ok": ok,
            "status": "online" if ok else "offline",
            "used_target": used_target,
            "used_fallback": used_fallback,
            "latency_ms": elapsed_ms,
            "output": summary,
            "error": "" if ok else summary,
        }

    def wait_reachable(self, alias: str, timeout: int = 180, interval: int = 5) -> dict[str, Any]:
        spec = self.get_host(alias)
        if not spec or not spec.get("enabled", True):
            raise RemoteSshError(f"远程主机 {alias} 不存在或未启用")
        self.guard.authorize("remote_read", f"wait_reachable:{alias}", risky=False)
        timeout = max(5, min(int(timeout), 240))
        interval = max(2, min(int(interval), 30))
        fb_spec = self._fallback_spec(spec)
        started = time.monotonic()
        deadline = started + timeout
        attempts = 0
        last_error = ""
        cancel_event = self.guard.get_request_cancel_event()
        while True:
            if cancel_event is not None and cancel_event.is_set():
                return {
                    "alias": alias,
                    "reachable": False,
                    "cancelled": True,
                    "attempts": attempts,
                    "elapsed_ms": max(1, int((time.monotonic() - started) * 1000)),
                    "last_error": "客户端已断开连接，探测中止",
                }
            remaining = deadline - time.monotonic()
            if remaining <= 0 and attempts > 0:
                break
            attempts += 1
            probe_timeout = max(3, min(8, int(max(3.0, remaining))))
            candidates = [(spec, False)]
            if fb_spec is not None:
                candidates.append((fb_spec, True))
            for cand_spec, is_fb in candidates:
                try:
                    completed = self._run_ssh_process(
                        cand_spec,
                        "uname -sm && hostname",
                        timeout=probe_timeout,
                        connect_timeout=min(5, probe_timeout),
                    )
                except (OSError, subprocess.TimeoutExpired) as error:
                    last_error = str(error)[:220]
                    continue
                if completed.returncode == 0:
                    elapsed_ms = max(1, int((time.monotonic() - started) * 1000))
                    raw_out = (completed.stdout or "").strip()
                    summary = " · ".join(line.strip() for line in raw_out.splitlines() if line.strip())[:220]
                    with self._lock:
                        self._status_cache[alias] = {
                            "status": "online",
                            "ok": True,
                            "latency_ms": elapsed_ms,
                            "summary": summary,
                            "checked_at": time.time(),
                        }
                    return {
                        "alias": alias,
                        "reachable": True,
                        "used_target": str(cand_spec["target"]),
                        "used_fallback": is_fb,
                        "attempts": attempts,
                        "elapsed_ms": elapsed_ms,
                        "summary": summary,
                    }
                last_error = (completed.stderr or completed.stdout or f"exit {completed.returncode}").strip()[:220]
                if cancel_event is not None and cancel_event.is_set():
                    break
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            sleep_for = min(float(interval), remaining)
            if cancel_event is not None:
                if cancel_event.wait(sleep_for):
                    continue
            else:
                time.sleep(sleep_for)
        return {
            "alias": alias,
            "reachable": False,
            "attempts": attempts,
            "elapsed_ms": max(1, int((time.monotonic() - started) * 1000)),
            "last_error": last_error or "等待超时，主机仍不可达",
        }

    def test_all_hosts(self) -> list[dict[str, Any]]:
        hosts = self.list_hosts()
        enabled_aliases = [str(h["alias"]) for h in hosts if h.get("enabled", True)]
        if enabled_aliases:
            with concurrent.futures.ThreadPoolExecutor(max_workers=min(6, len(enabled_aliases))) as pool:
                list(pool.map(self.test_host, enabled_aliases))
        return self.list_hosts()
