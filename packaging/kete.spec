# -*- mode: python ; coding: utf-8 -*-
from __future__ import annotations

import os
import sys
from pathlib import Path
from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_submodules

ROOT = Path(SPECPATH).resolve().parent
IS_MAC = sys.platform == "darwin"
IS_WIN = sys.platform == "win32"

datas = [
    (str(ROOT / "app" / "static"), "app/static"),
    (str(ROOT / "fixtures"), "fixtures"),
]
binaries = []
hiddenimports = [
    "uvicorn.logging",
    "uvicorn.loops",
    "uvicorn.loops.auto",
    "uvicorn.protocols",
    "uvicorn.protocols.http",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.websockets",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.lifespan",
    "uvicorn.lifespan.on",
    "sqlalchemy.sql.default_comparator",
    "apscheduler.triggers.interval",
    "apscheduler.triggers.date",
    "apscheduler.triggers.cron",
]
if IS_MAC:
    hiddenimports.append("rumps")
if IS_WIN:
    hiddenimports += ["pystray", "pystray._win32", "PIL.Image", "PIL.ImageDraw"]

collect_pkgs = [
    "litellm",
    "scrapling",
    "browserforge",
    "apify_fingerprint_datapoints",
    "tldextract",
    "curl_cffi",
    "certifi",
    "tiktoken_ext",
]
if not IS_MAC:
    collect_pkgs.append("tableauhyperapi")
else:
    hiddenimports += collect_submodules("tableauhyperapi")

for pkg in collect_pkgs:
    try:
        pkg_datas, pkg_bins, pkg_hidden = collect_all(pkg)
        datas += pkg_datas
        binaries += pkg_bins
        hiddenimports += pkg_hidden
    except Exception:
        pass

for extra_data_pkg in ("tiktoken",):
    try:
        datas += collect_data_files(extra_data_pkg)
    except Exception:
        pass

for sub_pkg in ("app",):
    hiddenimports += collect_submodules(sub_pkg)

icon_path = ROOT / "packaging" / ("Kete.icns" if IS_MAC else "Kete.ico")

a = Analysis(
    [str(ROOT / "desktop_launcher.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["pytest", "tkinter", "matplotlib", "numpy", "scipy", "pandas"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Kete",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    icon=str(icon_path) if icon_path.exists() else None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="Kete",
)

if IS_MAC:
    app = BUNDLE(
        coll,
        name="Kete.app",
        icon=str(icon_path) if icon_path.exists() else None,
        bundle_identifier="nz.kete.app",
        info_plist={
            "CFBundleName": "Kete",
            "CFBundleDisplayName": "Kete",
            "CFBundleShortVersionString": os.environ.get("KETE_VERSION", "1.0.0"),
            "CFBundleVersion": os.environ.get("KETE_VERSION", "1.0.0"),
            "NSHighResolutionCapable": True,
            "LSMinimumSystemVersion": "12.0",
        },
    )
