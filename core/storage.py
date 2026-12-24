"""本地配置与安全落盘工具。"""

from __future__ import annotations

import json
import os
import tempfile
import threading
from pathlib import Path
from typing import Any, Callable

from .platform_compat import safe_chmod


_CONFIG_LOCK = threading.RLock()


def data_root() -> Path:
    configured = os.environ.get("GEMINIMATE_HOME")
    root = Path(configured).expanduser() if configured else Path.home() / ".gemini-mate"
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        root.chmod(0o700)
    except OSError:
        pass
    return root.resolve()


def load_json(path: Path, default: Any) -> Any:
    try:
        with path.open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, json.JSONDecodeError):
        return default


def save_json(path: Path, value: Any, mode: int = 0o600) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(value, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        safe_chmod(temporary, mode)
        os.replace(temporary, path)
        safe_chmod(path, mode)
    finally:
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass


def load_config() -> dict[str, Any]:
    with _CONFIG_LOCK:
        path = data_root() / "config.json"
        config = load_json(path, {})
        if not isinstance(config, dict):
            config = {}
        defaults = {
            "approval_mode": "auto",
            "read_only": False,
            "halted": False,
            "workflow_enabled": True,
            "auto_inject_rules": True,
            "language": "zh-CN",
            "theme": "cupertino-light",
            "security_rules": {
                "sandbox_enabled": True,
                "allow_network": False,
                "restrict_workspace": True,
                "hide_secrets": True,
            },
            "tool_settings": {
                "enabled": {"read": True, "write": True, "edit": True, "bash": True},
                "log_fold_lines": 120,
                "command_timeout": 60,
            },
            "tunnel": {
                "entry": "local",
                "public_entry": "quick",
                "auth": "url-token",
                "enabled": False,
                "local_bypass_auth": True,
                "local_require_auth": False,
            },
            "extensions": {"pinned": [], "disabled_builtins": [], "mcp_servers": [], "catalog_mode": "compact"},
            "subagent": {
                "enabled": False,
                "backend": "pi",
                "allow_write": False,
                "model": "",
                "thinking": "",
                "timeout": 180,
                "max_concurrent": 2,
            },
            "remote_hosts": [],
            "preferences": {
                "auto_start_core": True,
                "close_to_tray": True,
                "magnetic_dock": True,
            },
        }
        for key, value in defaults.items():
            if isinstance(value, dict):
                current = config.get(key)
                if not isinstance(current, dict):
                    config[key] = dict(value)
                else:
                    for sub_key, sub_value in value.items():
                        current.setdefault(sub_key, sub_value)
            else:
                config.setdefault(key, value)
        tunnel_cfg = config.get("tunnel")
        if isinstance(tunnel_cfg, dict) and not tunnel_cfg.get("dual_channel_migrated"):
            if not tunnel_cfg.get("local_require_auth"):
                tunnel_cfg["local_bypass_auth"] = True
            if not tunnel_cfg.get("public_entry"):
                cur_entry = tunnel_cfg.get("entry")
                tunnel_cfg["public_entry"] = cur_entry if cur_entry in ("quick", "named", "external") else "quick"
            tunnel_cfg["dual_channel_migrated"] = True
        return config


def save_config(config: dict[str, Any]) -> None:
    with _CONFIG_LOCK:
        save_json(data_root() / "config.json", config)


def update_config(update: Callable[[dict[str, Any]], Any]) -> Any:
    """在同一把锁内读取、修改并保存配置，避免并发更新互相覆盖。"""
    with _CONFIG_LOCK:
        config = load_config()
        result = update(config)
        save_config(config)
        return result
