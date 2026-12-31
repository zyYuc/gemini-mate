"""本地控制台 HTTP + SSE 服务（仅绑定 127.0.0.1）。"""

from __future__ import annotations

import html
import json
import os
import platform
import queue
import shutil
import sys
import time
import urllib.parse
from contextlib import suppress
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any

from . import __version__
from .application import GeminiMateService
from .auth_gateway import AuthConfigError
from .log_retention import LogRetention, load_retention_config, normalize_retention_config
from .platform_compat import LocalThreadingHTTPServer, pick_path_dialog, sandbox_supported
from .runtime_log import log_error
from .storage import data_root, load_config, update_config
from .tunnel_manager import TunnelError
from .workspace import WorkspaceError


ALLOWED_CONSOLE_HOSTS = {"127.0.0.1", "localhost", "::1"}
MAX_CONSOLE_BODY = 1_048_576
GLASS_DIST_DIR = Path(__file__).resolve().parent.parent / "ui" / "glass_dist"
STATIC_MIME_TYPES = {
    ".js": "application/javascript; charset=utf-8",
    ".mjs": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".woff2": "font/woff2",
    ".json": "application/json; charset=utf-8",
}


def _parse_int(query: dict[str, list[str]], key: str, default: int) -> int:
    raw = (query.get(key) or [""])[0]
    try:
        return int(raw)
    except ValueError:
        return default


def _host_allowed(host_header: str | None) -> bool:
    raw = (host_header or "").strip().lower()
    if not raw:
        return False
    if raw.startswith("["):
        end = raw.find("]")
        if end <= 1:
            return False
        host = raw[1:end]
    else:
        host, _, _ = raw.partition(":")
    return host in ALLOWED_CONSOLE_HOSTS


def _local_browser_url_allowed(value: str | None, port: int) -> bool:
    if not value:
        return False
    try:
        parsed = urllib.parse.urlsplit(value)
        return (
            parsed.scheme == "http"
            and parsed.hostname in ALLOWED_CONSOLE_HOSTS
            and parsed.port == port
            and parsed.username is None
            and parsed.password is None
        )
    except ValueError:
        return False


def _log_dir() -> Path:
    return Path(os.environ.get("GEMINIMATE_LOG_DIR", str(data_root() / "logs"))).expanduser()


def _log_retention_payload(config: dict[str, Any] | None = None) -> dict[str, Any]:
    cfg = normalize_retention_config((config or load_config()).get("log_retention"))
    retention = LogRetention(
        _log_dir(),
        max_age_days=cfg["max_age_days"],
        max_files=cfg["max_files"],
        mode=cfg["mode"],
    )
    preview = retention.preview()
    return {
        **cfg,
        "preview": {
            "count": int(preview.get("count", 0)),
            "total_bytes": int(preview.get("total_bytes", 0)),
            "candidates": preview.get("candidates", [])[:20],
        },
    }


def _runtime_status(service: GeminiMateService) -> dict[str, Any]:
    runtime_dir = data_root() / "runtime"
    return {
        "platform": platform.system(),
        "python_path": sys.executable,
        "python_version": sys.version.split()[0],
        "venv_exists": (runtime_dir / "venv" / "bin" / "python3").is_file() or (runtime_dir / "venv" / "Scripts" / "python.exe").is_file(),
        "cloudflared_path": service.tunnel.find_cloudflared() or "",
        "cloudflared_available": service.tunnel.find_cloudflared() is not None,
        "data_root": str(data_root()),
        "sandbox_available": sandbox_supported(),
    }


def build_console_state(service: GeminiMateService) -> dict[str, Any]:
    config = load_config()
    guard_state = service.guard.state()
    workspace_state = service.workspace.as_dict()
    tunnel_state = service.tunnel.status()
    return {
        "ok": True,
        "version": __version__,
        "repo_url": "https://github.com/zyYuc/gemini-mate",
        "started_at": service.started_at,
        "pid": os.getpid(),
        "mcp_port": service.mcp_port,
        "console_port": service.console_port,
        "guard": guard_state,
        "permissions_preview": service.permissions_preview(),
        "workspace": workspace_state,
        "tasks": service.workflow.workspace_task_files(),
        "agent_rules": service.workflow.read_rules(),
        "tunnel": tunnel_state,
        "subagent": service.subagent.status(),
        "chat": service.chat.summary(),
        "tools": {
            "settings": config.get("tool_settings", {}),
            "workflow_enabled": bool(config.get("workflow_enabled", True)),
            "catalog_mode": service._catalog_mode(config),
            "pinned": service.extension_hub.pinned_ids() if service.extension_hub else [],
            "definitions": service.tool_definitions(),
        },
        "preferences": {
            "language": config.get("language", "zh-CN"),
            "theme": config.get("theme", "cupertino-light"),
            **(config.get("preferences") or {}),
            "log_retention": normalize_retention_config(config.get("log_retention")),
        },
        "log_retention": _log_retention_payload(config),
        "runtime": _runtime_status(service),
    }


