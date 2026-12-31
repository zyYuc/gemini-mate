# Changelog / 更新日志

All notable changes to **GeminiMate** are documented in this file.  
本文件记录 **GeminiMate** 的主要版本演进与修复说明。

---

## [v1.2.1] - 2026-12-31

### Changes / 更新

- The ledger counts nonzero exit codes as failures when calculating the failure rate. It rotates `events.jsonl` with an atomic rename at 20 MB by default.
  台账按非零退出码识别失败，修正失败率统计。`events.jsonl` 默认达到 20 MB 时通过原子重命名归档。
- `core.log` redacts sensitive values and uses `O_APPEND` to prevent gaps after truncation. The console can automatically delete or gzip old command logs.
  `core.log` 对敏感信息脱敏，使用 `O_APPEND` 追加写入，避免截短后出现空洞。控制台可设置自动删除旧的长命令日志或用 gzip 压缩归档。
- SSH reuses connections through `ControlMaster` on POSIX systems. Use `job_status`, `job_output`, and `job_kill` to manage remote background jobs with `ssh-` IDs.
  POSIX 系统通过 `ControlMaster` 复用 SSH 连接。远程长任务可在后台运行，凭 `ssh-` 开头的编号查询状态、读取输出或终止任务。
- Updated the Glass group chat and ledger pages. The chatroom remains available for compatibility and dispatch receipts. New chat features are on hold.
  同步 Glass 群聊与台账页面。聊天室已标注冻结，保留现有功能和派单回执，不再新增群聊特性。
- `scripts/gemini_web_dispatch.py` dispatches web tasks across multiple accounts. On macOS, `--auto-launch-profile` can start a Chrome profile when no browser is available.
  `scripts/gemini_web_dispatch.py` 支持多账号网页派单。macOS 上没有可用浏览器时，可用 `--auto-launch-profile` 自动拉起指定的 Chrome 用户配置。
- Fixed Windows test assumptions about response order and SSH paths. On macOS, all 159 tests passed and Swift compiled without warnings.
  修正 Windows 测试对回复顺序和 SSH 路径的假设。macOS 本机 159 项回归测试全部通过，Swift 编译零告警。

---

## [v1.2.0] - 2026-12-24

### Added & Improved / 新增与改进
- **Liquid Glass Console Frontend (`ui/glass_dist`)**: Added optional bundled Liquid Glass web console UI served when `theme` is set to `liquid-glass` (with `?classic=1` fallback to the classic dashboard), packaged automatically in both macOS and Windows builds.
  新增可选的「液态玻璃（`liquid-glass`）」现代前端控制台静态包（`ui/glass_dist`），切换对应主题后自动加载（支持 `?classic=1` 临时切回经典界面），并已纳入 macOS 与 Windows 双平台打包。
- **Multi-Agent Live Chatroom (`tool:agent_chat`)**: Added `core/agent_chat.py` and a real-time **Agent Chat** console tab (desktop & magnetic dock) with rounded chat bubbles, brand/hash avatars, source client badges, live listening indicators, quote replies, room switching, one-click invite prompt copy, and direct host interjection. Supports bash-free long-polling (`send` / `wait` / `read` / `rooms` / `clear`) with instant wake-up across connected web and desktop MCP clients.
  新增原生多 Agent 实时群聊桥接工具 `tool:agent_chat`（`core/agent_chat.py`）与控制台「Agent 群聊」页签（适配桌面完整态与 `460pt` 磁吸伴侣态）：支持清爽圆角聊天气泡、品牌/哈希专属头像、来源客户端标识、在线「等待接话」呼吸绿点、引用回复、多房间切换、一键复制进群口令与主持人底部直接插话；内置免 `bash` 长轮询（`send` / `wait` / `read` / `rooms` / `clear`），消息到达 0ms 唤醒等待中的其他 Agent。
