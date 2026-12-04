"""启动引导：日志、种子安装、外置 jmcomic 导入与回滚。"""

from __future__ import annotations

import importlib
import logging
import logging.handlers
import os
import sys
import threading
import traceback
from dataclasses import dataclass

from . import ca, paths, updater

app_logger = logging.getLogger("jmapp")

_INITIALIZED = False


class BootstrapError(Exception):
    pass


@dataclass
class RuntimeInfo:
    root: str
    logs_dir: str
    libs_dir: str
    jmcomic_version: str | None = None
    lib_dir: str | None = None
    frozen: bool = False
    error: str | None = None


def setup_logging(root: str | None = None) -> str:
    """初始化应用日志与 jmcomic 日志文件，返回日志目录。"""
    global _INITIALIZED
    root = root or paths.writable_root()
    log_dir = paths.logs_dir(root)
    os.makedirs(log_dir, exist_ok=True)

    if not _INITIALIZED:
        app_logger.setLevel(logging.INFO)
        app_logger.handlers.clear()
        app_logger.propagate = False

        file_handler = logging.handlers.RotatingFileHandler(
            os.path.join(log_dir, "app.log"),
            maxBytes=2 * 1024 * 1024,
            backupCount=3,
            encoding="utf-8",
        )
        file_handler.setFormatter(logging.Formatter(
            "[%(asctime)s] [%(levelname)s] [%(threadName)s] %(name)s: %(message)s"
        ))
        app_logger.addHandler(file_handler)

        # 源码/控制台模式下同时输出到终端；窗口模式 sys.stderr 为 None，不添加
        if sys.stderr is not None:
            console = logging.StreamHandler()
            console.setFormatter(logging.Formatter("[%(levelname)s] %(message)s"))
            app_logger.addHandler(console)

        _install_excepthooks()
        _INITIALIZED = True
        app_logger.info("日志初始化完成: %s", log_dir)

    return log_dir


def _install_excepthooks() -> None:
    original_hook = sys.excepthook

    def handle_exception(exc_type, exc_value, exc_tb):
        if issubclass(exc_type, KeyboardInterrupt):
            original_hook(exc_type, exc_value, exc_tb)
            return
        app_logger.critical(
            "未捕获异常:\n%s",
            "".join(traceback.format_exception(exc_type, exc_value, exc_tb)),
        )
        try:
            original_hook(exc_type, exc_value, exc_tb)
        except Exception:
            pass

    sys.excepthook = handle_exception

    if hasattr(threading, "excepthook"):
        original_thread_hook = threading.excepthook

        def handle_thread_exception(args):
            app_logger.critical(
                "线程未捕获异常 (%s):\n%s",
                getattr(args.thread, "name", "?"),
                "".join(traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback)),
            )
            try:
                original_thread_hook(args)
            except Exception:
                pass

        threading.excepthook = handle_thread_exception


def configure_jmcomic_logging(log_dir: str) -> None:
    """把 jmcomic 的输出重定向到 rolling 文件；窗口模式没有 stdout 也能留痕。"""
    jm_logger = logging.getLogger("jmcomic")
    jm_logger.handlers.clear()
    jm_logger.propagate = False
    jm_logger.setLevel(logging.INFO)
    handler = logging.handlers.RotatingFileHandler(
        os.path.join(log_dir, "jmcomic.log"),
        maxBytes=2 * 1024 * 1024,
        backupCount=3,
        encoding="utf-8",
    )
    handler.setFormatter(logging.Formatter(
        "[%(asctime)s] [%(levelname)s] [%(threadName)s] %(message)s"
    ))
    jm_logger.addHandler(handler)


