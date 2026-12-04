"""生成一个本地 PEP 503 假索引，用于测试更新器（不参与运行时）。

用法：
  python tests/make_fake_index.py --dir <输出目录> --version 9.9.9 [--broken]
然后：
  python -m http.server 8123 --directory <输出目录>
"""

from __future__ import annotations

import argparse
import hashlib
import os
import zipfile


def build(out_dir: str, version: str, broken: bool = False) -> str:
    simple_dir = os.path.join(out_dir, "simple", "jmcomic")
    files_dir = os.path.join(out_dir, "files")
    os.makedirs(simple_dir, exist_ok=True)
    os.makedirs(files_dir, exist_ok=True)

    filename = f"jmcomic-{version}-py3-none-any.whl"
    wheel_path = os.path.join(files_dir, filename)
    init_code = f"__version__ = '{version}'\n"
    if broken:
        init_code += "raise RuntimeError('broken update for rollback test')\n"
    with zipfile.ZipFile(wheel_path, "w") as archive:
        archive.writestr("jmcomic/__init__.py", init_code)

    with open(wheel_path, "rb") as f:
        digest = hashlib.sha256(f.read()).hexdigest()

    index_html = (
        "<!DOCTYPE html><html><body>\n"
        f'<a href="../../files/{filename}#sha256={digest}" '
        'data-requires-python="&gt;=3.9">' + filename + "</a>\n"
        "</body></html>\n"
    )
    with open(os.path.join(simple_dir, "index.html"), "w", encoding="utf-8") as f:
        f.write(index_html)
    return wheel_path


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dir", required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--broken", action="store_true")
    args = parser.parse_args()
    print(build(args.dir, args.version, args.broken))


if __name__ == "__main__":
    main()
