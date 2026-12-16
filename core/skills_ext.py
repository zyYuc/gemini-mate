"""Skill 目录管理与外部 MCP（stdio / http）插线板。"""

from __future__ import annotations

import base64
import collections
import hashlib
import html
import ipaddress
import json
import os
import pwd
import queue
import re
import secrets
import shlex
import shutil
import signal
import socket
import stat
import subprocess
import tarfile
import tempfile
import threading
import time
try:
    import tomllib  # type: ignore[import-not-found]
except ModuleNotFoundError:  # pragma: no cover (Python < 3.11)
    tomllib = None  # type: ignore[assignment]
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

from .storage import data_root, load_json, save_json


SKILL_NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
SERVER_NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
NO_PROXY_HOSTS = "127.0.0.1,localhost,::1,100.64.0.0/10,192.168.0.0/16"
URL_SECRET_PARAM_RE = re.compile(r"(key|token|secret|pass|pwd|auth)", re.IGNORECASE)


def _shorten_home(path: Path) -> str:
    home = Path.home()
    for base in (home, home.resolve(strict=False)):
        try:
            rel = path.relative_to(base)
            return "~" if str(rel) == "." else f"~/{rel.as_posix()}"
        except ValueError:
            pass
    try:
        rel = path.resolve(strict=False).relative_to(home.resolve(strict=False))
        return "~" if str(rel) == "." else f"~/{rel.as_posix()}"
    except ValueError:
        return str(path)


def _infer_agent_label(path: Path) -> str:
    lower = str(path).lower()
    mapping = [
        ("antigravity", "Antigravity"),
        (".claude", "Claude"),
        ("claude", "Claude Desktop"),
        (".codex", "Codex"),
        (".gemini", "Gemini"),
        (".cursor", "Cursor"),
        ("windsurf", "Windsurf"),
        (".zcode", "ZCode"),
        ("magpie", "Magpie"),
        (".agents", "Agents"),
    ]
    for token, label in mapping:
        if token in lower:
            return label
    return path.name or "Agent"


def _mask_url_secrets(url: str) -> str:
    text = str(url or "").strip()
    if not text:
        return ""
    try:
        parsed = urllib.parse.urlsplit(text)
    except ValueError:
        return text
    if not parsed.query:
        return text
    parts: list[str] = []
    for key, val in urllib.parse.parse_qsl(parsed.query, keep_blank_values=True):
        escaped_key = urllib.parse.quote(key, safe="-_.~")
        if val and URL_SECRET_PARAM_RE.search(key):
            prefix = val[:6] if len(val) > 8 else val[:2]
            parts.append(f"{escaped_key}={prefix}***")
        elif val:
            parts.append(f"{escaped_key}={urllib.parse.quote(val, safe='-_.~')}")
        else:
            parts.append(escaped_key)
    return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path, "&".join(parts), parsed.fragment))


def _safe_child_env() -> dict[str, str]:
    try:
        real_home = pwd.getpwuid(os.getuid()).pw_dir
    except KeyError:
        real_home = str(Path.home())
    env = {key: value for key, value in os.environ.items() if not key.startswith("GEMINIMATE_")}
    env["HOME"] = real_home
    env["NO_PROXY"] = NO_PROXY_HOSTS
    env["no_proxy"] = NO_PROXY_HOSTS
    return env


def _is_local_or_private_url(url: str) -> bool:
    try:
        host = (urllib.parse.urlsplit(url).hostname or "").strip().lower()
    except ValueError:
        return False
    if host in {"localhost", "127.0.0.1", "::1", "0.0.0.0"} or host.endswith((".local", ".ts.net")):
        return True
    try:
        address = ipaddress.ip_address(host)
        return (
            address.is_loopback
            or address.is_private
            or address.is_link_local
            or address in ipaddress.ip_network("100.64.0.0/10")
        )
    except ValueError:
        return False


def _has_dead_local_proxy() -> bool:
    for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        raw = os.environ.get(key, "").strip()
        if not raw:
            continue
        try:
            parsed = urllib.parse.urlsplit(raw if "://" in raw else f"http://{raw}")
            host = (parsed.hostname or "").lower()
            port = parsed.port
        except ValueError:
            continue
        if host in {"127.0.0.1", "localhost", "::1"} and port:
            try:
                with socket.create_connection((host, int(port)), timeout=0.2):
                    pass
            except OSError:
                return True
    return False


def _build_url_opener(url: str) -> urllib.request.OpenerDirector:
    if _is_local_or_private_url(url):
        return urllib.request.build_opener(urllib.request.ProxyHandler({}))
    if _has_dead_local_proxy():
        sys_fn = getattr(urllib.request, "getproxies_macosx_sysconf", None)
        sys_proxies = sys_fn() if callable(sys_fn) else {}
        return urllib.request.build_opener(urllib.request.ProxyHandler(sys_proxies if isinstance(sys_proxies, dict) else {}))
    return urllib.request.build_opener()


def _resolve_oauth_bearer(
    cfg: dict[str, Any],
    on_refresh: Callable[[dict[str, Any]], None] | None = None,
) -> str | None:
    oauth = cfg.get("oauth")
    if not isinstance(oauth, dict):
        return None
    token = str(oauth.get("access_token") or "").strip()
    if not token:
        return None
    expires_at = oauth.get("expires_at")
    refresh_token = str(oauth.get("refresh_token") or "").strip()
    token_endpoint = str(oauth.get("token_endpoint") or "").strip()
    if isinstance(expires_at, (int, float)) and expires_at > 0 and time.time() >= float(expires_at) - 60:
        if refresh_token and token_endpoint:
            form: dict[str, str] = {
                "grant_type": "refresh_token",
                "refresh_token": refresh_token,
            }
            cid = str(oauth.get("client_id") or cfg.get("oauth_client_id") or "").strip()
            csec = str(cfg.get("oauth_client_secret") or oauth.get("client_secret") or "").strip()
            if cid:
                form["client_id"] = cid
            if csec:
                form["client_secret"] = csec
            body = urllib.parse.urlencode(form).encode("utf-8")
            req = urllib.request.Request(
                token_endpoint,
                data=body,
                headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
                method="POST",
            )
            try:
                with _build_url_opener(token_endpoint).open(req, timeout=15.0) as resp:
                    refreshed = json.loads(resp.read().decode("utf-8", errors="replace"))
                if isinstance(refreshed, dict) and refreshed.get("access_token"):
                    updated = dict(oauth)
                    updated["access_token"] = str(refreshed["access_token"])
                    if refreshed.get("refresh_token"):
                        updated["refresh_token"] = str(refreshed["refresh_token"])
                    exp_in = refreshed.get("expires_in")
                    if isinstance(exp_in, (int, float)) and exp_in > 0:
                        updated["expires_at"] = time.time() + float(exp_in)
                    cfg["oauth"] = updated
                    if on_refresh is not None:
                        on_refresh(updated)
                    return updated["access_token"]
            except Exception:
                return token
    return token


