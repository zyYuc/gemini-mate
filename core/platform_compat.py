"""跨平台系统兼容层（macOS / Windows / Linux 统一适配，零三方依赖）。"""

from __future__ import annotations

import getpass
import os
import platform
import shutil
import signal
import socketserver
import subprocess
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any


IS_WINDOWS = os.name == "nt"
IS_MACOS = platform.system() == "Darwin"


def sandbox_supported() -> bool:
    """当前系统是否具备可用的 macOS sandbox-exec 命令沙盒。"""
    return platform.system() == "Darwin" and shutil.which("sandbox-exec") is not None


def current_username() -> str:
    """跨平台获取当前系统用户名。"""
    if not IS_WINDOWS:
        try:
            import pwd

            return pwd.getpwuid(os.getuid()).pw_name
        except Exception:
            pass
    try:
        name = getpass.getuser()
        if name:
            return name
    except Exception:
        pass
    return os.environ.get("USERNAME") or os.environ.get("USER") or "user"


def real_home_dir() -> str:
    """跨平台获取真实用户主目录路径。"""
    if not IS_WINDOWS:
        try:
            import pwd

            return pwd.getpwuid(os.getuid()).pw_dir
        except Exception:
            pass
    return str(Path.home())


def safe_chmod(path: Path, mode: int) -> None:
    """尽力设置 POSIX 文件权限，Windows 或无权场景静默跳过。"""
    try:
        path.chmod(mode)
    except OSError:
        pass


def popen_group_kwargs() -> dict[str, Any]:
    """返回隔离进程组的 Popen 参数，便于急停或超时一键清理子进程树。"""
    if IS_WINDOWS:
        flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "CREATE_NO_WINDOW", 0)
        return {"creationflags": flags} if flags else {}
    return {"start_new_session": True}


def terminate_process_tree(process: Any, *, force: bool = False, wait_timeout: float = 1.5) -> None:
    """跨平台优雅或强制终止进程及其子进程树。"""
    if process is None:
        return
    try:
        if process.poll() is not None:
            return
    except Exception:
        return

    if IS_WINDOWS:
        pid = getattr(process, "pid", None)
        if pid:
            try:
                no_win = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                kwargs = {"creationflags": no_win} if no_win else {}
                subprocess.run(
                    ["taskkill", "/PID", str(pid), "/T", "/F"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=5,
                    check=False,
                    **kwargs,
                )
            except Exception:
                pass
        try:
            if process.poll() is None:
                process.kill()
        except OSError:
            pass
        return

    if not force:
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except OSError:
            try:
                process.terminate()
            except OSError:
                pass
        try:
            process.wait(timeout=wait_timeout)
            return
        except subprocess.TimeoutExpired:
            pass

    try:
        os.killpg(process.pid, signal.SIGKILL)
    except OSError:
        try:
            process.kill()
        except OSError:
            pass
    try:
        process.wait(timeout=1.0)
    except subprocess.TimeoutExpired:
        pass


def kill_process_group(process_id: int) -> None:
    """POSIX 清理残留进程组；Windows 无进程组概念直接跳过。"""
    if IS_WINDOWS:
        return
    try:
        os.killpg(process_id, signal.SIGKILL)
    except OSError:
        pass


def normal_termination_codes() -> set[int]:
    """返回主动停止隧道/子进程后应视为正常退出的返回码集合。"""
    codes = {0}
    for sig_name in ("SIGTERM", "SIGKILL", "SIGINT"):
        sig = getattr(signal, sig_name, None)
        if sig is not None:
            codes.add(-int(sig))
    if IS_WINDOWS:
        codes.update({1, 15})
    return codes


def resolve_shell_argv(command: str) -> list[str]:
    """按平台返回本地终端命令执行参数。"""
    if IS_WINDOWS:
        preferred = os.environ.get("GEMINIMATE_WINDOWS_SHELL", "").strip().lower()
        if preferred == "cmd":
            comspec = os.environ.get("COMSPEC", "cmd.exe")
            return [comspec, "/d", "/s", "/c", command]
        if preferred in {"pwsh", "powershell"}:
            exe = shutil.which(preferred) or shutil.which("pwsh") or shutil.which("powershell")
            if exe:
                return [exe, "-NoProfile", "-NonInteractive", "-Command", command]
        ps_bin = shutil.which("pwsh") or shutil.which("powershell") or shutil.which("powershell.exe")
        if ps_bin:
            return [ps_bin, "-NoProfile", "-NonInteractive", "-Command", command]
        return [os.environ.get("COMSPEC", "cmd.exe"), "/d", "/s", "/c", command]

    bash_bin = "/bin/bash" if Path("/bin/bash").exists() else (shutil.which("bash") or "/bin/sh")
    return [bash_bin, "-c", command]


def pick_path_dialog(mode: str = "folder") -> tuple[bool, str]:
    """打开系统原生文件夹或文件选择框，返回 (cancelled, selected_path)。"""
    if IS_MACOS:
        if shutil.which("osascript") is None:
            return True, ""
        script = (
            'POSIX path of (choose file with prompt "Select File")'
            if mode == "file"
            else 'POSIX path of (choose folder with prompt "Select Project Folder")'
        )
        completed = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=60, check=False)
        if completed.returncode != 0:
            return True, ""
        return False, completed.stdout.strip().rstrip("/") or "/"

    if IS_WINDOWS:
        ps_bin = shutil.which("powershell") or shutil.which("powershell.exe") or shutil.which("pwsh")
        if not ps_bin:
            return True, ""
        if mode == "file":
            ps_script = (
                "Add-Type -AssemblyName System.Windows.Forms; "
                "$d = New-Object System.Windows.Forms.OpenFileDialog; "
                "if ($d.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) { Write-Output $d.FileName }"
            )
        else:
            ps_script = (
                "Add-Type -AssemblyName System.Windows.Forms; "
                "$d = New-Object System.Windows.Forms.FolderBrowserDialog; "
                "if ($d.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) { Write-Output $d.SelectedPath }"
            )
        no_win = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        kwargs = {"creationflags": no_win} if no_win else {}
        completed = subprocess.run(
            [ps_bin, "-NoProfile", "-STA", "-Command", ps_script],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
            **kwargs,
        )
        selected = completed.stdout.strip()
        if completed.returncode != 0 or not selected:
            return True, ""
        return False, selected

    zenity = shutil.which("zenity")
    if zenity:
        args = [zenity, "--file-selection"]
        if mode != "file":
            args.append("--directory")
        completed = subprocess.run(args, capture_output=True, text=True, timeout=60, check=False)
        selected = completed.stdout.strip()
        if completed.returncode != 0 or not selected:
            return True, ""
        return False, selected
    return True, ""


class LocalThreadingHTTPServer(ThreadingHTTPServer):
    """跳过标准库 HTTPServer.server_bind() 的 socket.getfqdn() 反向 DNS 阻塞。"""

    def server_bind(self) -> None:
        socketserver.TCPServer.server_bind(self)
        host, port = self.server_address[:2]
        self.server_name = str(host or "127.0.0.1")
        self.server_port = int(port)
