"""审批状态机与不可绕过的本地安全开关。"""

from __future__ import annotations

import os
import re
import shlex
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from .events import EventBus
from .ledger import Ledger
from .platform_compat import terminate_process_tree
from .storage import load_config, update_config
from .workspace import WorkspaceManager


class GuardError(PermissionError):
    """操作被安全策略阻止。"""


class Guard:
    READ_ONLY_COMMANDS = {
        "pwd", "ls", "cat", "head", "tail", "wc", "find", "rg", "grep", "file", "stat",
        "du", "tree", "which",
    }
    READ_ONLY_GIT_COMMANDS = {"status", "diff", "log", "show", "branch", "rev-parse"}
    SHELL_SEPARATORS = {"&&", "||", ";", "|"}
    TRUSTED_BIN_DIRS = {"/bin", "/usr/bin", "/opt/homebrew/bin", "/usr/local/bin"}
    FIND_WRITE_OPTIONS = {"-delete", "-exec", "-execdir", "-ok", "-okdir", "-fprint", "-fprint0", "-fprintf", "-fls", "-files0-from"}
    GIT_WRITE_OPTIONS = {"-o", "--output", "--ext-diff", "--textconv", "-c", "--config-env", "--no-index"}
    GIT_BRANCH_WRITE_OPTIONS = {"-d", "-D", "-m", "-M", "-c", "-C", "--delete", "--move", "--copy", "--set-upstream-to", "--unset-upstream", "--edit-description", "--track", "--no-track"}
    GIT_BRANCH_SAFE_FLAGS = {"-a", "--all", "-r", "--remotes", "-v", "-vv", "--verbose", "--show-current", "--list", "-l", "--no-color", "--color", "--abbrev", "--no-abbrev", "--column", "--no-column"}
    GIT_BRANCH_VALUE_OPTIONS = {"--contains", "--no-contains", "--merged", "--no-merged", "--points-at", "--sort", "--format"}
    RG_DANGEROUS_OPTIONS = {"--pre", "--pre-glob", "--hostname-bin", "-z", "--search-zip"}

    def __init__(self, ledger: Ledger, events: EventBus, timeout: int = 120):
        self.ledger = ledger
        self.events = events
        self.timeout = timeout
        self._pending: dict[str, dict[str, Any]] = {}
        self._session_allowed: set[str] = set()
        self._steer_messages: list[dict[str, Any]] = []
        self._active_processes: set[Any] = set()
        self._running_count = 0
        self._lock = threading.RLock()
        self._req_cancel = threading.local()
        self._halted = bool(load_config().get("halted"))

    def set_request_cancel_event(self, event: threading.Event | None) -> None:
        self._req_cancel.event = event

    def get_request_cancel_event(self) -> threading.Event | None:
        return getattr(self._req_cancel, "event", None)

    @property
    def is_halted(self) -> bool:
        with self._lock:
            if self._halted:
                return True
        return bool(load_config().get("halted"))

    @staticmethod
    def _session_key(tool: str, target: str) -> str:
        if tool == "bash":
            try:
                head = shlex.split(target)[0].rsplit("/", 1)[-1]
            except (ValueError, IndexError):
                head = "bash"
            return f"bash:{head}"
        return tool

    def register_process(self, process: Any) -> None:
        with self._lock:
            halted = self._halted
            if not halted:
                self._active_processes.add(process)
        if halted:
            self._kill_process(process)

    @staticmethod
    def _kill_process(process: Any) -> None:
        terminate_process_tree(process, force=True)

    def unregister_process(self, process: Any) -> None:
        with self._lock:
            self._active_processes.discard(process)

    def interrupt_running(self) -> int:
        with self._lock:
            processes = list(self._active_processes)
        killed = 0
        for process in processes:
            try:
                if process.poll() is None:
                    terminate_process_tree(process, force=True)
                    killed += 1
            except (OSError, AttributeError):
                pass
        return killed

    def begin_run(self, tool: str = "tool_call", target: str = "") -> None:
        config = load_config()
        with self._lock:
            if self._halted or config.get("halted"):
                self.ledger.record({"tool": tool or "tool_call", "target": target, "denied": True, "reason": "急停已启用"})
                raise GuardError("急停已启用，当前操作已阻止")
            self._running_count += 1
        self.events.publish({"type": "control", "state": self.state()})

    def end_run(self) -> None:
        with self._lock:
            self._running_count = max(0, self._running_count - 1)
        self.events.publish({"type": "control", "state": self.state()})

    def state(self) -> dict[str, Any]:
        config = load_config()
        with self._lock:
            pending = [
                {key: value for key, value in item.items() if key not in {"event", "decision"}}
                for item in self._pending.values()
            ]
            running = self._running_count > 0
            steer_count = len(self._steer_messages)
        raw_rules = config.get("security_rules") or {}
        security_rules = {
            "sandbox_enabled": bool(raw_rules.get("sandbox_enabled", True)),
            "allow_network": bool(raw_rules.get("allow_network", False)),
            "restrict_workspace": bool(raw_rules.get("restrict_workspace", True)),
            "hide_secrets": bool(raw_rules.get("hide_secrets", True)),
        }
        return {
            "mode": config.get("approval_mode", "auto"),
            "read_only": bool(config.get("read_only")),
            "halted": bool(config.get("halted")),
            "running": running,
            "security_rules": security_rules,
            "steer_count": steer_count,
            "pending": pending,
        }

    def set_control(
        self,
        mode: str | None = None,
        read_only: bool | None = None,
        halt: bool | None = None,
        sandbox_enabled: bool | None = None,
        allow_network: bool | None = None,
        restrict_workspace: bool | None = None,
        hide_secrets: bool | None = None,
    ) -> dict[str, Any]:
        def update(config: dict[str, Any]) -> dict[str, Any]:
            if mode is not None:
                if mode not in {"ask", "auto", "bypass"}:
                    raise ValueError("审批模式只能是 ask、auto 或 bypass")
                config["approval_mode"] = mode
            if read_only is not None:
                config["read_only"] = bool(read_only)
            if halt is not None:
                config["halted"] = bool(halt)
            rules = dict(config.get("security_rules", {}))
            if sandbox_enabled is not None:
                rules["sandbox_enabled"] = bool(sandbox_enabled)
            if allow_network is not None:
                rules["allow_network"] = bool(allow_network)
            if restrict_workspace is not None:
                rules["restrict_workspace"] = bool(restrict_workspace)
            if hide_secrets is not None:
                rules["hide_secrets"] = bool(hide_secrets)
            config["security_rules"] = rules
            return config

        with self._lock:
            config = update_config(update)
            self._halted = bool(config.get("halted"))
            if mode is not None:
                self._session_allowed.clear()
            if halt:
                for item in self._pending.values():
                    item["decision"] = "deny"
                    item["reason"] = "用户触发急停"
                    item["event"].set()
        if halt:
            self.interrupt_running()
        state = self.state()
        self.events.publish({"type": "control", "state": state})
        self.events.publish({"type": "tools_changed"})
        return state

    def push_steer(self, message: str, halt: bool = False) -> dict[str, Any]:
        cleaned = message.strip()[:2000]
        if halt:
            self.set_control(halt=True)
        if cleaned:
            entry = {"id": uuid.uuid4().hex, "message": cleaned, "created_at": time.time(), "halt": bool(halt)}
            with self._lock:
                self._steer_messages.append(entry)
                self._steer_messages = self._steer_messages[-20:]
            self.ledger.record({"tool": "steer", "target": cleaned})
            self.events.publish({"type": "steer", "steer": entry})
        return self.state()

    def pop_steers(self) -> list[str]:
        with self._lock:
            messages = [item["message"] for item in self._steer_messages]
            self._steer_messages.clear()
            return messages

    @staticmethod
    def _git_is_read_only(tokens: list[str], *, remote: bool = False) -> bool:
        index = 1
        while index < len(tokens):
            token = tokens[index]
            if token in {"--no-pager", "--no-optional-locks", "--no-replace-objects", "--literal-pathspecs", "--no-advice"}:
                index += 1
                continue
            allowed_with_arg = {"-C"} if remote else {"-C", "--git-dir", "--work-tree", "--namespace", "--super-prefix"}
            if token in allowed_with_arg:
                if index + 1 >= len(tokens):
                    return False
                if remote and not Guard._is_safe_remote_path(tokens[index + 1]):
                    return False
                index += 2
                continue
            if not remote and token.startswith(("--git-dir=", "--work-tree=", "--namespace=", "--super-prefix=")):
                index += 1
                continue
            if token.startswith("-C") and len(token) > 2:
                if remote and not Guard._is_safe_remote_path(token[2:]):
                    return False
                index += 1
                continue
            if token.startswith("-"):
                return False
            subcommand = token
            options = tokens[index + 1 :]
            if subcommand not in Guard.READ_ONLY_GIT_COMMANDS:
                return False
            if any(
                option in Guard.GIT_WRITE_OPTIONS
                or option.startswith(("--output=", "--exec=", "--config-env=", "--upload-pack=", "-c"))
                for option in options
            ):
                return False
            if subcommand == "branch":
                return Guard._git_branch_is_read_only(options)
            return Guard._git_operands_are_safe(options, remote=remote)
        return False

    @staticmethod
    def _git_target_is_safe(value: str, *, after_double_dash: bool, remote: bool) -> bool:
        if WorkspaceManager.is_sensitive(Path(value)):
            return False
        if remote:
            if value.startswith(("~", "/")) or ":(" in value:
                return False
            if any(ch in value for ch in "*?["):
                return False
            if after_double_dash and ("{" in value or "}" in value):
                return False
            if ".." in Path(value).parts:
                return False
        if ":" in value:
            for segment in value.split(":"):
                if not segment:
                    continue
                if WorkspaceManager.is_sensitive(Path(segment)):
                    return False
                if remote and (segment.startswith(("~", "/")) or ".." in Path(segment).parts):
                    return False
        return True

    @staticmethod
    def _git_operands_are_safe(options: list[str], *, remote: bool = False) -> bool:
        non_path_value_flags = {
            "-n", "--max-count", "--skip", "--since", "--after", "--until", "--before",
            "--author", "--committer", "--grep", "--format", "--pretty", "-U", "--unified",
            "--abbrev", "--date", "--encoding", "--decorate-refs", "--decorate-refs-exclude",
            "-S", "-G",
        }
        short_skip_chars = {"n", "U", "S", "G"}
        parsing_options = True
        expect_mode: str | None = None
        for argument in options:
            if expect_mode == "skip":
                expect_mode = None
                continue
            if expect_mode == "line_range":
                expect_mode = None
                if not Guard._git_target_is_safe(argument, after_double_dash=False, remote=remote):
                    return False
                continue
            if parsing_options and argument == "--":
                parsing_options = False
                continue
            if parsing_options and argument.startswith("--"):
                opt, has_eq, _ = argument.partition("=")
                if not has_eq and opt in non_path_value_flags:
                    expect_mode = "skip"
                continue
            if parsing_options and argument.startswith("-") and argument != "-":
                if argument in non_path_value_flags:
                    expect_mode = "skip"
                elif argument == "-L":
                    expect_mode = "line_range"
                elif argument.startswith("-L") and len(argument) > 2:
                    if not Guard._git_target_is_safe(argument[2:], after_double_dash=False, remote=remote):
                        return False
                elif len(argument) >= 2 and argument[1] in short_skip_chars:
                    continue
                continue
            if not Guard._git_target_is_safe(argument, after_double_dash=not parsing_options, remote=remote):
                return False
        return expect_mode is None

    @staticmethod
    def _git_branch_is_read_only(options: list[str]) -> bool:
        list_mode = False
        expect_value = False
        for option in options:
            if expect_value:
                expect_value = False
                continue
            if option in Guard.GIT_BRANCH_WRITE_OPTIONS or option in {"-f", "--force", "-u", "--create-reflog"}:
                return False
            if option in Guard.GIT_BRANCH_SAFE_FLAGS or option.startswith(("--color=", "--abbrev=", "--column=", "--sort=", "--format=")):
                if option in {"--list", "-l"}:
                    list_mode = True
                continue
            if option in Guard.GIT_BRANCH_VALUE_OPTIONS:
                expect_value = True
                continue
            if option.startswith(tuple(f"{flag}=" for flag in Guard.GIT_BRANCH_VALUE_OPTIONS)):
                continue
            if option.startswith("-"):
                return False
            if not list_mode:
                return False
        return not expect_value

    @staticmethod
    def _find_is_read_only(tokens: list[str]) -> bool:
        return not any(argument.split("=", 1)[0] in Guard.FIND_WRITE_OPTIONS for argument in tokens[1:])

    @staticmethod
    def _rg_is_read_only(tokens: list[str]) -> bool:
        parsing_options = True
        expect_value = False
        value_options = {
            "-A", "-B", "-C", "-d", "-E", "-e", "-f", "-g", "-G", "-j", "-M", "-m", "-r", "-t", "-T",
            "--regexp", "--file", "--ignore-file", "--encoding", "--engine", "--glob", "--glob-not",
            "--iglob", "--max-depth", "--max-count", "--replace", "--type", "--type-not",
            "--after-context", "--before-context", "--context", "--color", "--colors",
            "--max-columns", "--sort", "--sortr", "--in", "--in0", "--generate",
        }
        short_value_chars = {"A", "B", "C", "d", "E", "e", "f", "g", "G", "j", "M", "m", "r", "t", "T"}
        for argument in tokens[1:]:
            if expect_value:
                expect_value = False
                continue
            if parsing_options and argument == "--":
                parsing_options = False
                continue
            if not parsing_options:
                continue
            option = argument.split("=", 1)[0]
            if option in Guard.RG_DANGEROUS_OPTIONS:
                return False
            if argument.startswith("--"):
                if "=" not in argument and option in value_options:
                    expect_value = True
            elif argument.startswith("-") and argument != "-":
                for idx, ch in enumerate(argument[1:], start=1):
                    if ch == "z":
                        return False
                    if ch in short_value_chars:
                        if idx == len(argument) - 1:
                            expect_value = True
                        break
        return True

    @staticmethod
    def _tree_is_read_only(tokens: list[str]) -> bool:
        for argument in tokens[1:]:
            if argument == "-o" or argument.startswith("-o") or argument == "--output" or argument.startswith("--output="):
                return False
        return True

    @staticmethod
    def _is_safe_remote_path(value: str) -> bool:
        if not value or value == "-":
            return False
        if value.startswith(("~", "/")) or any(marker in value for marker in "*?[]{}"):
            return False
        path = Path(value)
        if path.is_absolute() or ".." in path.parts:
            return False
        return not WorkspaceManager.is_sensitive(path)

    @staticmethod
    def _remote_path_command_is_read_only(
        tokens: list[str],
        *,
        require_path: bool,
        value_flags: set[str] | frozenset[str] = frozenset(),
        short_value_chars: set[str] | frozenset[str] = frozenset(),
        file_flags: set[str] | frozenset[str] = frozenset(),
        short_file_chars: set[str] | frozenset[str] = frozenset(),
        blocked_flags: set[str] | frozenset[str] = frozenset(),
    ) -> bool:
        paths: list[str] = []
        checked_files: list[str] = []
        parsing_options = True
        expect_mode: str | None = None
        for argument in tokens[1:]:
            if expect_mode == "file":
                checked_files.append(argument)
                expect_mode = None
                continue
            if expect_mode == "value":
                expect_mode = None
                continue
            if parsing_options and argument == "--":
                parsing_options = False
                continue
            if parsing_options and argument.startswith("--"):
                opt, has_eq, val = argument.partition("=")
                if opt in blocked_flags:
                    return False
                if opt in file_flags:
                    if has_eq:
                        checked_files.append(val)
                    else:
                        expect_mode = "file"
                elif opt in value_flags and not has_eq:
                    expect_mode = "value"
                continue
            if parsing_options and argument.startswith("-") and argument != "-":
                if argument in blocked_flags:
                    return False
                for idx, ch in enumerate(argument[1:], start=1):
                    rest = argument[idx + 1 :]
                    if f"-{ch}" in blocked_flags:
                        return False
                    if ch in short_file_chars:
                        if rest:
                            checked_files.append(rest)
                        else:
                            expect_mode = "file"
                        break
                    if ch in short_value_chars:
                        if not rest:
                            expect_mode = "value"
                        break
                continue
            paths.append(argument)
        if expect_mode is not None:
            return False
        if require_path and not paths:
            return False
        return all(Guard._is_safe_remote_path(value) for value in [*paths, *checked_files])

    @staticmethod
    def _remote_find_is_read_only(tokens: list[str]) -> bool:
        if not Guard._find_is_read_only(tokens):
            return False
        paths: list[str] = []
        index = 1
        saw_double_dash = False
        while index < len(tokens):
            arg = tokens[index]
            if arg in {"-H", "-L", "-P"} or (arg.startswith("-O") and len(arg) >= 2):
                index += 1
                continue
            if arg == "-D":
                if index + 1 >= len(tokens):
                    return False
                index += 2
                continue
            if arg == "--":
                saw_double_dash = True
                index += 1
                break
            if arg.startswith("-") or arg in {"!", "(", ")", ","}:
                break
            paths.append(arg)
            index += 1
        if saw_double_dash:
            while index < len(tokens):
                arg = tokens[index]
                if arg.startswith("-") or arg in {"!", "(", ")", ","}:
                    break
                paths.append(arg)
                index += 1
        return bool(paths) and all(Guard._is_safe_remote_path(path) for path in paths)

    @staticmethod
    def _remote_search_is_read_only(tokens: list[str], *, is_rg: bool, piped_stdin: bool = False) -> bool:
        if is_rg and not Guard._rg_is_read_only(tokens):
            return False
        has_pattern = False
        files_mode = False
        parsing_options = True
        expect_mode: str | None = None
        positionals: list[str] = []
        checked_files: list[str] = []
        if is_rg:
            long_value_flags = {
                "--encoding", "--engine", "--dfa-size-limit", "--max-bytes", "--max-count",
                "--regex-size-limit", "--threads", "--glob", "--glob-not", "--iglob",
                "--max-depth", "--max-filesize", "--type", "--type-not", "--type-add",
                "--type-clear", "--after-context", "--before-context", "--color",
                "--colors", "--context", "--context-separator", "--field-context-separator",
                "--field-match-separator", "--hyperlink-format", "--max-columns",
                "--path-separator", "--replace", "--sort", "--sortr", "--generate",
            }
            long_pattern_flags = {"--regexp"}
            long_file_flags = {"--file", "--ignore-file", "--in", "--in0"}
            short_value_chars = {"A", "B", "C", "d", "E", "g", "G", "j", "M", "m", "r", "t", "T"}
            blocked_long_flags = {
                "--hidden", "--unrestricted", "--follow", "--no-ignore", "--no-ignore-dot",
                "--no-ignore-global", "--no-ignore-parent", "--no-ignore-vcs",
                "--no-ignore-files", "--no-ignore-messages", "--binary", "--text",
            }
            blocked_short_chars = {".", "u", "L", "a"}
        else:
            long_value_flags = {
                "--after-context", "--before-context", "--context", "--max-count",
                "--devices", "--binary-files", "--label",
                "--include", "--exclude", "--exclude-dir",
            }
            long_pattern_flags = {"--regexp"}
            long_file_flags = {"--file", "--exclude-from"}
            short_value_chars = {"A", "B", "C", "m", "D"}
            blocked_long_flags = {"--recursive", "--dereference-recursive", "--directories"}
            blocked_short_chars = {"r", "R", "d"}
        for argument in tokens[1:]:
            if expect_mode == "file":
                checked_files.append(argument)
                expect_mode = None
                continue
            if expect_mode in {"arg", "pattern"}:
                expect_mode = None
                continue
            if parsing_options and argument == "--":
                parsing_options = False
                continue
            if parsing_options and argument.startswith("--"):
                opt, has_eq, val = argument.partition("=")
                if opt in blocked_long_flags:
                    return False
                if is_rg and opt == "--files":
                    has_pattern = True
                    files_mode = True
                elif opt in long_pattern_flags:
                    has_pattern = True
                    if not has_eq:
                        expect_mode = "pattern"
                elif opt in long_file_flags:
                    if opt == "--file":
                        has_pattern = True
                    if has_eq:
                        checked_files.append(val)
                    else:
                        expect_mode = "file"
                elif opt in long_value_flags and not has_eq:
                    expect_mode = "arg"
                continue
            if parsing_options and argument.startswith("-") and argument != "-":
                for idx, ch in enumerate(argument[1:], start=1):
                    if ch in blocked_short_chars:
                        return False
                    rest = argument[idx + 1 :]
                    if ch == "e":
                        has_pattern = True
                        if not rest:
                            expect_mode = "pattern"
                        break
                    if ch == "f":
                        has_pattern = True
                        if rest:
                            checked_files.append(rest)
                        else:
                            expect_mode = "file"
                        break
                    if ch in short_value_chars:
                        if not rest:
                            expect_mode = "arg"
                        break
                continue
            positionals.append(argument)
        if expect_mode is not None:
            return False
        if not has_pattern and not positionals:
            return False
        paths = positionals if has_pattern else positionals[1:]
        if not paths and (files_mode or not piped_stdin):
            return False
        return all(Guard._is_safe_remote_path(item) for item in [*paths, *checked_files])

    @staticmethod
    def _journalctl_is_read_only(tokens: list[str]) -> bool:
        blocked_long_flags = {
            "--file", "--directory", "--root", "--image", "--image-policy",
            "--machine", "--cursor-file", "--flush", "--relinquish-var",
            "--smart-relinquish-var", "--sync", "--rotate", "--vacuum-size",
            "--vacuum-time", "--vacuum-files", "--update-catalog",
            "--setup-keys", "--verify-key",
        }
        long_value_flags = {
            "--unit", "--user-unit", "--lines", "--priority", "--since", "--until",
            "--boot", "--output", "--output-fields", "--facility", "--identifier",
            "--grep", "--cursor", "--after-cursor", "--namespace", "--invocation",
        }
        blocked_short_chars = {"D", "M"}
        short_value_chars = {"u", "n", "p", "S", "U", "b", "o", "t", "g", "c", "F"}
        parsing_options = True
        expect_value = False
        for argument in tokens[1:]:
            if expect_value:
                expect_value = False
                continue
            if parsing_options and argument == "--":
                parsing_options = False
                continue
            if parsing_options and argument.startswith("--"):
                opt, has_eq, _ = argument.partition("=")
                if opt in blocked_long_flags:
                    return False
                if not has_eq and opt in long_value_flags:
                    expect_value = True
                continue
            if parsing_options and argument.startswith("-") and argument != "-":
                for idx, ch in enumerate(argument[1:], start=1):
                    if ch in blocked_short_chars:
                        return False
                    if ch in short_value_chars:
                        if idx == len(argument) - 1:
                            expect_value = True
                        break
                continue
            if WorkspaceManager.is_sensitive(Path(argument)):
                return False
        return not expect_value

    @staticmethod
    def _remote_file_reader_is_read_only(tokens: list[str], *, require_path: bool, value_flags: set[str]) -> bool:
        short_value_chars = {flag[1:] for flag in value_flags if flag.startswith("-") and not flag.startswith("--") and len(flag) == 2}
        return Guard._remote_path_command_is_read_only(
            tokens,
            require_path=require_path,
            value_flags=value_flags,
            short_value_chars=short_value_chars,
        )

    @staticmethod
    def _cat_is_read_only(tokens: list[str], remote: bool) -> bool:
        if not remote:
            return True
        return Guard._remote_path_command_is_read_only(tokens, require_path=True)

    @staticmethod
    def _tokenize_shell(command: str) -> list[tuple[str, bool]] | None:
        if not command.strip() or len(command) > 8000:
            return None
        if any(marker in command for marker in ("$", chr(96), chr(10), chr(13))):
            return None
        tokens: list[tuple[str, bool]] = []
        buf: list[str] = []
        in_token = False
        quote: str | None = None
        index = 0
        length = len(command)
        multi_ops = (";;&", "<<<", "&>>", "&&", "||", ";;", ";&", "|&", ">>", "<<", ">&", "<&", "<>", ">|", "&>")

        def flush_word() -> None:
            nonlocal in_token
            if in_token:
                tokens.append(("".join(buf), False))
                buf.clear()
                in_token = False

        while index < length:
            ch = command[index]
            if quote == "'":
                if ch == "'":
                    quote = None
                else:
                    buf.append(ch)
                index += 1
                continue
            if quote == '"':
                if ch == '"':
                    quote = None
                    index += 1
                elif ch == "\\":
                    if index + 1 >= length:
                        return None
                    nxt = command[index + 1]
                    if nxt in ('"', "\\"):
                        buf.append(nxt)
                    else:
                        buf.append("\\")
                        buf.append(nxt)
                    index += 2
                else:
                    buf.append(ch)
                    index += 1
                continue
            if ch.isspace():
                flush_word()
                index += 1
            elif ch == "'":
                quote = "'"
                in_token = True
                index += 1
            elif ch == '"':
                quote = '"'
                in_token = True
                index += 1
            elif ch == "\\":
                if index + 1 >= length:
                    return None
                buf.append(command[index + 1])
                in_token = True
                index += 2
            elif ch in "()":
                return None
            elif ch in ";&|<>":
                flush_word()
                matched = next((op for op in multi_ops if command.startswith(op, index)), ch)
                tokens.append((matched, True))
                index += len(matched)
            else:
                buf.append(ch)
                in_token = True
                index += 1
        if quote is not None:
            return None
        flush_word()
        return tokens

    @staticmethod
    def command_is_read_only(
        command: str,
        allowed_heads: set[str] | None = None,
        *,
        remote: bool = False,
        allow_systemctl: bool = False,
        separators: set[str] | None = None,
    ) -> bool:
        tokens = Guard._tokenize_shell(command)
        if not tokens:
            return False

        allowed_separators = separators if separators is not None else Guard.SHELL_SEPARATORS
        commands: list[tuple[list[str], bool]] = []
        current: list[str] = []
        prev_op: str | None = None
        for token, is_operator in tokens:
            if is_operator:
                if token not in allowed_separators or not current:
                    return False
                commands.append((current, prev_op in {"|", "|&"}))
                current = []
                prev_op = token
            else:
                current.append(token)
        if not current:
            return False
        commands.append((current, prev_op in {"|", "|&"}))

        heads = allowed_heads if allowed_heads is not None else Guard.READ_ONLY_COMMANDS
        for arguments, piped_stdin in commands:
            cmd = arguments[0]
            if "/" in cmd:
                if os.path.dirname(cmd) not in Guard.TRUSTED_BIN_DIRS:
                    return False
                name = cmd.rsplit("/", 1)[-1]
            else:
                name = cmd
            if name == "git":
                if not Guard._git_is_read_only(arguments, remote=remote):
                    return False
            elif name == "find":
                find_ok = Guard._remote_find_is_read_only(arguments) if remote else Guard._find_is_read_only(arguments)
                if name not in heads or not find_ok:
                    return False
            elif name == "rg":
                rg_ok = (
                    Guard._remote_search_is_read_only(arguments, is_rg=True, piped_stdin=piped_stdin)
                    if remote
                    else Guard._rg_is_read_only(arguments)
                )
                if name not in heads or not rg_ok:
                    return False
            elif remote and name in {"grep", "egrep", "fgrep"}:
                if name not in heads or not Guard._remote_search_is_read_only(arguments, is_rg=False, piped_stdin=piped_stdin):
                    return False
            elif name == "tree":
                tree_ok = Guard._tree_is_read_only(arguments) and (
                    not remote
                    or Guard._remote_path_command_is_read_only(
                        arguments,
                        require_path=False,
                        value_flags={"--charset", "--sort", "--timefmt"},
                        short_value_chars={"L", "P", "I", "T", "H", "o"},
                    )
                )
                if name not in heads or not tree_ok:
                    return False
            elif name == "cat":
                if name not in heads or not Guard._cat_is_read_only(arguments, remote):
                    return False
            elif remote and name in {"head", "tail"}:
                if name not in heads or not Guard._remote_path_command_is_read_only(
                    arguments, require_path=False, value_flags={"--lines", "--bytes"}, short_value_chars={"n", "c"}
                ):
                    return False
            elif remote and name == "ls":
                if name not in heads or not Guard._remote_path_command_is_read_only(
                    arguments,
                    require_path=False,
                    value_flags={"--width", "--tabsize", "--ignore", "--hide", "--time-style", "--sort", "--format", "--quoting-style", "--block-size"},
                    short_value_chars={"w", "T", "I"},
                ):
                    return False
            elif remote and name == "wc":
                if name not in heads or not Guard._remote_path_command_is_read_only(
                    arguments, require_path=False, file_flags={"--files0-from"}
                ):
                    return False
            elif remote and name == "stat":
                if name not in heads or not Guard._remote_path_command_is_read_only(
                    arguments, require_path=True, value_flags={"--format", "--printf"}, short_value_chars={"c"}
                ):
                    return False
            elif remote and name == "file":
                if name not in heads or not Guard._remote_path_command_is_read_only(
                    arguments,
                    require_path=True,
                    value_flags={"--exclude", "--parameter", "--separator"},
                    short_value_chars={"e", "P", "F"},
                    file_flags={"--files-from", "--magic-file"},
                    short_file_chars={"f", "m"},
                ):
                    return False
            elif remote and name == "du":
                if name not in heads or not Guard._remote_path_command_is_read_only(
                    arguments,
                    require_path=False,
                    value_flags={"--max-depth", "--block-size", "--threshold", "--time-style", "--exclude"},
                    short_value_chars={"d", "B", "t"},
                    file_flags={"--files0-from", "--exclude-from"},
                    short_file_chars={"X"},
                ):
                    return False
            elif remote and name == "date":
                if name not in heads or any(arg == "-f" or arg.startswith(("-f", "--file", "-s", "--set")) for arg in arguments[1:]):
                    return False
            elif name == "journalctl":
                if name not in heads or not Guard._journalctl_is_read_only(arguments):
                    return False
            elif name == "systemctl" and allow_systemctl:
                if len(arguments) < 2 or arguments[1] not in {"status", "is-active", "list-units"}:
                    return False
            elif name not in heads:
                return False
        return True

    @staticmethod
    def command_is_risky(command: str) -> bool:
        return not Guard.command_is_read_only(command)

    def authorize(self, tool: str, target: str, risky: bool = False) -> None:
        config = load_config()
        with self._lock:
            halted = self._halted or bool(config.get("halted"))
        if halted:
            self.ledger.record({"tool": tool, "target": target, "denied": True, "reason": "急停已启用"})
            raise GuardError("急停已启用，当前操作已阻止")
        if config.get("read_only") and tool in {"write", "edit", "bash", "restore", "extension_write", "remote_write"}:
            self.ledger.record({"tool": tool, "target": target, "denied": True, "reason": "只读保护已启用"})
            raise GuardError("只读保护已启用，当前操作已阻止")

        mode = config.get("approval_mode", "auto")
        needs_approval = mode == "ask" and tool in {"write", "edit", "bash", "restore", "extension_write", "remote_write"}
        needs_approval = needs_approval or (mode == "auto" and risky)
        if mode == "bypass" or not needs_approval:
            return
        session_key = self._session_key(tool, target)
        with self._lock:
            if session_key in self._session_allowed:
                return
        self._wait_for_approval(tool, target)

    def _wait_for_approval(self, tool: str, target: str) -> None:
        approval_id = uuid.uuid4().hex
        waiter = threading.Event()
        request = {
            "id": approval_id,
            "created_at": time.time(),
            "tool": tool,
            "target": target[:1000],
            "event": waiter,
            "decision": None,
            "reason": "",
        }
        with self._lock:
            self._pending[approval_id] = request
        self.events.publish({"type": "approval", "approval": {key: value for key, value in request.items() if key not in {"event", "decision"}}})
        approved = waiter.wait(self.timeout)
        with self._lock:
            resolved = self._pending.pop(approval_id, None)
        decision = resolved.get("decision") if resolved else None
        if not approved or not resolved or decision not in {"allow", "allow_session"}:
            reason = (resolved or {}).get("reason") or "审批超时或被拒绝"
            self.ledger.record({"tool": tool, "target": target, "denied": True, "reason": reason})
            raise GuardError(f"操作未获批准：{reason}")
        if decision == "allow_session":
            with self._lock:
                self._session_allowed.add(self._session_key(tool, target))

    def resolve_approval(self, approval_id: str, decision: str, reason: str = "") -> bool:
        if decision not in {"allow", "allow_session", "deny"}:
            raise ValueError("审批决定无效")
        with self._lock:
            request = self._pending.get(approval_id)
            if not request:
                return False
            request["decision"] = decision
            request["reason"] = reason.strip()[:300]
            request["event"].set()
        self.events.publish({"type": "approval_resolved", "id": approval_id, "decision": decision, "reason": reason.strip()[:300]})
        return True