- **Beginner-friendly macOS installation guidance**: Added Finder **Control-click → Open**, **System Settings → Privacy & Security → Open Anyway**, and a narrowly scoped Terminal fallback for the current non-notarized macOS package.
  补充 macOS 新手安装路径：优先使用 Finder「按住 Control 点击 → 打开」、系统设置「隐私与安全性 → 仍要打开」，终端命令仅作为最后兜底，且只移除应用自身的隔离标记。
- **Optional Pi Subagent Tool (`subagent`)**: Added `core/subagent.py`, an opt-in top-level `subagent` MCP tool (`run` / `status` / `list` / `get` / `cancel`), and a configuration card under **Tools**. Runs local Pi CLI with `--no-session --no-mcp --no-extensions --no-approve`, defaults to read-only tools (`read,grep,find,ls`), gates `readwrite` behind an explicit console switch plus Guard approval, redacts credentials from returned output, enforces concurrency and timeout limits, and supports background jobs plus cancellation.
  新增可选的 Pi 子代理顶层工具 `subagent`（默认关闭，开启后在「工具」页管理）：通过 `--no-session --no-mcp --no-extensions --no-approve` 防止递归调用，默认只读工具（`read,grep,find,ls`），写入模式须手动开启并过审批闸门；支持凭据脱敏、并发与超时上限、后台任务查询与取消。
- **Background Jobs & Responsive MCP**: Added background `bash` jobs with status, output, and termination controls; capped synchronous local and SSH calls at `240s`; kept `stdio` requests responsive during slow tools and stopped subprocesses when HTTP clients disconnect.
  新增后台 `bash` 任务的状态查询、输出读取与终止能力；将本机命令和 SSH 同步等待上限收紧至 `240` 秒；慢工具执行期间仍可响应 `stdio` 请求，并在 HTTP 客户端断开时中止对应子进程。
- **SSH Failover & Reachability**: Added optional fallback hosts and `wait_reachable`; retry commands only after clear SSH connection failures to avoid repeating timed-out or ambiguous operations; preserve both head and tail when folding long output.
  新增 SSH 备用地址与 `wait_reachable` 等待能力；仅在明确的 SSH 连接故障时切换，避免因超时或结果不明而重复执行命令；长输出折叠时保留开头与结尾。
- **Validation**: All 95 unit tests, temporary macOS app packaging checks, and privacy scans pass.
  95 项单元测试、临时 macOS 应用打包校验与隐私扫描全部通过。

---

## [v1.1.0] - 2026-12-16

### Added & Improved / 新增与重构
- **Cross-Platform Core (`macOS` + `Windows` + `Linux` Web Console)**: Extracted `core/platform_compat.py` to replace POSIX-only process-group kills (`os.killpg`), `pwd` lookups, `chmod` assumptions, and `osascript` folder dialogs with unified cross-platform implementations (`PowerShell`/`cmd`, `taskkill /T /F`, `getpass.getuser()`, Windows Forms native dialogs, and non-sandbox graceful fallback).
  新增跨平台底层适配层 `core/platform_compat.py`：统一替换 macOS 专属的进程组强杀、`pwd`、`chmod`、`osascript` 弹窗与 `sandbox-exec` 强依赖；Windows 与 Linux 可直接运行本机终端与完整网页控制台。
- **Windows Desktop Launcher & Automated Dual-Platform CI/Release**: Added `app/win_launcher.py` (standalone Edge/Chrome app window + system tray controls), `scripts/build_windows.ps1` (PyInstaller packaging), and `.github/workflows/ci.yml` & `release.yml` for automated testing and building both `macOS` and `Windows-x64` packages on every release.
  新增 Windows 零配置桌面启动器 `app/win_launcher.py`（独立应用窗 + 系统托盘菜单）与 `scripts/build_windows.ps1` 打包脚本，并接入 GitHub Actions 双平台自动化测试与自动发版流水线。
- **Sidebar Footer Version Badge & GitHub Link**: Displayed the live `GeminiMate` version and a one-click GitHub repository button at the bottom-left of the sidebar, plus platform detection in **Runtime Health** and macOS-only labeling for sandbox toggles on other OSes.
  在控制台左下角新增软件版本号显示与 GitHub 仓库一键跳转按钮，运行环境新增系统平台检测，非 macOS 系统自动标注沙盒开关为「仅 macOS 支持」。

