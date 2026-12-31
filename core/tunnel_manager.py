"""cloudflared 子进程托管引擎（仅控制本进程拉起的隧道，绝不碰系统已有进程）。"""

from __future__ import annotations

import atexit
import collections
import ipaddress
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from .auth_gateway import AuthConfigError, AuthGateway
from .events import EventBus
from .platform_compat import IS_WINDOWS, normal_termination_codes, popen_group_kwargs, terminate_process_tree
from .runtime_log import log_info, log_warn
from .storage import data_root


TRY_CLOUDFLARE_RE = re.compile(r"https://(?!api\.trycloudflare\.com\b)[a-zA-Z0-9-]+\.trycloudflare\.com")
SAFE_TUNNEL_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]{1,120}$")
TIMESTAMP_PREFIX_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T[0-9:.]+Z\s+(?:INF|WRN|ERR|FTL|DBG)\s+")
BORDER_LINE_RE = re.compile(r"^[+|=\s-]+$")
PROBE_USER_AGENT = "GeminiMate/1.0"


class TunnelError(RuntimeError):
    """隧道启动或运行异常（对前端暴露单行中文提示，避免 500 堆叠长日志）。"""


class TunnelManager:
    def __init__(self, auth: AuthGateway, events: EventBus, mcp_port: int = 28890) -> None:
        self.auth = auth
        self.events = events
        self.mcp_port = mcp_port
        self._lock = threading.RLock()
        self._lifecycle_lock = threading.Lock()
        self._process: subprocess.Popen[str] | None = None
        self._public_url: str = ""
        self._last_error: str = ""
        self._stop_requested: bool = False
        self._logs: collections.deque[str] = collections.deque(maxlen=60)
        self._latency_cache: dict[str, Any] = {}
        atexit.register(self.stop)

    def set_mcp_port(self, port: int) -> None:
        with self._lock:
            self.mcp_port = int(port)

    @staticmethod
    def find_cloudflared() -> str | None:
        env_bin = os.environ.get("GEMINIMATE_CLOUDFLARED_BIN", "").strip()
        if env_bin:
            path = Path(env_bin).expanduser()
            if path.is_file() and (IS_WINDOWS or os.access(path, os.X_OK)):
                return str(path)
            return None
        bin_name = "cloudflared.exe" if IS_WINDOWS else "cloudflared"
        candidates = [
            data_root() / "runtime" / bin_name,
            Path("/opt/homebrew/bin/cloudflared"),
            Path("/usr/local/bin/cloudflared"),
        ]
        for candidate in candidates:
            if candidate.is_file() and (IS_WINDOWS or os.access(candidate, os.X_OK)):
                return str(candidate)
        found = shutil.which("cloudflared") or (shutil.which("cloudflared.exe") if IS_WINDOWS else None)
        if found:
            return found
        fallback = Path.home() / ".local" / "bin" / bin_name
        if fallback.is_file() and (IS_WINDOWS or os.access(fallback, os.X_OK)):
            return str(fallback)
        return None

    def status(self) -> dict[str, Any]:
        with self._lock:
            running = self._process is not None and self._process.poll() is None
            pid = self._process.pid if running and self._process is not None else None
            public_url = self._public_url
            last_error = self._last_error
            logs = list(self._logs)
            latency = dict(self._latency_cache)
        cfg = self.auth.tunnel_config()
        effective_pub_entry = cfg.get("entry") if cfg.get("entry") in ("quick", "named", "external") else cfg.get("public_entry", "quick")
        if effective_pub_entry == "external" and cfg.get("external_url"):
            public_url = str(cfg.get("external_url")).rstrip("/")
        elif effective_pub_entry == "named" and cfg.get("public_hostname"):
            host = str(cfg.get("public_hostname")).strip()
            public_url = (host if host.startswith(("http://", "https://")) else f"https://{host}").rstrip("/")
        state = self.auth.public_status(public_url=public_url, mcp_port=self.mcp_port)
        state.update(
            {
                "running": running,
                "pid": pid,
                "cloudflared_available": self.find_cloudflared() is not None,
                "last_error": last_error,
                "logs": logs[-12:],
                "latency": latency,
            }
        )
        return state

    @staticmethod
    def _is_local_url(url: str) -> bool:
        try:
            host = (urllib.parse.urlsplit(url).hostname or "").strip().lower()
        except ValueError:
            return False
        if host in {"localhost", "127.0.0.1", "::1", "0.0.0.0"} or host.endswith((".local", ".ts.net")):
            return True
        try:
            addr = ipaddress.ip_address(host)
            return addr.is_loopback or addr.is_private or addr.is_link_local or addr in ipaddress.ip_network("100.64.0.0/10")
        except ValueError:
            return False

    @staticmethod
    def _clean_proxy_env() -> tuple[dict[str, str], dict[str, str] | None]:
        clean_env = dict(os.environ)
        for cert_key in (
            "SSL_CERT_FILE",
            "REQUESTS_CA_BUNDLE",
            "CURL_CA_BUNDLE",
            "NODE_EXTRA_CA_CERTS",
            "GIT_SSL_CAINFO",
            "GRPC_DEFAULT_SSL_ROOTS_FILE_PATH",
        ):
            cert_val = clean_env.get(cert_key, "")
            if cert_val and ("/proxy_cert_" in cert_val or not Path(cert_val).is_file()):
                clean_env.pop(cert_key, None)
        clean_env["NO_PROXY"] = "127.0.0.1,localhost,::1"
        clean_env["no_proxy"] = "127.0.0.1,localhost,::1"
        dead_found = False
        proxy_keys = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy")
        for key in proxy_keys:
            raw = clean_env.get(key, "").strip()
            if not raw:
                continue
            try:
                parsed = urllib.parse.urlsplit(raw if "://" in raw else f"http://{raw}")
                host = (parsed.hostname or "").lower()
                port = parsed.port
            except ValueError:
                continue
            if host in {"127.0.0.1", "localhost", "::1"} and port:
                try:
                    with socket.create_connection((host, int(port)), timeout=0.2):
                        pass
                except OSError:
                    dead_found = True
                    clean_env.pop(key, None)
        if dead_found:
            for key in proxy_keys:
                clean_env.pop(key, None)
            sys_fn = getattr(urllib.request, "getproxies_macosx_sysconf", None)
            sys_proxies = sys_fn() if callable(sys_fn) else {}
            if not isinstance(sys_proxies, dict) or not sys_proxies:
                sys_proxies = {}
                for port in (7890, 7897, 1087):
                    try:
                        with socket.create_connection(("127.0.0.1", port), timeout=0.15):
                            sys_proxies = {"http": f"http://127.0.0.1:{port}", "https": f"http://127.0.0.1:{port}"}
                            break
                    except OSError:
                        continue
            return clean_env, sys_proxies
        return clean_env, None

    @staticmethod
    def _friendly_ping_error(raw_err: str) -> str:
        low = str(raw_err or "").lower()
        if "connection refused" in low or "errno 61" in low or "failed to connect" in low:
            return "连接被拒绝"
        if "timed out" in low or "timeout" in low or "operation timed out" in low:
            return "连接超时"
        if "nodename nor servname" in low or "could not resolve" in low or "name or service not known" in low:
            return "域名生效中，请稍后再测"
        if "certificate_verify_failed" in low or "ssl" in low or "tls" in low:
            return "TLS 握手失败"
        if raw_err.startswith("HTTP "):
            return raw_err[:24]
        return (raw_err.splitlines()[0] if raw_err else "不可达")[:32]

    @classmethod
    def _measure_endpoint(
        cls,
        url: str,
        body: bytes | None,
        headers: dict[str, str],
        ok_codes: set[int],
        bypass_proxy: bool,
        timeout: float,
    ) -> tuple[bool, float | None, str]:
        if bypass_proxy:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            clean_env = dict(os.environ)
        else:
            clean_env, proxy_override = cls._clean_proxy_env()
            opener = (
                urllib.request.build_opener(urllib.request.ProxyHandler(proxy_override))
                if proxy_override is not None
                else urllib.request.build_opener()
            )
        req_headers = dict(headers)
        if not any(k.lower() == "user-agent" for k in req_headers):
            req_headers["User-Agent"] = PROBE_USER_AGENT
        method = "POST" if body is not None else "GET"
        req = urllib.request.Request(url, data=body, headers=req_headers, method=method)
        started = time.monotonic()
        try:
            with opener.open(req, timeout=timeout) as resp:
                ms = round((time.monotonic() - started) * 1000.0, 1)
                return (resp.status in ok_codes), ms, ""
        except urllib.error.HTTPError as error:
            ms = round((time.monotonic() - started) * 1000.0, 1)
            with error:
                if error.code in ok_codes:
                    return True, ms, ""
            return False, None, cls._friendly_ping_error(f"HTTP {error.code}")
        except Exception as exc:
            first_err = str(exc)

        if not bypass_proxy and shutil.which("/usr/bin/curl"):
            argv = [
                "/usr/bin/curl",
                "-sS",
                "-o",
                "/dev/null",
                "-w",
                "%{http_code} %{time_total} %{time_appconnect}",
                "--max-time",
                str(max(2, int(timeout))),
                "-X",
                method,
            ]
            for hk, hv in req_headers.items():
                argv.extend(["-H", f"{hk}: {hv}"])
            if body is not None:
                argv.extend(["--data-binary", body.decode("utf-8", errors="replace")])
            argv.append(url)
            try:
                proc = subprocess.run(argv, env=clean_env, capture_output=True, text=True, timeout=timeout + 2.0, check=False)
                parts = (proc.stdout or "").strip().split()
                if proc.returncode == 0 and len(parts) >= 2:
                    code = int(parts[0])
                    t_total = float(parts[1])
                    t_app = float(parts[2]) if len(parts) >= 3 else 0.0
                    rtt_sec = (t_total - t_app) if (0.0 < t_app < t_total) else t_total
                    ms = round(max(1.0, rtt_sec * 1000.0), 1)
                    if code in ok_codes:
                        return True, ms, ""
                    return False, None, cls._friendly_ping_error(f"HTTP {code}")
                if proc.stderr.strip():
                    first_err = proc.stderr.strip()
            except Exception as curl_exc:
                first_err = str(curl_exc)
        return False, None, cls._friendly_ping_error(first_err)

    def probe_latency(self) -> dict[str, Any]:
        local_base = f"http://127.0.0.1:{self.mcp_port}"
        l_url, l_body, l_hdrs, l_codes = self.auth.internal_probe_request(local_base, local_direct=True)
        local_ok, local_ms, local_err = self._measure_endpoint(l_url, l_body, l_hdrs, l_codes, bypass_proxy=True, timeout=3.0)

        st = self.status()
        entry = st.get("entry", "local")
        pub_url = str(st.get("public_url") or "").strip()
        pub_active = bool(pub_url and (st.get("running") or (entry == "external" and st.get("enabled"))))
        pub_ok: bool | None = None
        pub_ms: float | None = None
        pub_err = ""
        if entry != "local" and pub_active:
            p_url, p_body, p_hdrs, p_codes = self.auth.internal_probe_request(pub_url, local_direct=False)
            pub_ok, pub_ms, pub_err = self._measure_endpoint(
                p_url, p_body, p_hdrs, p_codes, bypass_proxy=self._is_local_url(p_url), timeout=6.0
            )

        result = {
            "local_ok": local_ok,
            "local_ms": local_ms,
            "local_error": local_err,
            "public_ok": pub_ok,
            "public_ms": pub_ms,
            "public_error": pub_err,
            "checked_at": time.time(),
        }
        with self._lock:
            self._latency_cache = dict(result)
        return result

    def _auto_probe_after_ready(self) -> None:
        time.sleep(1.5)
        st = self.status()
        if not st.get("running"):
            return
        res = self.probe_latency()
        self.events.publish({"type": "tunnel", "tunnel": self.status()})
        if res.get("public_ok") is False:
            time.sleep(2.0)
            st2 = self.status()
            if not st2.get("running"):
                return
            self.probe_latency()
            self.events.publish({"type": "tunnel", "tunnel": self.status()})

    def _build_command(self, cf_bin: str, cfg: dict[str, Any]) -> list[str]:
        entry = cfg.get("entry")
        local_url = f"http://127.0.0.1:{self.mcp_port}"
        prefix = [sys.executable, cf_bin] if (IS_WINDOWS and cf_bin.lower().endswith(".py")) else [cf_bin]
        if entry == "quick":
            return [*prefix, "tunnel", "--no-autoupdate", "--protocol", "http2", "--url", local_url]
        if entry == "named":
            name = str(cfg.get("tunnel_name") or "").strip()
            if not SAFE_TUNNEL_NAME_RE.match(name):
                raise AuthConfigError("固定隧道名称仅支持字母、数字、点、下划线和短横线")
            cred = str(Path(cfg.get("credentials_file") or "").expanduser())
            return [
                *prefix,
                "tunnel",
                "--no-autoupdate",
                "--protocol",
                "http2",
                "run",
                "--credentials-file",
                cred,
                "--url",
                local_url,
                name,
            ]
        raise AuthConfigError(f"入口模式 {entry} 不需要拉起 cloudflared")

    @staticmethod
    def _summarize_startup_error(logs: list[str], exit_code: int | None = None) -> tuple[str, bool]:
        joined = "\n".join(logs).lower()
        if "status 429" in joined or "error code: 1015" in joined or "rate limit" in joined:
            return ("Cloudflare 临时隧道限流（429/1015）：当前出口或代理节点被限，请切换节点或改用固定隧道", True)

        noise_markers = (
            "thank you for trying cloudflare tunnel",
            "requesting new quick tunnel",
            "your quick tunnel has been created",
            "precheck component=",
            "precheck complete",
            "allow outbound quic traffic",
            "summary: environment ready",
        )
        candidate = ""
        for raw in reversed(logs):
            text = TIMESTAMP_PREFIX_RE.sub("", str(raw or "").strip()).strip()
            if not text or BORDER_LINE_RE.match(text):
                continue
            low = text.lower()
            if any(marker in low for marker in noise_markers):
                continue
            if any(tag in low for tag in ("err", "ftl", "failed", "error", "refused", "timeout", "deadline", "eof", "unable", "invalid")):
                candidate = text
                break

        if candidate:
            low_cand = candidate.lower()
            if any(k in low_cand for k in ("timeout", "timed out", "deadline exceeded", "eof", "connection reset", "refused", "tls", "handshake")):
                return ("连接 Cloudflare 临时隧道超时或网络波动，请点击重试", False)
            clean_one = " ".join(candidate.split())
            if len(clean_one) > 72:
                clean_one = clean_one[:72].rstrip() + "…"
            return (f"临时隧道启动失败：{clean_one}", False)

        if exit_code not in (None, 0):
            return (f"临时隧道启动失败（退出码 {exit_code}），请点击「运行日志」查看详情", False)
        return ("临时隧道启动失败，请点击「运行日志」查看详情", False)

    def _spawn_cloudflared_once(self, cf_bin: str, command: list[str], entry: str) -> tuple[bool, str, bool]:
        child_env, _ = self._clean_proxy_env()
        process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            env=child_env,
            **popen_group_kwargs(),
        )
        with self._lock:
            if self._stop_requested:
                self._terminate_process(process)
                return False, "", False
            self._process = process
        watcher = threading.Thread(target=self._watch_output, args=(process,), daemon=True)
        watcher.start()

        deadline = time.monotonic() + (9.0 if entry == "quick" else 1.0)
        while time.monotonic() < deadline:
            with self._lock:
                if self._stop_requested:
                    return False, "", False
                active_proc = self._process
                proc_rc = process.poll()
            if active_proc is not process or proc_rc is not None:
                watcher.join(timeout=0.4)
                if proc_rc is None:
                    try:
                        proc_rc = process.wait(timeout=0.3)
                    except subprocess.TimeoutExpired:
                        proc_rc = process.poll()
                with self._lock:
                    if self._stop_requested:
                        self._terminate_process(process)
                        return False, "", False
                    msg, rate_limited = self._summarize_startup_error(list(self._logs), proc_rc)
                    self._last_error = msg
                self._terminate_process(process)
                return False, msg, rate_limited
            with self._lock:
                if entry == "quick" and self._public_url:
                    self._last_error = ""
                    return True, "", False
            time.sleep(0.05)
        return True, "", False

    def start(self) -> dict[str, Any]:
        with self._lifecycle_lock:
            return self._start_locked()

    def _start_locked(self) -> dict[str, Any]:
        with self._lock:
            cfg = self.auth.tunnel_config()
            entry = cfg.get("entry", "local")
            if entry == "local":
                target_entry = str(cfg.get("public_entry") or "quick")
                if target_entry not in ("quick", "named", "external"):
                    target_entry = "quick"
                self.auth.update_config({"entry": target_entry})
                cfg = self.auth.tunnel_config()
                entry = cfg.get("entry", "quick")
            self.auth.validate_public_requirements(cfg)

            if (
                entry == "quick"
                and self._process is not None
                and self._process.poll() is None
                and self._public_url
            ):
                self.auth.update_config({"enabled": True})
                state = self.status()
                self.events.publish({"type": "tunnel", "tunnel": state})
                return state

            self._stop_inner()
            if entry == "external":
                self.auth.update_config({"enabled": True})
                threading.Thread(target=self.probe_latency, daemon=True).start()
                state = self.status()
                self.events.publish({"type": "tunnel", "tunnel": state})
                return state

            cf_bin = self.find_cloudflared()
            if not cf_bin:
                raise TunnelError("未找到 cloudflared，请先在软件设置检查运行环境")
            command = self._build_command(cf_bin, cfg)
            self._stop_requested = False
            self._public_url = ""
            self._last_error = ""
            self._logs.clear()
            self.auth.update_config({"enabled": True})

        max_attempts = 2 if entry == "quick" else 1
        last_msg = "临时隧道启动失败，请重试"
        for attempt in range(max_attempts):
            if self._stop_requested:
                return self.status()
            ok, err_msg, rate_limited = self._spawn_cloudflared_once(cf_bin, command, entry)
            if ok:
                state = self.status()
                log_info("tunnel", f"隧道已启动 entry={entry} pid={state.get('pid')} url={state.get('public_url') or '-'}")
                self.events.publish({"type": "tunnel", "tunnel": state})
                return state
            if self._stop_requested:
                return self.status()
            last_msg = err_msg or last_msg
            if rate_limited or attempt + 1 >= max_attempts:
                break
            log_warn("tunnel", f"隧道第 {attempt + 1} 次启动失败，准备重试 entry={entry} reason={last_msg}")
            time.sleep(0.9)
            with self._lock:
                self._public_url = ""
                self._logs.clear()

        self.auth.update_config({"enabled": False})
        with self._lock:
            self._last_error = last_msg
        log_warn("tunnel", f"隧道启动失败 entry={entry} reason={last_msg}")
        raise TunnelError(last_msg)

    def _watch_output(self, process: subprocess.Popen[str]) -> None:
        stream = process.stdout
        if stream is None:
            return
        try:
            for raw_line in stream:
                line = raw_line.rstrip("\r\n")
                if not line:
                    continue
                with self._lock:
                    if self._process is not process:
                        break
                    self._logs.append(line[:400])
                    match = TRY_CLOUDFLARE_RE.search(line)
                    if match and self._public_url != match.group(0):
                        self._public_url = match.group(0)
                        self.events.publish({"type": "tunnel", "tunnel": self.status()})
                        threading.Thread(target=self._auto_probe_after_ready, daemon=True).start()
        except OSError:
            pass
        finally:
            code = process.poll()
            if code is None:
                try:
                    code = process.wait(timeout=0.5)
                except subprocess.TimeoutExpired:
                    code = process.poll()
            with self._lock:
                if self._process is process:
                    self._process = None
                    if not self._stop_requested and code is not None and code not in normal_termination_codes():
                        msg, _ = self._summarize_startup_error(list(self._logs), code)
                        self._last_error = msg
                        log_warn("tunnel", f"隧道进程异常退出 code={code} reason={msg}")
                    self.events.publish({"type": "tunnel", "tunnel": self.status()})

    @staticmethod
    def _terminate_process(process: subprocess.Popen[str] | None) -> None:
        if process is None:
            return
        terminate_process_tree(process, force=False, wait_timeout=2.0)
        if process.stdout is not None:
            try:
                process.stdout.close()
            except OSError:
                pass

    def _stop_inner(self) -> dict[str, Any]:
        with self._lock:
            self._stop_requested = True
            process = self._process
            self._process = None
            self._public_url = ""
            self._last_error = ""
            if self._latency_cache:
                self._latency_cache["public_ok"] = None
                self._latency_cache["public_ms"] = None
                self._latency_cache["public_error"] = ""
        if process is not None:
            log_info("tunnel", f"正在停止隧道 pid={process.pid}")
        self._terminate_process(process)
        state = self.status()
        self.events.publish({"type": "tunnel", "tunnel": state})
        return state

    def stop(self) -> dict[str, Any]:
        with self._lock:
            self._stop_requested = True
        with self._lifecycle_lock:
            return self._stop_inner()

    def wait_for_url(self, timeout: float = 5.0) -> str:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            current = self.status().get("public_url")
            if current:
                return str(current)
            time.sleep(0.05)
        return str(self.status().get("public_url") or "")
