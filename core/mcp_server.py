"""MCP JSON-RPC stdio 与完整 Streamable HTTP + 鉴权/OAuth 2.1 入口。"""

from __future__ import annotations

import concurrent.futures
import http.client
import json
import secrets
import select
import socket
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler
from typing import Any, Callable

from . import __version__
from .application import GeminiMateService
from .platform_compat import LocalThreadingHTTPServer
from .runtime_log import log_error, log_warn
from .storage import data_root


MAX_RPC_BYTES = 2_000_000
MAX_OAUTH_BYTES = 16_384
SSE_KEEPALIVE_INTERVAL = 15.0


def _is_long_poll_chat_call(message: dict[str, Any]) -> bool:
    """判断是否为 agent_chat 长轮询调用（用于按需启用 SSE 心跳保活）。"""
    if message.get("method") != "tools/call":
        return False
    params = message.get("params")
    if not isinstance(params, dict):
        return False
    tool_name = str(params.get("name") or "")
    args = params.get("arguments")
    if not isinstance(args, dict):
        return False
    chat_args: dict[str, Any] | None = None
    if tool_name in {"ext_tool_agent_chat", "agent_chat"}:
        chat_args = args
    elif tool_name == "extension_hub" and args.get("action") == "call":
        hub_name = str(args.get("name") or "")
        if hub_name in {"tool:agent_chat", "agent_chat"} and isinstance(args.get("arguments"), dict):
            chat_args = args["arguments"]
    if not chat_args:
        return False
    act = str(chat_args.get("action") or "").strip().lower()
    wait_raw = chat_args.get("wait_seconds")
    if act == "wait":
        try:
            return True if wait_raw is None else int(wait_raw) > 0
        except (TypeError, ValueError):
            return False
    if act == "send":
        try:
            return wait_raw is not None and int(wait_raw) > 0
        except (TypeError, ValueError):
            return False
    return False


def _parse_json_or_sse_body(resp_headers: dict[str, str], body: bytes) -> dict[str, Any]:
    """兼容解析普通 application/json 与 Streamable HTTP text/event-stream 响应。"""
    ctype = str(resp_headers.get("content-type") or "").lower()
    text = body.decode("utf-8", errors="replace")
    if "text/event-stream" not in ctype:
        return json.loads(text)
    last_payload: dict[str, Any] | None = None
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if line.startswith("data:"):
            data_str = line[5:].strip()
            if not data_str:
                continue
            try:
                parsed = json.loads(data_str)
            except json.JSONDecodeError:
                continue
            if isinstance(parsed, dict):
                last_payload = parsed
    if last_payload is None:
        raise json.JSONDecodeError("SSE 响应中未找到有效 JSON-RPC 数据", text, 0)
    return last_payload


class RequestBodyError(ValueError):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


def _configure_utf8_stdio() -> None:
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            try:
                reconf(encoding="utf-8", errors="replace")
            except Exception:
                pass


def serve_stdio(service: GeminiMateService) -> None:
    _configure_utf8_stdio()
    write_lock = threading.Lock()
    stdio_client_name = ""

    def _emit(payload: dict[str, Any] | None) -> None:
        if payload is None:
            return
        line_out = json.dumps(payload, ensure_ascii=False) + "\n"
        with write_lock:
            sys.stdout.write(line_out)
            sys.stdout.flush()

    def _handle_one(msg: dict[str, Any]) -> None:
        service.set_caller_context(client_name=stdio_client_name, session_id="stdio")
        try:
            resp = service.handle_jsonrpc(msg)
        except Exception as error:
            log_error("mcp", f"stdio 请求未捕获异常 method={msg.get('method')}", error=error)
            resp = service._error(msg.get("id"), -32603, str(error))
        finally:
            service.set_caller_context()
        _emit(resp)

    with concurrent.futures.ThreadPoolExecutor(max_workers=8, thread_name_prefix="gm-stdio") as pool:
        futures: list[concurrent.futures.Future[Any]] = []
        for line in sys.stdin:
            try:
                message = json.loads(line)
                if not isinstance(message, dict):
                    _emit(service._error(None, -32600, "JSON-RPC 消息必须是对象"))
                    continue
                method = message.get("method")
                if method == "initialize":
                    params = message.get("params") if isinstance(message.get("params"), dict) else {}
                    cinfo = params.get("clientInfo") if isinstance(params.get("clientInfo"), dict) else {}
                    stdio_client_name = str(cinfo.get("name") or "").strip()[:40]
                    _emit(service.handle_jsonrpc(message))
                elif isinstance(method, str) and method.startswith("notifications/"):
                    _emit(service.handle_jsonrpc(message))
                else:
                    futures.append(pool.submit(_handle_one, message))
                    futures = [f for f in futures if not f.done()]
            except json.JSONDecodeError as error:
                _emit(service._error(None, -32700, f"JSON 格式错误：{error.msg}"))
            except Exception as error:
                _emit(service._error(None, -32603, str(error)))
        for fut in futures:
            try:
                fut.result()
            except Exception:
                pass