def _truncate_word_boundary(text: str, limit: int) -> str:
    cleaned = " ".join(str(text or "").split()).strip()
    if limit <= 0 or len(cleaned) <= limit:
        return cleaned
    if limit <= 3:
        return cleaned[:limit]
    cut = cleaned[: limit - 1]
    if " " in cut:
        head = cut.rsplit(" ", 1)[0].strip()
        if len(head) >= max(8, limit // 2):
            cut = head
    return cut.rstrip(" ,;:.-") + "…"


def _parse_skill_frontmatter(skill_md: Path, fallback_name: str) -> tuple[str, str]:
    try:
        text = skill_md.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return fallback_name, ""
    name = fallback_name
    description = ""
    lines = text.splitlines()
    if lines and lines[0].strip() == "---":
        fm_lines: list[str] = []
        for line in lines[1:80]:
            if line.strip() == "---":
                break
            fm_lines.append(line)
        idx = 0
        while idx < len(fm_lines):
            line = fm_lines[idx]
            stripped_line = line.lstrip()
            indent = len(line) - len(stripped_line)
            if indent == 0 and ":" in stripped_line:
                key, _, value = stripped_line.partition(":")
                cleaned_key = key.strip().lower()
                raw_val = value.strip()
                if raw_val in {">", ">-", ">+", "|", "|-", "|+"}:
                    block_parts: list[str] = []
                    idx += 1
                    while idx < len(fm_lines):
                        nxt = fm_lines[idx]
                        nxt_stripped = nxt.strip()
                        if not nxt_stripped:
                            idx += 1
                            continue
                        if len(nxt) - len(nxt.lstrip()) == 0:
                            break
                        block_parts.append(nxt_stripped)
                        idx += 1
                    cleaned_val = " ".join(block_parts).strip()
                else:
                    cleaned_val = raw_val.strip('"').strip("'")
                    idx += 1
                    while idx < len(fm_lines):
                        nxt = fm_lines[idx]
                        nxt_stripped = nxt.strip()
                        if not nxt_stripped:
                            idx += 1
                            continue
                        if len(nxt) - len(nxt.lstrip()) == 0:
                            break
                        cleaned_val = (cleaned_val + " " + nxt_stripped).strip()
                        idx += 1
                if cleaned_key == "name" and cleaned_val:
                    name = cleaned_val[:80]
                elif cleaned_key == "description" and cleaned_val:
                    description = _truncate_word_boundary(cleaned_val, 240)
            else:
                idx += 1
    if not description:
        in_fm = bool(lines and lines[0].strip() == "---")
        for line in lines[1 if in_fm else 0 :]:
            stripped = line.strip()
            if in_fm:
                if stripped == "---":
                    in_fm = False
                continue
            if stripped and not stripped.startswith(("---", "#")):
                description = _truncate_word_boundary(stripped, 200)
                break
    return name, description


class SkillsManager:
    """扫描、开关、新建并编辑标准目录与工作区内的 Skill。"""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.custom_dir = data_root() / "skills"
        self.state_path = data_root() / "skills_state.json"
        state = load_json(self.state_path, {"disabled": []})
        self._disabled: set[str] = set(state.get("disabled", []) if isinstance(state, dict) else [])
        self._discover_cache: tuple[Any, dict[str, dict[str, Any]]] | None = None

    def _save_state(self) -> None:
        save_json(self.state_path, {"disabled": sorted(self._disabled)})

    @staticmethod
    def _should_scan_host_roots() -> bool:
        if os.environ.get("GEMINIMATE_SKILL_ROOTS") is not None:
            return True
        env_home = os.environ.get("GEMINIMATE_HOME")
        if not env_home:
            return True
        default_home = (Path.home() / ".gemini-mate").resolve(strict=False)
        return Path(env_home).expanduser().resolve(strict=False) == default_home

    def _roots(self, workspace_root: Path | None) -> list[tuple[Path, str, str]]:
        roots: list[tuple[Path, str, str]] = [(self.custom_dir, "custom", "GeminiMate")]
        env_roots = os.environ.get("GEMINIMATE_SKILL_ROOTS")
        if env_roots is not None:
            for entry in env_roots.split(os.pathsep):
                if entry.strip():
                    path = Path(entry).expanduser()
                    roots.append((path, _shorten_home(path), _infer_agent_label(path)))
        elif self._should_scan_host_roots():
            home = Path.home()
            roots.extend([
                (home / ".agents" / "skills", "~/.agents/skills", "Agents"),
                (home / ".claude" / "skills", "~/.claude/skills", "Claude"),
                (home / ".codex" / "skills", "~/.codex/skills", "Codex"),
                (home / ".gemini" / "skills", "~/.gemini/skills", "Gemini"),
                (home / ".gemini" / "config" / "skills", "~/.gemini/config/skills", "Gemini"),
                (home / ".cursor" / "skills", "~/.cursor/skills", "Cursor"),
                (home / ".windsurf" / "skills", "~/.windsurf/skills", "Windsurf"),
                (home / ".zcode" / "skills", "~/.zcode/skills", "ZCode"),
                (home / ".config" / "magpie" / "library" / "skills", "~/.config/magpie/library/skills", "Magpie"),
            ])
        if workspace_root is not None and workspace_root.is_dir():
            roots.extend([
                (workspace_root / ".skills", ".skills", "Workspace"),
                (workspace_root / ".agents" / "skills", ".agents/skills", "Workspace"),
                (workspace_root / ".claude" / "skills", ".claude/skills", "Workspace"),
            ])
        return roots

    def discover(self, workspace_root: Path | None) -> dict[str, dict[str, Any]]:
        with self._lock:
            roots = self._roots(workspace_root)
            root_entries: list[tuple[Path, Path, str, str]] = []
            root_sigs: list[tuple[Any, ...]] = []
            seen_dirs: set[tuple[Path, str]] = set()
            for root, source_label, agent_tag in roots:
                try:
                    resolved_root = root.resolve(strict=False)
                    if (resolved_root, agent_tag) in seen_dirs:
                        continue
                    root_stat = root.stat()
                except OSError:
                    continue
                if not stat.S_ISDIR(root_stat.st_mode):
                    continue
                seen_dirs.add((resolved_root, agent_tag))
                child_sigs: list[tuple[Any, ...]] = []
                try:
                    with os.scandir(root) as entries:
                        for entry in entries:
                            if entry.name.startswith("."):
                                continue
                            try:
                                entry_stat = entry.stat(follow_symlinks=False)
                                dir_stat = entry.stat(follow_symlinks=True) if stat.S_ISLNK(entry_stat.st_mode) else entry_stat
                                if not stat.S_ISDIR(dir_stat.st_mode):
                                    continue
                                md_path = Path(entry.path) / "SKILL.md"
                                try:
                                    md_stat = md_path.stat()
                                    if stat.S_ISREG(md_stat.st_mode):
                                        md_sig = (md_stat.st_ino, md_stat.st_mtime_ns, md_stat.st_size)
                                    else:
                                        md_sig = (-1, -1, -1)
                                except OSError:
                                    md_sig = (-1, -1, -1)
                                child_sigs.append((entry.name, entry_stat.st_mtime_ns, dir_stat.st_ino, dir_stat.st_mtime_ns, *md_sig))
                            except OSError:
                                continue
                except OSError:
                    continue
                child_sigs.sort()
                root_entries.append((root, resolved_root, source_label, agent_tag))
                root_sigs.append((str(resolved_root), source_label, agent_tag, root_stat.st_mtime_ns, tuple(child_sigs)))
            signature = tuple(root_sigs)
            if self._discover_cache is not None and self._discover_cache[0] == signature:
                return {
                    name: {**item, "agents": list(item["agents"]), "enabled": name not in self._disabled}
                    for name, item in self._discover_cache[1].items()
                }

            skills: dict[str, dict[str, Any]] = {}
            for root, _, source_label, agent_tag in root_entries:
                try:
                    children = sorted(root.iterdir(), key=lambda item: item.name.lower())
                except OSError:
                    continue
                for child in children:
                    if child.name.startswith(".") or not child.is_dir():
                        continue
                    skill_md = child / "SKILL.md"
                    if not skill_md.is_file():
                        continue
                    linked_from = ""
                    if child.is_symlink():
                        try:
                            linked_from = _shorten_home(skill_md.resolve().parent)
                        except OSError:
                            linked_from = ""
                    elif source_label == "custom" and (child / ".gm_origin.json").is_file():
                        meta = load_json(child / ".gm_origin.json", {})
                        if isinstance(meta, dict) and meta.get("origin"):
                            linked_from = str(meta["origin"])[:160]
                    if child.name in skills:
                        existing = skills[child.name]
                        if agent_tag not in existing["agents"]:
                            existing["agents"].append(agent_tag)
                        if linked_from and not existing.get("linked_from"):
                            existing["linked_from"] = linked_from
                        continue
                    title, description = _parse_skill_frontmatter(skill_md, child.name)
                    try:
                        resolved_md = str(skill_md.resolve())
                    except OSError:
                        resolved_md = str(skill_md)
                    skills[child.name] = {
                        "name": child.name,
                        "title": title,
                        "description": description,
                        "source": source_label,
                        "agents": [agent_tag],
                        "linked_from": linked_from,
                        "path": resolved_md,
                        "custom": source_label == "custom",
                        "enabled": child.name not in self._disabled,
                    }
            prefix_counts: collections.Counter[str] = collections.Counter()
            prefixes: dict[str, str] = {}
            for name in skills:
                head = re.split(r"[-_]", name, maxsplit=1)[0].lower()
                if len(head) >= 2 and head != name.lower():
                    prefixes[name] = head
                    prefix_counts[head] += 1
            for name, item in skills.items():
                head = prefixes.get(name, "")
                item["group"] = head if head and prefix_counts[head] >= 2 else "general"
            self._discover_cache = (
                signature,
                {name: {**item, "agents": list(item["agents"])} for name, item in skills.items()},
            )
            return skills

    def list_skills(self, workspace_root: Path | None) -> list[dict[str, Any]]:
        with self._lock:
            return list(self.discover(workspace_root).values())

    def enabled_skills(self, workspace_root: Path | None) -> list[dict[str, Any]]:
        return [item for item in self.list_skills(workspace_root) if item.get("enabled")]

    def search_skills(self, workspace_root: Path | None, query: str = "", group: str = "", limit: int = 20) -> list[dict[str, Any]]:
        q = str(query or "").strip().lower()
        grp = str(group or "").strip().lower()
        cap = max(1, min(100, int(limit or 20)))
        matches: list[dict[str, Any]] = []
        for item in self.enabled_skills(workspace_root):
            if grp and str(item.get("group") or "").lower() != grp:
                continue
            if q:
                haystack = " ".join([
                    str(item.get("name") or ""),
                    str(item.get("title") or ""),
                    str(item.get("description") or ""),
                    str(item.get("group") or ""),
                ]).lower()
                if q not in haystack:
                    continue
            matches.append({
                "name": item["name"],
                "title": item.get("title") or item["name"],
                "group": item.get("group") or "general",
                "description": _truncate_word_boundary(str(item.get("description") or ""), 120),
            })
            if len(matches) >= cap:
                break
        return matches

    def catalog_summary(
        self,
        workspace_root: Path | None,
        pinned_names: set[str] | None = None,
        max_chars: int = 1200,
        items: list[dict[str, Any]] | None = None,
    ) -> str:
        items = items if items is not None else self.enabled_skills(workspace_root)
        if not items:
            return ""
        pinned = pinned_names or set()
        lines: list[str] = ["已启用技能（按需调用 skills(action=\"read\"|\"search\")）："]
        used = len(lines[0])
        shown_names: set[str] = set()

        def try_add(entry_line: str, names_covered: list[str]) -> bool:
            nonlocal used
            cost = len(entry_line) + 1
            if used + cost > max_chars:
                return False
            lines.append(entry_line)
            used += cost
            shown_names.update(names_covered)
            return True

        pinned_items = [it for it in items if it["name"] in pinned]
        for it in pinned_items:
            desc = _truncate_word_boundary(str(it.get("description") or ""), 56)
            line = f"- {it['name']}: {desc}" if desc else f"- {it['name']}"
            try_add(line, [it["name"]])

        remaining = [it for it in items if it["name"] not in shown_names]
        grouped: dict[str, list[dict[str, Any]]] = {}
        standalone: list[dict[str, Any]] = []
        for it in remaining:
            grp = str(it.get("group") or "general")
            if grp != "general":
                grouped.setdefault(grp, []).append(it)
            else:
                standalone.append(it)

        for grp, members in sorted(grouped.items(), key=lambda kv: (-len(kv[1]), kv[0])):
            if len(members) == 1:
                standalone.append(members[0])
                continue
            member_names = [m["name"] for m in members]
            prefix = member_names[0][: len(grp) + 1]
            preview_names = member_names[:5]
            if all(name.startswith(prefix) for name in preview_names):
                tails = ", ".join(name[len(prefix) :] for name in preview_names)
                preview = f"{prefix}{{{tails}}}"
            else:
                preview = ", ".join(preview_names)
            if len(members) > 5:
                preview += "…"
            line = f'- [{grp} 组 · {len(members)} 项] {preview}（用 search 查看全名，group="{grp}"）'
            if not try_add(line, member_names):
                break

        for it in sorted(standalone, key=lambda x: x["name"]):
            if it["name"] in shown_names:
                continue
            desc = _truncate_word_boundary(str(it.get("description") or ""), 56)
            line = f"- {it['name']}: {desc}" if desc else f"- {it['name']}"
            if not try_add(line, [it["name"]]):
                break

        hidden_count = len(items) - len(shown_names)
        if hidden_count > 0:
            lines.append(f"- ……另有 {hidden_count} 项可用 skills(action=\"search\") 按关键词查找")
        return "\n".join(lines)

    def set_enabled(self, name: str, enabled: bool) -> dict[str, Any]:
        with self._lock:
            if enabled:
                self._disabled.discard(name)
            else:
                self._disabled.add(name)
            self._save_state()
            return {"name": name, "enabled": bool(enabled)}

    def batch_set_enabled(self, names: list[str], enabled: bool) -> dict[str, Any]:
        cleaned = [str(name).strip() for name in names if str(name).strip()]
        with self._lock:
            for name in cleaned:
                if enabled:
                    self._disabled.discard(name)
                else:
                    self._disabled.add(name)
            self._save_state()
            return {"count": len(cleaned), "enabled": bool(enabled)}

    def read_skill(self, workspace_root: Path | None, name: str, include_disabled: bool = False) -> dict[str, Any]:
        with self._lock:
            skills = self.discover(workspace_root)
        info = skills.get(name)
        if info is None and name:
            matches = [
                item for full_name, item in skills.items()
                if (include_disabled or item["enabled"]) and full_name.endswith((f"-{name}", f"_{name}"))
            ]
            if len(matches) > 1:
                names = "、".join(item["name"] for item in matches)
                raise ValueError(f"技能短名 {name} 不唯一，请使用完整名称（{names}）")
            if matches:
                info = matches[0]
        if not info:
            raise ValueError(f"找不到技能：{name}")
        if not include_disabled and not info["enabled"]:
            raise PermissionError(f"技能 {name} 已被禁用")
        content = Path(info["path"]).read_text(encoding="utf-8", errors="replace")
        return {**info, "content": content}

    def save_skill(self, name: str, description: str, content: str, title: str | None = None) -> dict[str, Any]:
        cleaned_name = str(name or "").strip()
        if not SKILL_NAME_RE.match(cleaned_name):
            raise ValueError("技能名称只能包含 1-64 位字母、数字、下划线或短横线")
        body = str(content or "").strip()
        if not body:
            raise ValueError("SKILL.md 正文不能为空")
        desc = " ".join(str(description or "").splitlines()).strip() or f"Skill {cleaned_name}"
        if body.startswith("---\n") or body.startswith("---\r\n"):
            document = body + ("\n" if not body.endswith("\n") else "")
        else:
            document = f"---\nname: {title or cleaned_name}\ndescription: {desc}\n---\n\n{body}\n"
        self.custom_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        skill_dir = self.custom_dir / cleaned_name
        skill_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        md_path = skill_dir / "SKILL.md"
        md_path.write_text(document, encoding="utf-8")
        md_path.chmod(0o600)
        with self._lock:
            self._disabled.discard(cleaned_name)
            self._save_state()
            self._discover_cache = None
        parsed_title, parsed_desc = _parse_skill_frontmatter(md_path, cleaned_name)
        return {
            "name": cleaned_name,
            "title": parsed_title,
            "description": parsed_desc,
            "source": "custom",
            "path": str(md_path.resolve()),
            "custom": True,
            "enabled": True,
        }

    def delete_skill(self, name: str) -> bool:
        cleaned_name = str(name or "").strip()
        if not SKILL_NAME_RE.match(cleaned_name) or not self.custom_dir.is_dir():
            return False
        base = self.custom_dir.resolve()
        target = (base / cleaned_name).resolve(strict=False)
        if not target.is_dir() or target.parent != base:
            return False
        shutil.rmtree(target)
        with self._lock:
            self._disabled.discard(cleaned_name)
            self._save_state()
            self._discover_cache = None
        return True

    @staticmethod
    def _sanitize_skill_dir_name(raw_name: str, skill_md: Path) -> str:
        candidate = str(raw_name or "").strip()
        if candidate.lower() in {"skill", "skills", "main", "master", "head", "src", "repo", ""}:
            title, _ = _parse_skill_frontmatter(skill_md, candidate)
            if title and title.lower() not in {"skill", "skills", "main", "master", "head"}:
                candidate = title
        cleaned = re.sub(r"[^A-Za-z0-9_-]+", "-", candidate).strip("-")[:64]
        if not SKILL_NAME_RE.match(cleaned):
            cleaned = f"imported-skill-{secrets.token_hex(3)}"
        return cleaned

    @staticmethod
    def _find_skill_dirs(root: Path) -> list[Path]:
        if (root / "SKILL.md").is_file():
            return [root]
        skip = {".git", "node_modules", ".venv", "__pycache__", ".mypy_cache", ".pytest_cache", ".DS_Store"}
        found: list[Path] = []
        seen: set[Path] = set()
        candidates = [root, root / "skills", root / ".claude" / "skills", root / ".agents" / "skills"]
        for base in candidates:
            if not base.is_dir():
                continue
            try:
                children = sorted(base.iterdir(), key=lambda p: p.name.lower())
            except OSError:
                continue
            for child in children:
                if child.name in skip or child.name.startswith(".") and child.name not in {".claude", ".agents"}:
                    continue
                if child.is_dir() and (child / "SKILL.md").is_file():
                    resolved = child.resolve()
                    if resolved not in seen:
                        seen.add(resolved)
                        found.append(child)
        return found

    @staticmethod
    def _copy_skill_tree(src_dir: Path, dst_dir: Path, origin: str) -> None:
        skip = {".git", "node_modules", ".venv", "__pycache__", ".mypy_cache", ".pytest_cache", ".DS_Store"}
        src_root = src_dir.resolve()
        total_bytes = 0
        files_to_copy: list[tuple[Path, Path]] = []
        for cur_root, dirnames, filenames in os.walk(src_root, followlinks=False):
            cur_path = Path(cur_root)
            dirnames[:] = [d for d in dirnames if d not in skip and not (cur_path / d).is_symlink()]
            for fname in filenames:
                if fname in skip or fname == ".gm_origin.json":
                    continue
                fpath = cur_path / fname
                if fpath.is_symlink():
                    try:
                        resolved_target = fpath.resolve()
                        resolved_target.relative_to(src_root)
                        fpath = resolved_target
                    except Exception:
                        continue
                if not fpath.is_file():
                    continue
                try:
                    total_bytes += fpath.stat().st_size
                except OSError:
                    continue
                if total_bytes > 25 * 1024 * 1024:
                    raise ValueError("单个技能目录超过 25MB 限制，已中止导入")
                rel = (cur_path / fname).relative_to(src_root)
                files_to_copy.append((fpath, rel))

        if dst_dir.exists():
            shutil.rmtree(dst_dir)
        dst_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        for src_file, rel_path in files_to_copy:
            out_file = dst_dir / rel_path
            out_file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            shutil.copy2(src_file, out_file)
            out_file.chmod(0o600 if not os.access(src_file, os.X_OK) else 0o700)
        save_json(dst_dir / ".gm_origin.json", {"origin": origin[:160]})

    def import_from_folder(self, folder_path: str, origin_override: str | None = None) -> list[dict[str, Any]]:
        raw_text = str(folder_path or "").strip()
        if not raw_text:
            raise ValueError("请选择或输入要导入的技能文件夹路径")
        root = Path(raw_text).expanduser()
        if root.is_file() and root.name == "SKILL.md":
            root = root.parent
        if not root.is_dir():
            raise ValueError(f"找不到文件夹：{raw_text}")
        skill_dirs = self._find_skill_dirs(root)
        if not skill_dirs:
            raise ValueError("所选文件夹下未找到包含 SKILL.md 的技能目录")

        self.custom_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        imported: list[dict[str, Any]] = []
        base_custom = self.custom_dir.resolve()
        for src_dir in skill_dirs[:40]:
            skill_md = src_dir / "SKILL.md"
            name = self._sanitize_skill_dir_name(src_dir.name, skill_md)
            dst_dir = (base_custom / name).resolve(strict=False)
            if dst_dir.parent != base_custom:
                continue
            origin = origin_override or _shorten_home(src_dir)
            self._copy_skill_tree(src_dir, dst_dir, origin)
            with self._lock:
                self._disabled.discard(name)
            title, desc = _parse_skill_frontmatter(dst_dir / "SKILL.md", name)
            imported.append({
                "name": name,
                "title": title,
                "description": desc,
                "source": "custom",
                "agents": ["GeminiMate"],
                "linked_from": origin,
                "path": str((dst_dir / "SKILL.md").resolve()),
                "custom": True,
                "enabled": True,
            })
        with self._lock:
            self._save_state()
            self._discover_cache = None
        return imported

    @staticmethod
    def _parse_github_spec(raw_url: str, extra_subpath: str = "") -> tuple[str, str, str, str]:
        text = str(raw_url or "").strip()
        if not text:
            raise ValueError("请输入 GitHub 仓库地址，例如 owner/repo")
        cleaned = text.rstrip("/")
        if cleaned.startswith(("http://", "https://")):
            parsed = urllib.parse.urlsplit(cleaned)
            if (parsed.hostname or "").lower() not in {"github.com", "www.github.com"}:
                raise ValueError("当前仅支持 github.com 仓库地址")
            path_part = parsed.path.strip("/")
        elif cleaned.lower().startswith(("github.com/", "www.github.com/")):
            path_part = cleaned.split("/", 1)[1].strip("/")
        else:
            path_part = cleaned.strip("/")
        segments = [seg for seg in path_part.split("/") if seg]
        if len(segments) < 2:
            raise ValueError("GitHub 地址格式应为 owner/repo 或 github.com/owner/repo")
        owner = segments[0]
        repo = segments[1][:-4] if segments[1].endswith(".git") else segments[1]
        seg_re = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")
        if not seg_re.match(owner) or not seg_re.match(repo) or ".." in owner or ".." in repo:
            raise ValueError("GitHub owner 或仓库名不合法")
        ref = ""
        url_subpath = ""
        if len(segments) >= 4 and segments[2] in {"tree", "blob"}:
            ref = segments[3]
            if not re.match(r"^[A-Za-z0-9_./-]{1,120}$", ref) or ".." in ref:
                raise ValueError("GitHub 分支或标签名称不合法")
            rest = segments[4:]
            if segments[2] == "blob" and rest and rest[-1] == "SKILL.md":
                rest = rest[:-1]
            url_subpath = "/".join(rest)
        extra = str(extra_subpath or "").strip().strip("/")
        if extra.endswith("/SKILL.md"):
            extra = extra[:-len("/SKILL.md")].strip("/")
        subpath = extra or url_subpath
        if ".." in subpath.split("/") or subpath.startswith("/"):
            raise ValueError("子目录路径包含非法跳转")
        return owner, repo, ref, subpath

    @staticmethod
    def _github_opener() -> urllib.request.OpenerDirector:
        proxy_envs = ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy")
        if any(os.environ.get(k) for k in proxy_envs) and not _has_dead_local_proxy():
            return urllib.request.build_opener()
        sys_fn = getattr(urllib.request, "getproxies_macosx_sysconf", None)
        sys_proxies = sys_fn() if callable(sys_fn) else {}
        if isinstance(sys_proxies, dict) and sys_proxies:
            return urllib.request.build_opener(urllib.request.ProxyHandler(sys_proxies))
        for port in (7890, 7897, 1087):
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                    return urllib.request.build_opener(
                        urllib.request.ProxyHandler({"http": f"http://127.0.0.1:{port}", "https": f"http://127.0.0.1:{port}"})
                    )
            except OSError:
                continue
        return urllib.request.build_opener()

    def import_from_github(self, repo_url: str, subpath: str = "") -> list[dict[str, Any]]:
        owner, repo, ref, target_subpath = self._parse_github_spec(repo_url, subpath)
        mock_tar = os.environ.get("GEMINIMATE_GITHUB_MOCK_TARBALL")
        with tempfile.TemporaryDirectory() as tmp_str:
            tmp_dir = Path(tmp_str)
            archive_path = tmp_dir / "repo.tar.gz"
            if mock_tar:
                mock_path = Path(mock_tar)
                if not mock_path.is_file():
                    raise ValueError(f"找不到模拟仓库归档：{mock_tar}")
                shutil.copy2(mock_path, archive_path)
            else:
                refs_to_try = [ref] if ref else ["HEAD", "main", "master"]
                opener = self._github_opener()
                downloaded = False
                last_err: Exception | None = None
                for candidate_ref in refs_to_try:
                    dl_url = f"https://codeload.github.com/{owner}/{repo}/tar.gz/{urllib.parse.quote(candidate_ref)}"
                    req = urllib.request.Request(dl_url, headers={"User-Agent": "GeminiMate/1.0"}, method="GET")
                    try:
                        with opener.open(req, timeout=25.0) as resp:
                            total = 0
                            with archive_path.open("wb") as out_fp:
                                while True:
                                    chunk = resp.read(65536)
                                    if not chunk:
                                        break
                                    total += len(chunk)
                                    if total > 40 * 1024 * 1024:
                                        raise ValueError("GitHub 仓库归档超过 40MB 限制")
                                    out_fp.write(chunk)
                        downloaded = True
                        break
                    except Exception as error:
                        last_err = error
                        continue
                if not downloaded:
                    raise ValueError(f"下载 GitHub 仓库失败：{last_err}")

            extract_root = tmp_dir / "extract"
            extract_root.mkdir()
            extract_resolved = extract_root.resolve()
            unpacked_bytes = 0
            with tarfile.open(archive_path, "r:gz") as tf:
                for member in tf.getmembers():
                    if member.issym() or member.islnk() or member.isdev() or member.isfifo():
                        continue
                    rel_member = Path(member.name)
                    if rel_member.is_absolute() or ".." in rel_member.parts:
                        raise ValueError("压缩包内含非法路径成员，已拦截")
                    dest = (extract_resolved / rel_member).resolve(strict=False)
                    try:
                        dest.relative_to(extract_resolved)
                    except ValueError as error:
                        raise ValueError("压缩包路径越界，已拦截") from error
                    if member.isdir():
                        dest.mkdir(parents=True, exist_ok=True)
                    elif member.isfile():
                        unpacked_bytes += member.size
                        if unpacked_bytes > 60 * 1024 * 1024:
                            raise ValueError("解压内容超过 60MB 限制")
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        src_fp = tf.extractfile(member)
                        if src_fp is not None:
                            with src_fp, dest.open("wb") as dst_fp:
                                shutil.copyfileobj(src_fp, dst_fp)

            top_dirs = [p for p in extract_root.iterdir() if p.is_dir()]
            if not top_dirs:
                raise ValueError("GitHub 仓库压缩包为空")
            repo_root = top_dirs[0]
            scan_target = repo_root / target_subpath if target_subpath else repo_root
            resolved_target = scan_target.resolve(strict=False)
            try:
                resolved_target.relative_to(repo_root.resolve())
            except ValueError as error:
                raise ValueError("GitHub 子目录路径越界") from error
            if not resolved_target.is_dir():
                raise ValueError(f"仓库中找不到子目录：{target_subpath or '/'}")
            origin_label = f"GitHub · {owner}/{repo}" + (f"/{target_subpath}" if target_subpath else "")
            return self.import_from_folder(str(resolved_target), origin_override=origin_label)


class _StdioMcpClient:
    def __init__(self, cfg: dict[str, Any]) -> None:
        self.cfg = cfg
        self._lock = threading.RLock()
        self._proc: subprocess.Popen[str] | None = None
        self._next_id = 1
        self._tools: list[dict[str, Any]] = []
        self._initialized = False
        self.last_error: str | None = None
        self._stderr: collections.deque[str] = collections.deque(maxlen=40)

    def close(self) -> None:
        with self._lock:
            proc = self._proc
            self._proc = None
            self._initialized = False
        if proc is not None and proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except OSError:
                proc.terminate()
            try:
                proc.wait(timeout=1.5)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except OSError:
                    proc.kill()
        if proc is not None:
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                if stream is not None:
                    try:
                        stream.close()
                    except OSError:
                        pass

    def _drain_stderr(self, proc: subprocess.Popen[str]) -> None:
        if proc.stderr is None:
            return
        try:
            for line in proc.stderr:
                cleaned = line.strip()
                if cleaned:
                    self._stderr.append(cleaned[:300])
        except OSError:
            pass

    def _ensure_started(self) -> None:
        if self._proc is not None and self._proc.poll() is None and self._initialized:
            return
        self.close()
        cmd = str(self.cfg.get("command") or "").strip()
        args = [str(item) for item in (self.cfg.get("args") or []) if item is not None]
        if not cmd:
            raise ValueError("stdio MCP 缺少 command")
        env = _safe_child_env()
        for key, value in (self.cfg.get("env") or {}).items():
            if isinstance(key, str) and isinstance(value, (str, int, float, bool)):
                env[key] = str(value)
        self._stderr.clear()
        proc = subprocess.Popen(
            [cmd, *args],
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
            start_new_session=True,
        )
        self._proc = proc
        threading.Thread(target=self._drain_stderr, args=(proc,), daemon=True).start()
        try:
            self._rpc(
                "initialize",
                {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "GeminiMate", "version": "1.0.5"}},
                timeout=float(self.cfg.get("startup_timeout", 15.0)),
            )
            self._notify("notifications/initialized", {})
            self._initialized = True
            self.last_error = None
        except Exception as error:
            tail = " | ".join(list(self._stderr)[-3:])
            self.last_error = f"{error} ({tail})" if tail else str(error)
            self.close()
            raise

    def _notify(self, method: str, params: dict[str, Any]) -> None:
        assert self._proc is not None and self._proc.stdin is not None
        self._proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": method, "params": params}, ensure_ascii=False) + "\n")
        self._proc.stdin.flush()

    def _rpc(self, method: str, params: dict[str, Any], timeout: float = 30.0) -> dict[str, Any]:
        assert self._proc is not None and self._proc.stdin is not None and self._proc.stdout is not None
        request_id = self._next_id
        self._next_id += 1
        payload = json.dumps({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}, ensure_ascii=False)
        self._proc.stdin.write(payload + "\n")
        self._proc.stdin.flush()
        box: dict[str, Any] = {}
        done = threading.Event()

        def _read_loop() -> None:
            try:
                assert self._proc is not None and self._proc.stdout is not None
                while True:
                    line = self._proc.stdout.readline()
                    if not line:
                        box["err"] = RuntimeError("外部 stdio MCP 已退出")
                        break
                    stripped = line.strip()
                    if not stripped:
                        continue
                    try:
                        obj = json.loads(stripped)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(obj, dict) and obj.get("id") == request_id:
                        box["obj"] = obj
                        break
            except Exception as error:
                box["err"] = error
            finally:
                done.set()

        threading.Thread(target=_read_loop, daemon=True).start()
        if not done.wait(timeout):
            raise TimeoutError(f"外部 MCP 调用 {method} 超时")
        if "err" in box:
            raise box["err"]
        response = box.get("obj") or {}
        if response.get("error"):
            raise RuntimeError(str(response["error"]))
        return response.get("result") or {}

    def refresh_tools(self) -> list[dict[str, Any]]:
        with self._lock:
            self._ensure_started()
            result = self._rpc("tools/list", {}, timeout=float(self.cfg.get("startup_timeout", 15.0)))
            tools = [item for item in (result.get("tools") or []) if isinstance(item, dict) and item.get("name")]
            self._tools = tools
            self.last_error = None
            return list(tools)

    def cached_tools(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._tools)

    def call_tool(self, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            self._ensure_started()
            return self._rpc(
                "tools/call",
                {"name": tool_name, "arguments": arguments or {}},
                timeout=float(self.cfg.get("call_timeout", 60.0)),
            )


class _HttpMcpClient:
    def __init__(self, cfg: dict[str, Any], on_oauth_refresh: Callable[[dict[str, Any]], None] | None = None) -> None:
        self.cfg = cfg
        self._on_oauth_refresh = on_oauth_refresh
        self._lock = threading.RLock()
        self._next_id = 1
        self._session_id: str | None = None
        self._tools: list[dict[str, Any]] = []
        self.last_error: str | None = None

    def close(self) -> None:
        with self._lock:
            self._session_id = None

    def _post(self, payload: dict[str, Any], timeout: float = 30.0) -> dict[str, Any] | None:
        url = str(self.cfg.get("url") or "").strip()
        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
        for key, value in (self.cfg.get("headers") or {}).items():
            if isinstance(key, str) and isinstance(value, str):
                headers[key] = value
        if not any(k.lower() == "authorization" for k in headers):
            bearer = _resolve_oauth_bearer(self.cfg, self._on_oauth_refresh)
            if bearer:
                headers["Authorization"] = f"Bearer {bearer}"
        if self._session_id:
            headers["Mcp-Session-Id"] = self._session_id
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(url, data=body, headers=headers, method="POST")
        opener = _build_url_opener(url)
        with opener.open(request, timeout=timeout) as response:
            sid = response.headers.get("Mcp-Session-Id") or response.headers.get("mcp-session-id")
            if sid:
                self._session_id = sid.strip()
            raw = response.read().decode("utf-8", errors="replace").strip()
            if not raw:
                return None
            content_type = (response.headers.get("Content-Type") or "").lower()
            if "text/event-stream" in content_type or raw.startswith("data:") or "\ndata:" in raw:
                last_obj: dict[str, Any] | None = None
                for line in raw.splitlines():
                    if line.startswith("data:"):
                        try:
                            last_obj = json.loads(line[5:].strip())
                        except json.JSONDecodeError:
                            pass
                return last_obj
            return json.loads(raw)

    def _ensure_init(self) -> None:
        if self._session_id:
            return
        request_id = self._next_id
        self._next_id += 1
        response = self._post(
            {
                "jsonrpc": "2.0",
                "id": request_id,
                "method": "initialize",
                "params": {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "GeminiMate", "version": "1.0.5"}},
            },
            timeout=float(self.cfg.get("startup_timeout", 15.0)),
        )
        if isinstance(response, dict) and response.get("error"):
            raise RuntimeError(str(response["error"]))
        try:
            self._post({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}}, timeout=5.0)
        except Exception:
            pass

    def refresh_tools(self) -> list[dict[str, Any]]:
        with self._lock:
            try:
                self._ensure_init()
                request_id = self._next_id
                self._next_id += 1
                response = self._post(
                    {"jsonrpc": "2.0", "id": request_id, "method": "tools/list", "params": {}},
                    timeout=float(self.cfg.get("startup_timeout", 15.0)),
                ) or {}
                if response.get("error"):
                    raise RuntimeError(str(response["error"]))
                tools = [item for item in ((response.get("result") or {}).get("tools") or []) if isinstance(item, dict) and item.get("name")]
                self._tools = tools
                self.last_error = None
                return list(tools)
            except Exception as error:
                self.last_error = str(error)
                self._session_id = None
                raise

    def cached_tools(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._tools)

    def call_tool(self, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            try:
                self._ensure_init()
                request_id = self._next_id
                self._next_id += 1
                response = self._post(
                    {"jsonrpc": "2.0", "id": request_id, "method": "tools/call", "params": {"name": tool_name, "arguments": arguments or {}}},
                    timeout=float(self.cfg.get("call_timeout", 60.0)),
                ) or {}
                if response.get("error"):
                    raise RuntimeError(str(response["error"]))
                self.last_error = None
                return response.get("result") or {}
            except Exception as error:
                self.last_error = str(error)
                self._session_id = None
                raise


class _SseMcpClient:
    """兼容 Legacy MCP SSE (2024-11-05) 协议；若远端实际为 Streamable HTTP 则自动回退。"""

    def __init__(self, cfg: dict[str, Any], on_oauth_refresh: Callable[[dict[str, Any]], None] | None = None) -> None:
        self.cfg = cfg
        self._on_oauth_refresh = on_oauth_refresh
        self._lock = threading.RLock()
        self._next_id = 1
        self._tools: list[dict[str, Any]] = []
        self.last_error: str | None = None
        self._post_url: str | None = None
        self._endpoint_ready = threading.Event()
        self._stop_event = threading.Event()
        self._resp: Any = None
        self._thread: threading.Thread | None = None
        self._pending: dict[int, tuple[threading.Event, dict[str, Any]]] = {}
        self._initialized = False
        self._fallback_http: _HttpMcpClient | None = None

    def close(self) -> None:
        self._stop_event.set()
        with self._lock:
            resp = self._resp
            self._resp = None
            self._post_url = None
            self._initialized = False
            self._endpoint_ready.clear()
            fb = self._fallback_http
            self._fallback_http = None
            pending = list(self._pending.values())
            self._pending.clear()
        if resp is not None:
            try:
                resp.close()
            except Exception:
                pass
        if fb is not None:
            fb.close()
        for ev, box in pending:
            box.setdefault("err", RuntimeError("SSE 连接已关闭"))
            ev.set()

    def _auth_headers(self) -> dict[str, str]:
        headers: dict[str, str] = {}
        for key, value in (self.cfg.get("headers") or {}).items():
            if isinstance(key, str) and isinstance(value, str):
                headers[key] = value
        if not any(k.lower() == "authorization" for k in headers):
            bearer = _resolve_oauth_bearer(self.cfg, self._on_oauth_refresh)
            if bearer:
                headers["Authorization"] = f"Bearer {bearer}"
        return headers

    def _dispatch_sse_event(self, event_name: str, data_lines: list[str], base_url: str) -> None:
        data_str = "\n".join(data_lines).strip()
        if not data_str:
            return
        if event_name == "endpoint":
            self._post_url = urllib.parse.urljoin(base_url, data_str)
            self._endpoint_ready.set()
            return
        try:
            obj = json.loads(data_str)
        except json.JSONDecodeError:
            return
        if isinstance(obj, dict) and obj.get("id") is not None:
            try:
                req_id = int(obj["id"])
            except (TypeError, ValueError):
                return
            with self._lock:
                entry = self._pending.get(req_id)
            if entry is not None:
                ev, box = entry
                box["obj"] = obj
                ev.set()

    def _ensure_connected(self, timeout: float) -> bool:
        if self._fallback_http is not None:
            return False
        if self._post_url and self._thread and self._thread.is_alive():
            return True
        self.close()
        self._stop_event.clear()
        url = str(self.cfg.get("url") or "").strip()
        headers = {"Accept": "text/event-stream", "Cache-Control": "no-cache", **self._auth_headers()}
        req = urllib.request.Request(url, headers=headers, method="GET")
        try:
            resp = _build_url_opener(url).open(req, timeout=timeout)
        except urllib.error.HTTPError as error:
            if error.code in {405, 404, 400}:
                self._fallback_http = _HttpMcpClient(self.cfg, self._on_oauth_refresh)
                return False
            raise
        content_type = (resp.headers.get("Content-Type") or "").lower()
        if "application/json" in content_type and "text/event-stream" not in content_type:
            try:
                resp.close()
            except Exception:
                pass
            self._fallback_http = _HttpMcpClient(self.cfg, self._on_oauth_refresh)
            return False

        self._resp = resp

        def _reader() -> None:
            event_name = "message"
            data_lines: list[str] = []
            try:
                while not self._stop_event.is_set():
                    raw_line = resp.readline()
                    if not raw_line:
                        break
                    line = raw_line.decode("utf-8", errors="replace").rstrip("\r\n")
                    if not line:
                        if data_lines:
                            self._dispatch_sse_event(event_name, data_lines, url)
                        event_name = "message"
                        data_lines = []
                    elif line.startswith(":"):
                        continue
                    elif line.startswith("event:"):
                        event_name = line[6:].strip() or "message"
                    elif line.startswith("data:"):
                        data_lines.append(line[5:].lstrip(" "))
            except Exception:
                pass
            finally:
                with self._lock:
                    pending = list(self._pending.values())
                    self._pending.clear()
                for ev, box in pending:
                    box.setdefault("err", RuntimeError("SSE 连接已断开"))
                    ev.set()

        self._thread = threading.Thread(target=_reader, daemon=True)
        self._thread.start()
        if not self._endpoint_ready.wait(timeout):
            self.close()
            raise TimeoutError("SSE 未在超时时间内返回 endpoint 事件")
        return True

    def _rpc(self, method: str, params: dict[str, Any], timeout: float) -> dict[str, Any]:
        assert self._post_url is not None
        req_id = self._next_id
        self._next_id += 1
        ev = threading.Event()
        box: dict[str, Any] = {}
        with self._lock:
            self._pending[req_id] = (ev, box)
        try:
            headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream", **self._auth_headers()}
            payload = json.dumps({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}, ensure_ascii=False).encode("utf-8")
            req = urllib.request.Request(self._post_url, data=payload, headers=headers, method="POST")
            with _build_url_opener(self._post_url).open(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace").strip()
                if raw:
                    try:
                        direct = json.loads(raw)
                        if isinstance(direct, dict) and ("result" in direct or "error" in direct):
                            box["obj"] = direct
                            ev.set()
                    except json.JSONDecodeError:
                        pass
            if not ev.wait(timeout):
                raise TimeoutError(f"SSE MCP 调用 {method} 超时")
            if "err" in box:
                raise box["err"]
            obj = box.get("obj") or {}
            if obj.get("error"):
                raise RuntimeError(str(obj["error"]))
            return obj.get("result") or {}
        finally:
            with self._lock:
                self._pending.pop(req_id, None)

    def _notify(self, method: str, params: dict[str, Any]) -> None:
        if not self._post_url:
            return
        headers = {"Content-Type": "application/json", **self._auth_headers()}
        payload = json.dumps({"jsonrpc": "2.0", "method": method, "params": params}, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(self._post_url, data=payload, headers=headers, method="POST")
        try:
            with _build_url_opener(self._post_url).open(req, timeout=5.0):
                pass
        except Exception:
            pass

    def _ensure_init(self) -> None:
        timeout = float(self.cfg.get("startup_timeout", 15.0))
        if not self._ensure_connected(timeout):
            return
        if self._initialized:
            return
        self._rpc(
            "initialize",
            {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "GeminiMate", "version": "1.0.5"}},
            timeout=timeout,
        )
        self._notify("notifications/initialized", {})
        self._initialized = True

    def refresh_tools(self) -> list[dict[str, Any]]:
        with self._lock:
            try:
                self._ensure_init()
                if self._fallback_http is not None:
                    tools = self._fallback_http.refresh_tools()
                    self._tools = tools
                    self.last_error = None
                    return tools
                result = self._rpc("tools/list", {}, timeout=float(self.cfg.get("startup_timeout", 15.0)))
                tools = [item for item in (result.get("tools") or []) if isinstance(item, dict) and item.get("name")]
                self._tools = tools
                self.last_error = None
                return list(tools)
            except Exception as error:
                self.last_error = str(error)
                self.close()
                raise

    def cached_tools(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._tools)

    def call_tool(self, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            try:
                self._ensure_init()
                if self._fallback_http is not None:
                    res = self._fallback_http.call_tool(tool_name, arguments)
                    self.last_error = None
                    return res
                res = self._rpc(
                    "tools/call",
                    {"name": tool_name, "arguments": arguments or {}},
                    timeout=float(self.cfg.get("call_timeout", 60.0)),
                )
                self.last_error = None
                return res
            except Exception as error:
                self.last_error = str(error)
                self.close()
                raise


class ExternalMcpManager:
    """管理第三方 stdio / http / sse MCP 连接，自动扫描本机 Agent 配置、支持 OAuth 登录并防止回连自身端口。"""

    def __init__(self, reserved_ports: set[int] | None = None) -> None:
        self.config_path = data_root() / "mcp_servers.json"
        self.reserved_ports = {8890, 28890, *(reserved_ports or set())}
        self._lock = threading.RLock()
        self.servers: dict[str, dict[str, Any]] = {}
        self.clients: dict[str, _StdioMcpClient | _HttpMcpClient | _SseMcpClient] = {}
        self._oauth_pending: dict[str, dict[str, Any]] = {}
        self._load()
        self.sync_discovered(None)

    def set_reserved_ports(self, ports: set[int]) -> None:
        with self._lock:
            self.reserved_ports.update(port for port in ports if isinstance(port, int) and port > 0)

    def _should_scan_host_configs(self) -> bool:
        if os.environ.get("GEMINIMATE_MCP_DISCOVERY_PATHS") is not None:
            return True
        env_home = os.environ.get("GEMINIMATE_HOME")
        if not env_home:
            return True
        default_home = (Path.home() / ".gemini-mate").resolve(strict=False)
        return Path(env_home).expanduser().resolve(strict=False) == default_home

    def _discovery_sources(self, workspace_root: Path | None) -> list[tuple[Path, str]]:
        sources: list[tuple[Path, str]] = []
        env_paths = os.environ.get("GEMINIMATE_MCP_DISCOVERY_PATHS")
        if env_paths is not None:
            for entry in env_paths.split(os.pathsep):
                if entry.strip():
                    path = Path(entry).expanduser()
                    sources.append((path, _infer_agent_label(path)))
        elif self._should_scan_host_configs():
            home = Path.home()
            sources.extend([
                (home / ".claude.json", "Claude"),
                (home / ".claude" / "mcp.json", "Claude"),
                (home / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json", "Claude Desktop"),
                (home / ".cursor" / "mcp.json", "Cursor"),
                (home / ".codex" / "config.toml", "Codex"),
                (home / ".gemini" / "settings.json", "Gemini"),
                (home / ".gemini" / "config" / "mcp.json", "Gemini"),
                (home / ".gemini" / "antigravity" / "mcp_config.json", "Antigravity"),
                (home / ".codeium" / "windsurf" / "mcp_config.json", "Windsurf"),
                (home / ".zcode" / "mcp.json", "ZCode"),
                (home / ".zcode" / "config.json", "ZCode"),
                (home / ".config" / "magpie" / "library.json", "Magpie"),
            ])
        if workspace_root is not None and workspace_root.is_dir():
            sources.append((workspace_root / ".mcp.json", "Workspace"))
        return sources

    def _parse_mcp_file(self, path: Path) -> dict[str, dict[str, Any]]:
        if not path.is_file():
            return {}
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return {}
        data: Any = None
        if path.suffix.lower() == ".toml":
            if tomllib is None:
                return {}
            try:
                data = tomllib.loads(text)
            except Exception:
                return {}
        else:
            try:
                data = json.loads(text)
            except Exception:
                return {}
        if not isinstance(data, dict):
            return {}
        mapping: dict[str, dict[str, Any]] = {}
        for key in ("mcpServers", "mcp_servers", "servers", "mcp"):
            val = data.get(key)
            if isinstance(val, dict):
                mapping = {str(k): v for k, v in val.items() if isinstance(v, dict)}
                break
            if isinstance(val, list):
                for entry in val:
                    if not isinstance(entry, dict) or entry.get("hidden") is True:
                        continue
                    ename = str(entry.get("name") or entry.get("id") or "").strip()
                    if ename:
                        mapping[ename] = entry
                break
        if not mapping:
            return {}
        result: dict[str, dict[str, Any]] = {}
        for raw_name, raw_entry in mapping.items():
            if not isinstance(raw_entry, dict) or raw_entry.get("hidden") is True:
                continue
            name = str(raw_name).strip()
            if not SERVER_NAME_RE.match(name):
                name = re.sub(r"[^A-Za-z0-9_-]+", "-", name).strip("-")[:40]
            if not SERVER_NAME_RE.match(name):
                continue
            result[name] = raw_entry
        return result

    def _convert_entry(self, name: str, raw_entry: dict[str, Any], default_enabled: bool) -> dict[str, Any] | None:
        raw_url = str(raw_entry.get("url") or raw_entry.get("serverUrl") or raw_entry.get("httpUrl") or "").strip()
        raw_type = str(raw_entry.get("type") or raw_entry.get("transport") or "").strip().lower()
        timeout_raw = raw_entry.get("startup_timeout") or raw_entry.get("startup_timeout_sec") or raw_entry.get("timeout")
        startup_timeout: float | None = None
        if isinstance(timeout_raw, (int, float)) and 1 <= float(timeout_raw) <= 300:
            startup_timeout = float(timeout_raw)
        if raw_url:
            transport_label = "sse" if ("sse" in raw_type or "/sse" in raw_url.lower()) else "http"
            headers = {str(k): str(v) for k, v in (raw_entry.get("headers") or {}).items()} if isinstance(raw_entry.get("headers"), dict) else {}
            payload: dict[str, Any] = {
                "name": name,
                "transport": "http",
                "transport_label": transport_label,
                "enabled": default_enabled,
                "url": raw_url,
                "headers": headers,
            }
            if raw_entry.get("note"):
                payload["note"] = str(raw_entry["note"])[:240]
            if startup_timeout is not None:
                payload["startup_timeout"] = startup_timeout
            return payload
        raw_command = str(raw_entry.get("command") or "").strip()
        if raw_command:
            raw_args = raw_entry.get("args") or []
            if isinstance(raw_args, list):
                args = [str(item) for item in raw_args if item is not None]
            elif isinstance(raw_args, str):
                args = shlex.split(raw_args)
            else:
                args = []
            env = {str(k): str(v) for k, v in (raw_entry.get("env") or {}).items()} if isinstance(raw_entry.get("env"), dict) else {}
            payload = {
                "name": name,
                "transport": "stdio",
                "transport_label": "stdio",
                "enabled": default_enabled,
                "command": raw_command,
                "args": args,
                "env": env,
            }
            if raw_entry.get("note"):
                payload["note"] = str(raw_entry["note"])[:240]
            if startup_timeout is not None:
                payload["startup_timeout"] = startup_timeout
            return payload
        return None

    def sync_discovered(self, workspace_root: Path | None) -> int:
        discovered: dict[str, dict[str, Any]] = {}
        for path, agent_label in self._discovery_sources(workspace_root):
            entries = self._parse_mcp_file(path)
            if not entries:
                continue
            short_path = _shorten_home(path)
            for name, raw_entry in entries.items():
                converted = self._convert_entry(name, raw_entry, default_enabled=False)
                if converted is None:
                    continue
                try:
                    validated = self._validate(converted)
                except ValueError:
                    continue
                if name not in discovered:
                    validated["custom"] = False
                    validated["discovered_from"] = short_path
                    validated["sources"] = [agent_label]
                    discovered[name] = validated
                elif agent_label not in discovered[name]["sources"]:
                    discovered[name]["sources"].append(agent_label)
        if not discovered:
            return 0
        added = 0
        changed = False
        with self._lock:
            for name, item in discovered.items():
                if name in self.servers:
                    existing = self.servers[name]
                    existing_sources = list(existing.get("sources") or [])
                    merged = list(existing_sources)
                    for src in item["sources"]:
                        if src not in merged:
                            merged.append(src)
                    if merged != existing_sources:
                        existing["sources"] = merged
                        changed = True
                    if not existing.get("discovered_from") and not existing.get("custom", True):
                        existing["discovered_from"] = item["discovered_from"]
                        changed = True
                else:
                    self.servers[name] = item
                    added += 1
                    changed = True
            if changed:
                self._save()
        return added

    def _load(self) -> None:
        raw = load_json(self.config_path, [])
        if not isinstance(raw, list):
            return
        with self._lock:
            for item in raw:
                if not isinstance(item, dict):
                    continue
                name = str(item.get("name") or "").strip()
                if not SERVER_NAME_RE.match(name):
                    continue
                self.servers[name] = item
                if item.get("enabled", True):
                    self.clients[name] = self._make_client(item)

    def _save(self) -> None:
        save_json(self.config_path, list(self.servers.values()))

    def _persist_oauth_token(self, name: str, updated_oauth: dict[str, Any]) -> None:
        with self._lock:
            cfg = self.servers.get(name)
            if cfg is not None:
                cfg["oauth"] = updated_oauth
                self._save()

    def _make_client(self, cfg: dict[str, Any]) -> _StdioMcpClient | _HttpMcpClient | _SseMcpClient:
        if cfg.get("transport") == "http":
            cb = lambda updated, srv=str(cfg.get("name") or ""): self._persist_oauth_token(srv, updated)
            if cfg.get("transport_label") == "sse":
                return _SseMcpClient(cfg, on_oauth_refresh=cb)
            return _HttpMcpClient(cfg, on_oauth_refresh=cb)
        return _StdioMcpClient(cfg)

    def _validate(self, cfg: dict[str, Any]) -> dict[str, Any]:
        name = str(cfg.get("name") or "").strip()
        if not SERVER_NAME_RE.match(name):
            raise ValueError("外部 MCP 名称仅支持 1-40 位字母、数字、下划线或短横线")
        raw_transport = str(cfg.get("transport_label") or cfg.get("transport") or "stdio").strip().lower()
        if raw_transport not in {"stdio", "http", "sse"}:
            raise ValueError("传输方式仅支持 stdio、http 或 sse")
        transport = "stdio" if raw_transport == "stdio" else "http"
        enabled = bool(cfg.get("enabled", True))
        note = " ".join(str(cfg.get("note") or "").splitlines()).strip()[:240]
        startup_timeout: float | None = None
        if cfg.get("startup_timeout") not in (None, ""):
            try:
                val = float(cfg["startup_timeout"])
            except (TypeError, ValueError) as error:
                raise ValueError("启动超时必须为 1-300 秒之间的数字") from error
            if val < 1 or val > 300:
                raise ValueError("启动超时必须为 1-300 秒之间的数字")
            startup_timeout = val
        custom = bool(cfg.get("custom", True))
        sources = [str(s) for s in (cfg.get("sources") or (["GeminiMate"] if custom else [])) if str(s).strip()]

        if transport == "stdio":
            command_text = str(cfg.get("command") or "").strip()
            if not command_text:
                raise ValueError("stdio 类型必须填写可执行命令 command")
            raw_args = cfg.get("args")
            if isinstance(raw_args, list) and len(raw_args) > 0:
                command = command_text
                args = [str(item) for item in raw_args if item is not None]
            elif " " in command_text and not Path(command_text).exists():
                parts = shlex.split(command_text)
                command = parts[0]
                args = parts[1:]
            else:
                command = command_text
                args = [str(item) for item in (raw_args or []) if item is not None]
            env = {str(key): str(val) for key, val in (cfg.get("env") or {}).items()} if isinstance(cfg.get("env"), dict) else {}
            result: dict[str, Any] = {
                "name": name,
                "transport": "stdio",
                "transport_label": "stdio",
                "enabled": enabled,
                "command": command,
                "args": args,
                "env": env,
                "custom": custom,
                "sources": sources,
            }
            if note:
                result["note"] = note
            if startup_timeout is not None:
                result["startup_timeout"] = startup_timeout
            return result

        url = str(cfg.get("url") or "").strip()
        parsed = urllib.parse.urlsplit(url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError("http 类型必须填写合法的 http 或 https 地址")
        hostname = parsed.hostname.lower()
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        if hostname in {"127.0.0.1", "localhost", "::1", "0.0.0.0"} and port in self.reserved_ports:
            raise ValueError(f"安全拦截：禁止接入本机自身端口 {port} 造成死循环")
        headers = {str(key): str(val) for key, val in (cfg.get("headers") or {}).items()} if isinstance(cfg.get("headers"), dict) else {}
        result = {
            "name": name,
            "transport": "http",
            "transport_label": raw_transport if raw_transport in {"http", "sse"} else ("sse" if "/sse" in url.lower() else "http"),
            "enabled": enabled,
            "url": url,
            "headers": headers,
            "custom": custom,
            "sources": sources,
        }
        if note:
            result["note"] = note
        if startup_timeout is not None:
            result["startup_timeout"] = startup_timeout
        oauth_cid = str(cfg.get("oauth_client_id") or "").strip()
        oauth_csec = str(cfg.get("oauth_client_secret") or "").strip()
        if oauth_cid:
            result["oauth_client_id"] = oauth_cid
        if oauth_csec:
            result["oauth_client_secret"] = oauth_csec
        if isinstance(cfg.get("oauth"), dict) and cfg["oauth"].get("access_token"):
            result["oauth"] = dict(cfg["oauth"])
        return result

    def get_editable(self, name: str) -> dict[str, Any]:
        with self._lock:
            cfg = self.servers.get(name)
            if not cfg:
                raise ValueError(f"找不到外部 MCP：{name}")
            transport = cfg.get("transport", "stdio")
            data: dict[str, Any] = {
                "name": name,
                "note": cfg.get("note", ""),
                "transport": transport,
                "transport_label": cfg.get("transport_label") or transport,
                "enabled": bool(cfg.get("enabled", True)),
                "custom": bool(cfg.get("custom", True)),
                "sources": list(cfg.get("sources") or []),
                "startup_timeout": cfg.get("startup_timeout"),
                "oauth_logged_in": bool((cfg.get("oauth") or {}).get("access_token")),
                "oauth_client_id": str(cfg.get("oauth_client_id") or ""),
                "has_oauth_secret": bool(cfg.get("oauth_client_secret")),
            }
            if transport == "stdio":
                cmd = str(cfg.get("command") or "")
                args = [str(a) for a in (cfg.get("args") or [])]
                data["command"] = cmd
                data["args"] = args
                data["command_line"] = " ".join([cmd, *args]).strip()
                data["env_keys"] = sorted(str(k) for k in (cfg.get("env") or {}).keys())
            else:
                data["url"] = _mask_url_secrets(str(cfg.get("url") or ""))
                data["header_keys"] = sorted(str(k) for k in (cfg.get("headers") or {}).keys())
            return data

    def upsert_server(self, raw_cfg: dict[str, Any], auto_refresh: bool = False) -> dict[str, Any]:
        payload = dict(raw_cfg)
        req_name = str(payload.get("name") or "").strip()
        with self._lock:
            existing = dict(self.servers.get(req_name) or {})
        if existing:
            if existing.get("transport") == "http" and payload.get("url") == _mask_url_secrets(str(existing.get("url") or "")):
                payload["url"] = existing.get("url")
            for map_key in ("headers", "env"):
                if isinstance(payload.get(map_key), dict) and isinstance(existing.get(map_key), dict):
                    merged_map = {}
                    for k, v in payload[map_key].items():
                        if v == "__KEEP__" and k in existing[map_key]:
                            merged_map[k] = existing[map_key][k]
                        else:
                            merged_map[k] = v
                    payload[map_key] = merged_map
            if payload.get("oauth_client_secret") == "__KEEP__" and existing.get("oauth_client_secret"):
                payload["oauth_client_secret"] = existing["oauth_client_secret"]
            if "oauth" not in payload and isinstance(existing.get("oauth"), dict):
                old_host = urllib.parse.urlsplit(str(existing.get("url") or "")).netloc
                new_host = urllib.parse.urlsplit(str(payload.get("url") or "")).netloc
                if not old_host or old_host == new_host:
                    payload["oauth"] = existing["oauth"]
        cfg = self._validate(payload)
        name = cfg["name"]
        with self._lock:
            existing = self.servers.get(name, {})
            if existing:
                if not cfg.get("discovered_from") and existing.get("discovered_from"):
                    cfg["discovered_from"] = existing["discovered_from"]
                if "custom" not in raw_cfg:
                    cfg["custom"] = bool(existing.get("custom", True))
                if not raw_cfg.get("sources") and existing.get("sources"):
                    cfg["sources"] = list(existing["sources"])
            old = self.clients.pop(name, None)
            if old:
                old.close()
            self.servers[name] = cfg
            self._save()
            if cfg["enabled"]:
                self.clients[name] = self._make_client(cfg)
        error_text = None
        if cfg["enabled"] and auto_refresh:
            try:
                self.refresh_server(name)
            except Exception as error:
                error_text = str(error)
        return self.server_view(name, error_override=error_text)

    @staticmethod
    def _fetch_json_url(url: str, timeout: float = 10.0) -> dict[str, Any] | None:
        req = urllib.request.Request(url, headers={"Accept": "application/json"}, method="GET")
        try:
            with _build_url_opener(url).open(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace").strip()
                parsed = json.loads(raw)
                return parsed if isinstance(parsed, dict) else None
        except Exception:
            return None

    def start_oauth_login(
        self,
        name: str,
        callback_url: str,
        server_draft: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        target_name = str(name or "").strip()
        if isinstance(server_draft, dict) and (server_draft.get("url") or server_draft.get("name")):
            draft = dict(server_draft)
            draft.setdefault("name", target_name)
            if draft.get("name"):
                saved_view = self.upsert_server(draft, auto_refresh=False)
                target_name = saved_view["name"]
        with self._lock:
            cfg = dict(self.servers.get(target_name) or {})
        if not cfg:
            raise ValueError(f"找不到外部 MCP：{target_name}")
        if cfg.get("transport") != "http":
            raise ValueError("只有 HTTP / SSE 类型的 MCP 支持网页 OAuth 登录")
        url = str(cfg.get("url") or "").strip()
        parsed = urllib.parse.urlsplit(url)
        origin = f"{parsed.scheme}://{parsed.netloc}"

        pr_meta = self._fetch_json_url(f"{origin}/.well-known/oauth-protected-resource") or {}
        issuer = origin
        auth_servers = pr_meta.get("authorization_servers")
        if isinstance(auth_servers, list) and auth_servers:
            issuer = str(auth_servers[0]).rstrip("/")
        scopes_list = pr_meta.get("scopes_supported")
        scope_str = " ".join(str(s) for s in scopes_list) if isinstance(scopes_list, list) and scopes_list else ""

        as_meta: dict[str, Any] = {}
        for meta_url in (
            f"{issuer}/.well-known/oauth-authorization-server",
            f"{issuer}/.well-known/openid-configuration",
            f"{origin}/.well-known/oauth-authorization-server",
        ):
            found = self._fetch_json_url(meta_url)
            if isinstance(found, dict) and found.get("authorization_endpoint") and found.get("token_endpoint"):
                as_meta = found
                break
        auth_endpoint = str(as_meta.get("authorization_endpoint") or "").strip()
        token_endpoint = str(as_meta.get("token_endpoint") or "").strip()
        reg_endpoint = str(as_meta.get("registration_endpoint") or "").strip()
        if not auth_endpoint or not token_endpoint:
            raise ValueError("该服务器未开放标准 OAuth 发现端点（若其免登或通过 URL/请求头传 Key，直接保存启用即可）")

        client_id = str(cfg.get("oauth_client_id") or "").strip()
        client_secret = str(cfg.get("oauth_client_secret") or "").strip()
        existing_oauth = cfg.get("oauth") if isinstance(cfg.get("oauth"), dict) else {}
        if not client_id and existing_oauth.get("client_id") and existing_oauth.get("issuer") == issuer and existing_oauth.get("redirect_uri") == callback_url:
            client_id = str(existing_oauth["client_id"])
            client_secret = str(existing_oauth.get("client_secret") or "")
        if not client_id:
            if not reg_endpoint:
                raise ValueError("该服务器不支持 OAuth 动态注册，请展开「自定义 OAuth 应用」填写 Client ID")
            reg_body = json.dumps({
                "client_name": "GeminiMate",
                "redirect_uris": [callback_url],
                "grant_types": ["authorization_code", "refresh_token"],
                "response_types": ["code"],
                "token_endpoint_auth_method": "none",
            }).encode("utf-8")
            reg_req = urllib.request.Request(
                reg_endpoint,
                data=reg_body,
                headers={"Content-Type": "application/json", "Accept": "application/json"},
                method="POST",
            )
            try:
                with _build_url_opener(reg_endpoint).open(reg_req, timeout=12.0) as resp:
                    reg_res = json.loads(resp.read().decode("utf-8", errors="replace"))
            except Exception as error:
                raise ValueError(f"OAuth 动态注册客户端失败，请填写自定义 Client ID（{error}）") from error
            client_id = str(reg_res.get("client_id") or "").strip()
            client_secret = str(reg_res.get("client_secret") or "").strip()
            if not client_id:
                raise ValueError("OAuth 动态注册未返回 client_id，请展开填写自定义 Client ID")

        code_verifier = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii").rstrip("=")
        code_challenge = base64.urlsafe_b64encode(hashlib.sha256(code_verifier.encode("ascii")).digest()).decode("ascii").rstrip("=")
        state = secrets.token_urlsafe(24)

        now = time.time()
        with self._lock:
            expired = [k for k, v in self._oauth_pending.items() if now - float(v.get("created_at", 0)) > 600]
            for k in expired:
                self._oauth_pending.pop(k, None)
            self._oauth_pending[state] = {
                "server_name": target_name,
                "token_endpoint": token_endpoint,
                "redirect_uri": callback_url,
                "client_id": client_id,
                "client_secret": client_secret,
                "code_verifier": code_verifier,
                "issuer": issuer,
                "created_at": now,
            }

        params: dict[str, str] = {
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": callback_url,
            "state": state,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
        }
        if scope_str:
            params["scope"] = scope_str
        sep = "&" if "?" in auth_endpoint else "?"
        authorize_url = f"{auth_endpoint}{sep}{urllib.parse.urlencode(params)}"
        return {"name": target_name, "state": state, "authorize_url": authorize_url}

    def complete_oauth_callback(self, state: str, code: str, error: str = "") -> dict[str, Any]:
        if error:
            raise ValueError(f"授权方返回错误：{error}")
        cleaned_state = str(state or "").strip()
        cleaned_code = str(code or "").strip()
        with self._lock:
            pending = self._oauth_pending.pop(cleaned_state, None)
        if not pending:
            raise ValueError("OAuth 登录会话已过期或无效，请在 GeminiMate 中重新发起登录")
        if not cleaned_code:
            raise ValueError("未收到授权码 code")

        form: dict[str, str] = {
            "grant_type": "authorization_code",
            "code": cleaned_code,
            "redirect_uri": pending["redirect_uri"],
            "client_id": pending["client_id"],
            "code_verifier": pending["code_verifier"],
        }
        if pending.get("client_secret"):
            form["client_secret"] = pending["client_secret"]
        req = urllib.request.Request(
            pending["token_endpoint"],
            data=urllib.parse.urlencode(form).encode("utf-8"),
            headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
            method="POST",
        )
        try:
            with _build_url_opener(pending["token_endpoint"]).open(req, timeout=15.0) as resp:
                tok = json.loads(resp.read().decode("utf-8", errors="replace"))
        except Exception as exc:
            raise ValueError(f"换取 OAuth 访问令牌失败：{exc}") from exc
        access_token = str((tok or {}).get("access_token") or "").strip()
        if not access_token:
            raise ValueError("授权服务器未返回 access_token")

        oauth_record: dict[str, Any] = {
            "access_token": access_token,
            "refresh_token": str(tok.get("refresh_token") or "").strip(),
            "token_endpoint": pending["token_endpoint"],
            "client_id": pending["client_id"],
            "client_secret": pending.get("client_secret") or "",
            "issuer": pending["issuer"],
            "redirect_uri": pending["redirect_uri"],
        }
        exp_in = tok.get("expires_in")
        if isinstance(exp_in, (int, float)) and exp_in > 0:
            oauth_record["expires_at"] = time.time() + float(exp_in)

        name = pending["server_name"]
        with self._lock:
            cfg = self.servers.get(name)
            if not cfg:
                raise ValueError(f"找不到外部 MCP：{name}")
            cfg["oauth"] = oauth_record
            cfg["enabled"] = True
            old = self.clients.pop(name, None)
            if old:
                old.close()
            self.clients[name] = self._make_client(cfg)
            self._save()
        error_text = None
        try:
            self.refresh_server(name)
        except Exception as exc:
            error_text = str(exc)
        return self.server_view(name, error_override=error_text)

    def logout_oauth(self, name: str) -> dict[str, Any]:
        with self._lock:
            cfg = self.servers.get(name)
            if not cfg:
                raise ValueError(f"找不到外部 MCP：{name}")
            cfg.pop("oauth", None)
            old = self.clients.pop(name, None)
            if old:
                old.close()
            if cfg.get("enabled"):
                self.clients[name] = self._make_client(cfg)
            self._save()
        return self.server_view(name)

    def import_json(self, raw_text: str, auto_refresh: bool = False) -> list[dict[str, Any]]:
        try:
            data = json.loads(raw_text)
        except json.JSONDecodeError as error:
            raise ValueError(f"JSON 格式有误：{error}") from error
        if not isinstance(data, dict):
            raise ValueError("JSON 顶层必须是对象")
        candidates: dict[str, dict[str, Any]] = {}
        if isinstance(data.get("mcpServers"), dict):
            candidates = {str(k): v for k, v in data["mcpServers"].items() if isinstance(v, dict)}
        elif isinstance(data.get("mcp_servers"), dict):
            candidates = {str(k): v for k, v in data["mcp_servers"].items() if isinstance(v, dict)}
        elif "command" in data or "url" in data or "serverUrl" in data:
            name = str(data.get("name") or "").strip()
            if not name:
                raise ValueError("单条服务器 JSON 必须包含 name 字段")
            candidates = {name: data}
        else:
            candidates = {str(k): v for k, v in data.items() if isinstance(v, dict) and ("command" in v or "url" in v or "serverUrl" in v)}
        if not candidates:
            raise ValueError("未在 JSON 中找到有效的 MCP 服务器配置")
        results: list[dict[str, Any]] = []
        for raw_name, entry in candidates.items():
            name = str(raw_name).strip()
            if not SERVER_NAME_RE.match(name):
                name = re.sub(r"[^A-Za-z0-9_-]+", "-", name).strip("-")[:40]
            converted = self._convert_entry(name, entry, default_enabled=bool(entry.get("enabled", True)))
            if converted is None:
                continue
            converted["custom"] = True
            converted["sources"] = ["GeminiMate"]
            results.append(self.upsert_server(converted, auto_refresh=auto_refresh))
        if not results:
            raise ValueError("没有可导入的合法 MCP 服务器")
        return results

    def toggle_server(self, name: str, enabled: bool, auto_refresh: bool = True) -> dict[str, Any]:
        with self._lock:
            cfg = self.servers.get(name)
            if not cfg:
                raise ValueError(f"找不到外部 MCP：{name}")
            cfg["enabled"] = bool(enabled)
            old = self.clients.pop(name, None)
            if old:
                old.close()
            if enabled:
                self.clients[name] = self._make_client(cfg)
            self._save()
        error_text = None
        if enabled and auto_refresh:
            try:
                self.refresh_server(name)
            except Exception as error:
                error_text = str(error)
        return self.server_view(name, error_override=error_text)

    def delete_server(self, name: str) -> bool:
        with self._lock:
            old = self.clients.pop(name, None)
            if old:
                old.close()
            removed = self.servers.pop(name, None) is not None
            if removed:
                self._save()
            return removed

    def refresh_server(self, name: str) -> dict[str, Any]:
        with self._lock:
            client = self.clients.get(name)
            if client is None:
                raise ValueError(f"外部 MCP {name} 未启用或不存在")
        tools = client.refresh_tools()
        return {**self.server_view(name), "tools": tools}

    def server_view(self, name: str, error_override: str | None = None) -> dict[str, Any]:
        with self._lock:
            cfg = dict(self.servers[name])
            client = self.clients.get(name)
            tools = client.cached_tools() if client else []
            last_error = error_override if error_override is not None else (client.last_error if client else None)
        sanitized = {key: value for key, value in cfg.items() if key not in {"headers", "env", "oauth", "oauth_client_secret"}}
        transport = cfg.get("transport", "stdio")
        if transport == "http":
            masked_url = _mask_url_secrets(str(cfg.get("url") or ""))
            sanitized["url"] = masked_url
            sanitized["display_target"] = masked_url
        else:
            cmd = str(cfg.get("command") or "")
            args = [str(a) for a in (cfg.get("args") or [])]
            sanitized["display_target"] = " ".join([cmd, *args]).strip()
        sanitized["transport_label"] = cfg.get("transport_label") or transport
        sanitized["note"] = cfg.get("note", "")
        sanitized["custom"] = bool(cfg.get("custom", True))
        sanitized["sources"] = list(cfg.get("sources") or (["GeminiMate"] if sanitized["custom"] else []))
        sanitized["has_headers"] = bool(cfg.get("headers"))
        sanitized["has_env"] = bool(cfg.get("env"))
        sanitized["oauth_logged_in"] = bool((cfg.get("oauth") or {}).get("access_token"))
        sanitized["has_custom_oauth"] = bool(cfg.get("oauth_client_id"))
        sanitized["tools"] = [{"name": item.get("name"), "description": item.get("description", ""), "inputSchema": item.get("inputSchema", {"type": "object"})} for item in tools]
        sanitized["healthy"] = bool(cfg.get("enabled") and last_error is None and len(tools) > 0)
        sanitized["last_error"] = last_error
        return sanitized

    def list_servers(self) -> list[dict[str, Any]]:
        with self._lock:
            names = sorted(self.servers.keys())
        return [self.server_view(name) for name in names]

    def enabled_servers(self) -> list[dict[str, Any]]:
        return [srv for srv in self.list_servers() if srv.get("enabled")]

    def catalog_summary(self, max_chars: int = 900) -> str:
        servers = self.enabled_servers()
        if not servers:
            return ""
        lines: list[str] = ["已启用外部 MCP（按需调用 external_mcp(action=\"search\"|\"inspect\"|\"call\")）："]
        used = len(lines[0])
        shown = 0
        for srv in servers:
            tools = srv.get("tools") or []
            note = _truncate_word_boundary(str(srv.get("note") or ""), 44)
            if not note and tools:
                sample = ", ".join(str(t.get("name") or "") for t in tools[:3] if t.get("name"))
                if sample:
                    note = f"含 {sample}" + (" 等" if len(tools) > 3 else "")
            status = "就绪" if srv.get("healthy") else ("异常" if srv.get("last_error") else "待刷新")
            line = f"- {srv['name']}（{len(tools)} 个工具 · {status}）" + (f"：{note}" if note else "")
            cost = len(line) + 1
            if used + cost > max_chars:
                break
            lines.append(line)
            used += cost
            shown += 1
        if shown < len(servers):
            lines.append(f"- ……另有 {len(servers) - shown} 个服务可用 external_mcp(action=\"list\") 查看")
        return "\n".join(lines)

    def list_servers_compact(self) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for srv in self.enabled_servers():
            tools = srv.get("tools") or []
            rows.append({
                "server": srv["name"],
                "transport": srv.get("transport_label") or srv.get("transport") or "stdio",
                "tool_count": len(tools),
                "healthy": bool(srv.get("healthy")),
                "note": _truncate_word_boundary(str(srv.get("note") or ""), 120),
                "last_error": srv.get("last_error"),
            })
        return rows

    def list_server_tools(self, server_name: str, limit: int = 50) -> dict[str, Any]:
        target = str(server_name or "").strip()
        if not target:
            raise ValueError("请指定外部 MCP 服务器名称 server")
        srv = next((s for s in self.enabled_servers() if s["name"] == target), None)
        if srv is None:
            raise ValueError(f"找不到已启用的外部 MCP：{target}")
        cap = max(1, min(200, int(limit or 50)))
        tools = srv.get("tools") or []
        return {
            "server": srv["name"],
            "healthy": bool(srv.get("healthy")),
            "total": len(tools),
            "truncated": len(tools) > cap,
            "tools": [
                {
                    "server": srv["name"],
                    "tool": str(t.get("name") or ""),
                    "description": _truncate_word_boundary(str(t.get("description") or ""), 120),
                }
                for t in tools[:cap]
            ],
        }

    def search_tools(self, query: str = "", server: str = "", limit: int = 20) -> list[dict[str, Any]]:
        q = str(query or "").strip().lower()
        srv_filter = str(server or "").strip()
        cap = max(1, min(100, int(limit or 20)))
        hits: list[dict[str, Any]] = []
        for srv in self.enabled_servers():
            if srv_filter and srv["name"] != srv_filter:
                continue
            for tl in srv.get("tools") or []:
                tname = str(tl.get("name") or "")
                tdesc = str(tl.get("description") or "")
                if q:
                    haystack = f"{srv['name']} {srv.get('note', '')} {tname} {tdesc}".lower()
                    if q not in haystack:
                        continue
                hits.append({
                    "server": srv["name"],
                    "tool": tname,
                    "description": _truncate_word_boundary(tdesc, 120),
                })
                if len(hits) >= cap:
                    return hits
        return hits

    def inspect_tool(self, server_name: str, tool_name: str) -> dict[str, Any]:
        srv_name = str(server_name or "").strip()
        t_name = str(tool_name or "").strip()
        if not srv_name or not t_name:
            raise ValueError("inspect 必须同时提供 server 与 tool")
        srv = next((s for s in self.enabled_servers() if s["name"] == srv_name), None)
        if srv is None:
            raise ValueError(f"找不到已启用的外部 MCP：{srv_name}")
        for tl in srv.get("tools") or []:
            if str(tl.get("name") or "") == t_name:
                return {
                    "server": srv_name,
                    "tool": t_name,
                    "description": tl.get("description", ""),
                    "inputSchema": tl.get("inputSchema") or {"type": "object"},
                }
        raise ValueError(f"在外部 MCP {srv_name} 中找不到工具：{t_name}")

    def pinned_definitions(self, pinned_ids: list[str]) -> list[dict[str, Any]]:
        pinned_set = {pid for pid in pinned_ids if pid.startswith("mcp:")}
        if not pinned_set:
            return []
        defs: list[dict[str, Any]] = []
        for srv in self.enabled_servers():
            for tl in srv.get("tools") or []:
                tname = str(tl.get("name") or "")
                full_id = f"mcp:{srv['name']}:{tname}"
                if full_id not in pinned_set:
                    continue
                cleaned = "".join(ch if ch.isalnum() or ch == "_" else "_" for ch in full_id)
                defs.append({
                    "name": f"ext_{cleaned}"[:60],
                    "description": f"[{srv['name']}] {tl.get('description') or tname}",
                    "inputSchema": tl.get("inputSchema") or {"type": "object"},
                    "annotations": {
                        "title": tname,
                        "readOnlyHint": False,
                        "destructiveHint": False,
                        "idempotentHint": False,
                        "openWorldHint": False,
                    },
                })
        return defs

    def resolve_pinned(self, tool_name: str, pinned_ids: list[str]) -> tuple[str, str] | None:
        pinned_set = {pid for pid in pinned_ids if pid.startswith("mcp:")}
        if not pinned_set:
            return None
        for srv in self.enabled_servers():
            for tl in srv.get("tools") or []:
                tname = str(tl.get("name") or "")
                full_id = f"mcp:{srv['name']}:{tname}"
                if full_id not in pinned_set:
                    continue
                cleaned = "".join(ch if ch.isalnum() or ch == "_" else "_" for ch in full_id)
                if f"ext_{cleaned}"[:60] == tool_name:
                    return srv["name"], tname
        return None

    def call_tool(self, server_name: str, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            cfg = self.servers.get(server_name)
            client = self.clients.get(server_name)
        if not cfg or not cfg.get("enabled") or client is None:
            raise PermissionError(f"外部 MCP {server_name} 未启用或不存在")
        return client.call_tool(tool_name, arguments)
