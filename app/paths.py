"""运行目录解析。

优先级：程序所在目录（绿色版习惯）→ 不可写时回退到 %LOCALAPPDATA%\\JM_Downloader。
外置库、配置、日志都放在同一个可写根目录下；下载目录默认仍为程序目录。
"""

from __future__ import annotations

import os
import sys
import tempfile

APP_DIR_NAME = "JM_Downloader"


def program_dir() -> str:
    """程序所在目录：冻结环境为 exe 目录，源码环境为项目根目录。"""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def local_appdata_root() -> str:
    base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
    return os.path.join(base, APP_DIR_NAME)


def is_writable(directory: str) -> bool:
    """通过实际创建临时文件判断目录可写，避免 os.access 在 Windows 上不准。"""
    try:
        os.makedirs(directory, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(prefix=".jm_write_test_", dir=directory)
        os.close(fd)
        os.remove(tmp_path)
        return True
    except OSError:
        return False


def writable_root() -> str:
    """库/配置/日志的根目录。"""
    prog = program_dir()
    if is_writable(prog):
        return prog
    fallback = local_appdata_root()
    os.makedirs(fallback, exist_ok=True)
    return fallback


def libs_dir(root: str | None = None) -> str:
    return os.path.join(root or writable_root(), "libs")


def logs_dir(root: str | None = None) -> str:
    return os.path.join(root or writable_root(), "logs")


def config_path(root: str | None = None) -> str:
    return os.path.join(root or writable_root(), "config.json")


def download_dir(config: dict | None = None, root: str | None = None) -> str:
    """下载目录：配置优先；否则程序目录；程序目录不可写时回退用户目录。"""
    configured = ((config or {}).get("download") or {}).get("dir")
    if configured:
        path = os.path.abspath(os.path.expanduser(str(configured)))
        os.makedirs(path, exist_ok=True)
        return path

    prog = program_dir()
    if is_writable(prog):
        return prog

    fallback = os.path.join(local_appdata_root(), "downloads")
    os.makedirs(fallback, exist_ok=True)
    return fallback


def seed_dirs() -> list[str]:
    """种子 wheel 的候选目录（冻结环境优先 _MEIPASS）。"""
    dirs: list[str] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        dirs.append(os.path.join(meipass, "vendor"))
    dirs.append(os.path.join(program_dir(), "vendor"))
    dirs.append(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "vendor"))
    # 去重且保持顺序
    seen = set()
    result = []
    for d in dirs:
        if d not in seen:
            seen.add(d)
            result.append(d)
    return result
