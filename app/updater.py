"""jmcomic 上游版本检查与热更新。

只处理纯 Python wheel（jmcomic-*-py3-none-any.whl）：
查 PEP 503 simple index → 下载 → 校验 sha256 → 安全解压 → 原子切换 → 保留旧版用于回滚。
"""

from __future__ import annotations

import hashlib
import html
import json
import logging
import os
import re
import shutil
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass
from html.parser import HTMLParser

logger = logging.getLogger("jmapp")

STATE_FILE = "current.json"
MAX_INDEX_BYTES = 5 * 1024 * 1024
MAX_WHEEL_BYTES = 20 * 1024 * 1024
MAX_EXTRACT_BYTES = 60 * 1024 * 1024
MAX_EXTRACT_FILES = 20000
MAX_KEEP_VERSIONS = 3
USER_AGENT = "JMDownloader-Updater/1.0"

_WHEEL_RE = re.compile(
    r"^jmcomic-(?P<ver>\d[^-]*)-(?P<py>[^-]+)-(?P<abi>[^-]+)-(?P<plat>[^-]+)\.whl$",
    re.IGNORECASE,
)
_STABLE_RE = re.compile(r"^\d+(?:\.\d+)*$")
_DIR_RE = re.compile(r"^jmcomic-[0-9][0-9A-Za-z.]*$")
_PKG_VERSION_RE = re.compile(r"""^__version__\s*=\s*['"]([^'"]+)['"]""", re.MULTILINE)


class UpdateError(Exception):
    """更新过程中的可展示错误。"""


@dataclass(frozen=True)
class Version:
    parts: tuple[int, ...]
    text: str

    @classmethod
    def parse(cls, text: str) -> "Version":
        text = text.strip()
        if not _STABLE_RE.match(text):
            raise ValueError(f"不是稳定版本号: {text!r}")
        return cls(tuple(int(x) for x in text.split(".")), text)

    def __lt__(self, other: "Version") -> bool:
        return _cmp_parts(self.parts, other.parts) < 0

    def __gt__(self, other: "Version") -> bool:
        return _cmp_parts(self.parts, other.parts) > 0

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Version) and _cmp_parts(self.parts, other.parts) == 0

    def __hash__(self) -> int:
        return hash(self.parts)


def _cmp_parts(a: tuple[int, ...], b: tuple[int, ...]) -> int:
    width = max(len(a), len(b))
    a = a + (0,) * (width - len(a))
    b = b + (0,) * (width - len(b))
    return (a > b) - (a < b)


def parse_version(text: str) -> Version:
    return Version.parse(text)


@dataclass(frozen=True)
class IndexEntry:
    version: str
    filename: str
    url: str
    sha256: str | None
    requires_python: str | None


class _IndexParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: list[dict] = []
        self._current: dict | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() != "a":
            return
        data = {k.lower(): (v or "") for k, v in attrs}
        href = data.get("href")
        if not href:
            return
        self._current = {
            "href": href,
            "requires_python": data.get("data-requires-python"),
        }

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "a" and self._current is not None:
            self.links.append(self._current)
            self._current = None


def _python_satisfies(spec: str | None) -> bool:
    """极简 requires-python 判断，覆盖 >=x.y / >x.y / <= / < / == 及组合。"""
    if not spec:
        return True
    current = sys.version_info[:3]
    for clause in html.unescape(spec).split(","):
        clause = clause.strip()
        if not clause:
            continue
        match = re.match(r"^(>=|<=|==|!=|>|<)\s*(\d+(?:\.\d+)*)$", clause)
        if not match:
            logger.debug("无法解析 requires-python 子句，忽略: %s", clause)
            continue
        op, num = match.group(1), match.group(2)
        want = tuple(int(x) for x in num.split("."))
        width = max(len(current), len(want))
        cur_p = current[:width] + (0,) * max(0, width - len(current))
        want_p = want + (0,) * (width - len(want))
        ok = {
            ">=": cur_p >= want_p,
            ">": cur_p > want_p,
            "<=": cur_p <= want_p,
            "<": cur_p < want_p,
            "==": cur_p == want_p,
            "!=": cur_p != want_p,
        }[op]
        if not ok:
            return False
    return True


