# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for the cross-platform Trio Translate packages.

The packaged front end is always Tk.  Source checkouts on Linux may still use
GTK through launch.py; GTK/PyGObject is intentionally not bundled here.
"""

import os
import sys

from PyInstaller.utils.hooks import collect_all


datas = [(os.path.join(SPECPATH, "trio.svg"), ".")]
binaries = []
hiddenimports = [
    "actions",
    "build_info",
    "capture",
    "hotkeys",
    "install",
    "instance",
    "optional_packages",
    "platforms",
    "readings",
    "runtime",
    "service",
    "speech",
    "translator",
    "trio_tk",
    "updater",
]

for package in ("pykakasi", "pypinyin", "ipadic", "fugashi", "jaconv"):
    try:
        package_datas, package_binaries, package_hidden = collect_all(package)
    except Exception:
        continue
    datas += package_datas
    binaries += package_binaries
    hiddenimports += package_hidden

# Packaged builds install allowlisted optional features at runtime through
# pip's in-process CLI API.  Collect pip and all vendored modules/data so the
# frozen app does not need a system Python or an external pip command.
try:
    pip_datas, pip_binaries, pip_hidden = collect_all("pip")
except Exception as error:
    raise SystemExit(
        f"TrioTranslate.spec needs pip in the build environment: {error}"
    ) from error
datas += pip_datas
binaries += pip_binaries
hiddenimports += pip_hidden


a = Analysis(
    [os.path.join(SPECPATH, "launch.py")],
    pathex=[SPECPATH],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["gi", "PyGObject"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="TrioTranslate",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="TrioTranslate",
)

if sys.platform == "darwin":
    app = BUNDLE(
        coll,
        name="Trio Translate.app",
        icon=None,
        bundle_identifier="local.trio.Translate",
        info_plist={
            "CFBundleName": "Trio Translate",
            "CFBundleDisplayName": "Trio Translate",
            "NSHighResolutionCapable": True,
        },
    )
