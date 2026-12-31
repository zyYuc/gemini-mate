# GeminiMate

[![Version](https://img.shields.io/badge/release-v1.2.1-007AFF.svg)](https://github.com/zyYuc/gemini-mate/releases/latest)
[![Platform](https://img.shields.io/badge/macOS%20%7C%20Windows%20%7C%20Web-1.2.1-1D1D1F.svg)](#quick-start)
[![Python](https://img.shields.io/badge/Python-3.10%2B%20Stdlib%20Zero--Deps-34C759.svg)](#architecture)
[![License](https://img.shields.io/badge/license-MIT-blue.svg)](./LICENSE)

**English** · [简体中文](./README.zh-CN.md) · [User Guide (EN)](./docs/USER_GUIDE.md) · [中文使用指南](./docs/USER_GUIDE.zh-CN.md) · [Architecture (EN)](./docs/ARCHITECTURE.md) · [架构与规格](./docs/ARCHITECTURE.zh-CN.md) · [Changelog](./CHANGELOG.md)

<p align="center">
  <img src="./docs/assets/hero-banner.png" alt="GeminiMate — The Local AI Safety Gate & Companion for macOS" width="100%">
</p>

**GeminiMate** is a standalone, zero-CLI macOS companion app and local MCP safety gate built for **`Gemini.app`** and modern AI coding clients (`Claude Code`, `Claude Desktop`, `Cursor`, `Codex`, and web MCP connectors).

Think of an AI coding assistant as a renovation crew working inside your Mac: **GeminiMate is your on-site project supervisor and safety valve**. It bundles a **zero-dependency Python MCP server** (exposing just **5 core tools** at the top level) inside a **native frosted-glass macOS `.app`**, giving you live execution visibility, pre-change file snapshots, interactive approvals, Cloudflare Tunnel + OAuth 2.1 access, and an on-demand extension hub—with zero terminal setup required.

---

## Why GeminiMate?

1. **Minimal 5-Tool Core + On-Demand Hub (Context-Window Efficiency)**
   Traditional MCP setups dump dozens of verbose tool schemas into the AI's context window from turn one. GeminiMate exposes only **5 primary tools** by default—`read`, `write`, `edit`, `bash`, and `extension_hub`—keeping **16 built-in utilities**, local **Skills**, external **MCP servers**, and **Remote SSH** hosts folded until needed (or **pinned** to the top level with one click).
2. **Single-`.app` Zero-CLI Experience**
   No background daemons to manage, no hand-edited `mcpServers` JSON, and no pip dependency conflicts. Double-clicking `GeminiMate.app` automatically initializes `~/.gemini-mate/runtime/`, locks folder permissions to `0700`/`0600`, starts the local console (`127.0.0.1:8890`) and MCP server (`127.0.0.1:28890`), and stays resident in the macOS menu bar.
3. **Zero-Permission Companion Dock + Desktop Console (`⌘G`)**
   Dock cleanly beside `Gemini.app` in a `460pt` companion strip using `CGWindowListCopyWindowInfo` (zero Accessibility permission prompts), or expand (`⌘G`) into a full Apple System Settings–style dual-pane console with 4 native frosted-glass themes.
4. **Defense-in-Depth Guardrails & Instant Reversibility**
   Switch live between **Ask**, **Auto**, and **Bypass**; confine commands to macOS `sandbox-exec` (`no-network`, workspace-only writes); hide `.env` / `.key` / `~/.ssh` secrets automatically; and roll back or fork any edit with **File Time Machine** and one-click **Plan B Handoff**.

### Comparison at a Glance

| Dimension | Raw CLI / Terminal Agents | Standalone MCP Bridges | Scattered Menu-Bar Utilities | **GeminiMate** |
| :--- | :--- | :--- | :--- | :--- |
| **Target Users** | Terminal power users | Users comfortable editing TOML/JSON | Developers stitching multiple tools | **Both non-coders & Mac developers** |
| **Setup** | CLI commands & flags | CLI scripts + manual config files | Separate apps & launch agents | **Single `.app` double-click, zero CLI** |
| **Desktop UX** | Terminal text stream | None | Basic toggles or status only | **Magnetic `Gemini.app` dock + 12-module console** |
| **Safety & Undo** | Mostly permissive | Sandbox/snapshots without UI bar | Single-purpose (only tunnels or only undo) | **3-tier guard + `sandbox-exec` + Time Machine + Plan B fork** |
| **Workflow Loop** | Manual tracking | Ledger-focused | None | **Auto `tasks/todo.md` + `tasks/summary.md` + 14-day ledger** |

---

## Architecture

```mermaid
flowchart LR
    Clients["Gemini.app / Desktop & Web AI Clients"] <-->|"Streamable HTTP or stdio"| Gateway["4x4 Entry & Auth Gateway (:28890)"]
    Gateway --> Core["Minimal 5-Tool Python MCP Core"]
    Core <--> Guard["Ask / Auto / Bypass Guardrails & sandbox-exec"]
    Core <--> TM["File Time Machine & Plan B Fork Handoff"]
    Core <--> ExtHub["Extension Hub (16 Builtins · Skills · External MCPs · SSH)"]
    Core <-->|"127.0.0.1:8890 HTTP + SSE"| Host["GeminiMate.app (Swift AppKit + WKWebView Vibrancy)"]
```

- **Native macOS Shell (`app/`)**: Swift AppKit host using `NSVisualEffectView` (`.behindWindow`), `WKWebView` offline bridge, 5-color menu bar status lamp, and `ProcessSupervisor` lifecycle management.
- **Zero-Dependency Python Kernel (`core/`)**: Pure Python 3.10+ standard library implementing Streamable HTTP (`/mcp`), `--stdio`, 4×4 Tunnel & Auth (`URL Token`, `Bearer`, `Basic`, `OAuth 2.1 + PKCE`), `cloudflared` supervision, File Time Machine, Skill & External MCP orchestration, Remote SSH (`BatchMode` + `SSH_ASKPASS`), and local JSONL ledger.
- **100% Offline Web Console (`ui/`)**: Self-contained HTML/CSS/JS with zero external network or CDN requests, bilingual (`English` / `简体中文`) hot-switch, and 4 curated themes (`Cupertino Light`, `Warm Paper`, `Nordic Mist`, `Native Dark`).

Deep technical details, security boundaries, and local APIs are documented in [Architecture & Technical Specification](./docs/ARCHITECTURE.md).

---

## Quick Start

### Option 1: macOS Prebuilt App (Recommended)

1. Download `GeminiMate-v1.2.1-macOS.zip` from [GitHub Releases](https://github.com/zyYuc/gemini-mate/releases/latest).
2. Double-click the archive and move `GeminiMate.app` into `~/Applications` or `/Applications`.
3. **Do not double-click it first**: this project currently has no Apple Developer ID notarization. macOS may say “cannot verify the developer” or “is damaged”. In Finder, hold **Control**, click `GeminiMate.app`, choose **Open**, then confirm **Open**. This is macOS’s first-download security check; it does not mean the archive is corrupt.
4. If macOS still blocks it, open **System Settings → Privacy & Security**, find the blocked GeminiMate message, click **Open Anyway**, enter your login password, and confirm.
5. Use Terminal only as a fallback (remove the quarantine flag from this app only):
   ```bash
   xattr -dr com.apple.quarantine ~/Applications/GeminiMate.app
   open ~/Applications/GeminiMate.app
   ```
   If you used `/Applications`, replace the path accordingly.

### Option 2: Windows Prebuilt Package (Zero Python Required)

1. Download `GeminiMate-v1.2.1-Windows-x64.zip` from [GitHub Releases](https://github.com/zyYuc/gemini-mate/releases/latest) and extract it to any folder.
2. Double-click `GeminiMate.exe` to start the local MCP server (`127.0.0.1:28890/mcp`) and automatically open the browser console (`http://127.0.0.1:8890/`), with a system tray icon for quick Read-Only / Halt / Quit controls.
   - *First-run Windows SmartScreen prompt*: because open-source builds are unsigned, click **More info → Run anyway** once.
   - *Sandbox note*: macOS `sandbox-exec` is unavailable on Windows; shell commands run directly via PowerShell/cmd while still guarded by workspace boundaries, secret hiding, and approval modes.

### Option 3: Local Web Console / Build from Source (macOS, Windows & Linux)

Run the web console directly on any OS with **Python 3.10+**:

```bash
git clone https://github.com/zyYuc/gemini-mate.git
cd gemini-mate
python3 -m core --http
# Open http://127.0.0.1:8890/ in your browser
```

To build native macOS `.app` (requires Xcode Command Line Tools):

```bash
bash scripts/build_app.sh --install
open ~/Applications/GeminiMate.app
```

### Connect Your AI Client in 60 Seconds

1. **Select a Project**: Open **Workspaces** in GeminiMate and pick your project folder (optionally add read-only or read-write `@alias` mounts).
2. **Copy Connection Config**: Open **Tunnel & Access** (dual-card view):
   - **Left Card — Local Service (Always On)**: always stays reachable at `http://127.0.0.1:28890/mcp` with zero-auth loopback bypass for local desktop/CLI clients (`Gemini.app`, `Claude Desktop`, `Cursor`, `Claude Code`), even while a public tunnel is running.
   - **Right Card — Public Access (Pick 1 of 3)**: choose **Quick Tunnel**, **Named Tunnel**, or **External Gateway** with **URL Token** / **Bearer** / **Basic** / **OAuth 2.1**, start independently, and click **Check Public URL** to verify end-to-end reachability.
3. **Adjust Guardrails**: Pick **Ask**, **Auto** (recommended), or **Bypass** in **Permissions**, and toggle **Halt** or **Steer** live whenever needed.

For step-by-step screenshots-free instructions covering every client and module, see the [Complete English User Guide](./docs/USER_GUIDE.md).

---

## Core Capabilities (12 Modules)

| Group | Module | Key Capabilities |
| :--- | :--- | :--- |
| **Monitor** | **Activity** | Live SSE timeline, collapsed consecutive `read` groups, keyword/type filters, **Steer & Halt** bar |
| | **Ledger** | 7d / 30d / all-time KPIs, 14-day bar chart, slowest-command audit, Markdown session export |
| | **Time Machine** | Automatic pre-edit snapshots, manual checkpoints, line-level diff viewer, 1-click **Restore** & **Fork (Plan B)** |
| **Workspace** | **Workspaces** | Native folder picker, `@alias` read-only / read-write mounts, live `tasks/todo.md` & `tasks/summary.md` preview |
| | **Agent Rules** | One-time per-session `AGENTS.md` / `CLAUDE.md` injection toggle with built-in style & safety presets |
| **Tunnel & Guard** | **Tunnel & Access** | **4×4 Entry × Auth matrix** (`Local Only`, `Quick Tunnel`, `Named Tunnel`, `External Gateway` × `URL Token`, `Bearer`, `Basic`, `OAuth 2.1 + PKCE`), local/public ping & setup guides |
| | **Permissions** | **Ask** / **Auto** / **Bypass** (with `readOnlyHint: true` annotations), Workspace confinement & Secret hiding |
| **Extensions** | **Tools** | Core 5 toggles, log fold threshold (`120` lines default), collapsible **16 Built-in Extensions** with 1-click pinning |
| | **Skills** | Auto-discovers major agent skill directories (symlink-aware & grouped), batch toggles, `SKILL.md` editor, **Folder / GitHub** import |
| | **External MCPs** | Read-only config discovery (disabled by default, URL secrets masked), `STDIO` / `HTTP` / `SSE`, JSON paste, per-tool pinning & **Browser OAuth 2.1** |
| | **Remote Hosts** | Host cards with **Green / Red / Amber status lamps**, `~/.ssh/config` import, `SSH_ASKPASS` isolation (`0600`), Read-Only command whitelist |
| **System** | **Preferences** | Instant `English` / `简体中文` switch, 4 themes, auto-start/tray/dock toggles, automatic long-log cleanup (`gzip`/`archive`/`delete`), runtime health check & sanitized diagnostics |

---

## Tooling Ecosystem

- **5 Top-Level Core Tools**: `read` (800-line default, binary-safe, dir listing), `write`, `edit` (strict match, auto-snapshot), `bash` (7200s max, `sandbox-exec`, auto-folded logs), `extension_hub` (`list` / `inspect` / `call`).
- **2 Conditional On-Demand Gateways** *(shown automatically when enabled items exist)*: `skills` (`list` / `search` / `read`) and `external_mcp` (`list` / `search` / `inspect` / `call`).
- **16 Built-in Extensions** *(under `extension_hub` or pinned)*: `view_image`, `preview_image_grid`, `read_doc` (PDF/DOCX/XLSX/PPTX), `search_text`, `list_files`, `code_outline`, `read_symbol`, `read_batch`, `git_ops`, `read_folded_log`, `project_memory`, `sys_info`, `job_status`, `job_output`, `job_kill`, `agent_chat`.
- **Log & Ledger Governance**: `events.jsonl` auto-rotates atomically at `20 MB` (`0600`), `core.log` records redacted key lifecycle/error events with `5 MB` auto-truncation, and folded `bash`/`ssh` logs support optional `gzip` / `archive` / `delete` cleanup in Preferences.

---

## Development, Testing & Verification

Run the full verification suite (Python bytecode compile, isolated `unittest` suite, Node `--check` on rendered JS, temporary `.app` build & `codesign --verify`, and open-source privacy/secret scan):

```bash
bash scripts/run_tests.sh
```

Community & security guidelines:
- [Contributing Guide (EN / 中文)](./CONTRIBUTING.md)
- [Security Policy (EN / 中文)](./SECURITY.md)
- [Changelog (EN / 中文)](./CHANGELOG.md)

## License

Released under the [MIT License](./LICENSE).
