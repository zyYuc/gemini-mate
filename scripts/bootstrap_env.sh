#!/bin/bash
# 初始化 ~/.gemini-mate/runtime 隔离 Python 环境并检查 cloudflared
set -euo pipefail

GM_HOME="${GEMINIMATE_HOME:-$HOME/.gemini-mate}"
RUNTIME_DIR="$GM_HOME/runtime"
mkdir -p "$GM_HOME" "$RUNTIME_DIR"
chmod 700 "$GM_HOME" "$RUNTIME_DIR"

find_python() {
  for cand in /opt/homebrew/bin/python3 /usr/local/bin/python3 /usr/bin/python3; do
    if [ -x "$cand" ] && "$cand" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" 2>/dev/null; then
      echo "$cand"
      return 0
    fi
  done
  return 1
}

PY_BIN="$(find_python || true)"
if [ -z "$PY_BIN" ]; then
  echo "错误：未找到 Python 3.10 或更高版本" >&2
  exit 1
fi

if [ ! -x "$RUNTIME_DIR/venv/bin/python3" ]; then
  "$PY_BIN" -m venv --without-pip "$RUNTIME_DIR/venv"
fi

echo "隔离 Python 已就绪：$RUNTIME_DIR/venv/bin/python3"
if command -v cloudflared >/dev/null 2>&1 || [ -x "$RUNTIME_DIR/cloudflared" ]; then
  echo "cloudflared 已可用"
else
  echo "提示：未检测到 cloudflared，仅使用本地模式不受影响；如需公网隧道请安装 cloudflared（例如 brew install cloudflared）"
fi
