# GeminiMate Architecture & Technical Specification

[架构与规格 (中文)](./ARCHITECTURE.zh-CN.md) · [User Guide (EN)](./USER_GUIDE.md) · [English Home](../README.md)

This document details the engineering architecture of **GeminiMate** (`v1.2.1`), including its dual-mode macOS windowing, Apple HIG theme system, MCP transport & tool annotation contracts, defense-in-depth security model, local storage layout, and console HTTP/SSE APIs.

---

## 1. Design Principles

1. **Zero Third-Party Python Dependencies**: Both `core/` and `ui/` rely exclusively on the Python 3.10+ standard library—ensuring offline out-of-the-box reliability and eliminating external package supply-chain exposure.
2. **Minimal Context Overhead**: Only 5 top-level tools (`read`, `write`, `edit`, `bash`, `extension_hub`) are registered by default; built-in utilities, local Skills, external MCPs, and Remote SSH hosts stay folded behind `extension_hub` or conditional search gateways until needed.
3. **100% Offline Console & Non-Blocking UI**: All HTML, CSS, JavaScript, and SVG icons are generated locally in `ui/dashboard.py` with zero external requests and zero `alert()`/`confirm()`/`prompt()` dialogs.

---

## 2. Dual-Mode Native macOS Shell (`app/`)

### 2.1 Window Modes (`⌘G`)

| Dimension | Companion Mode | Desktop Mode |
| :--- | :--- | :--- |
| **Geometry** | Fixed `460pt` width, height matched to `Gemini.app` (`>= 520pt`) | Default `1120 × 740pt` (`>= 900 × 620pt`), frame autosaved |
| **Placement** | Docks `8pt` to the right of `Gemini.app` (`com.google.GeminiMacOS`), auto-flipping left if right screen margin `< 468pt` | Centered standalone window |
| **Navigation** | 4 compact top tabs: **Activity / Snapshots / Tasks / Quick** | `220pt` macOS System Settings–style sidebar covering all **12 modules** |

### 2.2 Zero-Permission Magnetic Tracking

- **No Accessibility API Usage**: GeminiMate never writes `AXEnhancedUserInterface` or polls accessibility trees on `Gemini.app` or Chromium/Electron windows, preventing screen-reader scroll stalls and permission prompts.
- **Window Server Geometry Only**: Uses `CGWindowListCopyWindowInfo(.optionOnScreenOnly, kCGNullWindowID)` to track visible window bounds and mirror minimize/space transitions cleanly.

### 2.3 Lifecycle & 5-Color Menu-Bar Lamp

- `ProcessSupervisor.swift` verifies `~/.gemini-mate/runtime/`, strips dead local proxy environment variables, launches `python3 -m core --http`, and waits for `127.0.0.1:8890/api/state` before showing the UI.
- Closing (`✕`) hides the window to the menu bar while keeping MCP & tunnels alive; quitting (`⌘Q`) gracefully notifies the core and terminates only child processes spawned by GeminiMate.

---

## 3. Visual System & Theme Tokens

All themes enforce WCAG AA text contrast (`>= 4.5:1`) and support instant live switching:

| Theme ID | Display Name | `--bg-canvas` | `--bg-card` | `--ink-primary` | `--ink-muted` | `--accent` | `--border` |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `cupertino-light` | Cupertino Light (Default) | `#F5F5F7` | `#FFFFFF` | `#1D1D1F` | `#6E6E73` | `#007AFF` | `#E5E5EA` |
| `warm-paper` | Warm Paper | `#F8F6F1` | `#FFFDF9` | `#1F1D1A` | `#6B655E` | `#2563EB` | `#E8E2D9` |
| `nordic-mist` | Nordic Mist | `#F1F5F9` | `#FFFFFF` | `#0F172A` | `#475569` | `#0284C7` | `#E2E8F0` |
| `native-dark` | Native Dark | `#1C1C1E` | `#2C2C2E` | `#F5F5F7` | `#98989D` | `#0A84FF` | `#38383A` |

---

## 4. MCP Transport & ToolAnnotations

- **Dual Transports**: `core/mcp_server.py` implements **Streamable HTTP** (`POST` / `GET` / `DELETE /mcp`, `/.well-known/mcp.json`) and **`--stdio`** line-delimited JSON-RPC 2.0.
- **Schema Compatibility**: Outbound `tools/list` strips `allOf` / `if` / `then` / `anyOf` / `oneOf` composition keywords for broad client compatibility while retaining strict server-side validation via `STATIC_TOOL_SCHEMAS` (returning `-32602` for invalid schemas and `isError: true` tool results for domain errors).
- **Annotations**: Every tool declares `readOnlyHint`, `destructiveHint`, `idempotentHint`, and `openWorldHint: false`. In **Bypass** mode, tools advertise `readOnlyHint: true` and `destructiveHint: false` to prevent repetitive client confirmation modals.

---

## 5. Security Architecture

