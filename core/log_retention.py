"""长命令日志的可选归档、压缩与清理；仅处理本程序已完成的 bash/ssh 折叠日志。"""

from __future__ import annotations

import gzip
import os
import re
import shutil
import stat
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

from .platform_compat import safe_chmod
from .storage import load_config


_MANAGED_LOG_RE = re.compile(r"^(?:bash|ssh)-\d+-\d+-[0-9a-f]{8}\.log$")
_ACTIVE_WRITE_GRACE_SECONDS = 60
VALID_RETENTION_MODES = ("archive", "gzip", "delete")
DEFAULT_RETENTION_CONFIG: dict[str, Any] = {
    "enabled": False,
    "mode": "gzip",
    "max_age_days": 30,
    "max_files": 1000,
}


def _env_positive_int(name: str, default: int) -> int:
    try:
        return max(1, int(os.environ.get(name, str(default))))
    except (TypeError, ValueError):
        return default


def normalize_retention_config(raw: Any, *, strict_mode: bool = False) -> dict[str, Any]:
    data = raw if isinstance(raw, dict) else {}
    enabled = bool(data.get("enabled", DEFAULT_RETENTION_CONFIG["enabled"]))
    raw_mode = str(data.get("mode") or DEFAULT_RETENTION_CONFIG["mode"]).strip().lower()
    if raw_mode not in VALID_RETENTION_MODES:
        if strict_mode:
            raise ValueError(f"不支持的日志清理模式：{raw_mode}（仅支持 archive / gzip / delete）")
        raw_mode = str(DEFAULT_RETENTION_CONFIG["mode"])
    try:
        max_age_days = max(1, min(3650, int(data.get("max_age_days", DEFAULT_RETENTION_CONFIG["max_age_days"]))))
    except (TypeError, ValueError):
        max_age_days = int(DEFAULT_RETENTION_CONFIG["max_age_days"])
    try:
        max_files = max(1, min(100000, int(data.get("max_files", DEFAULT_RETENTION_CONFIG["max_files"]))))
    except (TypeError, ValueError):
        max_files = int(DEFAULT_RETENTION_CONFIG["max_files"])
    return {
        "enabled": enabled,
        "mode": raw_mode,
        "max_age_days": max_age_days,
        "max_files": max_files,
    }


def load_retention_config() -> dict[str, Any]:
    config = load_config()
    return normalize_retention_config(config.get("log_retention"))


