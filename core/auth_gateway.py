"""4x4 连接入口校验、凭据存储与 4 种鉴权实现（url-token / Bearer / Basic / OAuth 2.1 + PKCE）。"""

from __future__ import annotations

import base64
import hashlib
import hmac
import html
import json
import os
import re
import secrets
import threading
import time
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .storage import data_root, load_config, load_json, save_json, update_config


ENTRY_MODES = ("local", "quick", "named", "external")
PUBLIC_ENTRY_MODES = ("quick", "named", "external")
AUTH_MODES = ("url-token", "bearer", "basic", "oauth")
OAUTH_CODE_TTL_SECONDS = 300
OAUTH_TOKEN_TTL_SECONDS = 24 * 60 * 60
MAX_REGISTERED_CLIENTS = 512
MAX_PENDING_CODES = 256


LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
FORWARDING_HEADERS = (
    "Cf-Connecting-Ip",
    "Cf-Ray",
    "Cf-Ipcountry",
    "Cf-Visitor",
    "X-Forwarded-For",
    "X-Forwarded-Host",
    "X-Real-Ip",
    "Forwarded",
)


def _host_of(host_header: str) -> str:
    raw = (host_header or "").strip().lower()
    if not raw:
        return ""
    if raw.startswith("["):
        end = raw.find("]")
        return raw[1:end] if end > 1 else ""
    host, _, _ = raw.partition(":")
    return host


class AuthConfigError(ValueError):
    """网络入口或鉴权配置不符合安全要求。"""


def _normalize_url_or_host(raw: str) -> str:
    text = str(raw or "").strip()[:512]
    if not text:
        return ""
    if "://" in text:
        return text.rstrip("/")
    lowered = text.lower()
    if lowered.startswith(("127.0.0.1", "localhost", "[::1]")):
        return f"http://{text.rstrip('/')}"
    return f"https://{text.rstrip('/')}"


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + padding)


def hash_password(password: str, salt: str | None = None) -> str:
    actual_salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), actual_salt.encode("ascii"), 120_000)
    return f"pbkdf2_sha256${actual_salt}${digest.hex()}"


def verify_password_hash(password: str, stored_hash: str) -> bool:
    if not password or not stored_hash:
        return False
    parts = stored_hash.split("$")
    if len(parts) != 3 or parts[0] != "pbkdf2_sha256":
        return False
    expected = hash_password(password, parts[1])
    return secrets.compare_digest(expected, stored_hash)


def mask_secret(value: str | None) -> str:
    if not value:
        return ""
    if len(value) <= 6:
        return "•" * len(value)
    return f"{'•' * 8}{value[-4:]}"


@dataclass(frozen=True)
class OAuthClient:
    client_id: str
    redirect_uris: tuple[str, ...]
    token_endpoint_auth_method: str
    client_name: str | None = None
    secret_digest: str | None = None
    issued_at: int = field(default_factory=lambda: int(time.time()))

    def accepts_redirect(self, redirect_uri: str) -> bool:
        return redirect_uri in self.redirect_uris

    def verifies_secret(self, secret: str) -> bool:
        if self.token_endpoint_auth_method == "none":
            return not secret
        if self.secret_digest is None or not secret:
            return False
        digest = hashlib.sha256(secret.encode("utf-8")).hexdigest()
        return secrets.compare_digest(self.secret_digest, digest)


def validate_redirect_uris(value: Any) -> tuple[str, ...]:
    if not isinstance(value, list) or not value or len(value) > 10:
        raise ValueError("redirect_uris 必须包含 1 到 10 个有效回调地址")
    redirects: list[str] = []
    for item in value:
        if not isinstance(item, str) or len(item) > 2048:
            raise ValueError("redirect_uri 格式无效或过长")
        parsed = urllib.parse.urlsplit(item)
        if parsed.fragment or not parsed.scheme or not parsed.netloc or not parsed.hostname:
            raise ValueError("redirect_uri 必须是完整地址且不能包含片段")
        if parsed.username is not None or parsed.password is not None:
            raise ValueError("redirect_uri 不能包含用户信息")
        hostname = parsed.hostname.lower()
        if parsed.scheme == "http" and hostname not in {"localhost", "127.0.0.1", "::1"}:
            raise ValueError("非本机回调地址必须使用 HTTPS")
        if parsed.scheme not in {"http", "https"}:
            raise ValueError("redirect_uri 仅支持 HTTPS 或本机 HTTP")
        redirects.append(item)
    if len(set(redirects)) != len(redirects):
        raise ValueError("redirect_uris 不能重复")
    return tuple(redirects)


