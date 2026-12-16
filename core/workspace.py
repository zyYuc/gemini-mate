"""工作区档案、路径边界与敏感文件过滤。"""

from __future__ import annotations

import fnmatch
import os
import re
import threading
from pathlib import Path
from typing import Any

from .platform_compat import IS_WINDOWS
from .storage import data_root, load_config, load_json, save_json


SENSITIVE_NAMES = {".env", ".ssh", ".netrc", ".npmrc", "secrets.json", "id_rsa", "id_ed25519", "id_ecdsa"}
SENSITIVE_SUFFIXES = (".key", ".pem", ".pass", ".p12", ".pfx")


class WorkspaceError(ValueError):
    """工作区路径不符合安全边界。"""


class WorkspaceManager:
    def __init__(self, path: str | Path | None = None):
        self._lock = threading.RLock()
        self.profile_path = data_root() / "workspaces.json"
        self._profile_sig: tuple[int, int] | None = None
        self.profile = self._read_profile_from_disk()
        if path is not None:
            self.set_main(path)
        elif os.environ.get("GEMINIMATE_WORKSPACE") and not self.profile.get("root"):
            self.set_main(Path(os.environ["GEMINIMATE_WORKSPACE"]))

    def _stat_signature(self) -> tuple[int, int] | None:
        try:
            st = self.profile_path.stat()
            return (int(st.st_mtime_ns), int(st.st_size))
        except OSError:
            return None

    def _read_profile_from_disk(self) -> dict[str, Any]:
        loaded = load_json(self.profile_path, {"root": None, "recent": [], "mounts": []})
        if not isinstance(loaded, dict):
            loaded = {"root": None, "recent": [], "mounts": []}
        loaded.setdefault("mounts", [])
        loaded.setdefault("recent", [])
        self._profile_sig = self._stat_signature()
        return loaded

    def _reload_if_changed(self) -> None:
        with self._lock:
            sig = self._stat_signature()
            if sig != self._profile_sig:
                self.profile = self._read_profile_from_disk()

    def _save(self) -> None:
        with self._lock:
            save_json(self.profile_path, self.profile)
            self._profile_sig = self._stat_signature()

    @property
    def root(self) -> Path | None:
        self._reload_if_changed()
        value = self.profile.get("root")
        if not value:
            return None
        try:
            return Path(value).resolve(strict=True)
        except OSError:
            return Path(value).resolve(strict=False)

    def set_main(self, path: str | Path) -> Path:
        raw = os.fspath(path).strip()
        if not raw:
            raise WorkspaceError("请先选择或输入有效的项目文件夹路径")
        try:
            resolved = Path(raw).expanduser().resolve(strict=True)
        except OSError as error:
            raise WorkspaceError(f"找不到该文件夹：{raw}") from error
        if not resolved.is_dir():
            raise WorkspaceError("主工作区必须是已存在的文件夹")
        resolved_text = str(resolved)
        with self._lock:
            self._reload_if_changed()
            self.profile["root"] = resolved_text
            recent = [item for item in self.profile.get("recent", []) if isinstance(item, str) and item != resolved_text]
            recent.insert(0, resolved_text)
            self.profile["recent"] = recent[:12]
            self._save()
        return resolved

    def list_mounts(self) -> list[dict[str, Any]]:
        self._reload_if_changed()
        return list(self.profile.get("mounts", []))

    def writable_mount_roots(self) -> list[Path]:
        self._reload_if_changed()
        roots: list[Path] = []
        for mount in self.profile.get("mounts", []):
            if not mount.get("read_only", True):
                try:
                    roots.append(Path(mount["path"]).resolve(strict=True))
                except OSError:
                    continue
        return roots

    def readonly_mount_roots(self) -> list[Path]:
        self._reload_if_changed()
        roots: list[Path] = []
        for mount in self.profile.get("mounts", []):
            if mount.get("read_only", True):
                try:
                    roots.append(Path(mount["path"]).resolve(strict=True))
                except OSError:
                    continue
        return roots

    def add_mount(self, alias: str, path: str | Path, read_only: bool = True) -> dict[str, Any]:
        self._reload_if_changed()
        raw_path = os.fspath(path).strip()
        if not raw_path:
            raise WorkspaceError("请先选择或输入有效的挂载文件夹路径")
        try:
            resolved = Path(raw_path).expanduser().resolve(strict=True)
        except OSError as error:
            raise WorkspaceError(f"找不到挂载文件夹：{raw_path}") from error
        if not resolved.is_dir():
            raise WorkspaceError("挂载目标必须是已存在的文件夹")
        cleaned_alias = alias.strip().lstrip("@")
        if not cleaned_alias:
            cleaned_alias = re.sub(r"[^\w\u4e00-\u9fff-]+", "-", resolved.name).strip("-_") or "mount"
            cleaned_alias = cleaned_alias[:48]
        if not re.fullmatch(r"[\w\u4e00-\u9fff-]{1,48}", cleaned_alias):
            raise WorkspaceError("挂载别名仅支持 1-48 位字母、数字、中文、下划线或短横线")

        if IS_WINDOWS:
            if resolved == Path(resolved.anchor):
                raise WorkspaceError("不能直接挂载系统根目录")
            win_dir = Path(os.environ.get("SystemRoot") or r"C:\Windows")
            win_roots = [win_dir]
            for env_key in ("ProgramFiles", "ProgramFiles(x86)", "ProgramData"):
                val = os.environ.get(env_key)
                if val:
                    win_roots.append(Path(val))
            for protected in win_roots:
                protected_real = protected.resolve(strict=False)
                if resolved == protected_real or protected_real in resolved.parents:
                    raise WorkspaceError("不能直接挂载系统目录")
        else:
            system_subtree_roots = [
                Path("/System"),
                Path("/Applications"),
                Path("/Library"),
                Path("/usr"),
                Path("/bin"),
                Path("/sbin"),
                Path("/etc"),
            ]
            for protected in system_subtree_roots:
                protected_real = protected.resolve(strict=False)
                if resolved == protected_real or protected_real in resolved.parents:
                    raise WorkspaceError("不能直接挂载系统目录")
            for exact_root in (Path("/"), Path("/var"), Path("/private")):
                if resolved == exact_root.resolve(strict=False):
                    raise WorkspaceError("不能直接挂载系统根目录")

        secret_roots = [Path.home() / ".ssh", data_root()]
        for secret_dir in secret_roots:
            secret_real = secret_dir.resolve(strict=False)
            if resolved == secret_real or secret_real in resolved.parents:
                raise WorkspaceError("不能直接挂载凭据或运行数据目录")

        mounts = [item for item in self.profile["mounts"] if item.get("alias") != cleaned_alias]
        mount = {"alias": cleaned_alias, "path": str(resolved), "read_only": bool(read_only)}
        mounts.append(mount)
        self.profile["mounts"] = mounts
        self._save()
        return mount

    def update_mount(self, alias: str, read_only: bool) -> dict[str, Any]:
        self._reload_if_changed()
        cleaned_alias = alias.strip().lstrip("@")
        for mount in self.profile["mounts"]:
            if mount.get("alias") == cleaned_alias:
                mount["read_only"] = bool(read_only)
                self._save()
                return mount
        raise WorkspaceError(f"找不到挂载别名 @{cleaned_alias}")

    def remove_mount(self, alias: str) -> None:
        self._reload_if_changed()
        cleaned_alias = alias.strip().lstrip("@")
        self.profile["mounts"] = [item for item in self.profile["mounts"] if item.get("alias") != cleaned_alias]
        self._save()

    def _base_for(self, raw_path: str | Path) -> tuple[Path, bool, str]:
        self._reload_if_changed()
        text = os.fspath(raw_path)
        if text.startswith("@"):
            alias, _, remainder = text[1:].partition("/")
            for mount in self.profile["mounts"]:
                if mount.get("alias") == alias:
                    base = Path(mount["path"]).resolve(strict=True)
                    return base, bool(mount.get("read_only", True)), remainder or "."
            raise WorkspaceError(f"找不到挂载别名 @{alias}")
        base = self.root
        if base is None:
            raise WorkspaceError("请先在控制台选择一个项目文件夹")
        return base, False, text

    @staticmethod
    def is_sensitive(path: Path) -> bool:
        for part in path.parts:
            lowered = part.lower()
            if lowered in SENSITIVE_NAMES or lowered.startswith(".env.") or lowered.endswith(SENSITIVE_SUFFIXES):
                return True
            if fnmatch.fnmatch(lowered, "*.secret") or lowered == "credentials":
                return True
        return False

    def resolve(self, raw_path: str | Path, write: bool = False, allow_sensitive: bool = False) -> Path:
        rules = load_config().get("security_rules", {})
        restrict_workspace = bool(rules.get("restrict_workspace", True))
        hide_secrets = bool(rules.get("hide_secrets", True))
        base, mount_read_only, remainder = self._base_for(raw_path)
        candidate = Path(remainder).expanduser()
        if candidate.is_absolute():
            resolved = candidate.resolve(strict=False)
        else:
            resolved = (base / candidate).resolve(strict=False)
        if restrict_workspace or os.fspath(raw_path).startswith("@"):
            try:
                resolved.relative_to(base)
            except ValueError as error:
                raise WorkspaceError("路径超出已授权的工作区") from error
        if write and mount_read_only:
            raise WorkspaceError("此挂载目录处于只读模式")
        if hide_secrets and not allow_sensitive and self.is_sensitive(resolved):
            raise WorkspaceError("此路径包含受保护的凭据或敏感文件")
        return resolved

    def visible_entries(self, directory: str | Path = ".") -> list[dict[str, Any]]:
        target = self.resolve(directory)
        if not target.is_dir():
            raise WorkspaceError("目标不是文件夹")
        hide_secrets = bool(load_config().get("security_rules", {}).get("hide_secrets", True))
        entries = []
        for item in sorted(target.iterdir(), key=lambda value: (not value.is_dir(), value.name.lower())):
            if hide_secrets and self.is_sensitive(item):
                continue
            try:
                size = 0 if item.is_dir() else item.stat().st_size
            except OSError:
                size = 0
            entries.append({"name": item.name, "path": str(item), "directory": item.is_dir(), "size": size})
        return entries

    def as_dict(self) -> dict[str, Any]:
        self._reload_if_changed()
        return {
            "root": str(self.root) if self.root else None,
            "recent": list(self.profile.get("recent", [])),
            "mounts": self.list_mounts(),
        }
