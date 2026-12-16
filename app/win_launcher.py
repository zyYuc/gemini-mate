"""GeminiMate Windows / 跨平台桌面轻启动器（托盘 + 独立浏览器应用窗 + 本地内核）。"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path
from typing import Any


def _ensure_import_paths() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        base = Path(getattr(sys, "_MEIPASS")).resolve()
    else:
        base = Path(__file__).resolve().parent.parent
    if str(base) not in sys.path:
        sys.path.insert(0, str(base))
    return base


BASE_DIR = _ensure_import_paths()

from core.application import GeminiMateService  # noqa: E402
from core.http_console import create_console_server  # noqa: E402
from core.mcp_server import http_server  # noqa: E402


def _console_alive(console_port: int) -> bool:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(f"http://127.0.0.1:{console_port}/api/state", timeout=0.8) as resp:
            if resp.status != 200:
                return False
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
            return bool(data.get("ok"))
    except Exception:
        return False


def _find_chromium_app_browser() -> str | None:
    if os.name == "nt":
        candidates = [
            Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
            Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
            Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Google" / "Chrome" / "Application" / "chrome.exe",
            Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Google" / "Chrome" / "Application" / "chrome.exe",
            Path(os.environ.get("LOCALAPPDATA", "")) / "Google" / "Chrome" / "Application" / "chrome.exe",
        ]
        for cand in candidates:
            if str(cand) and cand.is_file():
                return str(cand)
        for name in ("msedge.exe", "chrome.exe"):
            found = shutil.which(name)
            if found:
                return found
    return None


def open_console_window(console_port: int) -> None:
    url = f"http://127.0.0.1:{console_port}/"
    browser = _find_chromium_app_browser()
    if browser:
        try:
            kwargs: dict[str, Any] = {}
            no_win = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            if os.name == "nt" and no_win:
                kwargs["creationflags"] = no_win
            subprocess.Popen([browser, f"--app={url}"], **kwargs)
            return
        except Exception:
            pass
    webbrowser.open(url)


def _load_tray_image():
    from PIL import Image, ImageDraw  # type: ignore

    for cand in (BASE_DIR / "AppIcon.png", BASE_DIR / "app" / "AppIcon.png"):
        if cand.is_file():
            try:
                return Image.open(cand).convert("RGBA").resize((64, 64))
            except Exception:
                pass
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle([4, 4, 60, 60], radius=14, fill=(0, 122, 255, 255))
    draw.polygon([(32, 14), (48, 22), (46, 39), (32, 50), (18, 39), (16, 22)], fill=(255, 255, 255, 235))
    return img


def main() -> None:
    parser = argparse.ArgumentParser(prog="geminimate-desktop", description="GeminiMate Desktop Launcher")
    parser.add_argument("--mcp-port", type=int, default=int(os.environ.get("GEMINIMATE_MCP_PORT", "28890")))
    parser.add_argument("--console-port", type=int, default=int(os.environ.get("GEMINIMATE_CONSOLE_PORT", "8890")))
    parser.add_argument("--no-browser", action="store_true", help="Do not open console browser window on startup")
    args = parser.parse_args()

    if _console_alive(args.console_port):
        if not args.no_browser:
            open_console_window(args.console_port)
        return

    service = GeminiMateService(None, mcp_port=args.mcp_port, console_port=args.console_port)
    mcp = http_server(service, "127.0.0.1", args.mcp_port)
    console = create_console_server(service, "127.0.0.1", args.console_port, mcp_port=args.mcp_port)

    threading.Thread(target=mcp.serve_forever, name="geminimate-mcp-http", daemon=True).start()
    threading.Thread(target=console.serve_forever, name="geminimate-console-http", daemon=True).start()

    tunnel_cfg = service.auth.tunnel_config()
    if tunnel_cfg.get("enabled") and tunnel_cfg.get("entry") != "local":
        threading.Thread(target=lambda: _try_start_tunnel(service), name="geminimate-tunnel", daemon=True).start()

    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline and not _console_alive(args.console_port):
        time.sleep(0.05)

    if not args.no_browser:
        open_console_window(args.console_port)

    stop_event = threading.Event()
    tray_icon = None

    def _shutdown() -> None:
        if stop_event.is_set():
            return
        stop_event.set()
        if tray_icon is not None:
            try:
                tray_icon.stop()
            except Exception:
                pass
        try:
            service.shutdown()
        except Exception:
            pass
        threading.Thread(target=console.shutdown, daemon=True).start()
        threading.Thread(target=mcp.shutdown, daemon=True).start()

    def _handle_signal(_sig: int, _frame: Any) -> None:
        _shutdown()

    signal.signal(signal.SIGINT, _handle_signal)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _handle_signal)

    try:
        import pystray  # type: ignore

        menu = pystray.Menu(
            pystray.MenuItem("打开 GeminiMate 控制台", lambda _i, _m: open_console_window(args.console_port), default=True),
            pystray.MenuItem(
                "只读保护开关",
                lambda _i, _m: service.guard.set_control(read_only=not service.guard.state().get("read_only")),
                checked=lambda _item: bool(service.guard.state().get("read_only")),
            ),
            pystray.MenuItem(
                "急停 / 恢复",
                lambda _i, _m: service.guard.set_control(halt=not service.guard.state().get("halted")),
                checked=lambda _item: bool(service.guard.state().get("halted")),
            ),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("退出 GeminiMate", lambda _i, _m: _shutdown()),
        )
        tray_icon = pystray.Icon("GeminiMate", _load_tray_image(), f"GeminiMate (:{args.console_port})", menu)
        tray_icon.run()
    except Exception:
        while not stop_event.is_set():
            stop_event.wait(0.5)
    finally:
        _shutdown()


def _try_start_tunnel(service: GeminiMateService) -> None:
    try:
        service.tunnel.start()
    except Exception:
        pass


if __name__ == "__main__":
    main()