---

## [v1.0.5] - 2026-12-16

### Added & Improved / 新增与重构
- **Transparent Permission Controls (`sandbox_enabled` & `allow_network`)**: Added explicit **Enable command sandbox (`sandbox-exec`)** and **Allow network access in commands** toggles alongside **Restrict workspace** and **Hide secrets**, plus 3 one-click presets (**Safe Sandbox**, **Daily Dev**, **Full Access**), synced `list_files`/`search_text`/`view_image` secret filtering, and live **MCP Instructions & Tool Descriptions Preview** in the **Permissions & Safety** console.
  新增 **启用命令系统沙盒（`sandbox-exec`）** 与 **允许命令访问网络** 显式开关（不再有后台隐藏限制），提供 **安全沙盒 / 日常开发 / 完全放行** 三档一键预设，使内置扩展同步遵守隐藏凭据开关，并在控制台实时预览发给 AI 的真实权限说明与动态工具描述。
- **Top-Level `remote_ssh` Tool**: Exposed enabled Remote SSH hosts as a first-class `remote_ssh` (`list` / `test` / `run`) MCP tool so AI sees and executes remote commands directly without being blocked by local bash sandbox networking or secret-hiding rules (while preserving `extension_hub` `ssh:<alias>` compatibility).
  将已启用的远程主机直接暴露为顶层 `remote_ssh` 工具（含主机摘要），不再受本地沙盒断网或隐藏私钥规则阻塞，同时保留 `extension_hub` 原有调用兼容。
- **Smart Stdio-to-HTTP Bridge (`StdioHttpBridge`)**: `--stdio` now automatically bridges to the running `GeminiMate.app` HTTP core (`127.0.0.1:28890/mcp`) when available—unifying activity logs, workspace switches, emergency halt, steering, and pushing `notifications/tools/list_changed` on changes—and seamlessly falls back to an in-process service when offline (use `--standalone` to force isolated mode).
  将 `--stdio` 升级为智能桥接代理：主内核在线时自动透明转发至本地主进程并实时推送 `notifications/tools/list_changed`，解决 `--stdio` 客户端与桌面伴侣双进程脑裂问题，离线时无缝回退独立兜底。
- **Reliability & Protocol Fixes**: Added automatic `workspaces.json` hot-reloading across processes, `Guard`-registered SSH subprocess management (supporting instant halt interruption and graceful `exit_code=124` timeouts), and HTTP `Transfer-Encoding: chunked` + `OPTIONS` preflight support. All 69 isolated tests pass.
  补全跨进程工作区热重载、SSH 命令纳入全局急停管控与超时友好返回（`exit_code=124`）、以及 HTTP `Transfer-Encoding: chunked` 与 `OPTIONS` 预检兼容；全量 69 项隔离单测全部通过。

---

## [v1.0.4] - 2026-12-15

### Changed & Added / 改进与新增
- **Dual-Channel Always-On Local + 3-Way Public Access UI**: Split **Tunnel & Access** into two side-by-side frosted-glass cards—left **Local Service (Always On)** with default loopback bypass (`local_bypass_auth: true` auto-migrated unless `local_require_auth` is enabled) and independent **Copy Endpoint / Copy Config / View Config / Ping**, plus right **Public Access (Pick 1 of 3)** across `Quick Tunnel`, `Named Tunnel`, and `External Gateway` with independent **Check Public URL** verification status banner.
  将 **MCP 隧道与访问** 重构为「本地服务常驻卡片 + 公网访问三选一卡片」并列架构：左侧本机回环默认常驻免密直连（旧配置自动平滑迁移），右侧在临时隧道、固定隧道、外部网关三者选一并独立控制启停、复制配置与「检查公网地址」验证提示，切换或停用公网隧道不再中断本地直连。
- **Targeted Config Snippets & Dual-Channel Tests**: Added `target: "local" | "public"` to `/api/tunnel/snippet`, `public_entry` / `local_endpoint` / `public_auth_ready` fields in status payloads, and end-to-end dual-channel tests in `tests/test_local_bypass.py`.