class LogRetention:
    """按最大年龄或保留数量归档、压缩或删除已完成的 bash/ssh 折叠日志。"""

    def __init__(
        self,
        log_dir: Path,
        *,
        max_age_days: int = 30,
        max_files: int = 1000,
        mode: str = "archive",
    ) -> None:
        normalized_mode = str(mode or "archive").strip().lower()
        if normalized_mode not in VALID_RETENTION_MODES:
            raise ValueError(f"不支持的日志清理模式：{mode}（仅支持 archive / gzip / delete）")
        self.log_dir = Path(log_dir).expanduser().resolve(strict=False)
        self.archive_dir = self.log_dir / "archive"
        self.max_age_days = max(1, int(max_age_days))
        self.max_files = max(1, int(max_files))
        self.mode = normalized_mode
        self._thread_lock = threading.Lock()
        self._worker: threading.Thread | None = None

    @classmethod
    def from_environment(cls, log_dir: Path) -> "LogRetention | None":
        enabled = os.environ.get("GEMINIMATE_LOG_RETENTION", "").strip().lower() in {"1", "true", "yes", "on"}
        if not enabled:
            return None
        raw_mode = os.environ.get("GEMINIMATE_LOG_RETENTION_MODE", "archive").strip().lower()
        mode = raw_mode if raw_mode in VALID_RETENTION_MODES else "archive"
        return cls(
            log_dir,
            max_age_days=_env_positive_int("GEMINIMATE_LOG_RETENTION_MAX_AGE_DAYS", 30),
            max_files=_env_positive_int("GEMINIMATE_LOG_RETENTION_MAX_FILES", 1000),
            mode=mode,
        )

    @classmethod
    def from_config(
        cls,
        log_dir: Path,
        *,
        config: dict[str, Any] | None = None,
        ignore_enabled: bool = False,
    ) -> "LogRetention | None":
        cfg = normalize_retention_config(config) if config is not None else load_retention_config()
        if not ignore_enabled and not cfg["enabled"]:
            return None
        return cls(
            log_dir,
            max_age_days=cfg["max_age_days"],
            max_files=cfg["max_files"],
            mode=cfg["mode"],
        )

    @classmethod
    def resolve_active(cls, log_dir: Path) -> "LogRetention | None":
        raw_env = os.environ.get("GEMINIMATE_LOG_RETENTION")
        if raw_env is not None and raw_env.strip() != "":
            return cls.from_environment(log_dir)
        return cls.from_config(log_dir)

    def preview(self, *, now: float | None = None) -> dict[str, Any]:
        """以只读方式列出将处理的旧日志文件。"""
        current_time = time.time() if now is None else float(now)
        cutoff = current_time - self.max_age_days * 86400
        candidates: list[tuple[Path, float, int]] = []
        try:
            entries = list(self.log_dir.iterdir())
        except OSError as error:
            return {
                "enabled": True,
                "mode": self.mode,
                "candidates": [],
                "count": 0,
                "total_bytes": 0,
                "max_age_days": self.max_age_days,
                "max_files": self.max_files,
                "error": str(error),
            }

        for path in entries:
            if not _MANAGED_LOG_RE.fullmatch(path.name) or path.is_symlink():
                continue
            try:
                info = path.stat(follow_symlinks=False)
                if not stat.S_ISREG(info.st_mode) or info.st_nlink < 1 or info.st_mtime > current_time - _ACTIVE_WRITE_GRACE_SECONDS:
                    continue
            except OSError:
                continue
            candidates.append((path, info.st_mtime, info.st_size))

        newest_first = sorted(candidates, key=lambda row: (row[1], row[0].name), reverse=True)
        excess_names = {path.name for path, _, _ in newest_first[self.max_files :]}
        selected: list[dict[str, Any]] = []
        for path, modified_at, size in candidates:
            reasons = []
            if modified_at <= cutoff:
                reasons.append("age")
            if path.name in excess_names:
                reasons.append("count")
            if reasons:
                selected.append({"name": path.name, "modified_at": modified_at, "size": size, "reasons": reasons})
        selected.sort(key=lambda item: (item["modified_at"], item["name"]))
        total_bytes = sum(int(item["size"]) for item in selected)
        return {
            "enabled": True,
            "mode": self.mode,
            "candidates": selected,
            "count": len(selected),
            "total_bytes": total_bytes,
            "max_age_days": self.max_age_days,
            "max_files": self.max_files,
        }

    def _compress_to_archive(self, source: Path, destination: Path) -> int:
        self.archive_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        descriptor, temp_name = tempfile.mkstemp(prefix=f".{destination.name}.", dir=self.archive_dir)
        temp_path = Path(temp_name)
        try:
            with os.fdopen(descriptor, "wb") as raw_out:
                with gzip.GzipFile(filename=source.name, mode="wb", fileobj=raw_out) as gz_out:
                    with source.open("rb") as raw_in:
                        shutil.copyfileobj(raw_in, gz_out)
                raw_out.flush()
                os.fsync(raw_out.fileno())
            safe_chmod(temp_path, 0o600)
            os.replace(temp_path, destination)
            safe_chmod(destination, 0o600)
            gz_size = destination.stat(follow_symlinks=False).st_size
            source.unlink()
            return gz_size
        finally:
            try:
                temp_path.unlink()
            except FileNotFoundError:
                pass

    def run(self, *, now: float | None = None) -> dict[str, Any]:
        """按当前 mode（archive/gzip/delete）处理预览中仍符合规则的旧日志。"""
        current_time = time.time() if now is None else float(now)
        preview = self.preview(now=current_time)
        moved: list[str] = []
        compressed: list[str] = []
        deleted: list[str] = []
        failures: list[dict[str, str]] = []
        freed_bytes = 0

        for item in preview.get("candidates", []):
            name = str(item["name"])
            if not _MANAGED_LOG_RE.fullmatch(name):
                continue
            source = self.log_dir / name
            try:
                info = source.stat(follow_symlinks=False)
                if (
                    source.is_symlink()
                    or not stat.S_ISREG(info.st_mode)
                    or info.st_mtime != item["modified_at"]
                    or info.st_mtime > current_time - _ACTIVE_WRITE_GRACE_SECONDS
                ):
                    raise OSError("文件在预览后发生变化")

                if self.mode == "archive":
                    destination = self.archive_dir / name
                    if destination.exists() or destination.is_symlink():
                        raise FileExistsError("归档目录中已有同名文件")
                    self.archive_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
                    os.rename(source, destination)
                    moved.append(name)
                elif self.mode == "gzip":
                    destination = self.archive_dir / f"{name}.gz"
                    if destination.exists() or destination.is_symlink():
                        raise FileExistsError("归档目录中已有同名压缩文件")
                    gz_size = self._compress_to_archive(source, destination)
                    compressed.append(f"{name}.gz")
                    freed_bytes += max(0, info.st_size - gz_size)
                elif self.mode == "delete":
                    source.unlink()
                    deleted.append(name)
                    freed_bytes += info.st_size
            except OSError as error:
                failures.append({"name": name, "error": str(error)})

        processed_count = len(moved) + len(compressed) + len(deleted)
        return {
            "enabled": True,
            "mode": self.mode,
            "moved": moved,
            "compressed": compressed,
            "deleted": deleted,
            "count": processed_count,
            "freed_bytes": freed_bytes,
            "failures": failures,
        }

    def archive(self, *, now: float | None = None) -> dict[str, Any]:
        """兼容旧调用入口：执行当前配置的清理/归档动作。"""
        return self.run(now=now)

    def schedule(self) -> bool:
        """在后台执行一轮清理/归档，保证日志写入/命令返回不等待完成。"""
        with self._thread_lock:
            if self._worker is not None and self._worker.is_alive():
                return False

            def _worker_run() -> None:
                try:
                    self.run()
                except Exception:
                    # 归档故障不得影响启动或命令执行。
                    pass
                finally:
                    with self._thread_lock:
                        self._worker = None

            self._worker = threading.Thread(target=_worker_run, name="gm-log-retention", daemon=True)
            self._worker.start()
            return True


def find_managed_log(log_dir: Path, name: str) -> Path | None:
    """按程序生成的 basename 查找活动日志或其归档/压缩副本。"""
    basename = Path(name).name
    if basename != name:
        return None
    if basename.endswith(".gz"):
        base_log = basename[:-3]
        if not _MANAGED_LOG_RE.fullmatch(base_log):
            return None
        candidates = (Path("archive") / basename, Path(base_log), Path("archive") / base_log)
    else:
        if not _MANAGED_LOG_RE.fullmatch(basename):
            return None
        candidates = (Path(basename), Path("archive") / basename, Path("archive") / f"{basename}.gz")
    root = Path(log_dir).expanduser().resolve(strict=False)
    archive_root = root / "archive"
    for rel in candidates:
        candidate = root / rel
        try:
            if candidate.is_symlink():
                continue
            resolved = candidate.resolve(strict=False)
            if resolved.parent in {root, archive_root} and candidate.is_file():
                return candidate
        except OSError:
            continue
    return None
