"""JM下载器入口。

正常启动：初始化日志与运行时库 → 读取配置 → 打开界面。
内部参数（供打包后自检）：
  --print-runtime-info PATH   写出运行时信息 JSON 后退出
  --check-update PATH         检查 jmcomic 更新并写出结果 JSON 后退出
"""

from __future__ import annotations

import json
import os
import sys
import traceback

from app import APP_VERSION, paths
from app.bootstrap import prepare_runtime, setup_logging
from app.config import load_config


def _write_json(path: str, data: dict) -> None:
    directory = os.path.dirname(os.path.abspath(path))
    if directory:
        os.makedirs(directory, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def _runtime_info(root: str) -> tuple[dict, int]:
    info = prepare_runtime(root)
    data = {
        "app_version": APP_VERSION,
        "frozen": info.frozen,
        "root": info.root,
        "logs_dir": info.logs_dir,
        "libs_dir": info.libs_dir,
        "jmcomic_version": info.jmcomic_version,
        "lib_dir": info.lib_dir,
        "error": info.error,
    }
    return data, 0 if info.jmcomic_version else 2


def _check_update_info(root: str) -> tuple[dict, int]:
    from app import updater

    runtime = prepare_runtime(root)
    config, _ = load_config(root)
    data = {
        "current": runtime.jmcomic_version,
        "latest": None,
        "update_available": False,
        "error": runtime.error,
    }
    try:
        info = updater.check_for_update(
            config, runtime.jmcomic_version or "0.0.0", timeout=15,
        )
        if info:
            data["latest"] = info.version
            data["update_available"] = True
    except Exception as exc:
        data["error"] = str(exc)
        return data, 1
    return data, 0


def _download_test(root: str, album_id: str, download_dir: str) -> tuple[dict, int]:
    from app import jm_service, pdf_service

    runtime = prepare_runtime(root)
    config, _ = load_config(root)
    os.makedirs(download_dir, exist_ok=True)
    outcome = jm_service.download_one(album_id, config, download_dir)
    pdf_results = pdf_service.convert_downloaded_dirs(download_dir)
    data = {
        "current": runtime.jmcomic_version,
        "runtime_error": runtime.error,
        "ok": outcome.ok,
        "partial": outcome.partial,
        "impl": outcome.impl,
        "error_type": outcome.error_type,
        "message": outcome.message,
        "pdf_results": pdf_results,
    }
    return data, 0 if outcome.ok else 1


def _apply_update(root: str) -> tuple[dict, int]:
    from app import updater

    runtime = prepare_runtime(root)
    config, _ = load_config(root)
    data = {"current": runtime.jmcomic_version, "updated": False, "error": None}
    try:
        info = updater.check_for_update(
            config, runtime.jmcomic_version or "0.0.0", timeout=15,
        )
        if info is None:
            data["message"] = "已是最新版本"
            return data, 0
        version_dir = updater.update_to(config, runtime.libs_dir, info)
        data["updated"] = True
        data["installed_version"] = info.version
        data["installed_dir"] = version_dir
        return data, 0
    except Exception as exc:
        data["error"] = str(exc)
        return data, 1


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    root = paths.writable_root()
    log_dir = setup_logging(root)

    if "--print-runtime-info" in argv:
        index = argv.index("--print-runtime-info")
        if index + 1 >= len(argv):
            return 2
        data, code = _runtime_info(root)
        _write_json(argv[index + 1], data)
        return code

    if "--check-update" in argv:
        index = argv.index("--check-update")
        if index + 1 >= len(argv):
            return 2
        data, code = _check_update_info(root)
        _write_json(argv[index + 1], data)
        return code

    if "--apply-update" in argv:
        index = argv.index("--apply-update")
        if index + 1 >= len(argv):
            return 2
        data, code = _apply_update(root)
        _write_json(argv[index + 1], data)
        return code

    if "--download-test" in argv:
        index = argv.index("--download-test")
        if index + 3 >= len(argv):
            return 2
        data, code = _download_test(root, argv[index + 1], argv[index + 2])
        _write_json(argv[index + 3], data)
        return code

    try:
        runtime = prepare_runtime(root)
        config, config_path = load_config(root)
        from app.ui import run_app
        run_app(config, config_path, runtime)
        return 0
    except Exception:
        from app import bootstrap
        logging_error = traceback.format_exc()
        bootstrap.app_logger.critical("程序启动失败:\n%s", logging_error)
        try:
            from tkinter import messagebox
            messagebox.showerror(
                "JM下载器",
                f"程序启动失败：\n{logging_error.splitlines()[-1]}\n\n日志：{log_dir}",
            )
        except Exception:
            pass
        return 1


if __name__ == "__main__":
    sys.exit(main())
