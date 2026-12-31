"""GeminiMate 内核命令行入口。"""

from __future__ import annotations

import argparse
import os
import signal
import sys
import threading

from .application import GeminiMateService
from .mcp_server import http_server, serve_stdio, serve_stdio_bridge
from .runtime_log import log_info, log_warn


def _ensure_utf8_stdio() -> None:
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            try:
                reconf(encoding="utf-8", errors="replace")
            except Exception:
                pass


def main() -> None:
    _ensure_utf8_stdio()
    parser = argparse.ArgumentParser(prog="gemini-mate", description="GeminiMate 本地 AI 编程伴侣内核")
    transport = parser.add_mutually_exclusive_group()
    transport.add_argument("--stdio", action="store_true", help="通过标准输入输出运行 MCP（主程序在线时自动桥接）")
    transport.add_argument("--http", action="store_true", help="通过 Streamable HTTP 运行 MCP")
    parser.add_argument("--standalone", action="store_true", help="强制 --stdio 独立运行，不桥接运行中的主程序")
    parser.add_argument("--host", default="127.0.0.1", help="HTTP 监听地址，默认仅本机环回")
    parser.add_argument("--port", type=int, default=int(os.environ.get("GEMINIMATE_MCP_PORT", "28890")), help="MCP HTTP 端口")
    parser.add_argument("--console-port", type=int, default=int(os.environ.get("GEMINIMATE_CONSOLE_PORT", "8890")), help="控制台端口")
    parser.add_argument("--workspace", help="初始主工作区路径")
    arguments = parser.parse_args()

    if arguments.stdio:
        if arguments.standalone or arguments.workspace:
            log_info("core", f"启动 stdio 独立内核 pid={os.getpid()} mcp_port={arguments.port} console_port={arguments.console_port}")
            service = GeminiMateService(arguments.workspace, mcp_port=arguments.port, console_port=arguments.console_port)
            try:
                serve_stdio(service)
            finally:
                service.shutdown()
                log_info("core", f"stdio 独立内核已退出 pid={os.getpid()}")
            return
        log_info("core", f"启动 stdio 桥接内核 pid={os.getpid()} mcp_port={arguments.port} console_port={arguments.console_port}")
        serve_stdio_bridge(
            mcp_port=arguments.port,
            console_port=arguments.console_port,
            bridge_url=os.environ.get("GEMINIMATE_STDIO_BRIDGE_URL") or None,
            fallback_factory=lambda: GeminiMateService(None, mcp_port=arguments.port, console_port=arguments.console_port),
        )
        return

    log_info("core", f"启动 HTTP 内核 pid={os.getpid()} host={arguments.host} mcp_port={arguments.port} console_port={arguments.console_port}")
    service = GeminiMateService(arguments.workspace, mcp_port=arguments.port, console_port=arguments.console_port)

    from .http_console import create_console_server

    mcp = http_server(service, arguments.host, arguments.port)
    console = create_console_server(service, "127.0.0.1", arguments.console_port, mcp_port=arguments.port)

    def _graceful_exit(_signum, _frame):
        log_info("core", f"收到退出信号 signal={_signum}，正在关闭内核 pid={os.getpid()}")
        service.shutdown()
        threading.Thread(target=console.shutdown, daemon=True).start()
        threading.Thread(target=mcp.shutdown, daemon=True).start()
        sys.exit(0)

    signal.signal(signal.SIGTERM, _graceful_exit)
    signal.signal(signal.SIGINT, _graceful_exit)
    threading.Thread(target=mcp.serve_forever, name="geminimate-mcp-http", daemon=True).start()

    tunnel_cfg = service.auth.tunnel_config()
    if tunnel_cfg.get("enabled") and tunnel_cfg.get("entry") != "local":
        def _auto_start_tunnel() -> None:
            try:
                service.tunnel.start()
            except Exception as error:
                log_warn("tunnel", "启动时未能自动拉起隧道", error=error)

        threading.Thread(target=_auto_start_tunnel, name="geminimate-tunnel-boot", daemon=True).start()

    try:
        console.serve_forever()
    finally:
        service.shutdown()
        log_info("core", f"HTTP 内核已停止 pid={os.getpid()}")


if __name__ == "__main__":
    main()