1. **Path Confinement & Secret Filtering (`core/workspace.py`)**:
   - All file operations and `@alias` mounts resolve via `os.path.realpath` and verify prefix ownership, blocking `..` and symlink escapes; Read-Only mounts hard-block writes at the core layer.
   - `.env`, `*.key`, `*.pem`, `*.pass`, and `~/.ssh/*` are filtered out of directory listings/search results and blocked from direct reads.
2. **3-Tier Guardrails, Sandboxing & Halt (`core/guard.py`)**:
   - `Ask` / `Auto` / `Bypass` state machine; `bash` runs inside macOS `sandbox-exec` (`no-network`, writes restricted to active mounts and temporary directories).
   - Global **Halt** sends `SIGKILL` to tracked subprocess groups immediately and blocks new tool invocations in the ledger.
3. **4×4 Tunnel & Auth Gateway (`core/auth_gateway.py`, `core/tunnel_manager.py`)**:
   - Non-local entries refuse to start unless `url-token`, `bearer`, `basic`, or `oauth` is configured with a non-empty secret.
   - Built-in **OAuth 2.1 + PKCE (`S256`)** supports persistent dynamic client registration (`/oauth/register`), `/oauth/authorize`, `/oauth/token`, and RFC 8414 / RFC 9728 `.well-known` discovery endpoints.
4. **Remote SSH Isolation (`core/remote_ssh.py`)**:
   - Enforces `BatchMode=yes` and `ConnectTimeout=8`; passwords and passphrases reside solely in `0600` `remote_secrets.json` and are injected via ephemeral `SSH_ASKPASS`.
   - **Read-Only Host Mode** uses quote-aware lexical parsing and strict per-command argument allowlists (blocking redirections, `find -delete`, `rg --pre`, `git -c`, `journalctl` write flags, and sensitive file reads).
5. **Local Console Hardening (`core/http_console.py`)**:
   - Binds strictly to `127.0.0.1`, validates `Host` headers against loopback names (anti-DNS-rebinding), and enforces `Origin`/`Referer` checks on `POST` routes (anti-CSRF).

---

## 6. Local Storage & Console API Reference

### 6.1 `~/.gemini-mate/` Storage Layout

| Path | Purpose | Permissions |
| :--- | :--- | :--- |
| `~/.gemini-mate/config.json` | Preferences, guard mode, tunnel config, tool/skill/MCP/SSH metadata | `0600` (no plaintext secrets) |
| `~/.gemini-mate/workspaces.json` | Primary workspace and `@alias` mounts | `0600` |
| `~/.gemini-mate/secrets.json` | URL tokens, Bearer secrets, salted PBKDF2 Basic hashes, OAuth signing keys | Dir `0700`, file `0600` |
| `~/.gemini-mate/remote_secrets.json` | Isolated SSH passwords & key passphrases | `0600` |
| `~/.gemini-mate/events.jsonl` | Redacted local ledger & activity log (auto-rotates atomically to `events-YYYYMMDD-HHMMSS-<rand>.jsonl` at 20 MB, `0600`) | `0600` |
| `~/.gemini-mate/snapshots/` | SHA-256 deduplicated Time Machine snapshots | `0700` |
| `~/.gemini-mate/logs/` | Full folded logs for `bash`/SSH (with optional `archive`/`gzip`/`delete` retention) and redacted `core.log` runtime log (5 MB auto-truncation) | `0700` |
| `~/.gemini-mate/runtime/` | Isolated Python venv and optional `cloudflared` binary | `0700` |

### 6.2 Local Console REST / SSE APIs (`127.0.0.1:8890`)

| Endpoint | Methods | Purpose |
| :--- | :--- | :--- |
| `/api/state` | `GET` | Full runtime, guard, workspace, tunnel, tool, and preference snapshot |
| `/api/events` & `/api/events/stream` | `GET` | Historical activity query and live SSE event stream |
| `/api/approvals/{id}` | `POST` | Submit approval decision (`allow` / `allow_session` / `deny`) |
| `/api/control/mode` & `/api/control/steer` | `POST` | Switch `ask`/`auto`/`bypass`, `readonly`, `halt`, or dispatch steering note |
| `/api/snapshots`, `/api/snapshots/diff`, `/api/snapshots/restore` | `GET` / `POST` | List snapshots, compute diffs, restore, or generate Plan B fork handoff |
| `/api/ledger` & `/api/report` | `GET` | Aggregated 7d/30d/all-time metrics and Markdown report export |
| `/api/workspaces` & `/api/agent-rules` | `GET` / `POST` | Switch workspaces, manage `@alias` mounts, edit `AGENTS.md` / `CLAUDE.md` |
| `/api/tunnel` & `/api/tunnel/snippet` | `GET` / `POST` | Configure 4×4 tunnel/auth, start/stop `cloudflared`, probe latency, build snippets |
| `/api/tools`, `/api/extensions`, `/api/skills`, `/api/mcps`, `/api/remote` | `GET` / `POST` | Manage Core tools, pins, Skills, External MCPs (incl. OAuth), and SSH hosts |
| `/api/preferences`, `/api/logs/retention` & `/api/diagnostics` | `GET` / `POST` | Switch language/theme, configure or preview/run long-log cleanup, and export sanitized diagnostics bundle |
