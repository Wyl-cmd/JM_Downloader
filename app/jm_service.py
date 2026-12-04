"""jmcomic 下载服务：选项构建、域名/代理/超时、异常分级与网页端回退。"""

from __future__ import annotations

import logging
import os
import threading
import time
from dataclasses import dataclass

from . import ca

logger = logging.getLogger("jmapp")

_log_lock = threading.Lock()


@dataclass
class DownloadOutcome:
    album_id: str
    ok: bool
    message: str
    impl: str = "api"
    partial: bool = False
    failed_photos: int = 0
    failed_images: int = 0
    error_type: str | None = None


def _get_jmcomic():
    try:
        import jmcomic  # noqa: WPS433 - 运行时导入，bootstrap 必须先执行
        return jmcomic
    except Exception as exc:  # pragma: no cover - 仅异常路径
        raise RuntimeError("jmcomic 未加载，请查看 logs/app.log 或重新安装程序") from exc


def _exc_class(jmcomic, name: str):
    return getattr(jmcomic, name, None)


def configure_module(config: dict) -> None:
    """把配置里的域名覆盖写入 jmcomic 全局配置，避免在线域名发现失败后锁死。"""
    jmcomic = _get_jmcomic()
    client_cfg = (config or {}).get("client") or {}
    domains = client_cfg.get("domains") or {}

    api_domains = list(domains.get("api") or [])
    if api_domains:
        jmcomic.JmModuleConfig.DOMAIN_API_UPDATED_LIST = api_domains
        logger.info("使用配置的 API 域名: %s", api_domains)
    elif jmcomic.JmModuleConfig.DOMAIN_API_UPDATED_LIST == []:
        # 上次在线域名发现失败会在进程内锁死为空列表，这里重置以便本次重试
        jmcomic.JmModuleConfig.DOMAIN_API_UPDATED_LIST = None
        logger.info("重置空的 API 域名缓存，允许重新发现")

    html_domains = list(domains.get("html") or [])
    if html_domains:
        jmcomic.JmModuleConfig.DOMAIN_HTML_LIST = html_domains
        logger.info("使用配置的 HTML 域名: %s", html_domains)


def build_option(config: dict, base_dir: str, impl: str | None = None):
    """按配置构建 JmOption；不依赖任何默认配置文件。"""
    ca.ensure_ascii_ca_bundle()
    jmcomic = _get_jmcomic()
    client_cfg = (config or {}).get("client") or {}

    option = jmcomic.JmOption.default()
    option.dir_rule.base_dir = os.path.abspath(base_dir)
    option.client.impl = impl or client_cfg.get("impl") or "api"
    option.client.retry_times = int(client_cfg.get("retry_times", 5) or 0)

    timeout = client_cfg.get("timeout")
    if timeout:
        # 同步链路唯一可用的超时开关，同时约束启动时的域名探测
        option.client.postman.meta_data.timeout = float(timeout)

    proxies = client_cfg.get("proxies")
    if proxies:
        option.client.postman.meta_data.proxies = proxies

    return option


def classify_error(exc: BaseException) -> tuple[str, str | None]:
    """返回（用户可读信息，异常类型名）。按类名匹配，兼容上游重命名。"""
    name = type(exc).__name__
    if name == "MissingAlbumPhotoException":
        return "漫画/章节 ID 不存在或当前不可访问", name
    if name == "RequestRetryAllFailException":
        return (
            "网络或域名全部不可达：请检查代理/DNS，"
            "或在 config.json 将 client.impl 改为 html 后重试（详见 logs/jmcomic.log）",
            name,
        )
    if name == "ResponseUnexpectedException":
        return "服务器返回异常（可能地区受限或站点规则变更），请稍后重试或更新 jmcomic", name
    if name == "PartialDownloadFailedException":
        return "部分章节或图片下载失败", name
    if name == "DownloadCancelledException":
        return "下载已取消", name
    if isinstance(exc, OSError):
        return f"文件写入失败（目录无权限或磁盘空间不足）：{exc}", name
    return f"{name}: {exc}", name


def _partial_counts(exc: BaseException) -> tuple[int, int]:
    downloader = getattr(exc, "downloader", None)
    if downloader is None:
        return 0, 0
    failed_photos = len(getattr(downloader, "download_failed_photo", {}) or {})
    failed_images = len(getattr(downloader, "download_failed_image", {}) or {})
    return failed_photos, failed_images


def _append_download_log(base_dir: str, text: str) -> None:
    """保留原有 download_log.txt 行为，便于用户直接查看。"""
    try:
        path = os.path.join(base_dir, "download_log.txt")
        with _log_lock:
            with open(path, "a", encoding="utf-8") as f:
                f.write(text.rstrip("\n") + "\n")
    except OSError:
        logger.debug("写入 download_log.txt 失败", exc_info=True)


