# Contributing to GeminiMate / 参与贡献指南

Thank you for your interest in contributing to **GeminiMate**!  
感谢你关注并参与 **GeminiMate** 开源项目！

---

## Development Setup / 开发环境准备

- **OS**: macOS 13.0+ (with Xcode Command Line Tools installed for `swiftc`)
- **Python**: Python 3.10+ (strictly standard library only—**no third-party pip packages** in `core/` or `ui/`)
- **Optional**: Node.js (used by `tests/test_ui_contract.py` to syntax-check the embedded dashboard JS)

```bash
git clone https://github.com/zyYuc/gemini-mate.git
cd gemini-mate
bash scripts/run_tests.sh
```

## Engineering Guardrails / 代码规范红线

1. **Zero External Dependencies / 零第三方依赖**：`core/` 和 `ui/` 必须保持 100% 纯 Python 标准库实现；`ui/dashboard.py` 必须保持 100% 离线，不得引入外部 CDN、字体或网络脚本。
2. **No Accessibility APIs / 严禁无障碍权限依赖**：`app/` 窗口磁吸仅可使用 `CGWindowListCopyWindowInfo`，不得触碰 `AXUIElement` / `AXEnhancedUserInterface`。
3. **No Blocking Native Popups / 禁用原生阻塞弹窗**：前端严禁调用 `alert()`、`confirm()` 或 `prompt()`。
4. **No Private Data / 严禁提交个人隐私**：切勿在代码、测试或文档中写入真实用户名路径、内网 IP、域名、Token 或私钥；提交前务必运行 `bash scripts/run_tests.sh`。

## Pull Request Workflow / 提交 PR 流程

1. Fork the repository and create a topic branch from `main`.
2. Add or update isolated unit tests under `tests/` (never touch real user files outside `tempfile.TemporaryDirectory`).
3. Ensure `bash scripts/run_tests.sh` passes completely (`0` failures, `.app` build & codesign succeed, privacy scan clean).
4. Open a Pull Request describing the problem, solution, and verification output.
