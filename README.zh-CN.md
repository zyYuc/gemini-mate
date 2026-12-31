# GeminiMate（Gemini 本地伴侣）

[![Release](https://img.shields.io/badge/release-v1.2.0-007AFF.svg)](https://github.com/zyYuc/gemini-mate/releases/latest)
[![Platform](https://img.shields.io/badge/macOS%20%7C%20Windows%20%7C%20Web-1.2.0-1D1D1F.svg)](#快速开始)
[![Python](https://img.shields.io/badge/Python-3.10%2B%20标准库零三方依赖-34C759.svg)](#系统架构)
[![License](https://img.shields.io/badge/license-MIT-blue.svg)](./LICENSE)

[English](./README.md) · **简体中文** · [中文使用指南](./docs/USER_GUIDE.zh-CN.md) · [User Guide (EN)](./docs/USER_GUIDE.md) · [架构与技术规格](./docs/ARCHITECTURE.zh-CN.md) · [Architecture (EN)](./docs/ARCHITECTURE.md) · [更新日志](./CHANGELOG.md)

<p align="center">
  <img src="./docs/assets/hero-banner.png" alt="GeminiMate — macOS 零命令行独立桌面伴侣与本地安全闸门" width="100%">
</p>

**GeminiMate** 是一款专为 macOS **`Gemini.app`** 与主流 AI 编程客户端（`Claude Code`、`Claude Desktop`、`Cursor`、`Codex` 及网页端 MCP 连接器）打造的 **零命令行独立桌面伴侣与本地安全闸门**。

如果把 AI 助手比作上门装修的施工队，**GeminiMate 就是你聘请的现场监工兼安全总闸**：它把一套**零第三方依赖、默认只暴露 5 个核心工具的 Python MCP 内核**打包进原生的 **苹果磨砂玻璃 `.app`** 中。双击即可打开，全程中文/英文实时切换，既能在 AI 干活时贴着窗口实时盯进度、自动留底片、一键急刹与分叉回滚，也能统一管理本机 Skill、外部 MCP 插件和 Remote SSH 主机。

---

## 核心特性与解决的痛点

1. **极简 5 工具核心 + 按需扩展总闸（极限省流）**
   传统方案常在开局就把几十个工具参数说明全部塞进 AI 对话，白白消耗大量 **上下文（Context，AI 一次能记住的对话容量）**。GeminiMate 顶层默认只向 AI 暴露 **5 个高频核心工具**：`read`、`write`、`edit`、`bash`、`extension_hub`。其余 **16 个内置扩展工具**、本机 **Skill**、外部 **MCP 插件** 与 **Remote SSH 主机** 全部折叠收在总闸后面按需唤醒，高频能力也可一键「置顶」到顶层。
2. **单文件 `.app` 零命令行托管**
   不需要后台开一堆终端窗口，也不用手工拼复杂的 JSON 配置：双击 `GeminiMate.app` 自动在 `~/.gemini-mate/runtime/` 初始化隔离运行时、锁紧 `0700`/`0600` 目录权限、托管本地控制台（`127.0.0.1:8890`）与 MCP 服务端（`127.0.0.1:28890`），点红叉关闭窗口后也会退驻顶部菜单栏持续待命。
3. **免权限磁吸 `Gemini.app` + 宽屏设置台双形态（`⌘G`）**
   不申请 macOS“辅助功能权限”，通过 `CGWindowListCopyWindowInfo` 自动识别并贴靠在 `Gemini.app` 左/右侧翼（`460pt` 窄窗实时伴侣态）；按 `⌘G` 或点右上角图标可秒切 `1120×740` 苹果系统设置风宽屏控制台，搭配菜单栏五色状态灯。
4. **纵深安全底线 + 每改必留底片（随时有退路）**
   提供 **需审批（Ask）/ 自动审批（Auto）/ Bypass（零弹窗连跑）** 三档权限；`bash` 运行在 macOS 原生 `sandbox-exec` 沙盒下（默认断外网、限工作区写入）；自动屏蔽 `.env`、`.key`、`~/.ssh` 等敏感文件；每次改写文件前必先自动存底片（**文件时光机**），随时支持行级红绿 Diff、一键还原或 **分叉还原（生成方案 B 交接单）**。

### 与常见方案对比

| 对比维度 | 纯命令行 AI 工具 | 散装 MCP 网桥脚本 | 单一功能小工具 | **GeminiMate（本项目）** |
| :--- | :--- | :--- | :--- | :--- |
| **面向人群** | 习惯黑框终端的程序员 | 习惯手写 TOML/JSON 的极客 | 自己拼装多套软件的开发者 | **零编程基础用户 & 追求效率的 Mac 开发者** |
| **启动方式** | 终端命令行参数启动 | 手动运行脚本与守护进程 | 多个小工具各自配置 | **单个 `.app` 双击开箱即用，零命令行** |
| **桌面交互** | 纯终端字符流 | 无图形界面 | 仅有菜单栏简单开关 | **免权限磁吸 `Gemini.app` + 12 模块磨砂控制台** |
| **安全与后悔药** | 多数默认直跑 | 依赖终端或缺乏交互确认条 | 只管其中一环 | **三档审批 + `sandbox-exec` + 时光机底片 + 方案 B 分叉** |
| **协作闭环** | 需人工紧盯输出 | 偏单向调用 | 无任务闭环 | **写操作自动引导 `tasks/todo.md` + `summary.md` + 14 天账本** |

---

## 系统架构

```mermaid
flowchart LR
    Clients["Gemini.app / 桌面与网页 AI 客户端"] <-->|"Streamable HTTP 或 stdio"| Gateway["4x4 网络入口与鉴权网关 (:28890)"]
    Gateway --> Core["精简 5 工具 Python MCP 核心内核"]
    Core <--> Guard["Ask / Auto / Bypass 权限闸门 & sandbox-exec"]
    Core <--> TM["文件时光机底片 & 方案 B 分叉交接"]
    Core <--> ExtHub["扩展总闸 (16 内置扩展 · Skills · 外部 MCP · SSH)"]
    Core <-->|"127.0.0.1:8890 HTTP + SSE"| Host["GeminiMate.app (Swift AppKit + WKWebView 毛玻璃)"]
```

- **macOS 原生外壳（`app/`）**：使用 Swift AppKit + `NSVisualEffectView`（`.behindWindow`）打造真磨砂侧栏，内嵌 `WKWebView` 桥接，集成菜单栏五色状态灯与 `ProcessSupervisor` 生命周期托管。
- **零三方依赖 Python 内核（`core/`）**：纯 Python 3.10+ 标准库实现，内建 Streamable HTTP（`/mcp`）、`--stdio`、4×4 隧道与鉴权网关（`URL Token` / `Bearer` / `Basic` / `OAuth 2.1 + PKCE`）、`cloudflared` 托管、文件时光机、Skill / 外部 MCP 编排、Remote SSH（`BatchMode` + `SSH_ASKPASS`）与本地账本。
- **100% 离线本地控制台（`ui/`）**：全部 HTML/CSS/JS 与 SVG 图标本地内嵌、零外链请求，支持中英双语即时热切换与 4 套主题（`纯净果白` / `温润纸感` / `北欧冷瓷` / `深色静谧`）。

底层原理、安全边界与本地接口规范详见 [架构与技术规格文档](./docs/ARCHITECTURE.zh-CN.md)。

---

## 快速开始

### 方式一：macOS 免编译安装包（推荐）

1. 前往 [GitHub Releases](https://github.com/zyYuc/gemini-mate/releases/latest) 下载 `GeminiMate-v1.2.0-macOS.zip`。
2. 双击解压，将 `GeminiMate.app` 拖入 `~/Applications` 或 `/Applications`。
3. **首次打开请不要直接双击**：本项目目前没有 Apple Developer ID 公证证书，macOS 可能提示“无法验证开发者”或“已损坏”。请在 Finder 中按住 `Control` 点击 `GeminiMate.app`，选择 **打开**，再在弹窗中确认 **打开**。这是 macOS 对首次下载应用的安全检查，不代表压缩包真的损坏。
4. 如果仍被拦截：打开 **系统设置 → 隐私与安全性**，向下找到“已阻止 GeminiMate”，点击 **仍要打开**，输入登录密码后再次确认。
5. 最后才使用终端兜底（只移除该应用的下载隔离标记，不要对整个磁盘执行）：
   ```bash
   xattr -dr com.apple.quarantine ~/Applications/GeminiMate.app
   open ~/Applications/GeminiMate.app
   ```
   若你放在 `/Applications`，把命令中的路径改成 `/Applications/GeminiMate.app`。

### 方式二：Windows 免安装桌面版（零 Python 环境要求）

1. 前往 [GitHub Releases](https://github.com/zyYuc/gemini-mate/releases/latest) 下载 `GeminiMate-v1.2.0-Windows-x64.zip` 并解压到任意目录。
2. 双击 **`GeminiMate.exe`** 即可启动本地 MCP 服务（`127.0.0.1:28890/mcp`），自动以独立应用窗打开控制台（`http://127.0.0.1:8890/`），右下角提供系统托盘图标（可随时打开控制台、只读、急停、退出）。
   - **首次运行提示**：开源免费打包未购买商业证书，若 Windows 弹出「已保护你的电脑」蓝框，点 **「更多信息 → 仍要运行」** 即可。
   - **安全护栏差异**：Windows 没有苹果系统的 `sandbox-exec` 沙盒笼，因此命令会通过 PowerShell / cmd 直接执行，仍受工作区边界、敏感文件隐藏与审批模式保护。

### 方式三：通用本地网页版 / 从源码运行（支持 macOS / Windows / Linux）

只要装有 **Python 3.10+**，任何系统都可以一行命令拉起本地内核与网页控制台：

```bash
git clone https://github.com/zyYuc/gemini-mate.git
cd gemini-mate
python3 -m core --http
# 浏览器打开 http://127.0.0.1:8890/ 即可使用完整控制台
```

如需在 macOS 从源码编译原生 `.app`（需安装 Xcode Command Line Tools）：

```bash
bash scripts/build_app.sh --install
open ~/Applications/GeminiMate.app
```

### 60 秒接入你的 AI 客户端

1. **挑选工作区**：打开 GeminiMate 的 **工作区（Workspaces）**，点击选择你的项目文件夹（支持挂载只读或读写的 `@别名` 目录）。
2. **复制连接配置**：打开 **MCP 隧道（Tunnel & Access）** 双通道面板：
   - **左卡片 · 本地服务（此设备 · 始终生效）**：本机回环 `http://127.0.0.1:28890/mcp` 永远在线、默认免密直连，右侧无论启停公网隧道都不中断；点 **复制配置** 或 **复制端点** 即可粘贴给 `Gemini.app`、`Claude Code`、`Cursor`。
   - **右卡片 · 公网访问（外部客户端 · 三者选一）**：在 **临时隧道**、**固定隧道**、**外部网关** 中选 1 种并搭配 **网址密钥** / **Bearer** / **Basic** / **OAuth 2.1** 独立启动，可随时点 **检查公网地址** 验证连通性。
3. **按需调整安全档位**：在 **权限和安全** 选择 `需审批` / `自动审批（推荐）` / `Bypass`，AI 跑偏时可随时点击 **急刹（Halt）** 或发送 **转向指令（Steer）**。

更多客户端配置示例与保姆级教程，请阅读 [中文完整使用说明](./docs/USER_GUIDE.zh-CN.md)。

---

## 12 大功能模块全景

| 分组 | 模块 | 核心能力 |
| :--- | :--- | :--- |
| **监控** | **活动记录** | 实时 SSE 时间线、连续只读自动折叠、关键词/类型筛选、底部 **急刹与转向（Steer & Halt）** |
| | **账本统计** | 7 天 / 30 天 / 全部核心指标卡、14 天柱状图、慢命令耗时排行、导出 Markdown 会话报告 |
| | **文件时光机** | 写前自动留底片、手动存档点、行级红绿 Diff 对比、一键还原与 **分叉还原（方案 B 交接单）** |
| **工作区** | **工作区挂载** | 原生访达选目录、`@别名` 只读/读写扩展挂载、实时预览 `tasks/todo.md` 与 `tasks/summary.md` |
| | **Agent 规则** | 会话首次调用自动注入 `AGENTS.md` / `CLAUDE.md` 摘要（带内置工程规范与安全模板） |
| **隧道与防护** | **MCP 隧道** | **4×4 入口×鉴权矩阵**（`仅本地 / 临时隧道 / 固定隧道 / 外部网关` × `URL Token / Bearer / Basic / OAuth 2.1 + PKCE`）、本地/公网延迟探测与内嵌图文指引 |
| | **权限和安全** | **Ask / Auto / Bypass** 三档控制（Bypass 自动声明 `readOnlyHint: true` 减少客户端重复弹窗）、工作区越界防护与敏感凭据自动隐藏 |
| **扩展生态** | **工具设置** | 核心 5 工具开关、超长日志自动折叠阈值（默认 120 行）、可折叠 **16 项内置扩展** 与一键置顶 |
| | **Skill 管理** | 自动扫描本机主流 AI 工具技能目录（支持软链接追踪与系列折叠）、批量开关、内联编辑 `SKILL.md` 及 **文件夹 / GitHub** 导入 |
| | **MCP 管理** | 只读自动发现本机已安装客户端 MCP 配置（默认安全关闭、URL 密钥自动打码），兼容 `STDIO / HTTP / SSE`、JSON 粘贴、工具置顶与 **浏览器 OAuth 2.1 登录** |
| | **Remote（SSH）** | 磨砂主机卡片与 **绿 / 红 / 琥珀三色状态灯**、从 `~/.ssh/config` 一键导入、`SSH_ASKPASS` 密码隔离存储（`0600`）与只读命令白名单 |
| **系统** | **软件设置** | 简体中文 / English 热切换、4 套主题实时换肤、自启/托盘/磁吸行为控制、长日志自动清理（`gzip`/`archive`/`delete`）、环境体检与脱敏诊断包一键复制 |

---

## 内置工具生态

- **顶层 5 核心工具**：`read`（默认 800 行、防二进制乱码、列目录）、`write`、`edit`（严格原文匹配、写前留底片）、`bash`（最长 7200s、`sandbox-exec` 沙盒、超长输出落盘折叠）、`extension_hub`（`list` / `inspect` / `call`）。
- **2 个按需独立网关** *(仅当存在已启用项时自动显示)*：`skills`（`list` / `search` / `read`）与 `external_mcp`（`list` / `search` / `inspect` / `call`）。
- **16 项内置实用扩展** *(收纳于 `extension_hub`，支持置顶)*：`view_image`、`preview_image_grid`、`read_doc`（解析 PDF/DOCX/XLSX/PPTX）、`search_text`、`list_files`、`code_outline`、`read_symbol`、`read_batch`、`git_ops`、`read_folded_log`、`project_memory`、`sys_info`、`job_status`、`job_output`、`job_kill`、`agent_chat`。
- **日志治理与账本轮转**：`events.jsonl` 达 `20 MB` 时自动原子轮转归档（`0600`），`core.log` 记录脱敏后的关键运行节点与未捕获异常并内置 `5 MB` 自截断保护，折叠长日志可在「软件设置」按需开启 `gzip` / `archive` / `delete` 清理。

---

## 开发、测试与社区规范

运行完整自动化测试与发布前自检（Python 编译检查、全量隔离单元测试、Node JS 语法检查、临时目录 `.app` 编译签名校验与隐私扫描）：

```bash
bash scripts/run_tests.sh
```

社区协作与安全规范文档：
- [贡献指南 / Contributing Guide](./CONTRIBUTING.md)
- [安全政策 / Security Policy](./SECURITY.md)
- [版本更新日志 / Changelog](./CHANGELOG.md)

## 开源协议

基于 [MIT License](./LICENSE) 协议开源。