def ensure_libs(root: str, seed_dirs: list[str] | None = None) -> str:
    """确保 libs 目录至少有一套可用的 jmcomic（首次运行从种子 wheel 安装）。"""
    libs = paths.libs_dir(root)
    os.makedirs(libs, exist_ok=True)

    if updater.candidate_dirs(libs):
        return libs

    if seed_dirs is None:
        seed_dirs = [os.path.join(root, "vendor")] + paths.seed_dirs()
    installed = updater.install_seed(libs, seed_dirs)
    if installed:
        updater.activate(libs, os.path.basename(installed))
        app_logger.info("已从种子安装 jmcomic: %s", installed)
    else:
        app_logger.error("没有可用的 jmcomic 库，且种子安装失败")
    return libs


def _purge_jmcomic_modules() -> None:
    for name in list(sys.modules):
        if name == "jmcomic" or name.startswith("jmcomic."):
            del sys.modules[name]


def _is_under(child: str, parent: str) -> bool:
    try:
        child_n = os.path.normcase(os.path.abspath(child))
        parent_n = os.path.normcase(os.path.abspath(parent))
        return os.path.commonpath([child_n, parent_n]) == parent_n
    except ValueError:
        return False


def _import_from(candidate: str):
    path = os.path.join(candidate)
    _purge_jmcomic_modules()
    importlib.invalidate_caches()
    sys.path.insert(0, path)
    try:
        module = importlib.import_module("jmcomic")
        loaded_path = os.path.abspath(getattr(module, "__file__", "") or "")
        if not _is_under(loaded_path, path):
            raise BootstrapError(
                f"加载到的 jmcomic 位于 {loaded_path}，不在外置库 {path} 内（可能被内置模块遮蔽）"
            )
        return module
    except Exception:
        try:
            sys.path.remove(path)
        except ValueError:
            pass
        raise


def prepare_runtime(root: str | None = None, seed_dirs: list[str] | None = None) -> RuntimeInfo:
    """初始化日志、准备库目录并尽可能加载 jmcomic；失败不抛出，写入 RuntimeInfo.error。"""
    root = root or paths.writable_root()
    log_dir = setup_logging(root)
    ca.ensure_ascii_ca_bundle()
    info = RuntimeInfo(
        root=root,
        logs_dir=log_dir,
        libs_dir=paths.libs_dir(root),
        frozen=bool(getattr(sys, "frozen", False)),
    )

    try:
        libs = ensure_libs(root, seed_dirs)
    except Exception as exc:
        app_logger.exception("准备库目录失败")
        info.error = f"准备库目录失败: {exc}"
        return info

    candidates = updater.candidate_dirs(libs)
    if not candidates:
        info.error = "没有可用的 jmcomic 库。请联网后点击“检查更新”，或重新安装完整程序包。"
        return info

    state_current = updater.load_state(libs).get("current")
    errors: list[str] = []
    for name in candidates:
        candidate = os.path.join(libs, name)
        try:
            module = _import_from(candidate)
            version = getattr(module, "__version__", None)
            info.jmcomic_version = version
            info.lib_dir = candidate
            configure_jmcomic_logging(log_dir)
            if state_current and name != state_current:
                updater.activate(libs, name)
                info.error = f"版本 {state_current} 加载失败，已自动切换到 {name}。详情见 logs/app.log"
                app_logger.warning("已从 %s 降级到 %s", state_current, name)
            app_logger.info(
                "jmcomic %s 已加载: %s（frozen=%s，root=%s）",
                version, candidate, info.frozen, root,
            )
            return info
        except Exception as exc:
            app_logger.exception("加载外置库失败: %s", candidate)
            errors.append(f"{name}: {exc}")

    # 所有候选都失败时，再尝试一次显式回滚
    previous = updater.rollback(libs)
    if previous:
        candidate = os.path.join(libs, previous)
        try:
            module = _import_from(candidate)
            info.jmcomic_version = getattr(module, "__version__", None)
            info.lib_dir = candidate
            configure_jmcomic_logging(log_dir)
            info.error = "新版本加载失败，已自动回滚到旧版本。详情见 logs/app.log"
            app_logger.warning("已回滚并加载 %s", candidate)
            return info
        except Exception as exc:
            errors.append(f"rollback {previous}: {exc}")

    info.error = "jmcomic 加载失败：" + "；".join(errors[-2:])
    return info