---

## [v1.0.3] - 2026-12-15

### Added / 新增
- **Concurrent Local Direct + Public/Named Tunnel Access (`local_bypass_auth`)**: Added `local_bypass_auth` (default `false`) in `core/auth_gateway.py` (`is_local_direct_request()` / `local_bypass_active()`) and passed `client_ip` from `core/mcp_server.py`. When enabled alongside Quick or Named Tunnels, local clients hitting `127.0.0.1` / `localhost` / `::1` without forwarding headers or cross-site `Origin` bypass auth while public tunnel requests remain strictly authenticated.
  新增 `local_bypass_auth` 开关（默认关闭），在满足本机回环 IP、`Host`、无转发头、安全 `Origin` 且非 `external` 模式五重条件时，允许本机客户端免密直连与固定/临时隧道同时运行，公网隧道流量仍严格鉴权。
- **Tests / 测试**：Added 6 unit & end-to-end HTTP tests in `tests/test_local_bypass.py` (63 total tests passing).

---

## [v1.0.2] - 2026-12-15

### Added / 新增
- **Open-Source Release Package**: Bilingual `README.md` / `README.zh-CN.md`, complete user guides (`docs/USER_GUIDE.md`, `docs/USER_GUIDE.zh-CN.md`), architecture specifications (`docs/ARCHITECTURE.md`, `docs/ARCHITECTURE.zh-CN.md`), `CONTRIBUTING.md`, and `SECURITY.md`.
- **Client Compatibility & ToolAnnotations**: Stripped unsupported `allOf`/`if`/`then` keywords from outbound `tools/list` schemas while preserving strict server-side `-32602` validation; added explicit `ToolAnnotations` (`openWorldHint: false`, `destructiveHint`, `idempotentHint`) across all tools and Bypass mode to eliminate repetitive client confirmation prompts.
- **Long-Task Ergonomics**: Raised `read` default limit to `800` lines, expanded `bash`/`SSH` timeout ceilings (`7200s` / `600s`), added ~100-step turn watermark guidance, and enriched SSH responses with `duration_ms`, `truncated`/`omitted_chars`/`omitted_bytes`, and folded disk logs.

### Security & Fixes / 安全加固与修复
- Hardened Remote Read-Only SSH lexical validation (quote-aware pipe parsing, path/flag checks for `find`, `grep`/`rg`, `stat`/`file`/`ls`/`wc`/`du`/`date`, `journalctl`, and `git -C`).
- Hardened local console `POST` `Origin`/`Referer` CSRF protection, loopback `Host` validation, and OAuth 2.1 dynamic client persistence.
- Fixed `CoreTools.read` `has_more`/`total_lines` accuracy when hitting the `64KB` or long-line truncation cap; cached `SkillsManager` metadata and static tool schemas.
- Generalized local proxy fallback probing across standard local proxy ports `(7890, 7897, 1087)` and system macOS proxies.

---

## [v1.0.1] - 2026-12-15

- Fixed public tunnel latency probes hitting HTTP 403 (`Cloudflare Error 1010`) by sending an explicit `User-Agent`.
- Improved Quick Tunnel startup retries, non-blocking boot, stale proxy cleanup, and actionable `429`/`1015` rate-limit guidance.
- Cleared stale tunnel error banners when stopping tunnels or switching entry modes.

---

## [v1.0.0] - 2026-12-15

- Initial standalone macOS `GeminiMate.app` release: Swift AppKit frosted-glass shell with zero-permission `Gemini.app` companion docking (`⌘G`), 5-color menu-bar status lamp, zero-dep Python MCP kernel (`read`, `write`, `edit`, `bash`, `extension_hub`), 12 built-in extensions, File Time Machine (`Restore` & `Fork Plan B`), 4×4 Tunnel & Auth gateway (with `cloudflared` and OAuth 2.1 + PKCE), Skills & External MCP discovery, Remote SSH (`BatchMode` + `SSH_ASKPASS`), and 14-day local Ledger.