def _is_timeout_error(error: BaseException) -> bool:
    if isinstance(error, (TimeoutError, socket.timeout)):
        return True
    if isinstance(error, urllib.error.URLError) and isinstance(error.reason, (TimeoutError, socket.timeout)):
        return True
    return False


class StdioHttpBridge:
    """智能 Stdio->HTTP 桥接器：主内核在线时透明转发并同步热更新，离线时无缝回退进程内服务。"""

    def __init__(
        self,
        mcp_port: int = 28890,
        console_port: int = 8890,
        *,
        bridge_url: str | None = None,
        fallback_factory: Callable[[], GeminiMateService] | None = None,
        allow_sse_notify: bool = True,
        stdout: Any = None,
    ) -> None:
        self.mcp_port = int(mcp_port)
        self.console_port = int(console_port)
        self.bridge_url = bridge_url.rstrip("/") if bridge_url else None
        self.fallback_factory = fallback_factory
        self.allow_sse_notify = allow_sse_notify
        self.stdout = stdout if stdout is not None else sys.stdout
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self._write_lock = threading.Lock()
        self._state_lock = threading.RLock()
        self._stop_event = threading.Event()
        self._session_id: str | None = None
        self._init_message: dict[str, Any] | None = None
        self._initialized_notified = False
        self._fallback_service: GeminiMateService | None = None
        self._use_http: bool | None = None
        self._last_probe_at = 0.0
        self._sse_started = False

    def _mcp_endpoint(self) -> str:
        if self.bridge_url:
            return self.bridge_url
        return f"http://127.0.0.1:{self.mcp_port}/mcp"

    def _console_base(self) -> str:
        return f"http://127.0.0.1:{self.console_port}"

    def _write_message(self, payload: dict[str, Any]) -> None:
        line = json.dumps(payload, ensure_ascii=False) + "\n"
        with self._write_lock:
            self.stdout.write(line)
            self.stdout.flush()

    def _get_fallback(self) -> GeminiMateService:
        with self._state_lock:
            if self._fallback_service is None:
                if self.fallback_factory is not None:
                    self._fallback_service = self.fallback_factory()
                else:
                    self._fallback_service = GeminiMateService(None, mcp_port=self.mcp_port, console_port=self.console_port)
            return self._fallback_service

    def probe_live_core(self) -> bool:
        self._last_probe_at = time.monotonic()
        if self.bridge_url:
            try:
                parsed = urllib.parse.urlsplit(self.bridge_url)
                card_url = urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, "/.well-known/mcp/server-card.json", "", ""))
                req = urllib.request.Request(card_url, method="GET")
                with self._opener.open(req, timeout=1.0) as resp:
                    return resp.status == 200
            except Exception:
                return False
        try:
            req = urllib.request.Request(f"{self._console_base()}/api/state", method="GET")
            with self._opener.open(req, timeout=1.0) as resp:
                if resp.status != 200:
                    return False
                payload = json.loads(resp.read().decode("utf-8", errors="replace"))
            if not payload.get("ok"):
                return False
            remote_root = str(payload.get("runtime", {}).get("data_root") or "")
            return remote_root == str(data_root())
        except Exception:
            return False

    def _ensure_sse_listener(self) -> None:
        if not self.allow_sse_notify or self.bridge_url:
            return
        with self._state_lock:
            if self._sse_started:
                return
            self._sse_started = True
        thread = threading.Thread(target=self._sse_loop, name="geminimate-stdio-sse", daemon=True)
        thread.start()

    def _sse_loop(self) -> None:
        while not self._stop_event.is_set():
            if not self._use_http:
                if self._stop_event.wait(2.0):
                    break
                continue
            resp = None
            try:
                req = urllib.request.Request(f"{self._console_base()}/api/events/stream", headers={"Accept": "text/event-stream"}, method="GET")
                resp = self._opener.open(req, timeout=20.0)
                event_name = ""
                while not self._stop_event.is_set():
                    raw = resp.readline()
                    if not raw:
                        break
                    line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
                    if line.startswith("event:"):
                        event_name = line[6:].strip()
                    elif line == "":
                        if event_name == "tools_changed":
                            self._write_message({"jsonrpc": "2.0", "method": "notifications/tools/list_changed"})
                        event_name = ""
            except Exception:
                pass
            finally:
                if resp is not None:
                    try:
                        resp.close()
                    except Exception:
                        pass
            if self._stop_event.wait(1.5):
                break

    def _local_auth_override(self, endpoint: str) -> tuple[str, dict[str, str]] | None:
        try:
            from .auth_gateway import AuthGateway

            gateway = AuthGateway()
            cfg = gateway.tunnel_config()
            sec = gateway._ensure_secrets()
            auth = cfg.get("auth", "url-token")
            if auth == "url-token" and sec.get("url_token"):
                parsed = urllib.parse.urlsplit(endpoint)
                authed = urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, f"/mcp/{sec['url_token']}", "", ""))
                return authed, {}
            if auth == "bearer" and sec.get("bearer_token"):
                return endpoint, {"Authorization": f"Bearer {sec['bearer_token']}"}
        except Exception:
            return None
        return None

    def _post_http(self, message: dict[str, Any], *, timeout: float = 300.0) -> tuple[int, dict[str, str], bytes]:
        endpoint = self._mcp_endpoint()
        payload = json.dumps(message, ensure_ascii=False).encode("utf-8")

        def _send_once(target_url: str, extra_headers: dict[str, str]) -> tuple[int, dict[str, str], bytes]:
            headers: dict[str, str] = {
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
                **extra_headers,
            }
            if self._session_id:
                headers["Mcp-Session-Id"] = self._session_id
            req = urllib.request.Request(target_url, data=payload, headers=headers, method="POST")
            try:
                with self._opener.open(req, timeout=timeout) as resp:
                    resp_headers = {k.lower(): v for k, v in resp.headers.items()}
                    return resp.status, resp_headers, resp.read()
            except urllib.error.HTTPError as err:
                body = err.read()
                resp_headers = {k.lower(): v for k, v in err.headers.items()} if err.headers else {}
                err.close()
                return err.code, resp_headers, body

        status, resp_headers, body = _send_once(endpoint, {})
        if status in {401, 403}:
            override = self._local_auth_override(endpoint)
            if override is not None:
                alt_url, alt_headers = override
                status, resp_headers, body = _send_once(alt_url, alt_headers)
        if resp_headers.get("mcp-session-id"):
            self._session_id = resp_headers["mcp-session-id"]
        return status, resp_headers, body

    def _replay_session_if_needed(self) -> None:
        if self._init_message is None:
            return
        self._session_id = None
        try:
            init_copy = dict(self._init_message)
            status, _, _ = self._post_http(init_copy, timeout=5.0)
            if status == 200 and self._initialized_notified:
                self._post_http({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}}, timeout=5.0)
                if self.allow_sse_notify:
                    self._write_message({"jsonrpc": "2.0", "method": "notifications/tools/list_changed"})
        except Exception:
            pass

    def handle_message(self, message: dict[str, Any]) -> dict[str, Any] | None:
        method = message.get("method")
        if method == "initialize":
            self._init_message = dict(message)
        elif method == "notifications/initialized":
            self._initialized_notified = True

        with self._state_lock:
            now = time.monotonic()
            if self._use_http is None:
                self._use_http = self.probe_live_core()
            elif not self._use_http and (now - self._last_probe_at) >= 5.0:
                if self.probe_live_core():
                    self._use_http = True
                    self._replay_session_if_needed()

        if self._use_http:
            for attempt in range(2):
                try:
                    status, resp_headers, body = self._post_http(message, timeout=660.0)
                    if status == 202 or not body:
                        if method == "initialize":
                            self._ensure_sse_listener()
                        return None
                    if status == 200:
                        if method == "initialize":
                            self._ensure_sse_listener()
                        return _parse_json_or_sse_body(resp_headers, body)
                    break
                except (urllib.error.URLError, OSError, http.client.HTTPException, json.JSONDecodeError) as error:
                    if _is_timeout_error(error):
                        log_warn("mcp", f"stdio->http 桥接请求超时 method={method}", error=error)
                        if message.get("id") is not None:
                            return GeminiMateService._error(
                                message.get("id"),
                                -32000,
                                "本地内核处理超时，已停止等待（未自动重试以避免重复执行）",
                            )
                        return None
                    if attempt == 0 and self.probe_live_core():
                        self._replay_session_if_needed()
                        time.sleep(0.25)
                        continue
                    with self._state_lock:
                        self._use_http = False
                    break

        fallback = self._get_fallback()
        if method != "initialize" and self._init_message is not None and not getattr(fallback, "_bridge_inited", False):
            fallback.handle_jsonrpc(dict(self._init_message))
            setattr(fallback, "_bridge_inited", True)
        return fallback.handle_jsonrpc(message)

    def close(self) -> None:
        self._stop_event.set()
        with self._state_lock:
            if self._fallback_service is not None:
                self._fallback_service.shutdown()
                self._fallback_service = None


