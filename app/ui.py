"""CustomTkinter 界面：所有控件只在主线程更新，工作线程通过队列汇报。"""

from __future__ import annotations

import logging
import os
import queue
import shutil
import subprocess
import sys
import threading
import tkinter as tk
import webbrowser
from tkinter import messagebox

import customtkinter as ctk

from . import APP_TITLE, APP_VERSION, jm_service, paths, pdf_service, updater
from .bootstrap import RuntimeInfo

logger = logging.getLogger("jmapp")

GITHUB_RELEASES = "https://github.com/Wyl-cmd/JM_Downloader/releases"


class App(ctk.CTk):
    def __init__(self, config: dict, config_path: str, runtime: RuntimeInfo):
        super().__init__()
        self.config_data = config
        self.config_path = config_path
        self.runtime = runtime
        self.download_base = paths.download_dir(config, runtime.root)
        self.events: queue.Queue = queue.Queue()
        self._downloading = False
        self._checking_update = False
        self._update_info: updater.UpdateInfo | None = None
        self._update_ready_version: str | None = None
        self._last_progress = -1
        self._pdf_list: tk.Listbox | None = None
        self._manage_window: ctk.CTkToplevel | None = None

        self.title(f"{APP_TITLE} v{APP_VERSION}")
        self._apply_window_icon()
        self.geometry("440x400")
        self.minsize(420, 380)
        self._build_ui()

        logger.info(
            "界面启动：jmcomic=%s lib=%s root=%s download=%s",
            runtime.jmcomic_version, runtime.lib_dir, runtime.root, self.download_base,
        )
        if runtime.error:
            self._set_status(f"状态: {runtime.error}")

        self.after(100, self._pump_events)
        if self.config_data.get("update", {}).get("auto_check", True):
            self.after(1500, lambda: self._check_update(manual=False))

    # ---------- 界面 ----------
    def _apply_window_icon(self) -> None:
        base = getattr(sys, "_MEIPASS", paths.program_dir())
        icon_path = os.path.join(base, "b.ico")
        if not os.path.isfile(icon_path):
            logger.info("未找到窗口图标: %s", icon_path)
            return
        try:
            self.iconbitmap(icon_path)
            logger.info("窗口图标已设置: %s", icon_path)
        except Exception:
            logger.warning("设置窗口图标失败: %s", icon_path, exc_info=True)

    def _build_ui(self) -> None:
        top = ctk.CTkFrame(self, fg_color="transparent")
        top.pack(fill="x", padx=10, pady=(8, 0))

        help_button = ctk.CTkButton(
            top, text="?", command=self._show_help, width=28, height=28,
            font=("Arial", 14, "bold"), corner_radius=14,
            fg_color="#808080", hover_color="#666666",
        )
        help_button.pack(side="left")

        version_text = f"jmcomic {self.runtime.jmcomic_version or '未加载'}"
        self.version_label = ctk.CTkLabel(top, text=version_text, text_color="#888888")
        self.version_label.pack(side="right")

        self.entry = ctk.CTkEntry(
            self, placeholder_text="请输入漫画ID，多个ID用/分隔（如：123/456/789）", width=380,
        )
        self.entry.pack(pady=(14, 8), padx=10)
        self.entry.bind("<Return>", lambda _event: self._start_download())

        self.download_button = ctk.CTkButton(
            self, text="开始下载并转换", command=self._start_download,
        )
        self.download_button.pack(pady=6, padx=10)

        self.status_label = ctk.CTkLabel(
            self, text="状态: 空闲", wraplength=400, justify="left",
        )
        self.status_label.pack(pady=6, padx=10, fill="x")

        self.update_banner = ctk.CTkButton(
            self, text="", command=self._on_update_banner_click,
            fg_color="#1E90FF", hover_color="#1874CD", height=30, corner_radius=6,
        )

        self.manage_button = ctk.CTkButton(
            self, text="管理PDF文件", command=self._manage_pdfs,
        )
        self.manage_button.pack(pady=6, padx=10)

        paths_label = ctk.CTkLabel(
            self, text=f"下载目录：{self.download_base}",
            text_color="#888888", wraplength=400, justify="center",
        )
        paths_label.pack(side="bottom", pady=(0, 6))

    def _set_status(self, text: str) -> None:
        self.status_label.configure(text=text)

    def _post(self, event: dict) -> None:
        self.events.put(event)

    def _pump_events(self) -> None:
        try:
            while True:
                event = self.events.get_nowait()
                try:
                    self._handle_event(event)
                except Exception:
                    logger.exception("处理界面事件失败: %r", event)
        except queue.Empty:
            pass
        self.after(100, self._pump_events)

    def _handle_event(self, event: dict) -> None:
        kind = event.get("type")
        if kind == "status":
            self._set_status(event.get("text", ""))
        elif kind == "download_done":
            self._set_status(event.get("text", "下载结束"))
        elif kind == "pdf_status":
            self._set_status(event.get("text", ""))
        elif kind == "idle":
            self._finish_download()
        elif kind == "update_available":
            self._update_info = event["info"]
            self._show_banner(f"发现 jmcomic {self._update_info.version}，点击更新", clickable=True)
            self._set_status(f"状态: 有新版本 jmcomic {self._update_info.version} 可用")
        elif kind == "update_progress":
            loaded = event.get("loaded", 0)
            total = event.get("total", 0)
            if total:
                percent = int(loaded * 100 / total)
                if percent != self._last_progress:
                    self._last_progress = percent
                    self._show_banner(f"正在下载 jmcomic {self._update_info.version}… {percent}%", clickable=False)
            else:
                self._show_banner(f"正在下载 jmcomic {self._update_info.version}…", clickable=False)
        elif kind == "update_ready":
            self._update_ready_version = event.get("version")
            self._show_banner(f"jmcomic {self._update_ready_version} 已就绪，点击重启生效", clickable=True)
            self._set_status("状态: 更新已下载，重启后生效")
        elif kind == "update_error":
            self._set_status(f"状态: 更新失败 - {event.get('text', '')}")
            if self._update_info is not None:
                self._show_banner("更新失败，点击重试", clickable=True)
        elif kind == "check_result":
            self._set_status(event.get("text", ""))

    # ---------- 下载 ----------
    def _parse_ids(self) -> list[str]:
        raw = self.entry.get().strip()
        if not raw:
            return []
        if "/" in raw:
            return [item.strip() for item in raw.split("/") if item.strip()]
        return [raw]

    def _start_download(self) -> None:
        if self._downloading:
            logger.info("已有下载任务，忽略重复点击")
            return
        if self.runtime.error and not self.runtime.jmcomic_version:
            messagebox.showerror(APP_TITLE, self.runtime.error, parent=self)
            return

        ids = self._parse_ids()
        if not ids:
            self._set_status("状态: 请输入漫画ID")
            return

        self._downloading = True
        self.download_button.configure(state="disabled", text="下载中…")
        self._set_status(f"状态: 准备下载 {len(ids)} 个漫画…")

        base_dir = self.download_base
        config = self.config_data

        def worker() -> None:
            try:
                jm_service.download_batch(ids, config, base_dir, on_event=self._post)
                self._post({"type": "pdf_status", "text": "状态: 正在转换为 PDF…"})
                results = pdf_service.convert_downloaded_dirs(base_dir)
                if results:
                    last_name, last_message = results[-1]
                    self._post({
                        "type": "pdf_status",
                        "text": f"状态: PDF 转换完成（{len(results)} 个）｜{last_name}: {last_message}",
                    })
                else:
                    self._post({"type": "pdf_status", "text": "状态: 没有需要转换的新目录"})
            except Exception as exc:
                logger.exception("下载任务异常")
                self._post({"type": "pdf_status", "text": f"状态: 任务异常 - {exc}"})
            finally:
                self._post({"type": "idle"})

        threading.Thread(target=worker, name="download-worker", daemon=True).start()

    def _finish_download(self) -> None:
        self._downloading = False
        self.download_button.configure(state="normal", text="开始下载并转换")

    # ---------- 更新 ----------
    def _show_banner(self, text: str, clickable: bool = True) -> None:
        self.update_banner.configure(text=text, state="normal" if clickable else "disabled")
        if not self.update_banner.winfo_ismapped():
            self.update_banner.pack(fill="x", padx=10, pady=(0, 6), before=self.manage_button)

    def _check_update(self, manual: bool = False) -> None:
        if self._checking_update or self._update_ready_version:
            return
        self._checking_update = True
        if manual:
            self._set_status("状态: 正在检查 jmcomic 更新…")
        current_version = self.runtime.jmcomic_version or "0.0.0"

        def worker() -> None:
            try:
                info = updater.check_for_update(self.config_data, current_version, timeout=10)
                if info:
                    self._post({"type": "update_available", "info": info})
                else:
                    self._post({
                        "type": "check_result",
                        "text": f"状态: 已是最新版本（jmcomic {current_version}）",
                    })
            except Exception as exc:
                logger.warning("检查更新失败: %s", exc)
                if manual:
                    self._post({"type": "check_result", "text": f"状态: 检查更新失败 - {exc}"})
            finally:
                self._checking_update = False

        threading.Thread(target=worker, name="update-check", daemon=True).start()

    def _on_update_banner_click(self) -> None:
        if self._update_ready_version:
            self._restart_app()
            return
        if not self._update_info:
            return
        self._last_progress = -1
        self._show_banner("正在下载更新…", clickable=False)

        info = self._update_info
        libs_dir = self.runtime.libs_dir

        def progress(loaded: int, total: int) -> None:
            self._post({"type": "update_progress", "loaded": loaded, "total": total})

        def worker() -> None:
            try:
                updater.update_to(self.config_data, libs_dir, info, progress=progress)
                self._post({"type": "update_ready", "version": info.version})
            except Exception as exc:
                logger.exception("下载/安装更新失败")
                self._post({"type": "update_error", "text": str(exc)})

        threading.Thread(target=worker, name="update-download", daemon=True).start()

    def _restart_app(self) -> None:
        args = [sys.executable]
        if not getattr(sys, "frozen", False):
            args.append(os.path.join(paths.program_dir(), "main.py"))
        args.extend(sys.argv[1:])
        try:
            subprocess.Popen(args, cwd=paths.program_dir())
        except Exception:
            logger.exception("重启失败，请手动重新打开程序")
            messagebox.showwarning(APP_TITLE, "自动重启失败，请手动关闭并重新打开程序。", parent=self)
            return
        logger.info("已启动新进程，退出当前进程")
        self.destroy()

    # ---------- PDF 管理 ----------
    def _manage_pdfs(self) -> None:
        if self._manage_window is not None and self._manage_window.winfo_exists():
            self._manage_window.focus()
            return

        window = ctk.CTkToplevel(self)
        window.title("管理PDF文件")
        window.geometry("420x520")
        self._manage_window = window

        listbox = tk.Listbox(window, selectmode=tk.SINGLE)
        listbox.pack(pady=16, padx=10, fill=tk.BOTH, expand=True)
        listbox.bind("<Double-1>", self._on_pdf_double_click)
        self._pdf_list = listbox

        status_label = ctk.CTkLabel(window, text="", wraplength=380)
        status_label.pack(pady=8, padx=10)

        ctk.CTkButton(window, text="刷新列表", command=self._refresh_pdf_list).pack(pady=6)
        ctk.CTkButton(
            window, text="删除选中的PDF及文件夹",
            command=lambda: self._delete_selected_pdf(status_label),
        ).pack(pady=6)

        self._refresh_pdf_list()

    def _refresh_pdf_list(self) -> None:
        if self._pdf_list is None:
            return
        self._pdf_list.delete(0, tk.END)
        try:
            with os.scandir(self.download_base) as entries:
                for entry in entries:
                    if entry.is_dir():
                        pdf_path = os.path.join(self.download_base, entry.name + ".pdf")
                        if os.path.exists(pdf_path):
                            self._pdf_list.insert(tk.END, entry.name)
        except OSError:
            logger.warning("扫描下载目录失败", exc_info=True)

    def _on_pdf_double_click(self, event) -> None:
        widget = event.widget
        selection = widget.curselection()
        if not selection:
            return
        name = widget.get(selection[0])
        pdf_path = os.path.join(self.download_base, name + ".pdf")
        try:
            if os.name == "nt":
                os.startfile(pdf_path)  # noqa: S606
            else:
                webbrowser.open(pdf_path)
        except OSError:
            logger.warning("打开 PDF 失败: %s", pdf_path, exc_info=True)

    def _delete_selected_pdf(self, status_label) -> None:
        if self._pdf_list is None:
            return
        selection = self._pdf_list.curselection()
        if not selection:
            status_label.configure(text="没有选中的PDF文件")
            return
        name = self._pdf_list.get(selection[0])
        if not messagebox.askyesno(
            APP_TITLE, f"确定删除《{name}》的 PDF 和原始图片文件夹吗？", parent=self,
        ):
            return

        pdf_path = os.path.join(self.download_base, name + ".pdf")
        folder_path = os.path.join(self.download_base, name)
        deleted = []
        try:
            if os.path.exists(pdf_path):
                os.remove(pdf_path)
                deleted.append("PDF")
            if os.path.exists(folder_path):
                shutil.rmtree(folder_path)
                deleted.append("文件夹")
            status_label.configure(text="已删除: " + "、".join(deleted) if deleted else "没有找到可删除的文件")
        except OSError as exc:
            logger.exception("删除失败")
            messagebox.showerror(APP_TITLE, f"删除失败：{exc}", parent=self)
        self._refresh_pdf_list()

    # ---------- 帮助 ----------
    def _show_help(self) -> None:
        help_text = f"""
by：K_空想科技
版本：v{APP_VERSION}

注意！
单击选择，双击打开。
下载中按钮会自动禁用，请勿多开程序同时写同一目录。

批量下载：
输入多个漫画ID，用 / 分隔，例如：123/456/789。

更新说明：
本程序会自动检查 jmcomic 上游更新，点击提示条即可下载；
重启后生效，无需重新安装程序。更新失败会自动回滚。
"""
        window = ctk.CTkToplevel(self)
        window.title("帮助")
        window.geometry("600x520")

        ctk.CTkLabel(window, text=help_text, justify="left").pack(pady=(16, 8), padx=12)

        version = self.runtime.jmcomic_version or "未加载"
        lib_dir = self.runtime.lib_dir or "—"
        info_text = f"当前 jmcomic：{version}\n库路径：{lib_dir}\n配置：{self.config_path}"
        ctk.CTkLabel(window, text=info_text, justify="left", text_color="#888888").pack(pady=(0, 10), padx=12)

        ctk.CTkButton(
            window, text="检查更新", command=lambda: self._check_update(manual=True),
        ).pack(pady=4)

        ctk.CTkButton(
            window, text="打开日志文件夹",
            command=lambda: self._open_path(self.runtime.logs_dir),
        ).pack(pady=4)

        ctk.CTkButton(
            window, text="打开下载文件夹",
            command=lambda: self._open_path(self.download_base),
        ).pack(pady=4)

        ctk.CTkButton(
            window, text="打不开？去下载最新版本",
            command=lambda: webbrowser.open_new(GITHUB_RELEASES),
            fg_color="#1E90FF", hover_color="#1874CD",
        ).pack(pady=4)

    @staticmethod
    def _open_path(path: str) -> None:
        try:
            os.makedirs(path, exist_ok=True)
            os.startfile(path)  # noqa: S606
        except OSError:
            logger.warning("打开目录失败: %s", path, exc_info=True)


def run_app(config: dict, config_path: str, runtime: RuntimeInfo) -> None:
    app = App(config, config_path, runtime)
    app.mainloop()
