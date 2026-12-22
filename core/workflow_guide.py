"""按需读取项目规矩，并提示 AI 维护任务清单。"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

from .storage import load_config, update_config
from .workspace import WorkspaceManager


RULE_TEMPLATES: dict[str, dict[str, str]] = {
    "minimal_code": {
        "title_zh": "极简代码规范",
        "title_en": "Minimal Code Rules",
        "content": "# Agent Rules\n\n- Keep changes minimal, readable, and strictly scoped to the request.\n- Verify every change with a real command before reporting done.\n",
    },
    "explain_first": {
        "title_zh": "动文件前先说明方案",
        "title_en": "Explain Before Editing",
        "content": "# Agent Rules\n\n- Summarize the plan and target files before editing code.\n- Maintain `tasks/todo.md` during multi-step work and write a concise `tasks/summary.md` when finished.\n",
    },
}


class WorkflowGuide:
    def __init__(self, workspace: WorkspaceManager, max_chars: int = 6000):
        self.workspace = workspace
        self.max_chars = max_chars
        self._rules_seen: set[str] = set()
        self._first_change_seen: set[str] = set()
        self._lock = threading.Lock()

    def rules_for_first_tool(self) -> str | None:
        config = load_config()
        if not config.get("auto_inject_rules", True):
            return None
        root = self.workspace.root
        if root is None:
            return None
        with self._lock:
            if str(root) in self._rules_seen:
                return None
            self._rules_seen.add(str(root))
        sections = []
        for name in ("AGENTS.md", "CLAUDE.md"):
            path = root / name
            if path.is_file() and not self.workspace.is_sensitive(path):
                try:
                    sections.append(f"## {name}\n{path.read_text(encoding='utf-8')}")
                except (OSError, UnicodeDecodeError):
                    continue
        if not sections:
            return None
        header = "Project rules (injected once per session)" if config.get("language") == "en-US" else "项目工作规矩（本会话仅提示一次）"
        return f"{header}\n\n" + "\n\n".join(sections)[: self.max_chars]

    @staticmethod
    def _uses_status_md(root: Path) -> bool:
        if (root / "tasks" / "STATUS.md").is_file():
            return True
        agents_md = root / "AGENTS.md"
        if agents_md.is_file():
            try:
                return "tasks/STATUS.md" in agents_md.read_text(encoding="utf-8", errors="replace")
            except OSError:
                return False
        return False

    def after_change(self) -> str | None:
        config = load_config()
        root = self.workspace.root
        if not config.get("workflow_enabled", True) or root is None:
            return None
        workspace_id = str(root)
        with self._lock:
            if workspace_id in self._first_change_seen:
                return None
            self._first_change_seen.add(workspace_id)
        use_status = self._uses_status_md(root)
        if config.get("language") == "en-US":
            if use_status:
                return "\n\nPlease track steps in `tasks/todo.md`, mark completed items, and update `tasks/STATUS.md` with changed files and verification results when finishing."
            return "\n\nPlease track steps in `tasks/todo.md`, mark completed items, and append changed files plus verification results to `tasks/summary.md` when finishing."
        if use_status:
            return "\n\n请在本项目的 `tasks/todo.md` 记录本次工作清单，完工时勾选完成项，并同步更新 `tasks/STATUS.md` 记录改动文件与验证结果。"
        return "\n\n请在本项目的 `tasks/todo.md` 记录本次工作清单，完工时勾选完成项，并把改动文件与验证结果追加到 `tasks/summary.md`。"

    def read_rules(self) -> dict[str, Any]:
        config = load_config()
        root = self.workspace.root
        files: dict[str, str] = {}
        active_name = "AGENTS.md"
        if root is not None:
            for name in ("AGENTS.md", "CLAUDE.md"):
                candidate = root / name
                if candidate.is_file():
                    try:
                        files[name] = candidate.read_text(encoding="utf-8")
                    except (OSError, UnicodeDecodeError):
                        pass
            if "AGENTS.md" not in files and "CLAUDE.md" in files:
                active_name = "CLAUDE.md"
        return {
            "auto_inject_rules": bool(config.get("auto_inject_rules", True)),
            "active_file": active_name,
            "files": files,
            "templates": RULE_TEMPLATES,
        }

    def save_rules(self, filename: str, content: str, auto_inject_rules: bool | None = None) -> dict[str, Any]:
        if filename not in {"AGENTS.md", "CLAUDE.md"}:
            raise ValueError("规则文件名只能是 AGENTS.md 或 CLAUDE.md")
        root = self.workspace.root
        if root is None:
            raise ValueError("请先选择一个项目文件夹")
        target = self.workspace.resolve(filename, write=True)
        target.write_text(content, encoding="utf-8")
        with self._lock:
            self._rules_seen.discard(str(root))
        if auto_inject_rules is not None:
            update_config(lambda config: config.update(auto_inject_rules=bool(auto_inject_rules)))
        return self.read_rules()

    def workspace_task_files(self) -> dict[str, str | None]:
        root = self.workspace.root
        if root is None:
            return {"todo": None, "summary": None}
        output: dict[str, str | None] = {}
        for key, name in (("todo", "tasks/todo.md"), ("summary", "tasks/summary.md")):
            path = root / name
            try:
                self.workspace.resolve(path)
                output[key] = path.read_text(encoding="utf-8") if path.is_file() else None
            except (OSError, UnicodeDecodeError, ValueError):
                output[key] = None
        return output