def serve_stdio_bridge(
    mcp_port: int = 28890,
    console_port: int = 8890,
    *,
    bridge_url: str | None = None,
    fallback_factory: Callable[[], GeminiMateService] | None = None,
    allow_sse_notify: bool = True,
) -> None:
    _configure_utf8_stdio()
    bridge = StdioHttpBridge(
        mcp_port=mcp_port,
        console_port=console_port,
        bridge_url=bridge_url,
        fallback_factory=fallback_factory,
        allow_sse_notify=allow_sse_notify,
    )
    def _handle_one_bridge(msg: dict[str, Any]) -> None:
        try:
            resp = bridge.handle_message(msg)
        except Exception as error:
            log_error("mcp", f"stdio 桥接未捕获异常 method={msg.get('method')}", error=error)
            resp = GeminiMateService._error(msg.get("id"), -32603, str(error))
        if resp is not None:
            bridge._write_message(resp)

    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=8, thread_name_prefix="gm-bridge") as pool:
            futures: list[concurrent.futures.Future[Any]] = []
            for line in sys.stdin:
                try:
                    message = json.loads(line)
                    if not isinstance(message, dict):
                        bridge._write_message(GeminiMateService._error(None, -32600, "JSON-RPC 消息必须是对象"))
                        continue
                    method = message.get("method")
                    if method == "initialize" or (isinstance(method, str) and method.startswith("notifications/")):
                        response = bridge.handle_message(message)
                        if response is not None:
                            bridge._write_message(response)
                    else:
                        futures.append(pool.submit(_handle_one_bridge, message))
                        futures = [f for f in futures if not f.done()]
                except json.JSONDecodeError as error:
                    bridge._write_message(GeminiMateService._error(None, -32700, f"JSON 格式错误：{error.msg}"))
                except Exception as error:
                    bridge._write_message(GeminiMateService._error(None, -32603, str(error)))
            for fut in futures:
                try:
                    fut.result()
                except Exception:
                    pass
    finally:
        bridge.close()


