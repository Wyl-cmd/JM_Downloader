"""构建前下载 jmcomic 种子 wheel 到 vendor/。

用法：
  python scripts/fetch_vendor.py                # 下载最新稳定版
  python scripts/fetch_vendor.py --version 2.7.13
  python scripts/fetch_vendor.py --index https://pypi.org/simple/jmcomic/
"""

from __future__ import annotations

import argparse
import os
import sys

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)

from app import updater  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="下载 jmcomic wheel 作为打包种子")
    parser.add_argument("--version", default="latest", help="指定版本，默认 latest")
    parser.add_argument(
        "--index",
        default="https://mirrors.aliyun.com/pypi/simple/jmcomic/",
        help="PEP 503 simple index 地址",
    )
    parser.add_argument("--out", default=os.path.join(PROJECT_ROOT, "vendor"))
    args = parser.parse_args()

    entries = updater.fetch_index(args.index)
    if not entries:
        print(f"索引中没有可用 wheel: {args.index}")
        return 1

    if args.version == "latest":
        entry = updater.pick_latest(entries)
    else:
        matches = [e for e in entries if e.version == args.version]
        entry = matches[0] if matches else None
    if entry is None:
        print(f"找不到指定版本: {args.version}")
        return 1

    os.makedirs(args.out, exist_ok=True)
    # 只保留一个种子，避免打包时混入多个版本
    for name in os.listdir(args.out):
        if name.lower().startswith("jmcomic-") and name.lower().endswith(".whl"):
            os.remove(os.path.join(args.out, name))

    dest = os.path.join(args.out, entry.filename)
    print(f"下载 {entry.version}: {entry.url}")
    updater.download_wheel(entry, dest, timeout=120)
    print(f"已保存: {dest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
