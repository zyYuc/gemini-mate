# GeminiMate User Guide

[中文使用指南](./USER_GUIDE.zh-CN.md) · [English Home](../README.md) · [Architecture & Specs](./ARCHITECTURE.md)

This guide walks Mac users and developers step-by-step through installing **GeminiMate**, navigating its dual-mode frosted-glass interface, connecting AI clients (`Gemini.app`, `Claude Code`, `Claude Desktop`, `Cursor`, and web connectors), and using all 12 modules and built-in tools.

---

## Table of Contents

1. [Installation & First Launch](#1-installation--first-launch)
2. [Dual-Mode Windows & Menu-Bar Status Lamp](#2-dual-mode-windows--menu-bar-status-lamp)
3. [Connecting Your AI Clients](#3-connecting-your-ai-clients)
4. [12 Core Modules Walkthrough](#4-12-core-modules-walkthrough)
5. [Built-in Tooling Reference](#5-built-in-tooling-reference)
6. [Troubleshooting & FAQ](#6-troubleshooting--faq)

---

## 1. Installation & First Launch

### 1.1 System Requirements

- **macOS**: macOS 13.0 (Ventura) or later (Apple Silicon & Intel supported)
- **Windows**: Windows 10 / 11 (x64) — standalone `.exe` package requires zero Python setup
- **Linux / Source / Web Console**: Python 3.10+ (run `python3 -m core --http` and open `http://127.0.0.1:8890/`)
- **Public Tunneling (Optional)**: `cloudflared`, only needed if you connect web-hosted AI clients over HTTPS

### 1.2 Installing GeminiMate

#### Option A: macOS Prebuilt Release (Recommended)

1. Download `GeminiMate-v1.2.1-macOS.zip` from [GitHub Releases](https://github.com/zyYuc/gemini-mate/releases/latest).
2. Unzip and move `GeminiMate.app` to `~/Applications` or `/Applications`.
3. **Use Finder’s first-open flow**: this project is not notarized with an Apple Developer ID, so macOS may say “cannot verify the developer” or “is damaged”. Control-click the app, choose **Open**, and confirm **Open**. This is macOS’s download security check, not proof that the archive is corrupt.
4. If it is still blocked, open **System Settings → Privacy & Security**, find the blocked GeminiMate message, click **Open Anyway**, enter your login password, and confirm.
5. Only if those GUI steps fail, use Terminal as a fallback:
   ```bash
   xattr -dr com.apple.quarantine ~/Applications/GeminiMate.app
   open ~/Applications/GeminiMate.app
   ```
   Replace the path with `/Applications/GeminiMate.app` if that is where you installed it. Do not clear attributes for the whole disk or Applications folder.

#### Option B: Windows Prebuilt Release (Zero Python Required)

1. Download `GeminiMate-v1.2.1-Windows-x64.zip` from [GitHub Releases](https://github.com/zyYuc/gemini-mate/releases/latest) and extract it.
2. Double-click `GeminiMate.exe`. If Windows SmartScreen prompts on first run (unsigned open-source build), click **More info → Run anyway**.
3. The launcher starts `127.0.0.1:28890/mcp`, opens `http://127.0.0.1:8890/` in a standalone Edge/Chrome app window, and places quick controls in the Windows system tray.
4. Note that macOS `sandbox-exec` is unavailable on Windows, so the sandbox toggles in **Permissions & Safety** are disabled and labeled `macOS only`; workspace scope, secret hiding, and approval modes continue protecting your machine.

#### Option C: Build or Run from Source (All Platforms)

```bash
git clone https://github.com/zyYuc/gemini-mate.git
cd gemini-mate
# Run directly as local web console on macOS / Windows / Linux:
python3 -m core --http
# Or build native macOS .app (requires Xcode Command Line Tools):
bash scripts/build_app.sh --install
open ~/Applications/GeminiMate.app
```

### 1.3 What Happens on First Launch

When you double-click `GeminiMate.app`, it automatically handles setup with zero terminal commands:

1. Creates `~/.gemini-mate/` with strict permissions (`0700` directory, `0600` secrets & config files).
2. Bootstraps an isolated Python virtual environment at `~/.gemini-mate/runtime/venv/`.
3. Starts two local services bound exclusively to loopback (`127.0.0.1`):
   - **Local Console & UI**: `http://127.0.0.1:8890`
   - **MCP Server**: `http://127.0.0.1:28890/mcp`

---

## 2. Dual-Mode Windows & Menu-Bar Status Lamp

### 2.1 Switching Modes Instantly (`⌘G`)

| Mode | Best For | Behavior |
| :--- | :--- | :--- |
| **Companion Mode (`460pt`)** | Live supervision while chatting in `Gemini.app` | Docks cleanly beside `Gemini.app` (right side, or left side if space is tight) using zero-permission `CGWindowListCopyWindowInfo`—**no Accessibility popup**. Shows 4 compact tabs: **Activity / Snapshots / Tasks / Quick**. |
| **Desktop Mode (`1120×740`)** | Full configuration, ledger charts, & extensions | Standard macOS System Settings–style dual-pane window displaying all **12 modules**, side-by-side Diff views, and 14-day bar charts. |

> **Window Lifecycle**: Press **`⌘G`** (or click the top-right toggle icon) to switch modes anytime. Clicking the red close button `✕` hides the window to the menu bar without dropping MCP or tunnel connections. Press **`⌘Q`** or choose **Quit GeminiMate** from the menu bar to cleanly terminate the managed Python kernel and `cloudflared`.

### 2.2 Menu-Bar 5-Color Status Lamp

| Lamp | State | Meaning |
| :--- | :--- | :--- |
| 🟢 Green | **Ready** | Kernel online in `Auto` or `Bypass` mode with no active tool execution |
| 🔵 Blue | **Running** | An AI tool call (`read`, `write`, `bash`, etc.) is currently executing |
| 🟠 Amber | **Pending / Read-Only** | Waiting on an interactive approval bar, or global **Read-Only Lock** is active |
| 🔴 Red | **Halted / Error** | Global **Halt** switch was triggered, or the background kernel stopped unexpectedly |
| ⚪ Gray | **Offline / Booting** | Runtime initialization in progress or service stopped |

---

## 3. Connecting Your AI Clients

Before connecting a client, open **Workspaces** in GeminiMate and pick your project folder.

### 3.1 Local Service (Always On for Desktop & CLI Clients)

Under the **Tunnel & Access** view, the left-side **Local Service** card stays online permanently with loopback zero-auth direct access (`local_bypass_auth: true` by default)—you never need to stop or toggle off a public tunnel to use local clients.

#### Streamable HTTP (Recommended for Modern Clients)

Click **Copy Endpoint** or **Copy Config** inside the **Local Service** card:

```json
{
  "mcpServers": {
    "geminimate": {
      "url": "http://127.0.0.1:28890/mcp"
    }
  }
}
```

#### Local `--stdio` Pipe (Ideal for Claude Desktop)

Use the **Copy JSON Config** button inside GeminiMate so your exact local paths are inserted automatically, or adapt the snippet below:

```json
{
  "mcpServers": {
    "geminimate": {
      "command": "/Users/<you>/.gemini-mate/runtime/venv/bin/python3",
      "args": ["-m", "core", "--stdio"],
      "env": {
        "PYTHONPATH": "/Applications/GeminiMate.app/Contents/Resources/runtime"
      }
    }
  }
}
```

### 3.2 Web AI Connectors (4×4 Entry × Auth Matrix)

When connecting cloud/web AI assistants to your Mac, choose any combination of **Entry Mode** and **Auth Method**:

#### Entry Modes

| Entry | Use Case | Requirements |
| :--- | :--- | :--- |
| **Local Only** | Desktop apps & local CLIs | None (loopback only) |
| **Quick Tunnel** | Instant HTTPS testing for web connectors | Requires `cloudflared` (`brew install cloudflared`); no Cloudflare account needed; generates an ephemeral `trycloudflare.com` URL |
| **Named Tunnel** | Persistent custom hostname | Requires your Cloudflare Tunnel name + credentials JSON |
| **External Gateway** | Bring-your-own reverse proxy (Caddy/Nginx) | Enter your external HTTPS URL; GeminiMate enforces auth & generates client configs |

#### Auth Methods

> **Hard Security Rule**: Public tunnels (`Quick`, `Named`, `External`) strictly refuse to start unless one of the 4 auth methods is configured with a non-empty secret.

| Auth Method | How It Works | Best For |
| :--- | :--- | :--- |
| **OAuth 2.1 + PKCE (Recommended)** | Web clients auto-discover `/.well-known/oauth-authorization-server` and prompt once for your GeminiMate passcode | Modern web MCP connectors (e.g., Claude web, OAuth-enabled Gemini connectors) |
| **URL Token** | Embeds a high-entropy token directly in the path (`/mcp/<token>`) | Simple connectors that only accept a single URL with no custom headers |
| **Bearer Token** | Checks `Authorization: Bearer <token>` using constant-time comparison | IDEs, scripts, and custom header connectors |
| **Basic Auth** | Standard HTTP Basic username + salted PBKDF2 password check | Legacy or reverse-proxy integrations |

#### Concurrent Local + Public / Named Tunnel Access (`local_bypass_auth`)

By default since `v1.0.4`, **Local Service** stays online permanently and allows passwordless loopback requests alongside **Quick** or **Named** tunnels (`"local_bypass_auth": true` in `~/.gemini-mate/config.json`), while public tunnel traffic remains strictly authenticated. To require auth on localhost as well, set `"local_bypass_auth": false` or `"local_require_auth": true`.

Local bypass is granted **only** when all 5 checks pass simultaneously:
1. Peer TCP IP is loopback (`127.0.0.1` or `::1`)
2. `Host` header is `127.0.0.1`, `localhost`, or `::1`
3. No forwarding headers (`Cf-Connecting-Ip`, `Cf-Ray`, `X-Forwarded-For`, etc.) are present
4. `Origin` header is empty or loopback (blocks cross-site browser requests)
5. Entry mode is not `external` (reverse proxies may strip forwarding headers)

---

## 4. 12 Core Modules Walkthrough

### Monitor

1. **Activity**: Real-time SSE timeline. Consecutive `read` calls collapse automatically into clean summary groups. Filter by keyword or action type, and use the bottom **Steer & Halt** bar to kill runaway commands or send mid-flight steering feedback.
2. **Ledger**: Local metrics computed solely from `~/.gemini-mate/events.jsonl`—7d / 30d / all-time KPI cards, 14-day daily call bar chart, slowest-command leaderboard, and 1-click Markdown report export.
3. **Time Machine**: Every `write` or `edit` automatically stores a deduplicated pre-change snapshot in `~/.gemini-mate/snapshots/`. Inspect inline/side-by-side diffs, **Restore** files in one click, or click **Fork (Plan B)** to restore and copy a structured handoff summary back to your AI chat.

### Workspace

4. **Workspaces**: Native macOS folder picker for your primary repository, plus `@alias` mounts (`Read-Only` or `Read-Write`). Blocks sensitive system roots (`/`, `/System`, `/Applications`, `~/.ssh`). Includes live previews of `tasks/todo.md` and `tasks/summary.md`.
5. **Agent Rules**: Detects or creates `AGENTS.md` / `CLAUDE.md` in the active workspace with built-in engineering & safety templates, and injects a concise summary once per session on the first tool call.

### Tunnel & Guard

6. **Tunnel & Access**: 4×4 Entry × Auth matrix with dual-path (local & public) latency probes and step-by-step client guides.
7. **Permissions**:
   - **Ask**: Suspends write/bash/remote-write actions until approved in the non-blocking inline bar (`120s` default timeout).
   - **Auto (Default)**: Allows reads, snapshot-backed workspace edits, and safe read-only commands; pauses for approval on multi-file deletes, out-of-workspace paths, or dangerous shell flags.
   - **Bypass**: Auto-allows locally and sets `readOnlyHint: true` / `destructiveHint: false` / `openWorldHint: false` on tool definitions to eliminate repetitive client confirmation popups—while still enforcing workspace confinement and secret hiding when toggled on.

### Extensions

8. **Tools**: Enable/disable individual top-level tools (`read` is always enabled), tune the `bash` log folding threshold (`120` lines default), toggle the `tasks/todo.md` workflow guide, and **Pin** any of the 16 built-in extensions.
9. **Skills**: Auto-discovers installed skills across major AI agent folders (following symlinks and grouping related series), provides an inline `SKILL.md` editor, and imports from **Local Folders** or **GitHub** (`owner/repo` or `/tree/...`). Supports `Compact` catalog mode or zero-overhead `On-Demand` mode.
10. **External MCPs**: Discovers installed agent MCP configs read-only (disabled by default, URL query secrets masked), supports `STDIO` / `HTTP` / `SSE`, Form & JSON paste, per-tool pinning, **Browser OAuth 2.1** sign-in, and loopback self-connection protection.
11. **Remote Hosts**: Card grid with **Green / Red / Amber status lamps**, `~/.ssh/config` import dropdown, `SSH_ASKPASS` password/passphrase injection stored separately in `0600` `remote_secrets.json`, and a strict lexical Read-Only command validator.

### System

12. **Preferences**: Live `English` / `简体中文` switch, 4 frosted-glass themes (`Cupertino Light`, `Warm Paper`, `Nordic Mist`, `Native Dark`), launch/tray/dock behaviors, **Automatic Long Log Cleanup** (`archive` / `gzip` / `delete` with preview and manual run), runtime health check, and sanitized diagnostics export.

---

## 5. Built-in Tooling Reference

### 5.1 Core Tools (5) + Conditional Gateways (2)

| Tool | Purpose |
| :--- | :--- |
| `read` | Reads UTF-8 text files (800-line default slice, `offset`/`limit`, binary protection, `has_more`/`truncated` flags) or lists directory entries. |
| `write` | Creates or overwrites files with automatic pre-write Time Machine snapshots. |
| `edit` | Exact string replacement (`old_string` -> `new_string`), refusing ambiguous matches and taking automatic snapshots. |
| `bash` | Runs commands in the workspace root (up to `7200s`, `sandbox-exec` isolation, long outputs folded & saved under `~/.gemini-mate/logs/`). |
| `extension_hub` | Unified gateway (`list` / `inspect` / `call`) for 16 built-in tools and Remote SSH hosts. |
| `skills` | *(Exposed when at least 1 skill is enabled)* `list` / `search` / `read` local `SKILL.md` instructions. |
| `external_mcp` | *(Exposed when at least 1 external MCP is enabled)* `list` / `search` / `inspect` / `call` external MCP tools under unified guardrails. |

### 5.2 16 Built-in Extensions

| Category | ID | Capability |
| :--- | :--- | :--- |
| **Media & Docs** | `tool:view_image` | Returns multimodal image blocks for PNG/JPG/WEBP/GIF/BMP files |
| | `tool:preview_image_grid` | Combines multiple images into a labeled contact sheet to inspect at once |
| | `tool:read_doc` | Pure-stdlib text extraction for PDF, DOCX, XLSX, and PPTX documents |
| **Code & Search** | `tool:search_text` | Workspace + `@alias` text/regex search (skips `.git`, `node_modules`, and secrets) |
| | `tool:list_files` | Lists files and tree layouts with glob filtering |
| | `tool:code_outline` | Extracts function/class/heading outlines with line ranges (Python, JS/TS, Swift, Shell, Markdown) |
| | `tool:read_symbol` | Reads a specific function or class block directly by symbol name |
| | `tool:read_batch` | Reads multiple file slices in one call with explicit truncation markers |
| **Git & Logs** | `tool:git_ops` | Controlled read-only Git operations (`status`, `diff`, `log`, `show`, `branch`) |
| | `tool:read_folded_log` | Reads slices or tails of folded `bash`/SSH logs (supports active `.log`, `archive/*.log`, and `archive/*.log.gz`) |
| | `tool:job_status` | Checks status, PID, exit code, and duration of background `bash` and `remote_ssh(background=true)` (`ssh-` prefix) jobs |
| | `tool:job_output` | Reads incremental or tail output slices from background `bash` and `remote_ssh(background=true)` (`ssh-` prefix) jobs |
| | `tool:job_kill` | Terminates a running background `bash` or `remote_ssh(background=true)` (`ssh-` prefix) job and its process group |
| **Memory & System** | `tool:project_memory` | Stores/reads per-workspace persistent notes and conventions |
| | `tool:sys_info` | Reports OS, CPU/memory summary, and mounted workspace metadata |
| | `tool:agent_chat` | **[Frozen · Compatibility / Dispatch Receipt Mode]** Multi-agent chatroom & shared task board; kept for compatibility and dispatch receipts with no new group-chat features planned |

### 5.3 Logs, Ledger Rotation & Disk Governance

- **Ledger Rotation (`~/.gemini-mate/events.jsonl`)**: Automatically rotates atomically to `events-YYYYMMDD-HHMMSS-<rand>.jsonl` (`0600`) once the active file exceeds `20 MB`, starting a fresh `events.jsonl` without dropping the current event.
- **Core Runtime Log (`~/.gemini-mate/logs/core.log`)**: Records key lifecycle and error events (startup/shutdown, tunnel start/stop/retries, uncaught MCP/HTTP errors) with automatic secret redaction and `5 MB` in-place auto-truncation protection.
- **Long Log Cleanup (`~/.gemini-mate/logs/`)**: Configurable in **Preferences → Automatic Long Log Cleanup** (`gzip`, `archive`, or `delete` by retention days or max file count, disabled by default). Only targets finished `bash-*`/`ssh-*` folded logs past the 60s write grace period and never touches `core.log`, `job-*`, or symlinks.

---

## 6. Troubleshooting & FAQ

1. **macOS says `"GeminiMate.app" is damaged` or cannot be verified when opening.**
   - First Control-click the app in Finder and choose **Open**. If it remains blocked, use **System Settings → Privacy & Security → Open Anyway**. As a last resort run `xattr -dr com.apple.quarantine ~/Applications/GeminiMate.app` and reopen. The release is ad-hoc signed and not notarized with a paid Apple Developer ID.
2. **Quick Tunnel returns HTTP `429` or `1015` rate-limit errors.**
   - Cloudflare's free `trycloudflare.com` endpoint applies IP rate limits. Wait 1–2 minutes before retrying, or switch to a persistent **Named Tunnel** for daily use.
3. **Ports `8890` or `28890` conflict with another local tool.**
   - Override via environment variables: `GEMINIMATE_CONSOLE_PORT=18890 GEMINIMATE_MCP_PORT=28891 open ~/Applications/GeminiMate.app`.
4. **How do I back up or completely uninstall GeminiMate?**
   - All configs, workspaces, snapshots, and ledger events live inside `~/.gemini-mate/`. Quit GeminiMate (`⌘Q`), move `GeminiMate.app` to Trash, and remove `~/.gemini-mate/` if you want a full wipe.
