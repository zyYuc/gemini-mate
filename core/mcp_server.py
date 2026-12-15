"""MCP JSON-RPC stdio 与完整 Streamable HTTP + 鉴权/OAuth 2.1 入口。"""

from __future__ import annotations

import json
import secrets
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from .application import GeminiMateService


MAX_RPC_BYTES = 2_000_000
MAX_OAUTH_BYTES = 16_384


class RequestBodyError(ValueError):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


def serve_stdio(service: GeminiMateService) -> None:
    for line in sys.stdin:
        try:
            message = json.loads(line)
            if not isinstance(message, dict):
                response = service._error(None, -32600, "JSON-RPC 消息必须是对象")
            else:
                response = service.handle_jsonrpc(message)
        except json.JSONDecodeError as error:
            response = service._error(None, -32700, f"JSON 格式错误：{error.msg}")
        except Exception as error:
            response = service._error(None, -32603, str(error))
        if response is not None:
            sys.stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
            sys.stdout.flush()


def make_http_handler(service: GeminiMateService):
    sessions: set[str] = set()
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

        def _read_body(self, limit: int) -> bytes:
            if self.headers.get("Transfer-Encoding"):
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
                "version": "1.0.4",
                "endpoint": "/mcp",
                "protocolVersion": "2025-11-25",
                "auth": auth_info,
            }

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
                response = service.handle_jsonrpc(message)
            except (ValueError, json.JSONDecodeError):
                self.send_error(400)
                return
            headers: dict[str, str] = {}
            if message.get("method") == "initialize" and response is not None and "result" in response:
                session_id = secrets.token_urlsafe(18)
                with sessions_lock:
                    sessions.add(session_id)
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
    server = ThreadingHTTPServer((host, port), make_http_handler(service))
    server.daemon_threads = True
    server.serve_forever()


def http_server(service: GeminiMateService, host: str = "127.0.0.1", port: int = 28890) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((host, port), make_http_handler(service))
    server.daemon_threads = True
    return server
