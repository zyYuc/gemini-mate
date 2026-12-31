"""文件改动前底片、差异查看与受控还原。"""

from __future__ import annotations

import difflib
import hashlib
import json
import os
import stat
import tempfile
import threading
import time
import uuid
import zlib
from pathlib import Path
from typing import Any

from .platform_compat import safe_chmod
from .storage import data_root, load_config
from .workspace import WorkspaceManager

MAX_AUTO_SNAPSHOTS = 400
SKIP_CHECKPOINT_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build"}


class TimeMachine:
    def __init__(self, workspace: WorkspaceManager):
        self.workspace = workspace
        self.directory = data_root() / "snapshots"
        self.blobs = self.directory / "blobs"
        self.index = self.directory / "index.jsonl"
        self.blobs.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def _entries(self) -> list[dict[str, Any]]:
        try:
            with self.index.open("r", encoding="utf-8") as handle:
                return [json.loads(line) for line in handle if line.strip()]
        except FileNotFoundError:
            return []

    def _append(self, entry: dict[str, Any]) -> None:
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        with self._lock, self.index.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        safe_chmod(self.index, 0o600)
        self._prune_automatic()

    def _prune_automatic(self) -> None:
        with self._lock:
            entries = self._entries()
            automatic = [item for item in entries if item.get("kind", "automatic") == "automatic"]
            if len(automatic) <= MAX_AUTO_SNAPSHOTS:
                return
            drop_ids = {item["id"] for item in automatic[: len(automatic) - MAX_AUTO_SNAPSHOTS]}
            kept = [item for item in entries if item.get("id") not in drop_ids]
            used_digests: set[str] = set()
            for item in kept:
                digest = item.get("digest")
                if digest:
                    used_digests.add(digest)
                for file_entry in item.get("files") or []:
                    if isinstance(file_entry, dict) and file_entry.get("digest"):
                        used_digests.add(file_entry["digest"])
            for item in entries:
                if item.get("id") in drop_ids and item.get("digest") and item.get("digest") not in used_digests:
                    blob = self.blobs / f"{item['digest']}.z"
                    try:
                        blob.unlink()
                    except FileNotFoundError:
                        pass
            temporary = self.index.with_suffix(".tmp")
            with temporary.open("w", encoding="utf-8") as handle:
                for item in kept:
                    handle.write(json.dumps(item, ensure_ascii=False) + "\n")
            safe_chmod(temporary, 0o600)
            os.replace(temporary, self.index)

    def _store_blob(self, data: bytes) -> str:
        digest = hashlib.sha256(data).hexdigest()
        blob = self.blobs / f"{digest}.z"
        if not blob.exists():
            temporary = blob.with_suffix(f".{uuid.uuid4().hex}.tmp")
            temporary.write_bytes(zlib.compress(data, level=6))
            safe_chmod(temporary, 0o600)
            os.replace(temporary, blob)
        return digest

    def before_write(self, path: Path, kind: str = "automatic", label: str = "") -> dict[str, Any]:
        existed = path.exists()
        data = path.read_bytes() if existed else b""
        digest = self._store_blob(data) if existed else None
        entry = {
            "id": uuid.uuid4().hex,
            "created_at": time.time(),
            "path": str(path),
            "workspace": str(self.workspace.root) if self.workspace.root else None,
            "existed": existed,
            "digest": digest,
            "size": len(data),
            "kind": kind,
            "label": label.strip()[:80],
        }
        self._append(entry)
        return entry

    def create_checkpoint(self, label: str = "", path: str | None = None) -> dict[str, Any]:
        root = self.workspace.root
        if root is None:
            raise ValueError("请先选择一个项目文件夹")
        checkpoint_label = label.strip()[:80] or time.strftime("手动存档 %m-%d %H:%M")
        if path:
            target = self.workspace.resolve(path)
            if not target.is_file():
                raise ValueError("存档目标必须是工作区内的文件")
            return self.before_write(target, kind="manual", label=checkpoint_label)
        files_meta: list[dict[str, Any]] = []
        total_size = 0
        for current, dirs, files in os.walk(root, followlinks=False):
            dirs[:] = sorted(name for name in dirs if name not in SKIP_CHECKPOINT_DIRS and not (Path(current) / name).is_symlink())
            for name in sorted(files):
                candidate = Path(current) / name
                if candidate.is_symlink() or self.workspace.is_sensitive(candidate):
                    continue
                try:
                    size = candidate.stat().st_size
                    if size > 512 * 1024:
                        continue
                    data = candidate.read_bytes()
                except OSError:
                    continue
                digest = self._store_blob(data)
                files_meta.append({"path": str(candidate), "digest": digest, "size": len(data)})
                total_size += len(data)
                if len(files_meta) >= 200 or total_size >= 8 * 1024 * 1024:
                    break
            if len(files_meta) >= 200 or total_size >= 8 * 1024 * 1024:
                break
        entry = {
            "id": uuid.uuid4().hex,
            "created_at": time.time(),
            "path": str(root),
            "workspace": str(root),
            "existed": True,
            "digest": None,
            "size": total_size,
            "kind": "manual",
            "label": checkpoint_label,
            "files": files_meta,
        }
        self._append(entry)
        return entry

    def list(self, limit: int = 200, workspace: str | None = None) -> list[dict[str, Any]]:
        entries = self._entries()
        if workspace:
            entries = [item for item in entries if item.get("workspace") == workspace]
        return sorted(entries, key=lambda item: item.get("created_at", 0), reverse=True)[:limit]

    def _find(self, snapshot_id: str) -> dict[str, Any]:
        for entry in reversed(self._entries()):
            if entry.get("id") == snapshot_id:
                return entry
        raise ValueError("找不到指定的文件底片")

    def diff(self, snapshot_id: str) -> dict[str, Any]:
        entry = self._find(snapshot_id)
        if isinstance(entry.get("files"), list):
            return {
                "snapshot": entry,
                "binary": False,
                "diff": f"手动存档点「{entry.get('label') or '未命名'}」，包含 {len(entry['files'])} 个文件。",
            }
        target = self.workspace.resolve(entry["path"])
        before = b""
        if entry.get("existed"):
            before = zlib.decompress((self.blobs / f"{entry['digest']}.z").read_bytes())
        current = target.read_bytes() if target.exists() else b""
        try:
            before_text = before.decode("utf-8").splitlines(keepends=True)
            current_text = current.decode("utf-8").splitlines(keepends=True)
        except UnicodeDecodeError:
            return {"snapshot": entry, "binary": True, "before_size": len(before), "current_size": len(current)}
        changes = list(difflib.unified_diff(before_text, current_text, fromfile="底片", tofile="当前文件"))
        return {"snapshot": entry, "binary": False, "diff": "".join(changes)}

    def restore(self, snapshot_id: str, fork: bool = False) -> dict[str, Any]:
        entry = self._find(snapshot_id)
        if isinstance(entry.get("files"), list):
            restore_items: list[tuple[Path, bytes]] = []
            for item in entry["files"]:
                target = self.workspace.resolve(item["path"], write=True)
                data = zlib.decompress((self.blobs / f"{item['digest']}.z").read_bytes())
                restore_items.append((target, data))
            restored_paths: list[str] = []
            for target, data in restore_items:
                if target.exists():
                    self.before_write(target)
                self._write_restored_file(target, data)
                restored_paths.append(str(target))
            handoff = self._fork_note(entry["path"], entry["created_at"], count=len(restored_paths)) if fork else None
            return {"restored": restored_paths, "fork": bool(fork), "handoff": handoff}
        target = self.workspace.resolve(entry["path"], write=True)
        data = b""
        if entry.get("existed"):
            data = zlib.decompress((self.blobs / f"{entry['digest']}.z").read_bytes())
        if target.exists():
            self.before_write(target)
        if entry.get("existed"):
            self._write_restored_file(target, data)
        else:
            try:
                target.unlink()
            except FileNotFoundError:
                pass
        handoff = self._fork_note(entry["path"], entry["created_at"]) if fork else None
        return {"restored": str(target), "fork": bool(fork), "handoff": handoff}

    @staticmethod
    def _write_restored_file(target: Path, data: bytes) -> None:
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            mode = stat.S_IMODE(target.stat().st_mode)
        except FileNotFoundError:
            mode = 0o644
        descriptor, temporary_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".restore", dir=target.parent)
        temporary = Path(temporary_name)
        try:
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            safe_chmod(temporary, mode)
            os.replace(temporary, target)
        finally:
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass

    @staticmethod
    def _fork_note(path: str, created_at: float, count: int | None = None) -> str:
        timestamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(created_at))
        if load_config().get("language") == "en-US":
            scope = f"{count} files under `{path}`" if count else f"`{path}`"
            return (
                "Plan B Handoff\n"
                f"Restored {scope} back to the snapshot from {timestamp}.\n"
                "Please review the restored state and try an alternative approach from here."
            )
        scope = f"`{path}` 下的 {count} 个文件" if count else f"`{path}`"
        return (
            "方案 B 交接单\n"
            f"已将{scope}还原到 {timestamp} 的版本。\n"
            "请先检查当前结果，再基于这份版本尝试另一种实现方案。"
        )