def valid_pkce_challenge(code_challenge: str) -> bool:
    return re.fullmatch(r"[A-Za-z0-9_-]{43}", code_challenge) is not None


def verify_pkce(code_verifier: str, code_challenge: str) -> bool:
    if not re.fullmatch(r"[A-Za-z0-9\-._~]{43,128}", code_verifier):
        return False
    digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
    expected = _b64url_encode(digest)
    return secrets.compare_digest(expected, code_challenge)


class AuthGateway:
    """管理本地加密凭据、4 种入口×4 种鉴权矩阵及标准 OAuth 2.1 + PKCE 流程。"""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._clients: dict[str, OAuthClient] = {}
        self._pending_codes: dict[str, dict[str, Any]] = {}
        secrets_data = self._ensure_secrets()
        stored_clients = secrets_data.get("oauth_clients", {})
        if isinstance(stored_clients, dict):
            for client_id, raw in stored_clients.items():
                if not isinstance(client_id, str) or not isinstance(raw, dict):
                    continue
                try:
                    method = str(raw.get("token_endpoint_auth_method") or "none")
                    if method not in {"none", "client_secret_post", "client_secret_basic"}:
                        continue
                    self._clients[client_id] = OAuthClient(
                        client_id=client_id,
                        redirect_uris=validate_redirect_uris(raw.get("redirect_uris")),
                        token_endpoint_auth_method=method,
                        client_name=str(raw["client_name"]) if raw.get("client_name") else None,
                        secret_digest=str(raw["secret_digest"]) if raw.get("secret_digest") else None,
                        issued_at=int(raw.get("issued_at") or time.time()),
                    )
                except (KeyError, TypeError, ValueError):
                    continue

    @property
    def secrets_path(self) -> Path:
        return data_root() / "secrets.json"

    def _load_secrets(self) -> dict[str, Any]:
        raw = load_json(self.secrets_path, {})
        return raw if isinstance(raw, dict) else {}

    def _save_secrets(self, secrets_data: dict[str, Any]) -> None:
        save_json(self.secrets_path, secrets_data, mode=0o600)

    def _ensure_secrets(self) -> dict[str, Any]:
        with self._lock:
            secrets_data = self._load_secrets()
            changed = False
            if not secrets_data.get("url_token"):
                secrets_data["url_token"] = secrets.token_urlsafe(24)
                changed = True
            if not secrets_data.get("bearer_token"):
                secrets_data["bearer_token"] = secrets.token_urlsafe(32)
                changed = True
            if not secrets_data.get("oauth_signing_secret"):
                secrets_data["oauth_signing_secret"] = secrets.token_hex(32)
                changed = True
            if not secrets_data.get("basic_username"):
                secrets_data["basic_username"] = "geminimate"
                changed = True
            if changed or not self.secrets_path.exists():
                self._save_secrets(secrets_data)
            return secrets_data

    def tunnel_config(self) -> dict[str, Any]:
        config = load_config()
        tunnel = dict(config.get("tunnel") or {})
        tunnel.setdefault("entry", "local")
        default_pub = tunnel.get("entry") if tunnel.get("entry") in PUBLIC_ENTRY_MODES else "quick"
        tunnel.setdefault("public_entry", default_pub)
        tunnel.setdefault("auth", "url-token")
        tunnel.setdefault("enabled", False)
        tunnel.setdefault("local_require_auth", False)
        tunnel.setdefault("local_bypass_auth", True)
        tunnel.setdefault("dual_channel_migrated", True)
        tunnel.setdefault("tunnel_name", "")
        tunnel.setdefault("credentials_file", "")
        tunnel.setdefault("public_hostname", "")
        tunnel.setdefault("external_url", "")
        return tunnel

    def update_config(self, payload: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            config = load_config()
            tunnel = dict(config.get("tunnel") or {})
            tunnel.setdefault("entry", "local")
            default_pub = tunnel.get("entry") if tunnel.get("entry") in PUBLIC_ENTRY_MODES else "quick"
            tunnel.setdefault("public_entry", default_pub)
            tunnel.setdefault("auth", "url-token")
            tunnel.setdefault("enabled", False)
            tunnel.setdefault("local_require_auth", False)
            tunnel.setdefault("local_bypass_auth", True)
            tunnel["dual_channel_migrated"] = True
            tunnel.setdefault("tunnel_name", "")
            tunnel.setdefault("credentials_file", "")
            tunnel.setdefault("public_hostname", "")
            tunnel.setdefault("external_url", "")
            if "public_entry" in payload:
                pub_entry = str(payload["public_entry"]).strip()
                if pub_entry not in PUBLIC_ENTRY_MODES:
                    raise AuthConfigError(f"不支持的公网入口模式：{pub_entry}")
                tunnel["public_entry"] = pub_entry
            if "entry" in payload:
                entry = str(payload["entry"]).strip()
                if entry not in ENTRY_MODES:
                    raise AuthConfigError(f"不支持的入口模式：{entry}")
                tunnel["entry"] = entry
                if entry in PUBLIC_ENTRY_MODES and "public_entry" not in payload:
                    tunnel["public_entry"] = entry
            if "auth" in payload:
                auth = str(payload["auth"]).strip()
                if auth not in AUTH_MODES:
                    raise AuthConfigError(f"不支持的身份验证方式：{auth}")
                tunnel["auth"] = auth
            if "local_require_auth" in payload:
                tunnel["local_require_auth"] = bool(payload["local_require_auth"])
            if "local_bypass_auth" in payload:
                tunnel["local_bypass_auth"] = bool(payload["local_bypass_auth"])
            for key in ("tunnel_name", "credentials_file", "public_hostname", "external_url"):
                if key in payload:
                    val = str(payload[key] or "").strip()[:512]
                    if key == "external_url":
                        val = _normalize_url_or_host(val)
                    tunnel[key] = val
            if "enabled" in payload:
                tunnel["enabled"] = bool(payload["enabled"])

            secrets_data = self._ensure_secrets()
            if payload.get("rotate_token"):
                if tunnel["auth"] == "url-token":
                    secrets_data["url_token"] = secrets.token_urlsafe(24)
                elif tunnel["auth"] == "bearer":
                    secrets_data["bearer_token"] = secrets.token_urlsafe(32)
                elif tunnel["auth"] == "oauth":
                    secrets_data["oauth_signing_secret"] = secrets.token_hex(32)
            if "url_token" in payload and str(payload["url_token"]).strip():
                secrets_data["url_token"] = str(payload["url_token"]).strip()[:256]
            if "bearer_token" in payload and str(payload["bearer_token"]).strip():
                secrets_data["bearer_token"] = str(payload["bearer_token"]).strip()[:256]
            if "basic_username" in payload and str(payload["basic_username"]).strip():
                secrets_data["basic_username"] = str(payload["basic_username"]).strip()[:64]
            if "basic_password" in payload and str(payload["basic_password"]):
                secrets_data["basic_password_hash"] = hash_password(str(payload["basic_password"]))
            if "oauth_password" in payload and str(payload["oauth_password"]):
                secrets_data["oauth_password_hash"] = hash_password(str(payload["oauth_password"]))
            if payload.get("clear_basic_password"):
                secrets_data.pop("basic_password_hash", None)
            if payload.get("clear_oauth_password"):
                secrets_data.pop("oauth_password_hash", None)

            self._save_secrets(secrets_data)
            update_config(lambda current: current.update(tunnel=tunnel))
            return self.public_status()

    def validate_public_requirements(
        self,
        tunnel: dict[str, Any] | None = None,
        secrets_data: dict[str, Any] | None = None,
        *,
        entry_override: str | None = None,
    ) -> None:
        cfg = tunnel or self.tunnel_config()
        sec = secrets_data or self._ensure_secrets()
        entry = entry_override or cfg.get("entry", "local")
        if entry == "local":
            return
        auth = cfg.get("auth")
        if auth not in AUTH_MODES:
            raise AuthConfigError("公网或外部入口必须选择有效的身份验证方式")
        if auth == "url-token" and len(str(sec.get("url_token") or "")) < 12:
            raise AuthConfigError("公网模式下 url-token 密钥不能为空且长度至少 12 位")
        if auth == "bearer" and len(str(sec.get("bearer_token") or "")) < 12:
            raise AuthConfigError("公网模式下 Bearer Token 不能为空且长度至少 12 位")
        if auth == "basic":
            if not sec.get("basic_username") or not sec.get("basic_password_hash"):
                raise AuthConfigError("公网模式下 Basic 验证必须同时设置用户名与密码")
        if auth == "oauth" and not sec.get("oauth_password_hash"):
            raise AuthConfigError("公网模式下 OAuth 2.1 必须先设置授权登录密码")
        if entry == "named":
            if not cfg.get("tunnel_name"):
                raise AuthConfigError("固定隧道模式必须填写隧道名称")
            cred = cfg.get("credentials_file") or ""
            if not cred or not Path(cred).expanduser().is_file():
                raise AuthConfigError("固定隧道模式需要有效的凭据 JSON 文件")
        if entry == "external":
            ext_url = str(cfg.get("external_url") or "")
            parsed = urllib.parse.urlsplit(ext_url)
            if parsed.scheme not in {"http", "https"} or not parsed.netloc:
                raise AuthConfigError("外部网关模式需要填写合法的 http 或 https 访问地址")

    def auth_enforced(self) -> bool:
        cfg = self.tunnel_config()
        return cfg.get("entry", "local") != "local" or bool(cfg.get("local_require_auth"))

    def is_local_direct_passwordless(self, cfg: dict[str, Any] | None = None) -> bool:
        """判断当前配置下本机回环直连是否免密放行（external 网关运行期间除外）。"""
        actual = cfg or self.tunnel_config()
        if actual.get("local_require_auth"):
            return False
        entry = actual.get("entry", "local")
        if entry == "local":
            return True
        if entry == "external":
            return False
        return bool(actual.get("local_bypass_auth", True))

    def public_status(self, public_url: str | None = None, mcp_port: int = 28890) -> dict[str, Any]:
        cfg = self.tunnel_config()
        sec = self._ensure_secrets()
        auth = cfg.get("auth", "url-token")
        pub_entry = cfg.get("public_entry") if cfg.get("public_entry") in PUBLIC_ENTRY_MODES else (
            cfg.get("entry") if cfg.get("entry") in PUBLIC_ENTRY_MODES else "quick"
        )
        ready = True
        missing_reason = ""
        if cfg.get("entry", "local") != "local":
            try:
                self.validate_public_requirements(cfg, sec)
            except AuthConfigError as error:
                ready = False
                missing_reason = str(error)
        pub_ready = True
        pub_missing_reason = ""
        try:
            self.validate_public_requirements(cfg, sec, entry_override=pub_entry)
        except AuthConfigError as error:
            pub_ready = False
            pub_missing_reason = str(error)
        local_base = f"http://127.0.0.1:{mcp_port}"
        local_snippet = self.local_connection_snippet(local_base)
        return {
            "entry": cfg.get("entry", "local"),
            "public_entry": pub_entry,
            "auth": auth,
            "enabled": bool(cfg.get("enabled")),
            "local_always_on": True,
            "local_require_auth": bool(cfg.get("local_require_auth")),
            "local_bypass_auth": bool(cfg.get("local_bypass_auth", True)),
            "local_passwordless": self.is_local_direct_passwordless(cfg),
            "tunnel_name": cfg.get("tunnel_name", ""),
            "credentials_file": cfg.get("credentials_file", ""),
            "public_hostname": cfg.get("public_hostname", ""),
            "external_url": cfg.get("external_url", ""),
            "public_url": public_url or "",
            "local_url": f"{local_base}/mcp",
            "local_endpoint": local_snippet["endpoint"],
            "auth_ready": ready,
            "missing_reason": missing_reason,
            "public_auth_ready": pub_ready,
            "public_missing_reason": pub_missing_reason,
            "secrets_masked": {
                "url_token": mask_secret(sec.get("url_token")),
                "bearer_token": mask_secret(sec.get("bearer_token")),
                "basic_username": sec.get("basic_username", "geminimate"),
                "has_basic_password": bool(sec.get("basic_password_hash")),
                "has_oauth_password": bool(sec.get("oauth_password_hash")),
            },
        }

    def local_connection_snippet(self, local_base_url: str) -> dict[str, Any]:
        """生成左侧「本地服务」专用连接配置：满足免密条件时始终输出纯回环 /mcp。"""
        clean_base = local_base_url.rstrip("/")
        if self.is_local_direct_passwordless():
            endpoint = f"{clean_base}/mcp"
            snippet = {"mcpServers": {"geminimate": {"url": endpoint}}}
            return {
                "endpoint": endpoint,
                "auth": "none",
                "passwordless": True,
                "json": json.dumps(snippet, ensure_ascii=False, indent=2),
            }
        data = self.connection_snippet(clean_base, force_auth=True)
        data["passwordless"] = False
        return data

    def connection_snippet(self, base_url: str, *, force_auth: bool = False) -> dict[str, Any]:
        cfg = self.tunnel_config()
        sec = self._ensure_secrets()
        auth = cfg.get("auth", "url-token")
        clean_base = base_url.rstrip("/")
        enforced = True if force_auth else self.auth_enforced()
        if not enforced:
            endpoint = f"{clean_base}/mcp"
            snippet = {"mcpServers": {"geminimate": {"url": endpoint}}}
            return {"endpoint": endpoint, "auth": "none", "json": json.dumps(snippet, ensure_ascii=False, indent=2)}
        if auth == "url-token":
            endpoint = f"{clean_base}/mcp/{sec['url_token']}"
            snippet = {"mcpServers": {"geminimate": {"url": endpoint}}}
            return {"endpoint": endpoint, "auth": auth, "json": json.dumps(snippet, ensure_ascii=False, indent=2)}
        endpoint = f"{clean_base}/mcp"
        if auth == "bearer":
            snippet = {
                "mcpServers": {
                    "geminimate": {
                        "url": endpoint,
                        "headers": {"Authorization": f"Bearer {sec['bearer_token']}"},
                    }
                }
            }
            return {"endpoint": endpoint, "auth": auth, "json": json.dumps(snippet, ensure_ascii=False, indent=2)}
        if auth == "basic":
            note = f"{sec.get('basic_username', 'geminimate')}:<your-password>"
            snippet = {
                "mcpServers": {
                    "geminimate": {
                        "url": endpoint,
                        "headers": {"Authorization": f"Basic <base64({note})>"},
                    }
                }
            }
            return {"endpoint": endpoint, "auth": auth, "json": json.dumps(snippet, ensure_ascii=False, indent=2)}
        snippet = {"mcpServers": {"geminimate": {"url": endpoint, "auth": "oauth2"}}}
        return {"endpoint": endpoint, "auth": auth, "json": json.dumps(snippet, ensure_ascii=False, indent=2)}

    def internal_probe_request(
        self, base_url: str, *, local_direct: bool = False
    ) -> tuple[str, bytes | None, dict[str, str], set[int]]:
        clean_base = base_url.rstrip("/")
        ping_body = b'{"jsonrpc":"2.0","id":1,"method":"ping","params":{}}'
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "GeminiMate/1.0",
        }
        if local_direct and self.is_local_direct_passwordless():
            return f"{clean_base}/mcp", ping_body, headers, {200}
        if not self.auth_enforced():
            return f"{clean_base}/mcp", ping_body, headers, {200}
        auth = self.tunnel_config().get("auth", "url-token")
        sec = self._ensure_secrets()
        if auth == "url-token":
            return f"{clean_base}/mcp/{sec['url_token']}", ping_body, headers, {200}
        if auth == "bearer":
            return f"{clean_base}/mcp", ping_body, {**headers, "Authorization": f"Bearer {sec['bearer_token']}"}, {200}
        if auth == "oauth":
            return (
                f"{clean_base}/.well-known/oauth-protected-resource",
                None,
                {"Accept": "application/json", "User-Agent": "GeminiMate/1.0"},
                {200},
            )
        return f"{clean_base}/mcp", ping_body, headers, {200, 401}

    def is_local_direct_request(self, headers: dict[str, str] | Any, client_ip: str | None) -> bool:
        """判断请求是否为本机进程直连（非 cloudflared / 反代转发、非浏览器跨站）。

        四重条件须同时满足：TCP 对端是回环地址；Host 是回环地址；
        不带任何转发头（cloudflared 必带 Cf-Connecting-Ip / Cf-Ray / X-Forwarded-For）；
        Origin 为空或同为回环地址（防恶意网页借浏览器打本机）。
        """
        if not client_ip or client_ip not in LOOPBACK_HOSTS:
            return False

        def _get(name: str) -> str:
            try:
                return str(headers.get(name) or "").strip()
            except Exception:
                return ""

        for forwarded_header in FORWARDING_HEADERS:
            if _get(forwarded_header):
                return False
        if _host_of(_get("Host")) not in LOOPBACK_HOSTS:
            return False
        origin = _get("Origin")
        if origin:
            try:
                origin_host = (urllib.parse.urlsplit(origin).hostname or "").lower()
            except ValueError:
                return False
            if origin_host not in LOOPBACK_HOSTS:
                return False
        return True

    def local_bypass_active(self, headers: dict[str, str] | Any, client_ip: str | None) -> bool:
        """满足本机直连条件且未启用强制鉴权/外部反代时，放行本机免密请求（公网隧道照常验证）。"""
        if not self.is_local_direct_passwordless():
            return False
        return self.is_local_direct_request(headers, client_ip)

    def normalize_mcp_request(
        self, path: str, headers: dict[str, str] | Any, base_url: str, client_ip: str | None = None
    ) -> tuple[str, bool, int, str]:
        """校验 MCP HTTP 请求权限。返回 (重写路径, 是否通过, 状态码, 错误文案)。"""
        parsed_path = urllib.parse.urlsplit(path).path
        cfg = self.tunnel_config()
        auth = cfg.get("auth", "url-token")
        sec = self._ensure_secrets()

        if parsed_path.startswith("/mcp/"):
            candidate_token = parsed_path[len("/mcp/") :]
            if "/" in candidate_token or not candidate_token:
                return parsed_path, False, 403, "Invalid MCP path token"
            if auth == "url-token":
                expected = str(sec.get("url_token") or "")
                if expected and secrets.compare_digest(candidate_token, expected):
                    return "/mcp", True, 200, ""
                return "/mcp", False, 403, "Invalid URL token"
            return parsed_path, False, 404, "Not Found"

        if parsed_path != "/mcp":
            return parsed_path, False, 404, "Not Found"

        if not self.auth_enforced():
            return "/mcp", True, 200, ""

        if self.local_bypass_active(headers, client_ip):
            return "/mcp", True, 200, ""

        if auth == "url-token":
            return "/mcp", False, 403, "URL token required in /mcp/<token>"

        auth_header = (headers.get("Authorization") or "").strip()
        if auth == "bearer":
            if auth_header.startswith("Bearer "):
                token = auth_header[7:].strip()
                expected = str(sec.get("bearer_token") or "")
                if expected and secrets.compare_digest(token, expected):
                    return "/mcp", True, 200, ""
            return "/mcp", False, 401, "Bearer token required"

        if auth == "basic":
            if auth_header.startswith("Basic "):
                try:
                    decoded = base64.b64decode(auth_header[6:].strip(), validate=True).decode("utf-8")
                except Exception:
                    decoded = ""
                user, sep, password = decoded.partition(":")
                expected_user = str(sec.get("basic_username") or "")
                expected_hash = str(sec.get("basic_password_hash") or "")
                if sep and expected_user and secrets.compare_digest(user, expected_user) and verify_password_hash(password, expected_hash):
                    return "/mcp", True, 200, ""
            return "/mcp", False, 401, "Basic credentials required"

        if auth == "oauth":
            if auth_header.startswith("Bearer "):
                token = auth_header[7:].strip()
                if self.validate_access_token(token, base_url):
                    return "/mcp", True, 200, ""
            return "/mcp", False, 401, "OAuth Bearer token required"

        return "/mcp", False, 401, "Unauthorized"

    def www_authenticate_header(self, base_url: str) -> str:
        auth = self.tunnel_config().get("auth", "bearer")
        clean_base = base_url.rstrip("/")
        if auth == "basic":
            return 'Basic realm="GeminiMate", charset="UTF-8"'
        if auth == "oauth":
            return f'Bearer realm="GeminiMate", resource_metadata="{clean_base}/.well-known/oauth-protected-resource"'
        return 'Bearer realm="GeminiMate"'

    # ---------- OAuth 2.1 + PKCE + 动态客户端注册 ----------

    def register_client(self, metadata: dict[str, Any]) -> dict[str, Any]:
        redirects = validate_redirect_uris(metadata.get("redirect_uris"))
        grant_types = metadata.get("grant_types", ["authorization_code"])
        response_types = metadata.get("response_types", ["code"])
        if not isinstance(grant_types, list) or "authorization_code" not in grant_types:
            raise ValueError("grant_types 必须包含 authorization_code")
        if not isinstance(response_types, list) or "code" not in response_types:
            raise ValueError("response_types 必须包含 code")
        method = str(metadata.get("token_endpoint_auth_method") or "none")
        if method not in {"none", "client_secret_post", "client_secret_basic"}:
            raise ValueError("不支持的 token_endpoint_auth_method")
        with self._lock:
            secrets_data = self._ensure_secrets()
            stored_clients = secrets_data.setdefault("oauth_clients", {})
            if not isinstance(stored_clients, dict):
                stored_clients = {}
                secrets_data["oauth_clients"] = stored_clients
            while len(self._clients) >= MAX_REGISTERED_CLIENTS:
                oldest_id = min(self._clients.items(), key=lambda pair: pair[1].issued_at)[0]
                self._clients.pop(oldest_id, None)
                stored_clients.pop(oldest_id, None)
            client_id = secrets.token_urlsafe(24)
            client_secret = secrets.token_urlsafe(32) if method != "none" else None
            client_name = str(metadata.get("client_name") or "").strip()[:120] or None
            client = OAuthClient(
                client_id=client_id,
                redirect_uris=redirects,
                token_endpoint_auth_method=method,
                client_name=client_name,
                secret_digest=hashlib.sha256(client_secret.encode("utf-8")).hexdigest() if client_secret else None,
            )
            self._clients[client_id] = client
            stored_clients[client_id] = {
                "redirect_uris": list(client.redirect_uris),
                "token_endpoint_auth_method": client.token_endpoint_auth_method,
                "client_name": client.client_name,
                "secret_digest": client.secret_digest,
                "issued_at": client.issued_at,
            }
            self._save_secrets(secrets_data)
        response: dict[str, Any] = {
            "client_id": client.client_id,
            "client_id_issued_at": client.issued_at,
            "redirect_uris": list(client.redirect_uris),
            "grant_types": ["authorization_code"],
            "response_types": ["code"],
            "token_endpoint_auth_method": client.token_endpoint_auth_method,
        }
        if client.client_name:
            response["client_name"] = client.client_name
        if client_secret is not None:
            response["client_secret"] = client_secret
            response["client_secret_expires_at"] = 0
        return response

    def get_client(self, client_id: str) -> OAuthClient | None:
        with self._lock:
            return self._clients.get(client_id)

    def validate_authorize_params(self, params: dict[str, str], base_url: str) -> dict[str, str]:
        client_id = params.get("client_id", "")
        redirect_uri = params.get("redirect_uri", "")
        response_type = params.get("response_type", "")
        code_challenge = params.get("code_challenge", "")
        method = params.get("code_challenge_method", "")
        state = params.get("state", "")
        resource = params.get("resource", "")
        scope = params.get("scope", "mcp")
        client = self.get_client(client_id)
        if client is None or not client.accepts_redirect(redirect_uri):
            raise ValueError("无效的 client_id 或 redirect_uri")
        if response_type != "code":
            raise ValueError("仅支持 response_type=code")
        if method != "S256" or not valid_pkce_challenge(code_challenge):
            raise ValueError("必须提供有效的 PKCE S256 code_challenge")
        base_resource = base_url.rstrip("/")
        if resource and resource.rstrip("/") not in {base_resource, f"{base_resource}/mcp"}:
            raise ValueError("resource 与当前服务地址不匹配")
        return {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "code_challenge": code_challenge,
            "state": state,
            "scope": scope or "mcp",
        }

    def create_authorization_code(self, params: dict[str, str], password: str, base_url: str) -> str:
        sec = self._ensure_secrets()
        stored_hash = str(sec.get("oauth_password_hash") or "")
        if not verify_password_hash(password, stored_hash):
            raise PermissionError("授权口令不正确")
        validated = self.validate_authorize_params(params, base_url)
        code = secrets.token_urlsafe(32)
        now = time.time()
        with self._lock:
            expired = [key for key, item in self._pending_codes.items() if now - item["created_at"] > OAUTH_CODE_TTL_SECONDS]
            for key in expired:
                self._pending_codes.pop(key, None)
            if len(self._pending_codes) >= MAX_PENDING_CODES:
                oldest = min(self._pending_codes.items(), key=lambda pair: pair[1]["created_at"])[0]
                self._pending_codes.pop(oldest, None)
            self._pending_codes[code] = {
                **validated,
                "server_url": base_url.rstrip("/"),
                "created_at": now,
            }
        return code

    def exchange_token(self, form: dict[str, str], auth_header: str, base_url: str) -> dict[str, Any]:
        grant_type = form.get("grant_type", "")
        if grant_type != "authorization_code":
            raise ValueError("unsupported_grant_type")
        code = form.get("code", "")
        redirect_uri = form.get("redirect_uri", "")
        code_verifier = form.get("code_verifier", "")
        client_id = form.get("client_id", "")
        client_secret = form.get("client_secret", "")
        auth_method = "none"
        if auth_header.startswith("Basic "):
            try:
                decoded = base64.b64decode(auth_header[6:].strip(), validate=True).decode("utf-8")
            except Exception as error:
                raise PermissionError("invalid_client") from error
            basic_id, sep, basic_secret = decoded.partition(":")
            if not sep:
                raise PermissionError("invalid_client")
            client_id = urllib.parse.unquote(basic_id)
            client_secret = urllib.parse.unquote(basic_secret)
            auth_method = "client_secret_basic"
        elif client_secret:
            auth_method = "client_secret_post"

        client = self.get_client(client_id)
        if client is None or client.token_endpoint_auth_method != auth_method or not client.verifies_secret(client_secret):
            raise PermissionError("invalid_client")

        with self._lock:
            pending = self._pending_codes.pop(code, None)
        if not pending or time.time() - pending["created_at"] > OAUTH_CODE_TTL_SECONDS:
            raise ValueError("invalid_grant")
        if pending["client_id"] != client_id or pending["redirect_uri"] != redirect_uri:
            raise ValueError("invalid_grant")
        if not verify_pkce(code_verifier, pending["code_challenge"]):
            raise ValueError("invalid_grant")
        server_url = base_url.rstrip("/")
        if pending["server_url"] != server_url:
            raise ValueError("invalid_grant")
        resource = form.get("resource", "")
        if resource and resource.rstrip("/") not in {server_url, f"{server_url}/mcp"}:
            raise ValueError("invalid_target")
        token = self._sign_jwt(server_url, client_id)
        return {"access_token": token, "token_type": "Bearer", "expires_in": OAUTH_TOKEN_TTL_SECONDS, "scope": pending["scope"]}

    def _sign_jwt(self, server_url: str, client_id: str) -> str:
        sec = self._ensure_secrets()
        secret_bytes = str(sec["oauth_signing_secret"]).encode("utf-8")
        now = int(time.time())
        header = _b64url_encode(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode("utf-8"))
        claims = _b64url_encode(
            json.dumps(
                {
                    "iss": server_url,
                    "aud": server_url,
                    "sub": client_id,
                    "client_id": client_id,
                    "iat": now,
                    "exp": now + OAUTH_TOKEN_TTL_SECONDS,
                    "scope": "mcp",
                },
                separators=(",", ":"),
            ).encode("utf-8")
        )
        signing_input = f"{header}.{claims}".encode("ascii")
        signature = _b64url_encode(hmac.new(secret_bytes, signing_input, hashlib.sha256).digest())
        return f"{header}.{claims}.{signature}"

    def validate_access_token(self, token: str, base_url: str) -> bool:
        parts = token.split(".")
        if len(parts) != 3:
            return False
        header_b64, claims_b64, sig_b64 = parts
        sec = self._ensure_secrets()
        secret_bytes = str(sec["oauth_signing_secret"]).encode("utf-8")
        expected_sig = _b64url_encode(hmac.new(secret_bytes, f"{header_b64}.{claims_b64}".encode("ascii"), hashlib.sha256).digest())
        if not secrets.compare_digest(sig_b64, expected_sig):
            return False
        try:
            header = json.loads(_b64url_decode(header_b64))
            claims = json.loads(_b64url_decode(claims_b64))
        except Exception:
            return False
        if not isinstance(header, dict) or header.get("alg") != "HS256":
            return False
        if not isinstance(claims, dict):
            return False
        clean_base = base_url.rstrip("/")
        if claims.get("iss") != clean_base or claims.get("aud") != clean_base:
            return False
        if int(claims.get("exp", 0)) <= int(time.time()):
            return False
        client_id = claims.get("client_id")
        return isinstance(client_id, str) and self.get_client(client_id) is not None

    @staticmethod
    def render_oauth_login_page(params: dict[str, str], error_message: str = "") -> str:
        hidden_fields = "\n".join(
            f'<input type="hidden" name="{html.escape(key)}" value="{html.escape(value)}">'
            for key, value in params.items()
        )
        error_block = f'<p class="err">{html.escape(error_message)}</p>' if error_message else ""
        return (
            "<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width,initial-scale=1'>"
            "<title>GeminiMate 授权登录</title>"
            "<style>"
            "body{margin:0;background:#F5F5F7;color:#1D1D1F;font:-apple-system,BlinkMacSystemFont,'SF Pro Text','PingFang SC',sans-serif;display:flex;align-items:center;justify-content:center;min-height:100vh}"
            ".card{background:#FFFFFF;border:1px solid #E5E5EA;border-radius:14px;padding:28px;width:min(380px,90vw);box-shadow:0 8px 24px rgba(0,0,0,.06)}"
            "h1{margin:0 0 8px;font-size:19px}p{margin:0 0 16px;color:#6E6E73;font-size:13.5px}"
            "input[type=password]{width:100%;box-sizing:border-box;padding:10px 12px;border:1px solid #E5E5EA;border-radius:8px;font-size:14px;margin-bottom:14px}"
            "button{width:100%;border:0;border-radius:8px;padding:10px 14px;background:#007AFF;color:#fff;font-size:14px;font-weight:600;cursor:pointer}"
            ".err{color:#DC2626;background:#FEF2F2;border-radius:8px;padding:8px 10px;font-size:13px}"
            "</style></head><body><div class='card'>"
            "<h1>GeminiMate 授权连接</h1>"
            "<p>请输入你在本机 GeminiMate 设置的 OAuth 授权密码。</p>"
            f"{error_block}"
            "<form method='POST' action='/oauth/authorize'>"
            f"{hidden_fields}"
            "<input type='password' name='password' placeholder='输入授权密码' required autofocus>"
            "<button type='submit'>允许连接</button>"
            "</form></div></body></html>"
        )
