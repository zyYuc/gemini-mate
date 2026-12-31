# GeminiMate 中文使用指南

[English User Guide](./USER_GUIDE.md) · [中文项目首页](../README.zh-CN.md) · [架构与技术规格](./ARCHITECTURE.zh-CN.md)

本手册面向 **Mac 普通用户与开发者**，从零开始手把手带你完成安装、启动、连接常见 AI 客户端（`Gemini.app`、`Claude Code`、`Claude Desktop`、`Cursor`、网页版 AI），以及使用 12 大功能模块和内置工具。

---

## 目录

1. [安装与首次启动](#1-安装与首次启动)
2. [双形态窗口与菜单栏状态灯](#2-双形态窗口与菜单栏状态灯)
3. [接入你的 AI 客户端（手把手配置）](#3-接入你的-ai-客户端手把手配置)
4. [12 大功能模块详解](#4-12-大功能模块详解)
5. [内置工具全集速查表](#5-内置工具全集速查表)
6. [常见问题与排错（FAQ）](#6-常见问题与排错faq)

---

## 1. 安装与首次启动

### 1.1 运行要求

- **macOS**：macOS 13.0（Ventura）或更高版本（Apple Silicon 与 Intel 均支持）
- **Windows**：Windows 10 / 11（64 位），下载独立安装包后无需安装 Python 即可双击使用
- **通用网页版 / Linux**：Python 3.10+（一行命令 `python3 -m core --http`，浏览器访问 `http://127.0.0.1:8890/`）
- **公网隧道（可选）**：仅在需要把本地工具暴露给**网页版 AI**时，才需 `cloudflared`

### 1.2 安装方式

#### 方式 A：macOS 免编译安装包（推荐）

1. 打开 [GitHub Releases](https://github.com/zyYuc/gemini-mate/releases/latest) 下载 `GeminiMate-v1.2.1-macOS.zip`。
2. 双击解压后，将 `GeminiMate.app` 拖入 `~/Applications`（当前用户应用程序文件夹）或 `/Applications`。
3. **首次启动建议走 Finder 放行**：本项目暂未购买 Apple Developer ID 公证证书，所以 macOS 可能提示“无法验证开发者”或“已损坏”。按住 `Control` 点击应用，选择 **打开**，再确认 **打开**。这不是文件损坏，而是 macOS 对互联网下载应用的首次检查。
4. 如果仍被拦截，打开 **系统设置 → 隐私与安全性**，在“已阻止 GeminiMate”旁点击 **仍要打开**，输入登录密码并确认。
5. 只有前两种方式都失败时，才在「终端」运行下面的兜底命令：
   ```bash
   xattr -dr com.apple.quarantine ~/Applications/GeminiMate.app
   open ~/Applications/GeminiMate.app
   ```
   如果应用放在 `/Applications`，请替换命令中的路径。不要执行针对整个磁盘或整个 `~/Applications` 的清除命令。

#### 方式 B：Windows 独立桌面版（免装 Python）

1. 前往 [GitHub Releases](https://github.com/zyYuc/gemini-mate/releases/latest) 下载 `GeminiMate-v1.2.1-Windows-x64.zip`，完整解压到任意目录。
2. 双击运行 **`GeminiMate.exe`**：
   - 因开源打包未购买付费数字签名，首次打开若弹出 Windows SmartScreen 提示，点 **「更多信息 → 仍要运行」** 即可。
   - 程序会自动拉起 `127.0.0.1:28890/mcp` 服务并优先以无地址栏独立应用窗打开 `http://127.0.0.1:8890/`，同时在右下角系统托盘常驻「只读保护 / 急停 / 退出」快捷菜单。
   - 由于 Windows 没有 macOS 的 `sandbox-exec` 沙盒，“权限和安全”页面中的沙盒开关会标注「仅 macOS 支持」，本地命令经由 PowerShell / cmd 执行，仍受目录边界、凭据过滤和审批模式保护。

#### 方式 C：通用本地网页版或从源码运行（全平台）

```bash
git clone https://github.com/zyYuc/gemini-mate.git
cd gemini-mate
# macOS / Windows / Linux 直接起网页控制台：
python3 -m core --http
# 或在 macOS 编译原生 .app（需 Xcode Command Line Tools）：
bash scripts/build_app.sh --install
open ~/Applications/GeminiMate.app
```

### 1.3 首次启动自动发生什么

双击打开 `GeminiMate.app` 后，应用会自动完成以下初始化，全程无需打开终端：

1. 创建隔离数据目录 `~/.gemini-mate/`（目录权限锁为 `0700`，密钥文件锁为 `0600`）。
2. 初始化隔离的 Python 虚拟环境 `~/.gemini-mate/runtime/venv/`。
3. 在本机环回地址启动两个后台服务：
   - **本地控制台与网页界面**：`127.0.0.1:8890`
   - **MCP 服务端**：`127.0.0.1:28890`（`Streamable HTTP` 与 JSON-RPC）

---

## 2. 双形态窗口与菜单栏状态灯

### 2.1 两种窗口形态一键互切（快捷键 `⌘G`）

| 形态 | 适用场景 | 窗口特点 |
| :--- | :--- | :--- |
| **磁吸伴侣态（Companion Mode）** | 日常边跟 AI 对话边盯进度 | 宽度锁定 `460pt`，自动紧贴 `Gemini.app` 右侧（空间不足时贴左侧），**不申请“辅助功能”权限**。顶部保留 4 个高频胶囊页签：**活动 / 时光机 / 待办 / 快捷控制**。 |
| **桌面完整态（Desktop Mode）** | 精细配置项目、查账本、管插件 | 标准 `1120×740` 苹果「系统设置」风格双栏控制台，左侧完整展示 **12 大模块**，支持双栏代码 Diff 对比与 14 天柱状图。 |

> **提示**：按 **`⌘G`** 或点击窗口右上角的 **「展开 / 磁吸」** 图标可随时丝滑切换；点击左上角红色 `✕` 按钮仅隐藏窗口退驻顶部菜单栏，MCP 服务不会断线；按 **`⌘Q`** 或在菜单栏点击 **「彻底退出 GeminiMate」** 会安全停止内置内核与隧道。

### 2.2 顶部菜单栏五色状态灯

| 状态灯 | 含义 | 说明 |
| :--- | :--- | :--- |
| 🟢 绿色 | **就绪（Ready）** | 内核在线，处于「自动审批」或「Bypass」且当前无运行中动作 |
| 🔵 蓝色 | **运行中（Running）** | AI 正在执行读写文件、终端命令或扩展调用 |
| 🟠 琥珀色 | **待审批 / 只读保护** | 有高危操作在等你在页面里点允许，或全局开启了「只读锁」 |
| 🔴 红色 | **已急停 / 异常** | 你点击了全局「急停（Halt）」按钮，或内核意外停止 |
| ⚪ 灰色 | **未连接 / 启动中** | 环境初始化阶段或服务尚未启动 |

---

## 3. 接入你的 AI 客户端（手把手配置）

接入前请先完成第 1 步：**打开「工作区（Workspaces）」页，点击「选择文件夹」选好你要让 AI 工作的项目目录**。

### 3.1 场景一：本机桌面或终端 AI 客户端（左卡片「本地服务」始终生效）

在 **MCP 隧道（Tunnel & Access）** 页面左侧的 **「本地服务（Local Service）」** 卡片永远保持在线（`local_bypass_auth` 自 `v1.0.4` 起默认开启），即使右侧正在运行临时隧道或固定隧道，本机应用也可同时免密直连 `127.0.0.1:28890/mcp`，无需来回切换模式。

#### 方式 1：通过 Streamable HTTP 地址直连（推荐）

适用客户端：支持 HTTP MCP 的桌面应用与 CLI（如 `Gemini.app`、`Claude Code`、`Cursor` 等）。直接点击左侧「本地服务」卡片里的 **「复制端点」** 或 **「复制配置」**：

```json
{
  "mcpServers": {
    "geminimate": {
      "url": "http://127.0.0.1:28890/mcp"
    }
  }
}
```

#### 方式 2：通过 `--stdio` 标准输入输出管道启动（离线最稳）

适用于仅支持本地命令行 MCP 或希望按会话自动拉起内核的客户端（例如 **Claude Desktop**）：

1. 获取安装包内 Python 与内核路径，点击界面上的 **「复制 JSON 配置」**（或使用下方模板，将 `<你的用户名>` 替换为你实际的 Mac 用户名或使用真实绝对路径）：
   ```json
   {
     "mcpServers": {
       "geminimate": {
         "command": "/Applications/GeminiMate.app/Contents/Resources/runtime/../../MacOS/GeminiMate",
         "args": []
       }
     }
   }
   ```
   更通用、与桌面 UI 同步同一套状态的标准 `--stdio` 写法是直接调用隔离虚拟环境里的 Python 内核：
   ```json
   {
     "mcpServers": {
       "geminimate": {
         "command": "~/.gemini-mate/runtime/venv/bin/python3",
         "args": ["-m", "core", "--stdio"],
         "env": {
           "PYTHONPATH": "/Applications/GeminiMate.app/Contents/Resources/runtime"
         }
       }
     }
   }
   ```
   *(注：部分客户端 JSON 不展开 `~`，推荐直接在 GeminiMate 控制台的「MCP 隧道」页点 **复制 JSON 配置**，会自动填入本机真实绝对路径。)*

### 3.2 场景二：网页版 AI 与云端连接器（4×4 隧道与鉴权矩阵）

当你需要让浏览器里的网页版 AI 访问本机项目时，可在 **MCP 隧道** 界面自由组合「4 种网络入口 × 4 种身份验证」：

#### 4 种网络入口对比

| 入口模式 | 适用场景 | 前提条件 |
| :--- | :--- | :--- |
| **仅本地（Local Only）** | 本机桌面软件 / 本机 CLI | 无需隧道，无需公网密码 |
| **临时隧道（Quick Tunnel）** | 临时测试、快速把本地能力连到网页 AI | 本机安装 `cloudflared`（`brew install cloudflared`），无需 Cloudflare 账号，自动生成随机 `trycloudflare.com` HTTPS 网址 |
| **固定隧道（Named Tunnel）** | 长期稳定使用的个人域名 | 需在 Cloudflare Zero Trust 创建隧道名称与凭证 JSON，绑定固定二级域名 |
| **外部网关（External Gateway）** | 你自己已有 Caddy / Nginx / frp / 内置隧道 | 仅填你的公网 HTTPS 入口地址，GeminiMate 只负责生成并校验鉴权 |

#### 4 种身份验证方式选型

> **安全红线**：只要入口不是「仅本地」，系统**强制要求**必须启用以下 4 种鉴权之一，未设密码绝不允许启动隧道。

| 验证方式 | 原理白话说明 | 适用客户端 |
| :--- | :--- | :--- |
| **OAuth 2.1 + PKCE（最推荐）** | 网页端 AI 自动发现 `/.well-known/oauth-authorization-server`，跳出登录页面输一次你设的口令即可 | 支持标准 MCP OAuth 的网页版 AI（如 Claude 网页版、支持 OAuth 的 Gemini 连接器） |
| **网址带密钥（URL Token）** | 在链接末尾自动拼接一段高强度随机密钥（`/mcp/<token>`） | 只支持贴入单个 URL、不支持自定义请求头的简易连接器 |
| **请求头 Token（Bearer）** | 要求请求携带 `Authorization: Bearer <token>` | 支持填 HTTP Header 的 IDE、自动化脚本与网页端工具 |
| **账号密码（Basic）** | 标准 HTTP Basic Auth 用户名与密码校验（本地仅存加盐哈希） | 习惯账号密码或兼容网关的工具 |

#### 临时隧道 4 步上手

1. 确认已安装 `cloudflared`（在软件设置页可看绿色就绪状态）。
2. 在 **MCP 隧道** 选择 **临时隧道**，下方身份验证选 **OAuth 2.1**（设好登录口令）或 **URL Token**（自动生成随机密钥）。
3. 点击 **启动隧道**，等待几秒出现绿色公网状态与 HTTPS 地址（也可点「测速」确认本地/公网连通延迟）。
4. 点击 **复制连接地址** 贴入网页 AI 连接器即可开始使用；若选了 OAuth 2.1，客户端跳转授权页面时输入你刚刚设定的口令即可完成绑定。

#### 本机直连与固定/临时隧道同时运行（`local_bypass_auth`）

默认情况下，一旦开启 **临时隧道** 或 **固定隧道**，所有请求（包括本机 `Gemini.app` / `Claude Code` / `Cursor` 访问 `http://127.0.0.1:28890/mcp`）都会要求鉴权。若你希望 **本机客户端免密直连与公网/固定隧道同时生效**（公网依然严格验密），可在 `~/.gemini-mate/config.json` 的 `"tunnel"` 对象中添加 `"local_bypass_auth": true` 并重启 GeminiMate。

免密仅在以下 5 个条件**同时满足**时放行，缺一不可：
1. TCP 对端 IP 为本机回环地址（`127.0.0.1` 或 `::1`）
2. `Host` 请求头为 `127.0.0.1`、`localhost` 或 `::1`
3. 不携带任何转发头（`Cf-Connecting-Ip`、`Cf-Ray`、`X-Forwarded-For` 等，`cloudflared` 流量必带）
4. `Origin` 请求头为空或同为本机地址（防止网页跨站调用本机接口）
5. 当前入口不是 `external`（外部网关模式）

---

## 4. 12 大功能模块详解

### 监控组

1. **活动记录（Activity）**
   - 实时流式展示 AI 调用过的每一次工具，连续多次纯 `read` 会自动折叠成单行摘要。
   - 支持按关键词搜索、按「全部 / 改文件 / 跑命令 / 只读」分类筛选。
   - 底部常驻 **急刹与转向（Steer & Halt）**：点击「急停」立即强杀正在跑的命令并拦截后续工具；也可输入一句纠偏指令直接下发给 AI 转向。
2. **账本统计（Ledger）**
   - 切换近 7 天 / 近 30 天 / 全部统计口径，查看总调用数、净增删代码行数、命令耗时、拦截与回滚次数。
   - 提供 14 天每日活跃柱状图、项目维度耗时排行、最慢命令 Top 10，并支持一键导出本次会话的 **Markdown 工作报告**。
3. **文件时光机（Time Machine）**
   - AI 每次调用 `write` 或 `edit` 前，内核都会自动保存原文件底片至 `~/.gemini-mate/snapshots/`（SHA-256 去重），你也可以手动拍一张快照。
   - 点开任意底片可查看 **行级红绿代码 Diff**。
   - **一键还原**：将文件恢复到改前状态。
   - **分叉还原（Plan B 交接单）**：还原文件的同时，自动生成一段清晰的“方案 B 交接提示词”复制到剪贴板，贴回 `Gemini.app` 就能让 AI 立刻避开死胡同换思路重做。

### 工作区组

4. **工作区挂载（Workspaces）**
   - 用原生 Mac 访达选择主工作区目录；工作区外路径一律在底层拦截（防 `..` 与软链接逃逸）。
   - 需要跨目录参考其他代码或资料时，可添加 **`@别名` 挂载**（如 `@docs` 设为**只读**、`@shared` 设为**读写**）。系统会自动拒绝挂载 `/`、`/System`、`/Applications`、`~/.ssh` 等敏感路径。
   - 右侧提供当前项目 `tasks/todo.md` 与 `tasks/summary.md` 的实时预览。
5. **Agent 规则（Agent Rules）**
   - 自动检测并编辑项目根目录下的 `AGENTS.md` 或 `CLAUDE.md`（若没有可一键创建），提供极简代码风格、先写方案再改文件等预设模板。
   - 开启 **「首轮自动喂规矩」** 后，AI 在该工作区第一次调工具时会自动收到规则摘要（仅注入一次，不反复占上下文）。

### 隧道与防护组

6. **MCP 隧道（Tunnel & Access）**：见上文第 3 节。
7. **权限和安全（Permissions）**
   - **需审批（Ask）**：所有写文件、终端命令与可写远程动作挂起，等待你在页面顶部的浮条点击「允许本次 / 本轮同类放行 / 拒绝」（默认 `120s` 超时自动拒绝防止卡死）。
   - **自动审批（Auto，默认推荐）**：常规读取、工作区内有底片兜底的改写、以及安全只读命令自动放行；一旦命中多文件删除、越界路径、高危 Shell 语法或可写远程操作，立刻暂停弹出审批条。
   - **Bypass 模式（零弹窗连跑）**：本地自动放行，**同时**向 MCP 客户端声明工具为 `readOnlyHint: true`、`destructiveHint: false`、`openWorldHint: false`，有效消除部分客户端每步都要点“确认共享信息/允许执行”的弹窗打扰。
   - **两条不可绕过的底线**（即便是 Bypass 也默认坚守）：`限制在已挂载工作区内` + `自动隐藏 .env/.key/.pem/.pass/~/.ssh 等敏感凭据`，且高风险操作支持 macOS `sandbox-exec`（断外网、禁写系统路径）。

### 扩展生态组

8. **工具设置（Tools）**
   - 管理顶层 5 工具开关（`read` 恒定开启不可禁用）、超长命令行日志自动折叠阈值（默认 `120` 行）、`tasks/todo.md` 工作流引导开关，以及把 **16 项内置扩展** 一键 **置顶（Pin）** 到顶层。
9. **Skill 管理（Skills）**
   - 自动扫描本机已安装的通用技能目录（支持 Claude、Codex、Gemini 等目录及软链接追踪，自动按同系列分组折叠）。
   - 支持开关控制、点击查看或内联编辑 `SKILL.md`、从 **本地文件夹** 批量导入，以及输入 `owner/repo` 或 `/tree/...` 链接直接从 **GitHub 导入**。
   - 可在「工具设置」切换目录暴露模式：**紧凑分组目录（默认）** 或 **纯按需搜索（零初始上下文开销）**。
10. **MCP 管理（External MCPs）**
    - 只读自动发现本机其他 AI 客户端已配置的外部 MCP（为防误触，自动发现项默认全部处于关闭状态，且 URL 中的 `?key=` 等敏感查询参数自动打码）。
    - 支持 `STDIO`、`HTTP`、`SSE` 三种传输，表单与直接粘贴 `mcpServers` JSON 互切，支持按工具单独置顶，以及对 Notion / Linear 等远程 MCP 服务一键触发 **浏览器 OAuth 2.1 授权登录**。
    - 内置防环路校验：自动阻止把 GeminiMate 自己的本地端口添回外部 MCP 造成死循环。
11. **Remote 主机（Remote Hosts / SSH）**
    - 卡片式展示远程服务器，支持「一键全部测速」显示 **绿灯（在线 + 延迟 ms + 系统信息）/ 红灯（离线或报错）/ 琥珀呼吸灯（检测中）**。
    - 弹窗支持从 `~/.ssh/config` 下拉一键导入，支持私钥或密码登录（密码与私钥口令通过系统 `SSH_ASKPASS` 注入，独立保存在 `0600` 权限的 `remote_secrets.json` 中，不入 `config.json`）。
    - 每台主机可独立设为 **只读（Read-Only）** 或 **允许写入（Read-Write）**：设为只读时，底层使用严格词法解析与白名单校验，禁止重定向写入、危险参数（如 `find -delete`、`git -c`、`journalctl` 写操作）及交互提权。

### 系统组

12. **软件设置（Preferences）**
    - 即时热切换 `简体中文` / `English`。
    - 4 套磨砂玻璃主题切换：`Cupertino 极简浅`（默认）、`温润纸感`、`北欧雾霭浅`、`原生深色`。
    - 启动即开启核心服务、关闭窗口退驻菜单栏、跟随 `Gemini.app` 自动磁吸等开关。
    - **长日志自动清理**设置卡片：支持开关、清理模式（`gzip` 压缩归档 / `archive` 原样归档 / `delete` 删除）、保留天数、最多保留份数，以及非阻塞的「预览候选」与「立即清理」按钮。
    - 内置环境体检面板（显示 Python、venv、`cloudflared`、`sandbox-exec` 状态）与 **一键复制脱敏诊断包**（已自动抹除全部密钥与本机用户名，方便反馈 Issue）。

---

## 5. 内置工具全集速查表

### 5.1 顶层核心工具（5 个）+ 按需网关（2 个）

| 工具名 | 说明与关键能力 |
| :--- | :--- |
| `read` | 读文本文件（默认 800 行，支持 `offset`/`limit` 行号切片；大文件流式截断标记 `has_more`/`truncated`；自动拦截二进制文件）或列出目录条目。 |
| `write` | 新建文件或整文件覆写；执行前自动触发「文件时光机」保留底片。 |
| `edit` | 精准局部替换（严格匹配 `old_string` -> `new_string`，找不到或多处歧义时拒绝猜测）；修改前自动留底片。 |
| `bash` | 在主工作区根目录执行 Shell 命令（单次上限 `7200s`，支持 `sandbox-exec` 沙盒、长输出自动折叠并把原稿落盘 `~/.gemini-mate/logs/`）。 |
| `extension_hub` | 扩展总闸，通过 `action`: `list` / `inspect` / `call` 按需发现并调用 16 项内置实用工具及 Remote SSH 主机。 |
| `skills` | *(仅当启用了 Skill 时出现)* 支持 `list` / `search` / `read`，读取本地 Skill 的 `SKILL.md` 操作指南。 |
| `external_mcp` | *(仅当启用了外部 MCP 时出现)* 支持 `list` / `search` / `inspect` / `call`，统一走权限闸门与账本记录。 |

### 5.2 16 项内置实用扩展（通过 `extension_hub` 调用或置顶直调）

| 分类 | 工具 ID | 功能说明 |
| :--- | :--- | :--- |
| **媒体与文档** | `tool:view_image` | 读取本地图片（PNG/JPG/WEBP/GIF/BMP）返回多模态图像内容块供视觉模型查看 |
| | `tool:preview_image_grid` | 将多张图片智能拼成带 `[编号] 文件名` 标牌的网格大图一次查看（省流量与轮次） |
| | `tool:read_doc` | 纯 Python 标准库提取 PDF、DOCX、XLSX、PPTX 文本与表格内容（无需安装额外 Office 库） |
| **代码检索与结构** | `tool:search_text` | 在工作区及 `@别名` 目录中做全文/正则检索，自动跳过 `.git`、`node_modules` 与敏感凭据 |
| | `tool:list_files` | 树形或平铺列出目录文件结构，支持通配符过滤 |
| | `tool:code_outline` | 提取 Python / JS / TS / Swift / Shell / Markdown 的类、函数与标题大纲及起止行号 |
| | `tool:read_symbol` | 按函数名/类名精准直读对应代码块（配合 `code_outline` 极大节省 Token） |
| | `tool:read_batch` | 一次性批量读取多个文件片段，总字符超限时明确标记截断状态 |
| **版本与日志** | `tool:git_ops` | 受控只读 Git 查看（`status` / `diff` / `log` / `show` / `branch`），严禁危险写入参数 |
| | `tool:read_folded_log` | 按行号或末尾倒序读取被 `bash` / SSH 折叠存盘的完整长日志（兼容活动 `.log`、`archive/*.log` 与 `archive/*.log.gz`） |
| | `tool:job_status` | 查询后台 `bash` 与 `remote_ssh(background=true)`（`ssh-` 前缀）任务运行状态、PID、退出码与耗时 |
| | `tool:job_output` | 按行号切片或倒序读取后台 `bash` 与 `remote_ssh(background=true)`（`ssh-` 前缀）任务输出日志 |
| | `tool:job_kill` | 终止运行中的后台 `bash` 或 `remote_ssh(background=true)`（`ssh-` 前缀）任务及其进程组 |
| **记忆与环境** | `tool:project_memory` | 读写当前项目工作区持久化的结构化备忘（如常用命令、架构约定） |
| | `tool:sys_info` | 查看当前操作系统、CPU/内存概况及已挂载工作区基础信息 |
| | `tool:agent_chat` | **【已冻结 · 兼容/派单回执模式】** 多 Agent 协同群聊与共享任务看板；仅保留现有兼容与派单回执能力，不再新增群聊特性 |

### 5.3 日志治理与账本轮转

- **`events.jsonl` 自动轮转**：账本文件达到 `20 MB` 阈值时，原子归档为同目录 `events-YYYYMMDD-HHMMSS-<短随机>.jsonl`（权限 `0600`），并新建干净的 `events.jsonl`，不丢失当前写入事件。
- **`core.log` 轻量运行日志**：仅记录关键节点（内核启停、隧道启停与异常重连、MCP/HTTP 未捕获异常或超时），自动脱敏密钥并内置 `5 MB` 超限原地自截断保护。
- **长日志自动清理**：在「软件设置 → 长日志自动清理」中可配置 `gzip`（压缩归档并删除原文件释放空间）、`archive`（原样移动归档）或 `delete`（直接删除），默认关闭；仅处理超过 60 秒写入宽限期的 `bash-*`/`ssh-*` 折叠日志，绝不触碰 `core.log`、`job-*` 或符号链接。

---

## 6. 常见问题与排错（FAQ）

1. **双击打不开，提示“已损坏”或“无法验证开发者”怎么办？**
   - 先在 Finder 中按住 `Control` 点击应用并选择 **打开**；仍被拦截时到 **系统设置 → 隐私与安全性 → 仍要打开**。最后才执行 `xattr -dr com.apple.quarantine ~/Applications/GeminiMate.app`。当前开源包只有临时签名，没有付费 Apple Developer ID 公证。
2. **启动「临时隧道（trycloudflare.com）」提示 `429` 或 `1015` 限流怎么办？**
   - 这是 Cloudflare 免费临时隧道的公开 IP 频次限制：请等待 1～2 分钟再试，或切换代理节点；长期使用建议改用免费的 **固定隧道（Named Tunnel）**。
3. **默认端口 `8890` 或 `28890` 与我电脑上的其他软件冲突怎么办？**
   - 可在启动前通过环境变量自定义：`GEMINIMATE_CONSOLE_PORT=18890 GEMINIMATE_MCP_PORT=28891 open ~/Applications/GeminiMate.app`。
4. **开启了本地代理工具导致 `trycloudflare.com` 公网测速失败或连不上？**
   - GeminiMate 内置了失效本地代理自动清理与常见本机代理自动探测（同时强制绕过 `127.0.0.1`、`100.64.0.0/10`、`192.168.0.0/16` 等内网地址）。若系统全局代理开启但节点断连，请先检查代理软件状态再点击测速。
5. **如何彻底备份或卸载？**
   - 全部用户配置、工作区列表、底片快照与账本均存放在 `~/.gemini-mate/`。卸载只需退出软件（`⌘Q`）后将 `GeminiMate.app` 移入废纸篓；如需彻底清空数据，一并删除 `~/.gemini-mate/` 即可。