def make_http_handler(service: GeminiMateService):
    sessions: set[str] = set()
    session_clients: dict[str, str] = {}
    sessions_lock = threading.Lock()

    class MCPHandler(BaseHTTPRequestHandler):
        server_version = "GeminiMate/1.0"

        def _base_url(self) -> str:
            forwarded_proto = (self.headers.get("X-Forwarded-Proto") or "").split(",")[0].strip().lower()
            cf_visitor = self.headers.get("Cf-Visitor") or ""
            if not forwarded_proto and '"https"' in cf_visitor:
                forwarded_proto = "https"
            host = (self.headers.get("X-Forwarded-Host") or self.headers.get("Host") or "").split(",")[0].strip()
            if not host:
                address, port = self.server.server_address[:2]
                host = f"{address}:{port}"
            scheme = forwarded_proto if forwarded_proto in {"http", "https"} else ("https" if host.endswith(".trycloudflare.com") else "http")
            return f"{scheme}://{host}"

        def _send_json(self, code: int, payload: Any, extra_headers: dict[str, str] | None = None, head_only: bool = False) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            try:
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                for key, value in (extra_headers or {}).items():
                    self.send_header(key, value)
                self.end_headers()
                if not head_only:
                    self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError, OSError):
                return

        def _send_html(self, code: int, document: str) -> None:
            body = document.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.end_headers()
            self.wfile.write(body)

        def _send_unauthorized(self, code: int, message: str) -> None:
            headers = {}
            if code == 401:
                headers["WWW-Authenticate"] = service.auth.www_authenticate_header(self._base_url())
            self._send_json(code, {"error": message}, extra_headers=headers)

        def _read_chunked_body(self, limit: int) -> bytes:
            chunks: list[bytes] = []
            total = 0
            while True:
                size_line = self.rfile.readline(65536)
                if not size_line or not size_line.endswith(b"\n"):
                    raise RequestBodyError(400, "chunked 请求体格式错误")
                raw_size = size_line.strip().split(b";", 1)[0]
                try:
                    chunk_size = int(raw_size, 16)
                except ValueError as error:
                    raise RequestBodyError(400, "无效的 chunk 长度") from error
                if chunk_size < 0:
                    raise RequestBodyError(400, "无效的 chunk 长度")
                if chunk_size == 0:
                    while True:
                        trailer = self.rfile.readline(65536)
                        if not trailer or trailer in (b"\r\n", b"\n"):
                            break
                    break
                if total + chunk_size > limit:
                    raise RequestBodyError(413, "请求体超过大小限制")
                chunk = self.rfile.read(chunk_size)
                if len(chunk) != chunk_size:
                    raise RequestBodyError(400, "chunk 数据不完整")
                eol = self.rfile.readline(4)
                if eol not in (b"\r\n", b"\n"):
                    raise RequestBodyError(400, "chunk 结束符格式错误")
                chunks.append(chunk)
                total += chunk_size
            if total == 0:
                raise RequestBodyError(400, "请求体不能为空")
            return b"".join(chunks)

        def _read_body(self, limit: int) -> bytes:
            transfer_encoding = (self.headers.get("Transfer-Encoding") or "").strip().lower()
            if transfer_encoding:
                if transfer_encoding == "chunked":
                    return self._read_chunked_body(limit)
                raise RequestBodyError(411, "请求必须提供 Content-Length")
            content_length = self.headers.get("Content-Length")
            if content_length is None:
                raise RequestBodyError(411, "请求必须提供 Content-Length")
            try:
                size = int(content_length)
            except ValueError as error:
                raise RequestBodyError(400, "无效的 Content-Length") from error
            if size <= 0:
                raise RequestBodyError(400, "请求体不能为空")
            if size > limit:
                raise RequestBodyError(413, "请求体超过大小限制")
            raw = self.rfile.read(size)
            if len(raw) != size:
                raise RequestBodyError(400, "请求体长度与 Content-Length 不一致")
            return raw

        def _read_body_or_send(self, limit: int, oauth: bool = False) -> bytes | None:
            try:
                return self._read_body(limit)
            except RequestBodyError as error:
                payload = (
                    {"error": "invalid_request", "error_description": str(error)}
                    if oauth
                    else {"error": "bad_request", "message": str(error)}
                )
                self._send_json(error.status, payload)
                return None

        def _oauth_enabled(self) -> bool:
            return service.auth.auth_enforced() and service.auth.tunnel_config().get("auth") == "oauth"

        def _server_card(self) -> dict[str, Any]:
            base = self._base_url()
            cfg = service.auth.tunnel_config()
            auth_mode = cfg.get("auth", "url-token")
            if not service.auth.auth_enforced() or service.auth.local_bypass_active(self.headers, self.client_address[0]) or auth_mode == "url-token":
                auth_info: dict[str, Any] = {"type": "none"}
            elif auth_mode == "oauth":
                auth_info = {
                    "type": "oauth2",
                    "authorizationUrl": f"{base}/oauth/authorize",
                    "tokenUrl": f"{base}/oauth/token",
                    "registrationUrl": f"{base}/oauth/register",
                }
            else:
                auth_info = {"type": auth_mode}
            return {
                "name": "GeminiMate",
                "version": __version__,
                "endpoint": "/mcp",
                "protocolVersion": "2025-11-25",
                "auth": auth_info,
            }

        def do_OPTIONS(self):
            self.send_response(204)
            self.send_header("Allow", "POST, GET, DELETE, OPTIONS")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()

        def do_HEAD(self):
            self._handle_get(head_only=True)

        def do_GET(self):
            self._handle_get(head_only=False)

        def _handle_get(self, head_only: bool = False):
            parsed = urllib.parse.urlsplit(self.path)
            route = parsed.path
            base = self._base_url()

            if route == "/.well-known/oauth-authorization-server":
                if not self._oauth_enabled():
                    self.send_error(404)
                    return
                self._send_json(
                    200,
                    {
                        "issuer": base,
                        "authorization_endpoint": f"{base}/oauth/authorize",
                        "token_endpoint": f"{base}/oauth/token",
                        "registration_endpoint": f"{base}/oauth/register",
                        "response_types_supported": ["code"],
                        "grant_types_supported": ["authorization_code"],
                        "code_challenge_methods_supported": ["S256"],
                        "token_endpoint_auth_methods_supported": ["none", "client_secret_post", "client_secret_basic"],
                        "scopes_supported": ["mcp"],
                    },
                    head_only=head_only,
                )
                return

            if route == "/.well-known/oauth-protected-resource" or route.startswith("/.well-known/oauth-protected-resource/"):
                if not self._oauth_enabled():
                    self.send_error(404)
                    return
                self._send_json(
                    200,
                    {
                        "resource": base,
                        "authorization_servers": [base],
                        "bearer_methods_supported": ["header"],
                        "scopes_supported": ["mcp"],
                    },
                    head_only=head_only,
                )
                return

            if route in {"/.well-known/mcp.json", "/.well-known/mcp/server-card.json"}:
                self._send_json(200, self._server_card(), head_only=head_only)
                return

            if route == "/oauth/authorize" and not head_only:
                if not self._oauth_enabled():
                    self.send_error(404)
                    return
                query = {key: values[0] for key, values in urllib.parse.parse_qs(parsed.query).items() if values}
                try:
                    validated = service.auth.validate_authorize_params(query, base)
                except ValueError as error:
                    self._send_json(400, {"error": "invalid_request", "error_description": str(error)})
                    return
                if "resource" in query:
                    validated["resource"] = query["resource"]
                self._send_html(200, service.auth.render_oauth_login_page(validated))
                return

            if route == "/mcp" or route.startswith("/mcp/"):
                _rewritten, allowed, code, reason = service.auth.normalize_mcp_request(route, self.headers, base, client_ip=self.client_address[0])
                if not allowed:
                    self._send_unauthorized(code, reason)
                    return
                self._send_json(405, {"error": "Use POST /mcp for JSON-RPC requests"}, extra_headers={"Allow": "POST, DELETE"}, head_only=head_only)
                return

            self.send_error(404)

        def do_DELETE(self):
            base = self._base_url()
            rewritten, allowed, code, reason = service.auth.normalize_mcp_request(self.path, self.headers, base, client_ip=self.client_address[0])
            if not allowed:
                self._send_unauthorized(code, reason)
                return
            if rewritten != "/mcp":
                self.send_error(404)
                return
            session_id = self.headers.get("Mcp-Session-Id")
            if session_id:
                with sessions_lock:
                    sessions.discard(session_id)
                    session_clients.pop(session_id, None)
            self.send_response(204)
            self.end_headers()

        def do_POST(self):
            parsed = urllib.parse.urlsplit(self.path)
            route = parsed.path
            base = self._base_url()

            if route == "/oauth/register":
                if not self._oauth_enabled():
                    self.send_error(404)
                    return
                raw = self._read_body_or_send(MAX_OAUTH_BYTES, oauth=True)
                if raw is None:
                    return
                try:
                    metadata = json.loads(raw)
                    registered = service.auth.register_client(metadata)
                except (ValueError, json.JSONDecodeError) as error:
                    self._send_json(400, {"error": "invalid_client_metadata", "error_description": str(error)})
                    return
                self._send_json(201, registered)
                return

            if route == "/oauth/authorize":
                if not self._oauth_enabled():
                    self.send_error(404)
                    return
                raw = self._read_body_or_send(MAX_OAUTH_BYTES, oauth=True)
                if raw is None:
                    return
                form = {key: values[0] for key, values in urllib.parse.parse_qs(raw.decode("utf-8", errors="replace")).items() if values}
                password = form.pop("password", "")
                try:
                    code = service.auth.create_authorization_code(form, password, base)
                except PermissionError as error:
                    self._send_html(401, service.auth.render_oauth_login_page(form, str(error)))
                    return
                except ValueError as error:
                    self._send_json(400, {"error": "invalid_request", "error_description": str(error)})
                    return
                redirect_parts = urllib.parse.urlsplit(form["redirect_uri"])
                query_pairs = urllib.parse.parse_qsl(redirect_parts.query, keep_blank_values=True)
                query_pairs.append(("code", code))
                if form.get("state"):
                    query_pairs.append(("state", form["state"]))
                location = urllib.parse.urlunsplit((
                    redirect_parts.scheme,
                    redirect_parts.netloc,
                    redirect_parts.path,
                    urllib.parse.urlencode(query_pairs),
                    "",
                ))
                self.send_response(302)
                self.send_header("Location", location)
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                return

            if route == "/oauth/token":
                if not self._oauth_enabled():
                    self.send_error(404)
                    return
                raw = self._read_body_or_send(MAX_OAUTH_BYTES, oauth=True)
                if raw is None:
                    return
                form = {key: values[0] for key, values in urllib.parse.parse_qs(raw.decode("utf-8", errors="replace")).items() if values}
                try:
                    token_payload = service.auth.exchange_token(form, self.headers.get("Authorization") or "", base)
                except PermissionError as error:
                    self._send_json(401, {"error": str(error)})
                    return
                except ValueError as error:
                    self._send_json(400, {"error": str(error)})
                    return
                self._send_json(200, token_payload)
                return

            rewritten, allowed, code, reason = service.auth.normalize_mcp_request(route, self.headers, base, client_ip=self.client_address[0])
            if not allowed:
                self._send_unauthorized(code, reason)
                return
            if rewritten != "/mcp":
                self.send_error(404)
                return
            try:
                raw = self._read_body_or_send(MAX_RPC_BYTES)
                if raw is None:
                    return
                message = json.loads(raw)
                if not isinstance(message, dict):
                    self._send_json(400, service._error(None, -32600, "JSON-RPC 消息必须是对象"))
                    return
                if message.get("method") == "tools/call":
                    accept_hdr = str(self.headers.get("Accept") or "").lower()
                    use_sse_stream = ("text/event-stream" in accept_hdr) and _is_long_poll_chat_call(message)
                    cancel_event = threading.Event()
                    done_event = threading.Event()
                    sid = (self.headers.get("Mcp-Session-Id") or "").strip()
                    with sessions_lock:
                        cname = session_clients.get(sid, "")

                    if use_sse_stream:
                        result_box: dict[str, Any] = {}

                        def _run_tool() -> None:
                            service.guard.set_request_cancel_event(cancel_event)
                            service.set_caller_context(client_name=cname, session_id=sid)
                            try:
                                result_box["response"] = service.handle_jsonrpc(message)
                            except Exception as exc:
                                log_error("mcp", f"HTTP SSE 工具调用未捕获异常 method={message.get('method')}", error=exc)
                                result_box["response"] = service._error(message.get("id"), -32603, str(exc))
                            finally:
                                service.set_caller_context()
                                service.guard.set_request_cancel_event(None)
                                done_event.set()

                        worker = threading.Thread(target=_run_tool, name="gm-sse-tool", daemon=True)
                        worker.start()

                        self.send_response(200)
                        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                        self.send_header("Cache-Control", "no-cache")
                        self.send_header("Connection", "close")
                        self.send_header("X-Accel-Buffering", "no")
                        if sid:
                            self.send_header("Mcp-Session-Id", sid)
                        self.end_headers()
                        try:
                            # 立即发一帧注释头，防止代理/隧道缓冲首字节超时
                            self.wfile.write(b": connected\n\n")
                            self.wfile.flush()
                            while not done_event.wait(SSE_KEEPALIVE_INTERVAL):
                                self.wfile.write(b": keepalive\n\n")
                                self.wfile.flush()
                            resp_obj = result_box.get("response")
                            if resp_obj is not None:
                                payload = json.dumps(resp_obj, ensure_ascii=False).encode("utf-8")
                                self.wfile.write(b"event: message\ndata: " + payload + b"\n\n")
                                self.wfile.flush()
                        except (BrokenPipeError, ConnectionResetError, OSError):
                            cancel_event.set()
                        finally:
                            worker.join(timeout=2.0)
                        return

                    conn = getattr(self, "connection", None)
                    has_sock = False
                    if conn is not None and callable(getattr(conn, "fileno", None)):
                        try:
                            has_sock = conn.fileno() >= 0
                        except (OSError, ValueError):
                            has_sock = False

                    def _watch_disconnect() -> None:
                        while not done_event.wait(0.25):
                            try:
                                readable, _, exceptional = select.select([conn], [], [conn], 0.0)
                                if exceptional:
                                    cancel_event.set()
                                    break
                                if readable:
                                    peek = conn.recv(1, socket.MSG_PEEK)
                                    if not peek:
                                        cancel_event.set()
                                        break
                            except (BrokenPipeError, ConnectionResetError, OSError):
                                cancel_event.set()
                                break
                            except (ValueError, TypeError, AttributeError):
                                break

                    watcher: threading.Thread | None = None
                    if has_sock:
                        watcher = threading.Thread(target=_watch_disconnect, name="gm-http-disconnect-watch", daemon=True)
                        watcher.start()
                    service.guard.set_request_cancel_event(cancel_event)
                    service.set_caller_context(client_name=cname, session_id=sid)
                    try:
                        response = service.handle_jsonrpc(message)
                    finally:
                        done_event.set()
                        service.set_caller_context()
                        service.guard.set_request_cancel_event(None)
                        if watcher is not None:
                            watcher.join(timeout=0.5)
                else:
                    response = service.handle_jsonrpc(message)
            except (ValueError, json.JSONDecodeError):
                self.send_error(400)
                return
            except Exception as error:
                log_error("mcp", f"HTTP POST /mcp 未捕获异常", error=error)
                self._send_json(500, service._error(None, -32603, str(error)))
                return
            headers: dict[str, str] = {}
            if message.get("method") == "initialize" and response is not None and "result" in response:
                session_id = secrets.token_urlsafe(18)
                params = message.get("params") if isinstance(message.get("params"), dict) else {}
                cinfo = params.get("clientInfo") if isinstance(params.get("clientInfo"), dict) else {}
                cname = str(cinfo.get("name") or "").strip()[:40]
                if not cname:
                    ua = str(self.headers.get("User-Agent") or "").strip()
                    if ua and not ua.lower().startswith(("python-urllib", "curl/", "mozilla/")):
                        cname = ua.split("/", 1)[0].strip()[:40]
                with sessions_lock:
                    sessions.add(session_id)
                    if cname:
                        session_clients[session_id] = cname
                headers["Mcp-Session-Id"] = session_id
            elif self.headers.get("Mcp-Session-Id"):
                headers["Mcp-Session-Id"] = self.headers.get("Mcp-Session-Id")
            if response is None:
                self.send_response(202)
                for key, value in headers.items():
                    self.send_header(key, value)
                self.end_headers()
                return
            self._send_json(200, response, extra_headers=headers)

        def log_message(self, _format, *_args):
            return

    return MCPHandler


def serve_http(service: GeminiMateService, host: str = "127.0.0.1", port: int = 28890):
    server = LocalThreadingHTTPServer((host, port), make_http_handler(service))
    server.daemon_threads = True
    server.serve_forever()


def http_server(service: GeminiMateService, host: str = "127.0.0.1", port: int = 28890) -> LocalThreadingHTTPServer:
    server = LocalThreadingHTTPServer((host, port), make_http_handler(service))
    server.daemon_threads = True
    return server
