# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置。

要点：
- excludes=['jmcomic']：jmcomic 不打进 PYZ，改由运行时 libs/ 目录加载，
  这样以后只替换 wheel 即可升级，无需重新打包。
- vendor/*.whl 作为种子数据带入，首次运行/离线也能安装。
- jmcomic 的依赖是运行时动态导入的，必须显式加入 hiddenimports。
"""

import os

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

project_root = os.path.abspath(os.path.dirname(SPEC))
vendor_dir = os.path.join(project_root, "vendor")
icon_path = os.path.join(project_root, "b.ico")

datas = []
if os.path.isdir(vendor_dir):
    for name in os.listdir(vendor_dir):
        if name.lower().startswith("jmcomic-") and name.lower().endswith(".whl"):
            datas.append((os.path.join(vendor_dir, name), "vendor"))

if os.path.exists(icon_path):
    datas.append((icon_path, "."))

datas += collect_data_files("customtkinter")
datas += collect_data_files("certifi")

hiddenimports = ["appdirs", "pyparsing", "certifi"]
hiddenimports += collect_submodules("curl_cffi")
hiddenimports += collect_submodules("Crypto")
hiddenimports.append("yaml")

icon = [icon_path] if os.path.exists(icon_path) else []

a = Analysis(
    ["main.py"],
    pathex=[],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["jmcomic"],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="main",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=icon,
)
