# Changelog / 更新日志

All notable changes to **GeminiMate** are documented in this file.  
本文件记录 **GeminiMate** 的主要版本演进与修复说明。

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