def parse_index_html(text: str, base_url: str) -> list[IndexEntry]:
    parser = _IndexParser()
    parser.feed(text)
    entries: list[IndexEntry] = []
    for link in parser.links:
        href = html.unescape(link["href"]).strip()
        url = urllib.parse.urljoin(base_url, href)
        path = urllib.parse.urlparse(url).path
        filename = os.path.basename(path)
        match = _WHEEL_RE.match(filename)
        if not match:
            continue
        if match.group("py").lower() not in ("py3", "py2.py3"):
            continue
        if match.group("abi").lower() != "none" or match.group("plat").lower() != "any":
            continue
        version = match.group("ver")
        if not _STABLE_RE.match(version):
            continue
        if not _python_satisfies(link.get("requires_python")):
            continue
        fragment = urllib.parse.urlparse(url).fragment
        sha256 = None
        if fragment.startswith("sha256="):
            sha256 = fragment[len("sha256="):].lower() or None
        entries.append(
            IndexEntry(
                version=version,
                filename=filename,
                url=url,
                sha256=sha256,
                requires_python=link.get("requires_python"),
            )
        )
    return entries


def fetch_index(index_url: str, timeout: float = 10.0) -> list[IndexEntry]:
    request = urllib.request.Request(index_url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read(MAX_INDEX_BYTES + 1)
            if len(raw) > MAX_INDEX_BYTES:
                raise UpdateError("索引页面过大，已中止")
            charset = response.headers.get_content_charset() or "utf-8"
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise UpdateError(f"无法访问索引 {index_url}: {exc}") from exc
    return parse_index_html(raw.decode(charset, errors="replace"), index_url)


def pick_latest(entries: list[IndexEntry]) -> IndexEntry | None:
    best: tuple[Version, IndexEntry] | None = None
    for entry in entries:
        try:
            version = parse_version(entry.version)
        except ValueError:
            continue
        if best is None or version > best[0]:
            best = (version, entry)
    return best[1] if best else None


@dataclass(frozen=True)
class UpdateInfo:
    version: str
    entry: IndexEntry
    index_url: str


def check_for_update(config: dict, current_version: str, timeout: float = 10.0) -> UpdateInfo | None:
    """查询所有配置的索引，取其中最高版本；全部失败时抛 UpdateError。"""
    current = parse_version(current_version)
    errors: list[str] = []
    reachable = False
    best_entry: IndexEntry | None = None
    best_index: str | None = None

    for index_url in (config.get("update") or {}).get("index_urls") or []:
        try:
            entries = fetch_index(index_url, timeout=timeout)
        except UpdateError as exc:
            errors.append(str(exc))
            continue
        reachable = True
        latest = pick_latest(entries)
        if latest is None:
            errors.append(f"{index_url} 未找到可用的 jmcomic wheel")
            continue
        if best_entry is None or parse_version(latest.version) > parse_version(best_entry.version):
            best_entry = latest
            best_index = index_url

    if not reachable:
        raise UpdateError("；".join(errors) or "没有可用的更新索引")

    if best_entry is not None and best_index is not None:
        if parse_version(best_entry.version) > current:
            return UpdateInfo(version=best_entry.version, entry=best_entry, index_url=best_index)
        return None

    logger.info("检查更新未发现可用版本: %s", "; ".join(errors))
    return None


def _sha256_file(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download_wheel(
    entry: IndexEntry,
    dest_path: str,
    timeout: float = 60.0,
    progress=None,
) -> str:
    """下载 wheel 并校验 sha256；失败时删除临时文件。"""
    if not entry.sha256:
        raise UpdateError("索引未提供 sha256，出于安全考虑拒绝安装")
    request = urllib.request.Request(entry.url, headers={"User-Agent": USER_AGENT})
    digest = hashlib.sha256()
    total = 0
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response, open(dest_path, "wb") as out:
            content_length = int(response.headers.get("Content-Length") or 0)
            while True:
                chunk = response.read(64 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_WHEEL_BYTES:
                    raise UpdateError("wheel 超过大小限制，已中止")
                digest.update(chunk)
                out.write(chunk)
                if progress:
                    progress(total, content_length)
        actual = digest.hexdigest()
        if actual.lower() != entry.sha256.lower():
            raise UpdateError(f"sha256 校验失败（期望 {entry.sha256[:12]}…，实际 {actual[:12]}…）")
    except Exception:
        try:
            os.remove(dest_path)
        except OSError:
            pass
        raise
    return dest_path


def _safe_member_parts(name: str) -> list[str]:
    normalized = name.replace("\\", "/")
    parts = [p for p in normalized.split("/") if p not in ("", ".")]
    if normalized.startswith("/") or re.match(r"^[A-Za-z]:", normalized):
        raise UpdateError(f"压缩包包含绝对路径: {name}")
    if any(p == ".." for p in parts):
        raise UpdateError(f"压缩包包含路径穿越: {name}")
    return parts


def safe_extract_zip(zip_path: str, dest_dir: str) -> None:
    os.makedirs(dest_dir, exist_ok=True)
    root = os.path.abspath(dest_dir)
    total = 0
    count = 0
    with zipfile.ZipFile(zip_path) as archive:
        for info in archive.infolist():
            parts = _safe_member_parts(info.filename)
            if not parts:
                continue
            count += 1
            if count > MAX_EXTRACT_FILES:
                raise UpdateError("wheel 文件数量异常，已中止")
            target = os.path.join(root, *parts)
            target_abs = os.path.abspath(target)
            if os.path.commonpath([root, target_abs]) != root:
                raise UpdateError(f"解压目标越界: {info.filename}")
            if info.is_dir():
                os.makedirs(target_abs, exist_ok=True)
                continue
            os.makedirs(os.path.dirname(target_abs), exist_ok=True)
            with archive.open(info) as src, open(target_abs, "wb") as out:
                while True:
                    chunk = src.read(64 * 1024)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > MAX_EXTRACT_BYTES:
                        raise UpdateError("解压后体积超过限制，已中止")
                    out.write(chunk)


def read_wheel_version(wheel_path: str) -> str:
    with zipfile.ZipFile(wheel_path) as archive:
        try:
            data = archive.read("jmcomic/__init__.py").decode("utf-8", errors="replace")
        except KeyError as exc:
            raise UpdateError("wheel 中缺少 jmcomic/__init__.py") from exc
    match = _PKG_VERSION_RE.search(data)
    if not match:
        raise UpdateError("无法从 wheel 读取 jmcomic 版本号")
    return match.group(1)


def read_dir_version(version_dir: str) -> str:
    init_path = os.path.join(version_dir, "jmcomic", "__init__.py")
    try:
        with open(init_path, "r", encoding="utf-8", errors="replace") as f:
            data = f.read()
    except OSError as exc:
        raise UpdateError(f"库目录缺少 jmcomic/__init__.py: {version_dir}") from exc
    match = _PKG_VERSION_RE.search(data)
    if not match:
        raise UpdateError(f"无法读取版本号: {init_path}")
    return match.group(1)


def is_valid_version_dir(path: str) -> bool:
    try:
        read_dir_version(path)
        return True
    except UpdateError:
        return False


def install_wheel(libs_dir: str, wheel_path: str, expected_version: str | None = None) -> str:
    """解压 wheel 到 libs/jmcomic-<ver>，返回目录；不修改 current.json。"""
    version = read_wheel_version(wheel_path)
    if expected_version and parse_version(version) != parse_version(expected_version):
        raise UpdateError(f"wheel 内版本 {version} 与索引版本 {expected_version} 不一致")
    if not _STABLE_RE.match(version):
        raise UpdateError(f"wheel 版本号不是稳定版本: {version}")

    os.makedirs(libs_dir, exist_ok=True)
    final_dir = os.path.join(libs_dir, f"jmcomic-{version}")
    if os.path.isdir(final_dir) and is_valid_version_dir(final_dir):
        logger.info("目标版本目录已存在，直接复用: %s", final_dir)
        return final_dir

    staging = os.path.join(libs_dir, f".staging-{version}-{os.getpid()}")
    if os.path.isdir(staging):
        shutil.rmtree(staging, ignore_errors=True)
    try:
        safe_extract_zip(wheel_path, staging)
        actual = read_dir_version(staging)
        if parse_version(actual) != parse_version(version):
            raise UpdateError(f"解压后版本校验失败: {actual} != {version}")
        if os.path.isdir(final_dir):
            logger.warning("同名库目录不可用，删除后重装: %s", final_dir)
            shutil.rmtree(final_dir, ignore_errors=True)
        os.replace(staging, final_dir)
    finally:
        if os.path.isdir(staging):
            shutil.rmtree(staging, ignore_errors=True)
    logger.info("已安装 jmcomic %s 到 %s", version, final_dir)
    return final_dir


def find_seed_wheel(seed_dirs: list[str]) -> str | None:
    candidates: list[str] = []
    for directory in seed_dirs:
        if not os.path.isdir(directory):
            continue
        for name in os.listdir(directory):
            if name.lower().startswith("jmcomic-") and name.lower().endswith(".whl"):
                candidates.append(os.path.join(directory, name))
    if not candidates:
        return None
    candidates.sort(key=lambda p: _wheel_sort_key(os.path.basename(p)), reverse=True)
    return candidates[0]


def _wheel_sort_key(filename: str) -> tuple:
    match = _WHEEL_RE.match(filename)
    if not match:
        return ((), filename)
    try:
        return (parse_version(match.group("ver")).parts, filename)
    except ValueError:
        return ((), filename)


def install_seed(libs_dir: str, seed_dirs: list[str]) -> str | None:
    wheel = find_seed_wheel(seed_dirs)
    if not wheel:
        logger.warning("未找到种子 wheel，无法离线安装 jmcomic")
        return None
    try:
        version = read_wheel_version(wheel)
        return install_wheel(libs_dir, wheel, expected_version=version)
    except (UpdateError, OSError, zipfile.BadZipFile) as exc:
        logger.error("安装种子 wheel 失败: %s", exc)
        return None


def state_path(libs_dir: str) -> str:
    return os.path.join(libs_dir, STATE_FILE)


def load_state(libs_dir: str) -> dict:
    path = state_path(libs_dir)
    try:
        with open(path, "r", encoding="utf-8") as f:
            state = json.load(f)
        if not isinstance(state, dict):
            raise ValueError("state 不是对象")
    except (OSError, ValueError):
        state = {}
    return {
        "current": _clean_dir_name(state.get("current")),
        "previous": _clean_dir_name(state.get("previous")),
        "history": [d for d in state.get("history", []) if _clean_dir_name(d)] if isinstance(state.get("history"), list) else [],
    }


def _clean_dir_name(name) -> str | None:
    if isinstance(name, str) and _DIR_RE.match(name):
        return name
    return None


def save_state(libs_dir: str, state: dict) -> None:
    os.makedirs(libs_dir, exist_ok=True)
    path = state_path(libs_dir)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def installed_version_dirs(libs_dir: str) -> list[str]:
    if not os.path.isdir(libs_dir):
        return []
    dirs = []
    for name in os.listdir(libs_dir):
        full = os.path.join(libs_dir, name)
        if os.path.isdir(full) and _DIR_RE.match(name) and is_valid_version_dir(full):
            dirs.append(name)
    def sort_key(name: str):
        try:
            return parse_version(name[len("jmcomic-"):]).parts
        except ValueError:
            return (0,)

    dirs.sort(key=sort_key, reverse=True)
    return dirs


def candidate_dirs(libs_dir: str) -> list[str]:
    """按优先级返回可尝试的库目录（仅目录名）。"""
    state = load_state(libs_dir)
    ordered: list[str] = []
    for name in (state.get("current"), state.get("previous")):
        if name and name not in ordered:
            ordered.append(name)
    for name in installed_version_dirs(libs_dir):
        if name not in ordered:
            ordered.append(name)
    return [name for name in ordered if os.path.isdir(os.path.join(libs_dir, name))]


def activate(libs_dir: str, dir_name: str) -> dict:
    if not _DIR_RE.match(dir_name):
        raise UpdateError(f"非法库目录名: {dir_name}")
    state = load_state(libs_dir)
    old_current = state.get("current")
    if old_current != dir_name:
        state["previous"] = old_current
    state["current"] = dir_name
    history = [h for h in state.get("history", []) if h != dir_name]
    history.insert(0, dir_name)
    state["history"] = history[:MAX_KEEP_VERSIONS]
    save_state(libs_dir, state)
    logger.info("jmcomic 当前版本切换为 %s（上一版 %s）", dir_name, state.get("previous"))
    return state


def rollback(libs_dir: str) -> str | None:
    state = load_state(libs_dir)
    previous = state.get("previous")
    if not previous or not os.path.isdir(os.path.join(libs_dir, previous)):
        return None
    state["previous"] = None
    state["current"] = previous
    save_state(libs_dir, state)
    logger.warning("已回滚 jmcomic 到 %s", previous)
    return previous


def cleanup(libs_dir: str, keep: int = MAX_KEEP_VERSIONS) -> None:
    state = load_state(libs_dir)
    protected = {state.get("current"), state.get("previous")}
    installed = installed_version_dirs(libs_dir)
    for name in installed[keep:]:
        if name in protected:
            continue
        shutil.rmtree(os.path.join(libs_dir, name), ignore_errors=True)
        logger.info("清理旧版本库目录: %s", name)

    # 清理中断留下的临时目录
    try:
        for name in os.listdir(libs_dir):
            full = os.path.join(libs_dir, name)
            if os.path.isdir(full) and (
                name.startswith(".staging-")
                or name.startswith(".download-")
                or ".broken-" in name
            ):
                shutil.rmtree(full, ignore_errors=True)
                logger.info("清理临时目录: %s", name)
    except OSError:
        pass


def update_to(
    config: dict,
    libs_dir: str,
    info: UpdateInfo,
    progress=None,
) -> str:
    """下载并安装指定版本，成功后切换为当前版本。"""
    os.makedirs(libs_dir, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".download-", suffix=".whl", dir=libs_dir)
    os.close(fd)
    try:
        download_wheel(info.entry, tmp_path, progress=progress)
        version_dir = install_wheel(libs_dir, tmp_path, expected_version=info.version)
        activate(libs_dir, os.path.basename(version_dir))
        cleanup(libs_dir)
        return version_dir
    finally:
        try:
            os.remove(tmp_path)
        except OSError:
            pass
