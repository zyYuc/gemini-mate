#!/bin/bash
# 全量隔离自动化测试 + 临时目录打包校验 + 隐私扫描
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

echo "[1/4] 检查 Python 语法..."
python3 -m compileall -q core ui tests

echo "[2/4] 运行隔离单元测试..."
python3 -m unittest discover -s tests -p "test_*.py" -v

echo "[3/4] 验证 GeminiMate.app 临时目录编译与签名..."
TMP_BUILD="$(mktemp -d)"
trap 'rm -rf "$TMP_BUILD"' EXIT
GEMINIMATE_BUILD_APP_DIR="$TMP_BUILD/GeminiMate.app" bash "$ROOT/scripts/build_app.sh"
test -x "$TMP_BUILD/GeminiMate.app/Contents/MacOS/GeminiMate"
test -f "$TMP_BUILD/GeminiMate.app/Contents/Info.plist"
test -f "$TMP_BUILD/GeminiMate.app/Contents/Resources/AppIcon.icns"
test -f "$TMP_BUILD/GeminiMate.app/Contents/Resources/runtime/core/__main__.py"
test -f "$TMP_BUILD/GeminiMate.app/Contents/Resources/runtime/ui/dashboard.py"

echo "[4/4] 执行开源隐私与合规关键字检查..."
PRIV_PATTERN='(/Users/[A-Za-z0-9._-]+|/home/[A-Za-z0-9._-]+|BEGIN (RSA|OPENSSH|EC|DSA|PGP) PRIVATE KEY|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|sk-[A-Za-z0-9_-]{20,}|tvly-[A-Za-z0-9_-]{24,}|AIza[0-9A-Za-z_-]{30,}|AKIA[0-9A-Z]{16})'
SCAN_TARGETS=()
for target in app core ui scripts tests docs README.md README.zh-CN.md CONTRIBUTING.md SECURITY.md CHANGELOG.md .github; do
  if [ -e "$ROOT/$target" ]; then
    SCAN_TARGETS+=("$target")
  fi
done
if command -v rg >/dev/null 2>&1; then
  if rg -ni --glob '!tasks/*' --glob '!build/*' --glob '!__pycache__/*' --glob '!scripts/run_tests.sh' \
    -e "$PRIV_PATTERN" "${SCAN_TARGETS[@]}"; then
    echo "发现潜在隐私或凭据泄露风险！" >&2
    exit 1
  fi
else
  if grep -rniE --exclude-dir='__pycache__' --exclude='run_tests.sh' \
    "$PRIV_PATTERN" "${SCAN_TARGETS[@]}"; then
    echo "发现潜在隐私或凭据泄露风险！" >&2
    exit 1
  fi
fi

echo "全部测试、打包校验与隐私审计通过。"