def make_console_handler(service: GeminiMateService):
    class ConsoleHandler(BaseHTTPRequestHandler):
        server_version = "GeminiMateConsole/0.1"

        def log_message(self, _format, *_args) -> None:
            return

        def _send(self, code: int, body: Any, content_type: str = "application/json; charset=utf-8") -> None:
            if isinstance(body, (bytes, bytearray)):
                raw = bytes(body)
            elif isinstance(body, str):
                raw = body.encode("utf-8")
            else:
                raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.end_headers()
            self.wfile.write(raw)

        def _read_json(self) -> dict[str, Any]:
            try:
                size = int(self.headers.get("Content-Length", "0"))
            except ValueError as error:
                raise ValueError("无效的 Content-Length") from error
            if size <= 0:
                return {}
            if size > MAX_CONSOLE_BODY:
                raise ValueError("请求体过大")
            raw = self.rfile.read(size)
            parsed = json.loads(raw.decode("utf-8"))
            if not isinstance(parsed, dict):
                raise ValueError("请求体必须是 JSON 对象")
            return parsed

        def _stream_events(self) -> None:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
            subscriber = service.events.subscribe()
            try:
                hello = json.dumps({"type": "state", "state": build_console_state(service)}, ensure_ascii=False)
                self.wfile.write(f"event: state\ndata: {hello}\n\n".encode("utf-8"))
                self.wfile.flush()
                while True:
                    try:
                        event = subscriber.get(timeout=15.0)
                        name = str(event.get("type") or "message")
                        payload = json.dumps(event, ensure_ascii=False)
                        self.wfile.write(f"event: {name}\ndata: {payload}\n\n".encode("utf-8"))
                        self.wfile.flush()
                    except queue.Empty:
                        self.wfile.write(b": ping\n\n")
                        self.wfile.flush()
            except (OSError, BrokenPipeError):
                pass
            finally:
                service.events.unsubscribe(subscriber)

        def do_GET(self) -> None:
            if not _host_allowed(self.headers.get("Host")):
                self._send(403, {"error": "Forbidden Host"})
                return
            try:
                self._handle_get()
            except Exception as error:
                log_error("http_console", f"GET {self.path} 未捕获异常", error=error)
                self._send(500, {"error": str(error)})

        def _handle_get(self) -> None:
            parsed = urllib.parse.urlsplit(self.path)
            route = parsed.path
            query = urllib.parse.parse_qs(parsed.query)

            if route == "/":
                cfg = load_config()
                classic_override = (query.get("classic") or [""])[0] == "1"
                glass_index = GLASS_DIST_DIR / "index.html"
                if cfg.get("theme") == "liquid-glass" and not classic_override and glass_index.is_file():
                    self._send(200, glass_index.read_bytes(), "text/html; charset=utf-8")
                    return
                from ui.dashboard import render_dashboard

                html_doc = render_dashboard(language=cfg.get("language", "zh-CN"), theme=cfg.get("theme", "cupertino-light"))
                self._send(200, html_doc, "text/html; charset=utf-8")
                return
            if route.startswith("/assets/"):
                assets_root = (GLASS_DIST_DIR / "assets").resolve()
                rel = route[len("/assets/"):].lstrip("/")
                if not rel or ".." in rel:
                    self._send(404, {"error": "Not Found"})
                    return
                candidate = (assets_root / rel).resolve()
                if not candidate.is_file() or assets_root not in candidate.parents:
                    self._send(404, {"error": "Not Found"})
                    return
                ctype = STATIC_MIME_TYPES.get(candidate.suffix.lower(), "application/octet-stream")
                self._send(200, candidate.read_bytes(), ctype)
                return
            if route == "/api/mcps/oauth/callback":
                state = (query.get("state") or [""])[0]
                code = (query.get("code") or [""])[0]
                err = (query.get("error_description") or query.get("error") or [""])[0]
                try:
                    view = service.mcps.complete_oauth_callback(state, code, err)
                    msg = f"OAuth 登录成功，已启用 {html.escape(view.get('name', 'MCP'))}，可返回 GeminiMate。"
                    doc = (
                        "<!doctype html><html><head><meta charset='utf-8'><title>GeminiMate OAuth</title>"
                        "<style>body{font-family:-apple-system,sans-serif;background:#F7F5F0;color:#1F2328;display:flex;align-items:center;justify-content:center;min-height:100vh;margin:0}"
                        ".box{background:#fff;border:1px solid #E5E7EB;border-radius:16px;padding:24px 28px;max-width:440px;text-align:center;box-shadow:0 8px 28px rgba(0,0,0,.06)}"
                        ".ok{color:#16A34A;font-weight:700;font-size:17px;margin-bottom:8px}</style></head>"
                        f"<body><div class='box'><div class='ok'>● 已登录</div><p>{msg}</p>"
                        "<script>setTimeout(()=>window.close(),1200)</script></div></body></html>"
                    )
                    self._send(200, doc, "text/html; charset=utf-8")
                except Exception as exc:
                    err_html = html.escape(str(exc))
                    doc = (
                        "<!doctype html><html><head><meta charset='utf-8'><title>GeminiMate OAuth</title>"
                        "<style>body{font-family:-apple-system,sans-serif;background:#F7F5F0;color:#1F2328;display:flex;align-items:center;justify-content:center;min-height:100vh;margin:0}"
                        ".box{background:#fff;border:1px solid #FCA5A5;border-radius:16px;padding:24px 28px;max-width:460px;text-align:center}"
                        ".bad{color:#DC2626;font-weight:700;font-size:17px;margin-bottom:8px}</style></head>"
                        f"<body><div class='box'><div class='bad'>OAuth 登录失败</div><p>{err_html}</p></div></body></html>"
                    )
                    self._send(400, doc, "text/html; charset=utf-8")
                return
            if route == "/api/state":
                self._send(200, build_console_state(service))
                return
            if route == "/api/events":
                limit = max(1, min(1000, _parse_int(query, "limit", 200)))
                term = (query.get("q") or [""])[0]
                category = (query.get("category") or ["all"])[0]
                self._send(200, {"events": service.ledger.events(limit=limit, query=term, category=category)})
                return
            if route == "/api/events/stream":
                self._stream_events()
                return
            if route == "/api/chat":
                room = (query.get("room") or ["general"])[0]
                limit = max(1, min(300, _parse_int(query, "limit", 120)))
                pinned = "tool:agent_chat" in (service.extension_hub.pinned_ids() if service.extension_hub else [])
                try:
                    snap = service.chat.console_snapshot(room=room, limit=limit)
                    snap["pinned"] = pinned
                    self._send(200, snap)
                except ValueError as error:
                    self._send(400, {"error": str(error)})
                return
            if route == "/api/logs":
                name = (query.get("name") or [""])[0]
                try:
                    text = service.tools.read_full_log(name)
                    self._send(200, text, "text/plain; charset=utf-8")
                except FileNotFoundError as error:
                    self._send(404, {"error": str(error)})
                return
            if route == "/api/snapshots":
                limit = max(1, min(500, _parse_int(query, "limit", 200)))
                workspace = (query.get("workspace") or [""])[0] or None
                self._send(200, {"snapshots": service.time_machine.list(limit=limit, workspace=workspace)})
                return
            if route == "/api/snapshots/diff":
                snap_id = (query.get("id") or [""])[0]
                try:
                    self._send(200, service.time_machine.diff(snap_id))
                except (ValueError, WorkspaceError) as error:
                    self._send(404, {"error": str(error)})
                return
            if route in {"/api/ledger", "/api/report"}:
                period = (query.get("period") or ["7d"])[0]
                if period not in {"7d", "30d", "all"}:
                    period = "7d"
                if route == "/api/report":
                    self._send(200, {"markdown": service.ledger.export_markdown(period)})
                else:
                    self._send(200, service.ledger.aggregate(period))
                return
            if route == "/api/workspaces":
                self._send(200, {**service.workspace.as_dict(), "tasks": service.workflow.workspace_task_files()})
                return
            if route == "/api/agent-rules":
                self._send(200, service.workflow.read_rules())
                return
            if route == "/api/tunnel":
                self._send(200, service.tunnel.status())
                return
            if route == "/api/tools":
                cfg = load_config()
                self._send(200, {
                    "settings": cfg.get("tool_settings", {}),
                    "workflow_enabled": bool(cfg.get("workflow_enabled", True)),
                    "catalog_mode": service._catalog_mode(cfg),
                    "pinned": service.extension_hub.pinned_ids() if service.extension_hub else [],
                    "definitions": service.tool_definitions(),
                })
                return
            if route == "/api/extensions":
                service.mcps.sync_discovered(service.workspace.root)
                hub_items = service.extension_hub.list_items() if service.extension_hub else []
                pinned = set(service.extension_hub.pinned_ids()) if service.extension_hub else set()
                builtins = [{**item, "pinned": item["id"] in pinned} for item in service.builtins.all_specs()]
                self._send(200, {
                    "hub": [{**item, "pinned": item["id"] in pinned} for item in hub_items],
                    "builtins": builtins,
                    "skills": service.skills.list_skills(service.workspace.root),
                    "mcps": service.mcps.list_servers(),
                    "remote_hosts": service.remote.list_hosts(),
                    "subagent": service.subagent.status(),
                })
                return
            if route == "/api/preferences":
                cfg = load_config()
                lr_payload = _log_retention_payload(cfg)
                self._send(200, {
                    "ok": True,
                    "preferences": {
                        "language": cfg.get("language", "zh-CN"),
                        "theme": cfg.get("theme", "cupertino-light"),
                        **(cfg.get("preferences") or {}),
                        "log_retention": normalize_retention_config(cfg.get("log_retention")),
                    },
                    "log_retention": lr_payload,
                    "runtime": _runtime_status(service),
                })
                return
            if route == "/api/diagnostics":
                state = build_console_state(service)
                state["tunnel"].pop("secrets_masked", None)
                self._send(200, {
                    "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "state": state,
                    "ledger_7d": service.ledger.aggregate("7d"),
                    "recent_events": service.ledger.events(limit=50),
                })
                return
            self._send(404, {"error": "Not Found"})

        def do_POST(self) -> None:
            if not _host_allowed(self.headers.get("Host")):
                self._send(403, {"error": "Forbidden Host"})
                return
            fetch_site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
            if fetch_site and fetch_site not in {"same-origin", "same-site", "none"}:
                self._send(403, {"error": "Forbidden Cross-Site Request"})
                return
            origin = self.headers.get("Origin")
            referer = self.headers.get("Referer")
            if origin and not _local_browser_url_allowed(origin, self.server.server_port):
                self._send(403, {"error": "Forbidden Origin"})
                return
            if not origin and referer and not _local_browser_url_allowed(referer, self.server.server_port):
                self._send(403, {"error": "Forbidden Referer"})
                return
            content_type = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
            if content_type != "application/json":
                self._send(415, {"error": "Content-Type 必须是 application/json"})
                return
            parsed = urllib.parse.urlsplit(self.path)
            route = parsed.path
            try:
                body = self._read_json()
            except (ValueError, json.JSONDecodeError) as error:
                self._send(400, {"error": str(error)})
                return

            try:
                if route.startswith("/api/approvals/"):
                    approval_id = route[len("/api/approvals/") :]
                    ok = service.guard.resolve_approval(
                        approval_id,
                        str(body.get("decision") or ""),
                        str(body.get("reason") or ""),
                    )
                    self._send(200 if ok else 404, {"ok": ok})
                    return

                if route == "/api/control/mode":
                    state = service.guard.set_control(
                        mode=body.get("mode"),
                        read_only=body.get("read_only"),
                        halt=body.get("halt"),
                        sandbox_enabled=body.get("sandbox_enabled"),
                        allow_network=body.get("allow_network"),
                        restrict_workspace=body.get("restrict_workspace"),
                        hide_secrets=body.get("hide_secrets"),
                    )
                    self._send(200, {"ok": True, "guard": state, "permissions_preview": service.permissions_preview()})
                    return

                if route == "/api/control/steer":
                    state = service.guard.push_steer(str(body.get("message") or ""), halt=bool(body.get("halt")))
                    self._send(200, {"ok": True, "guard": state})
                    return

                if route == "/api/chat":
                    action = str(body.get("action") or "send").strip().lower()
                    pinned = "tool:agent_chat" in (service.extension_hub.pinned_ids() if service.extension_hub else [])
                    if action == "send":
                        snap = service.chat.post_user_message(
                            room=str(body.get("room") or "general"),
                            text=str(body.get("message") or ""),
                            sender=str(body.get("sender") or ""),
                            reply_to=body.get("reply_to"),
                        )
                        snap["pinned"] = pinned
                        self._send(200, snap)
                        return
                    if action == "create_room":
                        snap = service.chat.create_room(str(body.get("room") or ""))
                        snap["pinned"] = pinned
                        self._send(200, snap)
                        return
                    if action == "clear":
                        target_room = str(body.get("room") or "general")
                        service.chat.clear_room(target_room, bypass_guard=True)
                        snap = service.chat.console_snapshot(room=target_room)
                        snap["pinned"] = pinned
                        self._send(200, snap)
                        return
                    if action == "delete_room":
                        target_room = str(body.get("room") or "")
                        service.chat.delete_room(target_room, bypass_guard=True)
                        snap = service.chat.console_snapshot(room="general")
                        snap["deleted_room"] = target_room
                        snap["pinned"] = pinned
                        self._send(200, snap)
                        return
                    if action == "board_update":
                        target_room = str(body.get("room") or "general")
                        snap = service.chat.console_update_board(target_room, body)
                        snap["pinned"] = pinned
                        self._send(200, snap)
                        return
                    if action == "board_clear":
                        target_room = str(body.get("room") or "general")
                        snap = service.chat.console_update_board(target_room, {"board_op": "clear"})
                        snap["pinned"] = pinned
                        self._send(200, snap)
                        return
                    raise ValueError("不支持的群聊操作")

                if route == "/api/snapshots":
                    entry = service.time_machine.create_checkpoint(
                        label=str(body.get("label") or ""),
                        path=body.get("path"),
                    )
                    self._send(200, {"ok": True, "snapshot": entry})
                    return

                if route == "/api/snapshots/restore":
                    result = service.time_machine.restore(str(body.get("id") or ""), fork=bool(body.get("fork")))
                    service.ledger.record({
                        "tool": "restore",
                        "target": str(result.get("restored")),
                        "workspace": str(service.workspace.root) if service.workspace.root else None,
                        "rolled_back": True,
                    })
                    self._send(200, {"ok": True, **result})
                    return

                if route == "/api/workspaces":
                    action = str(body.get("action") or "set_main")
                    if action == "set_main":
                        service.workspace.set_main(str(body.get("path") or ""))
                    elif action == "add_mount":
                        service.workspace.add_mount(
                            str(body.get("alias") or ""),
                            str(body.get("path") or ""),
                            read_only=bool(body.get("read_only", True)),
                        )
                    elif action == "update_mount":
                        service.workspace.update_mount(str(body.get("alias") or ""), bool(body.get("read_only", True)))
                    elif action == "remove_mount":
                        service.workspace.remove_mount(str(body.get("alias") or ""))
                    else:
                        raise ValueError("不支持的工作区操作")
                    self._send(200, {"ok": True, "workspace": service.workspace.as_dict(), "tasks": service.workflow.workspace_task_files()})
                    return

                if route == "/api/agent-rules":
                    if "auto_inject_rules" in body and "content" not in body:
                        update_config(lambda cfg: cfg.update(auto_inject_rules=bool(body["auto_inject_rules"])))
                        self._send(200, {"ok": True, **service.workflow.read_rules()})
                        return
                    rules = service.workflow.save_rules(
                        str(body.get("filename") or "AGENTS.md"),
                        str(body.get("content") or ""),
                        auto_inject_rules=body.get("auto_inject_rules"),
                    )
                    self._send(200, {"ok": True, **rules})
                    return

                if route == "/api/tunnel":
                    action = str(body.get("action") or "update")
                    prev_cfg = service.auth.tunnel_config()
                    prev_entry = prev_cfg.get("entry", "local")
                    prev_pub = prev_cfg.get("public_entry", "quick")
                    req_body = dict(body)
                    if action == "start":
                        chosen_entry = str(req_body.get("entry") or "").strip()
                        if not chosen_entry or chosen_entry == "local":
                            target_pub = str(req_body.get("public_entry") or prev_pub or "quick").strip()
                            req_body["entry"] = target_pub
                            req_body["public_entry"] = target_pub
                        service.auth.update_config(req_body)
                        status = service.tunnel.start()
                    elif action == "stop":
                        stop_patch: dict[str, Any] = {"enabled": False}
                        if req_body.get("reset_to_local", True):
                            stop_patch["entry"] = "local"
                        service.auth.update_config(stop_patch)
                        status = service.tunnel.stop()
                    elif action == "ping":
                        service.tunnel.probe_latency()
                        status = service.tunnel.status()
                    elif action == "update":
                        service.auth.update_config(req_body)
                        cur_cfg = service.auth.tunnel_config()
                        new_entry = cur_cfg.get("entry", "local")
                        new_pub = cur_cfg.get("public_entry", "quick")
                        if "entry" in req_body and new_entry != prev_entry:
                            service.auth.update_config({"enabled": False})
                            status = service.tunnel.stop()
                        elif "public_entry" in req_body and "entry" not in req_body and new_pub != prev_pub:
                            service.auth.update_config({"enabled": False, "entry": "local"})
                            status = service.tunnel.stop()
                        else:
                            status = service.tunnel.status()
                    else:
                        status = service.tunnel.status()
                    self._send(200, {"ok": True, "tunnel": status})
                    return

                if route == "/api/tunnel/snippet":
                    status = service.tunnel.status()
                    target = str(body.get("target") or "").strip().lower()
                    if target == "local":
                        local_base = f"http://127.0.0.1:{service.mcp_port}"
                        self._send(200, {"ok": True, **service.auth.local_connection_snippet(local_base)})
                        return
                    if target == "public":
                        pub_base = str(status.get("public_url") or "").strip()
                        if not pub_base:
                            raise AuthConfigError("请先启动公网隧道或填写公网地址，再复制公网配置")
                        self._send(200, {"ok": True, **service.auth.connection_snippet(pub_base, force_auth=True)})
                        return
                    base_url = status.get("public_url") or f"http://127.0.0.1:{service.mcp_port}"
                    self._send(200, {"ok": True, **service.auth.connection_snippet(base_url)})
                    return

                if route == "/api/tools":
                    def update_tools(cfg: dict[str, Any]) -> dict[str, Any]:
                        settings = dict(cfg.get("tool_settings", {}))
                        enabled = dict(settings.get("enabled", {}))
                        if isinstance(body.get("enabled"), dict):
                            for key in ("write", "edit", "bash"):
                                if key in body["enabled"]:
                                    enabled[key] = bool(body["enabled"][key])
                        enabled["read"] = True
                        settings["enabled"] = enabled
                        if "log_fold_lines" in body:
                            settings["log_fold_lines"] = max(20, min(2000, int(body["log_fold_lines"])))
                        if "command_timeout" in body:
                            settings["command_timeout"] = max(5, min(600, int(body["command_timeout"])))
                        cfg["tool_settings"] = settings
                        if "workflow_enabled" in body:
                            cfg["workflow_enabled"] = bool(body["workflow_enabled"])
                        if "catalog_mode" in body:
                            mode_val = str(body["catalog_mode"] or "").strip().lower()
                            if mode_val not in {"compact", "on_demand"}:
                                raise ValueError("catalog_mode 仅支持 compact 或 on_demand")
                            ext_cfg = dict(cfg.get("extensions") or {})
                            ext_cfg["catalog_mode"] = mode_val
                            cfg["extensions"] = ext_cfg
                        return cfg

                    cfg = update_config(update_tools)
                    settings = cfg.get("tool_settings", {})
                    if "pin" in body and service.extension_hub is not None:
                        service.extension_hub.set_pinned(str(body["pin"]), bool(body.get("pinned", True)))
                    disabled_builtins = service.builtins.disabled_ids()
                    if "builtin_id" in body:
                        disabled_builtins = set(
                            service.builtins.set_enabled(str(body["builtin_id"]), bool(body.get("enabled", True)))
                        )
                    service.events.publish({"type": "tools_changed"})
                    self._send(200, {
                        "ok": True,
                        "settings": settings,
                        "workflow_enabled": cfg["workflow_enabled"],
                        "catalog_mode": service._catalog_mode(cfg),
                        "pinned": service.extension_hub.pinned_ids() if service.extension_hub else [],
                        "disabled_builtins": sorted(disabled_builtins),
                    })
                    return

                if route == "/api/skills":
                    action = str(body.get("action") or "list")
                    if action == "toggle":
                        result = service.skills.set_enabled(str(body.get("name") or ""), bool(body.get("enabled", True)))
                    elif action == "batch_toggle":
                        names = body.get("names") if isinstance(body.get("names"), list) else []
                        result = service.skills.batch_set_enabled([str(n) for n in names], bool(body.get("enabled", True)))
                    elif action == "read":
                        result = service.skills.read_skill(service.workspace.root, str(body.get("name") or ""), include_disabled=True)
                    elif action == "save":
                        result = service.skills.save_skill(
                            str(body.get("name") or ""),
                            str(body.get("description") or ""),
                            str(body.get("content") or ""),
                            title=body.get("title"),
                        )
                    elif action == "import_folder":
                        result = {"imported": service.skills.import_from_folder(str(body.get("path") or ""))}
                    elif action == "import_github":
                        result = {"imported": service.skills.import_from_github(str(body.get("url") or ""), str(body.get("subpath") or ""))}
                    elif action == "delete":
                        result = {"deleted": service.skills.delete_skill(str(body.get("name") or ""))}
                    else:
                        raise ValueError("不支持的 Skill 操作")
                    if action in {"toggle", "batch_toggle", "save", "import_folder", "import_github", "delete"}:
                        service.events.publish({"type": "tools_changed"})
                    self._send(200, {"ok": True, "result": result, "skills": service.skills.list_skills(service.workspace.root)})
                    return

                if route == "/api/mcps":
                    action = str(body.get("action") or "upsert")
                    if action == "upsert":
                        item = service.mcps.upsert_server(body.get("server") or body, auto_refresh=bool(body.get("auto_refresh", False)))
                    elif action == "import_json":
                        item = service.mcps.import_json(str(body.get("json_text") or ""), auto_refresh=bool(body.get("auto_refresh", False)))
                    elif action == "rescan":
                        item = {"added": service.mcps.sync_discovered(service.workspace.root)}
                    elif action == "get_edit":
                        item = service.mcps.get_editable(str(body.get("name") or ""))
                    elif action == "oauth_start":
                        port = self.server.server_address[1]
                        callback_url = f"http://127.0.0.1:{port}/api/mcps/oauth/callback"
                        item = service.mcps.start_oauth_login(
                            str(body.get("name") or ""),
                            callback_url,
                            server_draft=body.get("server") if isinstance(body.get("server"), dict) else None,
                        )
                    elif action == "oauth_logout":
                        item = service.mcps.logout_oauth(str(body.get("name") or ""))
                    elif action == "toggle":
                        item = service.mcps.toggle_server(str(body.get("name") or ""), bool(body.get("enabled", True)), auto_refresh=bool(body.get("auto_refresh", True)))
                    elif action == "refresh":
                        item = service.mcps.refresh_server(str(body.get("name") or ""))
                    elif action == "delete":
                        item = {"deleted": service.mcps.delete_server(str(body.get("name") or ""))}
                    else:
                        raise ValueError("不支持的 MCP 操作")
                    if action in {"upsert", "import_json", "rescan", "toggle", "refresh", "delete", "oauth_logout"}:
                        service.events.publish({"type": "tools_changed"})
                    self._send(200, {"ok": True, "item": item, "mcps": service.mcps.list_servers()})
                    return

                if route == "/api/remote":
                    action = str(body.get("action") or "upsert")
                    if action == "upsert":
                        item = service.remote.upsert_host(body.get("host") or body)
                        if body.get("connect_now") and item.get("enabled", True):
                            probe = service.remote.test_host(item["alias"])
                            item = {**(service.remote.get_host(item["alias"]) or item), "probe": probe}
                    elif action == "get_edit":
                        item = service.remote.get_editable(str(body.get("alias") or ""))
                    elif action == "ssh_config_list":
                        item = {"candidates": service.remote.list_ssh_config_hosts()}
                    elif action == "toggle":
                        item = service.remote.toggle_host(str(body.get("alias") or ""), bool(body.get("enabled", True)))
                    elif action == "test":
                        item = service.remote.test_host(str(body.get("alias") or ""))
                    elif action == "test_all":
                        item = {"hosts": service.remote.test_all_hosts()}
                    elif action == "delete":
                        item = {"deleted": service.remote.delete_host(str(body.get("alias") or ""))}
                    else:
                        raise ValueError("不支持的 Remote 操作")
                    if action in {"upsert", "toggle", "delete"}:
                        service.events.publish({"type": "tools_changed"})
                    self._send(200, {"ok": True, "item": item, "remote_hosts": service.remote.list_hosts()})
                    return

                if route == "/api/subagent":
                    action = str(body.get("action") or "update").strip().lower()
                    if action == "status":
                        self._send(200, {"ok": True, "subagent": service.subagent.status()})
                        return
                    if action == "list":
                        self._send(200, {"ok": True, **service.subagent.list_jobs()})
                        return
                    if action == "cancel":
                        result = service.subagent.cancel_job(str(body.get("job_id") or ""))
                        self._send(200, {"ok": True, "result": result, "subagent": service.subagent.status()})
                        return
                    if action == "update":
                        updated = service.subagent.update_settings(body)
                        service.events.publish({"type": "tools_changed"})
                        self._send(200, {"ok": True, "subagent": updated})
                        return
                    raise ValueError("不支持的子代理操作")

                if route == "/api/preferences":
                    def update_preferences(cfg: dict[str, Any]) -> dict[str, Any]:
                        if body.get("language") in {"zh-CN", "en-US"}:
                            cfg["language"] = body["language"]
                        if body.get("theme") in {"cupertino-light", "warm-paper", "nordic-mist", "native-dark", "liquid-glass"}:
                            cfg["theme"] = body["theme"]
                        prefs = dict(cfg.get("preferences") or {})
                        for key in ("auto_start_core", "close_to_tray", "magnetic_dock"):
                            if key in body:
                                prefs[key] = bool(body[key])
                        cfg["preferences"] = prefs
                        if "log_retention" in body:
                            incoming = body.get("log_retention")
                            if not isinstance(incoming, dict):
                                raise ValueError("log_retention 必须是 JSON 对象")
                            merged_lr = {**normalize_retention_config(cfg.get("log_retention")), **incoming}
                            cfg["log_retention"] = normalize_retention_config(merged_lr, strict_mode=True)
                        return cfg

                    cfg = update_config(update_preferences)
                    service.tools.reload_log_retention()
                    prefs = cfg["preferences"]
                    lr_payload = _log_retention_payload(cfg)
                    self._send(200, {
                        "ok": True,
                        "preferences": {
                            "language": cfg["language"],
                            "theme": cfg["theme"],
                            **prefs,
                            "log_retention": normalize_retention_config(cfg.get("log_retention")),
                        },
                        "log_retention": lr_payload,
                        "runtime": _runtime_status(service),
                    })
                    return

                if route == "/api/logs/retention":
                    action = str(body.get("action") or "preview").strip().lower()
                    if action not in {"preview", "run"}:
                        raise ValueError("不支持的日志清理操作，仅支持 preview 或 run")
                    base_cfg = load_retention_config()
                    merged_cfg = dict(base_cfg)
                    for field in ("mode", "max_age_days", "max_files"):
                        if field in body and body[field] is not None:
                            merged_cfg[field] = body[field]
                    effective = normalize_retention_config(merged_cfg, strict_mode=True)
                    retention = LogRetention(
                        _log_dir(),
                        max_age_days=effective["max_age_days"],
                        max_files=effective["max_files"],
                        mode=effective["mode"],
                    )
                    result = retention.preview() if action == "preview" else retention.run()
                    self._send(200, {
                        "ok": True,
                        "action": action,
                        "result": result,
                        "log_retention": _log_retention_payload(),
                    })
                    return

                if route == "/api/pick-folder":
                    mode = str(body.get("mode") or "folder")
                    cancelled, picked = pick_path_dialog(mode)
                    self._send(200, {"cancelled": cancelled, "path": picked})
                    return

                self._send(404, {"error": "Not Found"})
            except (AuthConfigError, TunnelError, WorkspaceError, PermissionError, ValueError) as error:
                self._send(400, {"error": str(error)})
            except Exception as error:
                log_error("http_console", f"POST {route} 未捕获异常", error=error)
                self._send(500, {"error": str(error)})

    return ConsoleHandler


def create_console_server(service: GeminiMateService, host: str = "127.0.0.1", port: int = 8890, mcp_port: int | None = None) -> LocalThreadingHTTPServer:
    if mcp_port is not None:
        service.mcp_port = mcp_port
        service.tunnel.set_mcp_port(mcp_port)
    server = LocalThreadingHTTPServer((host, port), make_console_handler(service))
    server.daemon_threads = True
    service.console_port = server.server_address[1]
    service.mcps.set_reserved_ports({8890, 28890, service.mcp_port, service.console_port})
    return server
