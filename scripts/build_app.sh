#!/bin/bash
# 编译打包独立 macOS 单应用 GeminiMate.app（默认输出到项目 build/ 目录，传 --install 安装到 ~/Applications）
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
VERSION="$(cd "$ROOT" && python3 -c 'from core import __version__; print(__version__)')"
INSTALL_MODE="${1:-}"
if [ "$INSTALL_MODE" = "--install" ]; then
  REAL_HOME="$(python3 -c 'import os, pwd; print(pwd.getpwuid(os.getuid()).pw_dir)' 2>/dev/null || echo "$HOME")"
  DEFAULT_APP_DIR="$REAL_HOME/Applications/GeminiMate.app"
else
  DEFAULT_APP_DIR="$ROOT/build/GeminiMate.app"
fi

APP_DIR="${GEMINIMATE_BUILD_APP_DIR:-$DEFAULT_APP_DIR}"
CONTENTS="$APP_DIR/Contents"
MACOS_DIR="$CONTENTS/MacOS"
RES_DIR="$CONTENTS/Resources"
RUNTIME_DIR="$RES_DIR/runtime"
PLIST="$CONTENTS/Info.plist"
BIN="$MACOS_DIR/GeminiMate"

mkdir -p "$MACOS_DIR" "$RES_DIR" "$RUNTIME_DIR/core" "$RUNTIME_DIR/ui"

cat > "$PLIST" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key>
  <string>GeminiMate</string>
  <key>CFBundleDisplayName</key>
  <string>GeminiMate</string>
  <key>CFBundleIdentifier</key>
  <string>io.github.geminimate.app</string>
  <key>CFBundleExecutable</key>
  <string>GeminiMate</string>
  <key>CFBundleIconFile</key>
  <string>AppIcon</string>
  <key>CFBundlePackageType</key>
  <string>APPL</string>
  <key>CFBundleVersion</key>
  <string>$VERSION</string>
  <key>CFBundleShortVersionString</key>
  <string>$VERSION</string>
  <key>LSMinimumSystemVersion</key>
  <string>13.0</string>
  <key>NSHighResolutionCapable</key>
  <true/>
  <key>NSAppTransportSecurity</key>
  <dict>
    <key>NSAllowsLocalNetworking</key>
    <true/>
  </dict>
</dict>
</plist>
PLIST

plutil -lint "$PLIST" >/dev/null

rm -f "$RUNTIME_DIR/core/"*.py "$RUNTIME_DIR/ui/"*.py
cp -f "$ROOT/core/"*.py "$RUNTIME_DIR/core/"
cp -f "$ROOT/ui/"*.py "$RUNTIME_DIR/ui/"
if [ -d "$ROOT/ui/glass_dist" ]; then
  rm -rf "$RUNTIME_DIR/ui/glass_dist"
  cp -R "$ROOT/ui/glass_dist" "$RUNTIME_DIR/ui/glass_dist"
fi

if [ ! -f "$ROOT/app/AppIcon.icns" ] && [ -f "$ROOT/app/generate_icon.swift" ]; then
  /usr/bin/swift "$ROOT/app/generate_icon.swift" "$ROOT/app"
fi
if [ -f "$ROOT/app/AppIcon.icns" ]; then
  cp -f "$ROOT/app/AppIcon.icns" "$RES_DIR/AppIcon.icns"
fi

TMP_BIN="${BIN}.tmp.$$"
trap 'rm -f "$TMP_BIN"' EXIT
/usr/bin/swiftc -O \
  -framework Cocoa \
  -framework CoreGraphics \
  -framework WebKit \
  "$ROOT/app/ProcessSupervisor.swift" \
  "$ROOT/app/GeminiMateApp.swift" \
  -o "$TMP_BIN"
chmod +x "$TMP_BIN"
mv -f "$TMP_BIN" "$BIN"

if command -v codesign >/dev/null 2>&1; then
  codesign --force --sign - "$APP_DIR" >/dev/null
  codesign --verify --deep --strict "$APP_DIR" >/dev/null
fi

touch "$APP_DIR"
if [ "$INSTALL_MODE" = "--install" ] && [ -z "${GEMINIMATE_BUILD_APP_DIR:-}" ]; then
  LSREG="/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister"
  if [ -x "$LSREG" ]; then
    "$LSREG" -f "$APP_DIR" >/dev/null 2>&1 || true
  fi
fi
echo "GeminiMate.app 编译完成：$APP_DIR"
