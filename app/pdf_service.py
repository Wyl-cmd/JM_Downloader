"""图片目录转 PDF。由原 main.py 的 all2pdf 迁移并加固。"""

from __future__ import annotations

import logging
import os
import re
import time

from PIL import Image

logger = logging.getLogger("jmapp")

SUPPORTED_FORMATS = (".jpg", ".jpeg", ".png", ".webp")


def _natural_key(name: str):
    parts = re.split(r"(\d+)", name.lower())
    return [int(p) if p.isdigit() else p for p in parts]


def _image_files(folder: str) -> list[str]:
    result = []
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                if entry.is_file() and entry.name.lower().endswith(SUPPORTED_FORMATS):
                    result.append(entry.path)
    except OSError:
        logger.warning("无法读取目录: %s", folder, exc_info=True)
    result.sort(key=lambda p: _natural_key(os.path.basename(p)))
    return result


def _prepare_page(path: str) -> Image.Image | None:
    try:
        with Image.open(path) as source:
            source.load()
            if source.mode == "RGBA":
                background = Image.new("RGB", source.size, (255, 255, 255))
                background.paste(source, mask=source.split()[3])
                return background
            if source.mode != "RGB":
                return source.convert("RGB")
            return source.copy()
    except Exception:
        logger.warning("跳过无法读取的图片: %s", path, exc_info=True)
        return None


def all2pdf(input_folder: str, pdfpath: str, pdfname: str) -> str:
    """把一个目录下的图片合成为 PDF，返回可展示的结果文本。"""
    start_time = time.time()
    if not isinstance(input_folder, str):
        raise ValueError("input_folder 必须是字符串")

    # 根目录图片 + 数字命名的章节目录，与原行为一致
    image_paths: list[str] = _image_files(input_folder)
    chapter_dirs: list[tuple[int, str]] = []
    try:
        with os.scandir(input_folder) as entries:
            for entry in entries:
                if entry.is_dir():
                    try:
                        chapter_dirs.append((int(entry.name), entry.path))
                    except ValueError:
                        continue
    except OSError:
        logger.warning("无法读取目录: %s", input_folder, exc_info=True)

    for _, chapter_dir in sorted(chapter_dirs):
        image_paths.extend(_image_files(chapter_dir))

    if not image_paths:
        return f"未找到 {SUPPORTED_FORMATS} 图片，跳过生成 PDF"

    pages: list[Image.Image] = []
    try:
        for path in image_paths:
            page = _prepare_page(path)
            if page is not None:
                pages.append(page)
        if not pages:
            return "图片均无法读取，跳过生成 PDF"

        pdf_file_path = os.path.join(pdfpath, pdfname)
        if not pdf_file_path.lower().endswith(".pdf"):
            pdf_file_path += ".pdf"

        pages[0].save(
            pdf_file_path,
            "PDF",
            save_all=True,
            append_images=pages[1:],
        )
        elapsed = time.time() - start_time
        return f"PDF 已生成：{os.path.basename(pdf_file_path)}（{len(pages)} 页，{elapsed:.2f} 秒）"
    finally:
        for page in pages:
            try:
                page.close()
            except Exception:
                pass


def _has_images(folder: str) -> bool:
    if _image_files(folder):
        return True
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                if entry.is_dir():
                    try:
                        int(entry.name)
                    except ValueError:
                        continue
                    if _image_files(entry.path):
                        return True
    except OSError:
        pass
    return False


def convert_downloaded_dirs(base_dir: str, skip_existing: bool = True) -> list[tuple[str, str]]:
    """转换 base_dir 下含图片的目录；返回 (目录名, 结果文本)。"""
    results: list[tuple[str, str]] = []
    try:
        entries = list(os.scandir(base_dir))
    except OSError:
        logger.warning("无法扫描下载目录: %s", base_dir, exc_info=True)
        return results

    for entry in entries:
        if not entry.is_dir():
            continue
        if entry.name.startswith(".") or entry.name == "logs":
            continue
        pdf_path = os.path.join(base_dir, entry.name + ".pdf")
        if skip_existing and os.path.exists(pdf_path):
            logger.info("PDF 已存在，跳过: %s", pdf_path)
            continue
        if not _has_images(entry.path):
            continue
        logger.info("开始转换: %s", entry.path)
        try:
            results.append((entry.name, all2pdf(entry.path, base_dir, entry.name)))
        except Exception as exc:
            logger.exception("PDF 转换失败: %s", entry.path)
            results.append((entry.name, f"PDF 转换失败：{exc}"))
    return results
