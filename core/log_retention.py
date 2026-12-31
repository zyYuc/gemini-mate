"""长命令日志的可选归档；只移动本程序已完成的 bash/ssh 输出日志。"""

from __future__ import annotations

import os
import re
import threading
import time
from pathlib import Path
from typing import Any


_MANAGED_LOG_RE = re.compile(r"^(?:bash|ssh)-\d+-\d+-[0-9a-f]{8}\.log$")
_ACTIVE_WRITE_GRACE_SECONDS = 60


def _env_positive_int(name: str, default: int) -> int:
    try:
        return max(1, int(os.environ.get(name, str(default))))
    except (TypeError, ValueError):
        return default


class LogRetention:
    """按最大年龄或保留数量归档日志，不删除日志文件。"""

    def __init__(self, log_dir: Path, *, max_age_days: int = 30, max_files: int = 1000) -> None:
        self.log_dir = Path(log_dir).expanduser().resolve(strict=False)
        self.archive_dir = self.log_dir / "archive"
        self.max_age_days = max(1, int(max_age_days))
        self.max_files = max(1, int(max_files))
        self._thread_lock = threading.Lock()
        self._worker: threading.Thread | None = None

    @classmethod
    def from_environment(cls, log_dir: Path) -> "LogRetention | None":
        enabled = os.environ.get("GEMINIMATE_LOG_RETENTION", "").strip().lower() in {"1", "true", "yes", "on"}
        if not enabled:
            return None
        return cls(
            log_dir,
            max_age_days=_env_positive_int("GEMINIMATE_LOG_RETENTION_MAX_AGE_DAYS", 30),
            max_files=_env_positive_int("GEMINIMATE_LOG_RETENTION_MAX_FILES", 1000),
        )

    def preview(self, *, now: float | None = None) -> dict[str, Any]:
        """以只读方式列出将归档的文件。"""
        current_time = time.time() if now is None else float(now)
        cutoff = current_time - self.max_age_days * 86400
        candidates: list[tuple[Path, float, int]] = []
        try:
            entries = list(self.log_dir.iterdir())
        except OSError as error:
            return {"enabled": True, "candidates": [], "count": 0, "error": str(error)}

        for path in entries:
            if not _MANAGED_LOG_RE.fullmatch(path.name) or path.is_symlink():
                continue
            try:
                info = path.stat(follow_symlinks=False)
                if not path.is_file() or info.st_nlink < 1 or info.st_mtime > current_time - _ACTIVE_WRITE_GRACE_SECONDS:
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
        return {"enabled": True, "candidates": selected, "count": len(selected), "max_age_days": self.max_age_days, "max_files": self.max_files}

    def archive(self, *, now: float | None = None) -> dict[str, Any]:
        """把预览中仍符合规则的文件移入同一文件系统内的 archive 子目录。"""
        preview = self.preview(now=now)
        moved: list[str] = []
        failures: list[dict[str, str]] = []
        for item in preview.get("candidates", []):
            source = self.log_dir / item["name"]
            destination = self.archive_dir / item["name"]
            try:
                # 不覆盖已有归档底片，也不触碰预览后被替换成符号链接的路径。
                if destination.exists() or destination.is_symlink():
                    raise FileExistsError("归档目录中已有同名文件")
                info = source.stat(follow_symlinks=False)
                if source.is_symlink() or not source.is_file() or info.st_mtime != item["modified_at"]:
                    raise OSError("文件在预览后发生变化")
                self.archive_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
                os.rename(source, destination)
                moved.append(item["name"])
            except OSError as error:
                failures.append({"name": item["name"], "error": str(error)})
        return {"enabled": True, "moved": moved, "count": len(moved), "failures": failures}

    def schedule(self) -> bool:
        """在后台执行一轮归档，保证日志写入/命令返回不等待归档完成。"""
        with self._thread_lock:
            if self._worker is not None and self._worker.is_alive():
                return False

            def run() -> None:
                try:
                    self.archive()
                except Exception:
                    # 归档故障不得影响启动或命令执行。
                    pass
                finally:
                    with self._thread_lock:
                        self._worker = None

            self._worker = threading.Thread(target=run, name="gm-log-retention", daemon=True)
            self._worker.start()
            return True


def find_managed_log(log_dir: Path, name: str) -> Path | None:
    """按程序生成的 basename 查找活动日志或其归档副本。"""
    basename = Path(name).name
    if basename != name or not _MANAGED_LOG_RE.fullmatch(basename):
        return None
    root = Path(log_dir).expanduser().resolve(strict=False)
    for candidate in (root / basename, root / "archive" / basename):
        try:
            resolved = candidate.resolve(strict=False)
            if resolved.parent in {root, root / "archive"} and candidate.is_file():
                return candidate
        except OSError:
            continue
    return None
