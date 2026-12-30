# -*- mode: python ; coding: utf-8 -*-

import importlib.metadata
import sys
from pathlib import Path

_datas = [
    ("LICENSE", "."),
    ("packaging/THIRD_PARTY_NOTICES.txt", "."),
]

_python_license = Path(sys.base_prefix) / "LICENSE.txt"
if _python_license.is_file():
    _datas.append((str(_python_license), "licenses/python"))

try:
    _pyi_dist = importlib.metadata.distribution("pyinstaller")
    for _rel in _pyi_dist.files or ():
        if _rel.name.upper() in ("COPYING.TXT", "COPYING", "LICENSE", "LICENSE.TXT"):
            _candidate = Path(_pyi_dist.locate_file(_rel))
            if _candidate.is_file():
                _datas.append((str(_candidate), "licenses/pyinstaller"))
                break
except importlib.metadata.PackageNotFoundError:
    pass

a = Analysis(
    ["src/main.py"],
    pathex=["src"],
    binaries=[],
    datas=_datas,
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        # Dev-only pywin32 (pulled by pywinauto in local .venv) is leaked via
        # logging.handlers.NTEventLogHandler even though src/ uses RotatingFileHandler only.
        "pywin32_system32",
        "pywintypes",
        "win32api",
        "win32con",
        "win32evtlog",
        "win32evtlogutil",
        "winerror",
    ],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="FileOrganizer",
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
    icon="assets/icon.ico",
    version="packaging/version_info.txt",
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="FileOrganizer",
)
