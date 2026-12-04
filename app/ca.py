"""证书路径修复。

curl_cffi 使用的 libcurl 在 Windows 上无法打开含中文的 CA 文件路径（curl error 77），
因此当 certifi 证书路径包含非 ASCII 字符时，复制一份到纯 ASCII 目录，
并通过 CURL_CA_BUNDLE 让 curl_cffi（libcurl）使用该副本。
"""

from __future__ import annotations

import hashlib
import logging
import os
import shutil
import tempfile
import threading

logger = logging.getLogger("jmapp")

_lock = threading.Lock()
_resolved_path: str | None = None
_resolved_done = False


def _sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(256 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _is_writable(directory: str) -> bool:
    try:
        os.makedirs(directory, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".ca_test_", dir=directory)
        os.close(fd)
        os.remove(tmp)
        return True
    except OSError:
        return False


def _ascii_cache_dir() -> str | None:
    candidates: list[str] = []
    program_data = os.environ.get("ProgramData")
    if program_data:
        candidates.append(os.path.join(program_data, "JM_Downloader"))
    system_root = os.environ.get("SystemRoot")
    if system_root:
        candidates.append(os.path.join(system_root, "Temp", "JM_Downloader"))
    public_dir = os.environ.get("PUBLIC")
    if public_dir:
        candidates.append(os.path.join(public_dir, "JM_Downloader"))
    candidates.append(os.path.join(tempfile.gettempdir(), "JM_Downloader"))

    for directory in candidates:
        if not directory.isascii():
            continue
        if _is_writable(directory):
            return directory
    return None


def ensure_ascii_ca_bundle() -> str | None:
    """返回可用的证书路径；必要时设置环境变量。结果在进程内缓存。"""
    global _resolved_path, _resolved_done
    with _lock:
        if _resolved_done:
            return _resolved_path
        _resolved_done = True

        try:
            import certifi
            source = certifi.where()
        except Exception:
            logger.warning("certifi 不可用，无法检查 CA 路径", exc_info=True)
            return None

        if source.isascii():
            _resolved_path = source
            return source

        cache_dir = _ascii_cache_dir()
        if not cache_dir:
            logger.error(
                "CA 证书路径含非 ASCII 字符且找不到可写的 ASCII 目录，"
                "curl 请求可能失败: %s", source,
            )
            return None

        dest = os.path.join(cache_dir, "cacert.pem")
        try:
            source_hash = _sha256(source)
            if not (os.path.isfile(dest) and _sha256(dest) == source_hash):
                tmp = dest + f".{os.getpid()}.tmp"
                shutil.copyfile(source, tmp)
                os.replace(tmp, dest)
                logger.info("已复制 CA 证书到 ASCII 路径: %s", dest)
            else:
                logger.info("复用已有 CA 证书副本: %s", dest)
        except OSError:
            logger.exception("复制 CA 证书失败")
            return None

        os.environ["CURL_CA_BUNDLE"] = dest
        _resolved_path = dest
        return dest
