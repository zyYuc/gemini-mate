# GeminiMate 架构与技术规格说明书

[Architecture & Specs (EN)](./ARCHITECTURE.md) · [中文使用指南](./USER_GUIDE.zh-CN.md) · [中文项目首页](../README.zh-CN.md)

本文档说明 `GeminiMate`（当前版本 `v1.2.1`）的工程架构、双形态窗口机制、Apple HIG 视觉与主题规范、MCP 协议设计、纵深安全护栏、本地数据存储布局与控制台 HTTP/SSE 接口契约。

---

## 一、设计原则与核心约束

1. **零三方依赖 Python 内核**：`core/` 与 `ui/` 全部基于 Python 3.10+ 标准库构建，既保证单 `.app` 离线开箱即用，也彻底消除供应链外部依赖风险。
2. **上下文最小化**：默认顶层只向 MCP 客户端注册 5 个高频工具（`read` / `write` / `edit` / `bash` / `extension_hub`），其余内置扩展、Skill、外部 MCP 与 Remote SSH 均按需检索与懒加载，避免开局灌入庞大 JSON Schema。
3. **100% 离线控制台与零原生阻塞弹窗**：前端全部 HTML/CSS/JS 与 SVG 图标由 `ui/dashboard.py` 内嵌生成，严禁外链与 `alert()`/`confirm()`/`prompt()`；所有确认均通过非阻塞页内浮条与内嵌抽屉完成。

---

## 二、双形态窗口与原生宿主进程（`app/`）

### 2.1 双形态切换矩阵（`⌘G`）

| 维度 | 磁吸伴侣态（Companion Mode） | 桌面完整态（Desktop Mode） |
| :--- | :--- | :--- |
| **尺寸约束** | 宽度锁定 `460pt`，高度自动匹配 `Gemini.app`（最低 `520pt`） | 默认 `1120 × 740pt`，最小 `900 × 620pt`，自动记忆用户调整的尺寸与位置 |
| **跟随策略** | 自动贴靠 `Gemini.app`（Bundle ID `com.google.GeminiMacOS`）右侧 `8pt`；右侧空间不足 `468pt` 时贴左侧 | 独立居中窗口 |
| **导航结构** | 顶部 4 胶囊页签：**活动 / 时光机 / 待办 / 快捷控制** | 左侧 `220pt` 苹果系统设置风分组导航（完整 12 大模块） |

### 2.2 免辅助权限磁吸算法

- **严禁触碰 Accessibility API**：绝不向 `Gemini.app` 或任何 Chromium/Electron 窗口写入 `AXEnhancedUserInterface` 或轮询无障碍树（避免触发屏幕阅读器模式卡顿）。
- **纯图形层实现**：通过 `CGWindowListCopyWindowInfo(.optionOnScreenOnly, kCGNullWindowID)` 定期读取在屏窗口边界矩形，零弹窗权限即可精准贴边并在目标窗口最小化或切走时同步隐藏。

### 2.3 生命周期与五色菜单栏状态灯

- `ProcessSupervisor.swift` 启动时自动检查 `~/.gemini-mate/runtime/` 隔离环境，清理失效代理环境变量后拉起 `python3 -m core --http`，确认 `127.0.0.1:8890/api/state` 健康后呈现界面。
- 点击窗口红叉 `✕` 仅隐藏窗口退驻菜单栏；按 `⌘Q` 或点击菜单栏退出时，先通知内核保存状态，再精准终止自有内核与 `cloudflared` 子进程。

---

## 三、视觉规范与四套主题色板

正文对比度统一满足 WCAG AA（`>= 4.5:1`），支持在设置页一键热切换：

| 主题 ID | 中文名 / 英文名 | 窗口底色 (`--bg-canvas`) | 卡片表面 (`--bg-card`) | 主文字 (`--ink-primary`) | 次文字 (`--ink-muted`) | 强调色 (`--accent`) | 边框 (`--border`) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `cupertino-light` | 纯净果白 / Cupertino Light（默认） | `#F5F5F7` | `#FFFFFF` | `#1D1D1F` | `#6E6E73` | `#007AFF` | `#E5E5EA` |
| `warm-paper` | 温润纸感 / Warm Paper | `#F8F6F1` | `#FFFDF9` | `#1F1D1A` | `#6B655E` | `#2563EB` | `#E8E2D9` |
| `nordic-mist` | 北欧冷瓷 / Nordic Mist | `#F1F5F9` | `#FFFFFF` | `#0F172A` | `#475569` | `#0284C7` | `#E2E8F0` |
| `native-dark` | 深色静谧 / Native Dark | `#1C1C1E` | `#2C2C2E` | `#F5F5F7` | `#98989D` | `#0A84FF` | `#38383A` |

---

## 四、MCP 协议传输与工具注解规范

- **双通道传输**：`core/mcp_server.py` 原生实现标准 **Streamable HTTP**（`POST` / `GET` / `DELETE /mcp` 及 `/.well-known/mcp.json`）与 **`--stdio`** 逐行 JSON-RPC 2.0 管道。
- **Schema 兼容策略**：对外 `tools/list` 自动剥离部分客户端不兼容的 `allOf` / `if` / `then` / `anyOf` / `oneOf` 组合关键字，同时在服务端 `STATIC_TOOL_SCHEMAS` 保留严格结构校验（参数类型错误返回 JSON-RPC `-32602`，工具业务异常返回 MCP 工具结果 `isError: true`）。
- **工具注解（`ToolAnnotations`）**：全量工具显式声明 `readOnlyHint`、`destructiveHint`、`idempotentHint`、`openWorldHint: false`；在 **Bypass 模式** 下，内核统一声明 `readOnlyHint: true`、`destructiveHint: false` 以消除部分网页或桌面客户端的重复确认弹窗。