def _download_with_impl(manga_id: str, config: dict, base_dir: str, impl: str) -> DownloadOutcome:
    jmcomic = _get_jmcomic()
    option = build_option(config, base_dir, impl=impl)
    logger.info("开始下载 ID=%s impl=%s dir=%s", manga_id, impl, base_dir)
    jmcomic.download_album(manga_id, option=option)
    return DownloadOutcome(
        album_id=manga_id,
        ok=True,
        message="下载完成",
        impl=impl,
    )


def download_one(manga_id: str, config: dict, base_dir: str) -> DownloadOutcome:
    """下载单个本子；返回结构化结果，不向 UI 抛异常。"""
    jmcomic = _get_jmcomic()
    client_cfg = (config or {}).get("client") or {}
    impl = client_cfg.get("impl") or "api"
    fallback_enabled = bool(client_cfg.get("auto_fallback_html", True))

    try:
        return _download_with_impl(manga_id, config, base_dir, impl)
    except Exception as exc:
        logger.exception("下载失败 ID=%s impl=%s", manga_id, impl)
        message, error_type = classify_error(exc)

        is_network_error = error_type in ("RequestRetryAllFailException", "ResponseUnexpectedException")
        if is_network_error and impl == "api" and fallback_enabled:
            logger.warning("API 模式失败，尝试网页端回退: ID=%s", manga_id)
            try:
                domains = jmcomic.JmModuleConfig.get_html_domain_all()
                if domains:
                    jmcomic.JmModuleConfig.DOMAIN_HTML_LIST = list(domains)
                    logger.info("网页端域名: %s", domains)
            except Exception:
                logger.warning("获取网页端域名失败，仍尝试默认发现", exc_info=True)

            try:
                return _download_with_impl(manga_id, config, base_dir, "html")
            except Exception as html_exc:
                logger.exception("网页端回退仍失败 ID=%s", manga_id)
                html_message, html_type = classify_error(html_exc)
                return DownloadOutcome(
                    album_id=manga_id,
                    ok=False,
                    message=f"API 与网页端均失败：{html_message}（原始错误类型 {html_type}）",
                    impl="html",
                    error_type=html_type,
                )

        if error_type == "PartialDownloadFailedException":
            failed_photos, failed_images = _partial_counts(exc)
            message = (
                f"部分完成：{failed_photos} 个章节、{failed_images} 张图片失败；"
                "已下载内容仍会转为 PDF"
            )
            return DownloadOutcome(
                album_id=manga_id,
                ok=False,
                partial=True,
                message=message,
                impl=impl,
                failed_photos=failed_photos,
                failed_images=failed_images,
                error_type=error_type,
            )

        return DownloadOutcome(
            album_id=manga_id,
            ok=False,
            message=message,
            impl=impl,
            error_type=error_type,
        )


def download_batch(ids: list[str], config: dict, base_dir: str, on_event=None) -> list[DownloadOutcome]:
    """顺序下载多个 ID，通过 on_event(dict) 汇报进度（只应在工作线程调用）。"""
    configure_module(config)
    outcomes: list[DownloadOutcome] = []
    total = len(ids)

    for index, manga_id in enumerate(ids, 1):
        if on_event:
            on_event({"type": "status", "text": f"状态: 正在下载 ({index}/{total}): {manga_id}"})
        _append_download_log(
            base_dir,
            f"{time.strftime('%Y-%m-%d %H:%M:%S')} - 开始下载 ID={manga_id}，目录={base_dir}",
        )

        outcome = download_one(manga_id, config, base_dir)
        outcomes.append(outcome)

        if outcome.ok:
            text = f"状态: ({index}/{total}) {manga_id} 下载完成"
        elif outcome.partial:
            text = f"状态: ({index}/{total}) {manga_id} {outcome.message}"
        else:
            text = f"状态: ({index}/{total}) {manga_id} 失败 - {outcome.message}"
        if on_event:
            on_event({"type": "status", "text": text})

        _append_download_log(
            base_dir,
            f"{time.strftime('%Y-%m-%d %H:%M:%S')} - ID={manga_id} "
            f"{'完成' if outcome.ok else ('部分完成' if outcome.partial else '失败')}：{outcome.message}",
        )

    if on_event:
        ok_count = sum(1 for item in outcomes if item.ok)
        partial_count = sum(1 for item in outcomes if item.partial)
        fail_count = total - ok_count - partial_count
        on_event({
            "type": "download_done",
            "text": f"状态: 下载结束！成功 {ok_count} 个，部分完成 {partial_count} 个，失败 {fail_count} 个",
            "outcomes": outcomes,
        })
    return outcomes
