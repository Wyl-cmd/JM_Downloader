"""config.json 的读写、默认值与校验。"""

from __future__ import annotations

import copy
import json
import logging
import os
import time

from . import paths

logger = logging.getLogger("jmapp")

DEFAULT_CONFIG: dict = {
    "update": {
        "auto_check": True,
        # 依次尝试，第一个成功即用；均支持 PEP 503 simple index
        "index_urls": [
            "https://mirrors.aliyun.com/pypi/simple/jmcomic/",
            "https://pypi.org/simple/jmcomic/",
        ],
    },
    "client": {
        "impl": "api",              # api（推荐）/ html
        "retry_times": 5,           # 单个请求总尝试次数 = 1 + retry_times
        "timeout": 30,              # 同步请求超时（秒），避免域名探测长时间挂起
        "proxies": None,            # null=系统代理；可填 "127.0.0.1:7890" 或 dict
        "auto_fallback_html": True, # API 模式完全失败后，用网页端再试一次
        "domains": {"api": [], "html": []},  # 非空时直接使用，跳过在线域名发现
    },
    "download": {
        "dir": None,                # null=程序目录（不可写时回退用户目录）
    },
}


def _deep_merge(base: dict, override: dict) -> dict:
    """深合并：dict 递归合并，list/标量直接覆盖。"""
    result = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def _normalize(cfg: dict) -> dict:
    cfg = _deep_merge(DEFAULT_CONFIG, cfg)

    client = cfg["client"]
    if str(client.get("impl", "")).lower() not in ("api", "html"):
        logger.warning("config: client.impl 非法（%r），回退为 api", client.get("impl"))
        client["impl"] = "api"
    client["impl"] = str(client["impl"]).lower()

    try:
        client["retry_times"] = max(0, min(20, int(client.get("retry_times", 5))))
    except (TypeError, ValueError):
        client["retry_times"] = 5

    try:
        client["timeout"] = max(5.0, min(300.0, float(client.get("timeout", 30))))
    except (TypeError, ValueError):
        client["timeout"] = 30.0

    proxies = client.get("proxies")
    if proxies is not None and not isinstance(proxies, (str, dict)):
        logger.warning("config: client.proxies 类型非法，已忽略")
        client["proxies"] = None
    if isinstance(proxies, str) and not proxies.strip():
        client["proxies"] = None

    client["auto_fallback_html"] = bool(client.get("auto_fallback_html", True))

    domains = client.get("domains")
    if not isinstance(domains, dict):
        domains = {"api": [], "html": []}
    for key in ("api", "html"):
        value = domains.get(key) or []
        if isinstance(value, str):
            value = [x.strip() for x in value.replace(",", "\n").splitlines() if x.strip()]
        if not isinstance(value, list):
            value = []
        domains[key] = [str(x).strip() for x in value if str(x).strip()]
    client["domains"] = domains

    update = cfg["update"]
    update["auto_check"] = bool(update.get("auto_check", True))
    urls = update.get("index_urls") or []
    if isinstance(urls, str):
        urls = [urls]
    update["index_urls"] = [
        str(u).strip() for u in urls
        if isinstance(u, str) and str(u).strip().lower().startswith(("http://", "https://"))
    ]
    if not update["index_urls"]:
        update["index_urls"] = list(DEFAULT_CONFIG["update"]["index_urls"])

    download = cfg["download"]
    if download.get("dir") is not None and not str(download["dir"]).strip():
        download["dir"] = None

    return cfg


def save_config(cfg: dict, path: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, path)


def load_config(root: str | None = None) -> tuple[dict, str]:
    """读取配置；缺失或损坏时生成默认配置并返回。"""
    root = root or paths.writable_root()
    path = paths.config_path(root)

    if not os.path.exists(path):
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        try:
            save_config(cfg, path)
            logger.info("已生成默认配置: %s", path)
        except OSError as exc:
            logger.warning("无法写入默认配置 %s: %s", path, exc)
        return _normalize(cfg), path

    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)
        if not isinstance(raw, dict):
            raise ValueError("配置根节点必须是 JSON 对象")
        return _normalize(raw), path
    except (OSError, ValueError) as exc:
        bad_path = f"{path}.bad-{int(time.time())}"
        logger.error("配置文件损坏（%s），已备份到 %s，使用默认配置", exc, bad_path)
        try:
            os.replace(path, bad_path)
            save_config(copy.deepcopy(DEFAULT_CONFIG), path)
        except OSError as move_exc:
            logger.warning("备份/重建配置失败: %s", move_exc)
        return _normalize({}), path