---

## 五、纵深安全模型

1. **路径隔离与凭据隐藏（`core/workspace.py`）**：
   - 所有文件读写与 `@别名` 挂载均经 `os.path.realpath` 规范化并校验前缀归属，封堵 `..` 与软链接逃逸；只读挂载在底层拦截写动作。
   - `.env`、`*.key`、`*.pem`、`*.pass`、`~/.ssh/*` 等敏感文件默认从列目录与搜索结果中隐藏并拦截直读。
2. **三档审批、沙盒与急停（`core/guard.py`）**：
   - `Ask` / `Auto` / `Bypass` 三档状态机；`bash` 在 macOS `sandbox-exec` 下执行（默认断网、仅允许写工作区与临时目录）。
   - 支持一键全局 **急停（Halt）**：立即终止运行中子进程组（`SIGKILL`），并阻断后续任何新工具调用写入账本。
3. **4×4 公网鉴权网关（`core/auth_gateway.py` & `core/tunnel_manager.py`）**：
   - 非 `local` 入口强制校验已启用 `url-token` / `bearer` / `basic` / `oauth` 之一且密钥非空；未配置密钥拒绝拉起 `cloudflared`。
   - `OAuth 2.1 + PKCE` 实现动态客户端持久化注册（`/oauth/register`）、授权码 `S256` 校验（`/oauth/authorize` & `/oauth/token`）与 `/.well-known/oauth-authorization-server` / `/.well-known/oauth-protected-resource` 自动发现。
4. **Remote SSH 安全隔离（`core/remote_ssh.py`）**：
   - 强制 `BatchMode=yes` 与 `ConnectTimeout=8`；密码与私钥口令仅存 `0600` `remote_secrets.json` 并通过临时 `SSH_ASKPASS` 注入，不进 `config.json` 与日志。
   - **只读主机模式**：基于引号感知词法拆分与命令白名单校验，拦截写入重定向、多命令危险参数（如 `find -delete`、`rg --pre`、`git -c`、`journalctl` 写选项及敏感路径读取）。
5. **本地控制台防护（`core/http_console.py`）**：
   - 严格绑定 `127.0.0.1`，校验 `Host` 头白名单（防 DNS 重绑定）及 `POST` 请求 `Origin` / `Referer` 来源校验（防跨站请求伪造 CSRF）。

---

## 六、本地存储布局与控制台 API 速查

### 6.1 `~/.gemini-mate/` 本地存储

| 路径 | 用途 | 安全权限 |
| :--- | :--- | :--- |
| `~/.gemini-mate/config.json` | 偏好设置、审批档位、隧道模式、工具开关、Skill/MCP/SSH 元数据 | `0600`（不含明文密码） |
| `~/.gemini-mate/workspaces.json` | 主工作区及 `@别名` 挂载配置 | `0600` |
| `~/.gemini-mate/secrets.json` | URL Token、Bearer 密钥、Basic PBKDF2 加盐哈希、OAuth 签名密钥 | 目录 `0700`、文件 `0600` |
| `~/.gemini-mate/remote_secrets.json` | Remote SSH 密码与私钥口令（独立隔离存储） | `0600` |
| `~/.gemini-mate/events.jsonl` | 本地活动流水与账本数据（自动脱敏密钥；超过 20MB 时原子轮转为 `events-YYYYMMDD-HHMMSS-<短随机>.jsonl`，权限 `0600`） | `0600` |
| `~/.gemini-mate/snapshots/` | 文件时光机 SHA-256 去重底片快照 | `0700` |
| `~/.gemini-mate/logs/` | `bash`/SSH 超长折叠日志（支持 `archive`/`gzip`/`delete` 自动清理）与脱敏运行日志 `core.log`（5MB 自截断保护） | `0700` |
| `~/.gemini-mate/runtime/` | 隔离 Python 虚拟环境与可选 `cloudflared` 二进制 | `0700` |

### 6.2 本地控制台核心 REST / SSE 接口（`127.0.0.1:8890`）

| 路径 | 方法 | 说明 |
| :--- | :--- | :--- |
| `/api/state` | `GET` | 返回内核状态、审批状态、工作区、隧道、工具定义、偏好与运行时体检信息 |
| `/api/events` & `/api/events/stream` | `GET` | 查询历史事件流 / 订阅实时 SSE 事件推送 |
| `/api/approvals/{id}` | `POST` | 提交待审批决策（`allow` / `allow_session` / `deny`） |
| `/api/control/mode` & `/api/control/steer` | `POST` | 切换 `ask`/`auto`/`bypass`、`readonly` 锁、`halt` 急停及发送转向指令 |
| `/api/snapshots` & `/api/snapshots/diff` & `/api/snapshots/restore` | `GET` / `POST` | 列举底片、生成 Diff、还原或执行「分叉还原」生成方案 B 交接单 |
| `/api/ledger` & `/api/report` | `GET` | 返回多时间跨度账本统计数据 / 导出 Markdown 会话报告 |
| `/api/workspaces` & `/api/agent-rules` | `GET` / `POST` | 管理主工作区、`@别名` 挂载及 `AGENTS.md` / `CLAUDE.md` |
| `/api/tunnel` & `/api/tunnel/snippet` | `GET` / `POST` | 切换 4×4 配置、启停隧道、测速及生成客户端连接片段 |
| `/api/tools` / `/api/extensions` / `/api/skills` / `/api/mcps` / `/api/remote` | `GET` / `POST` | 管理工具开关、置顶、Skill、外部 MCP（含 OAuth 登录）及 Remote SSH 主机 |
| `/api/preferences` / `/api/logs/retention` & `/api/diagnostics` | `GET` / `POST` | 热切换语言与主题、配置或预览/执行长日志清理 / 导出脱敏诊断包 |
