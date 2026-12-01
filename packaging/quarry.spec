# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for a single-file Quarry.exe.

    pyinstaller --noconfirm --clean packaging/quarry.spec

Produces `dist/Quarry.exe`: one file, no console, no Python on the target machine, no pip. Quarry
keeps its `.env` and its window state beside the exe when frozen, which is why `config_dir()` in
`quarry/engine.py` looks at `sys.executable`.
"""
import os
import sys

WINDOWS = sys.platform.startswith("win")
# A spec is evaluated with its own folder as the working directory, so every path here is
# built from the repository root rather than assumed.
SPEC_DIR = os.path.abspath(globals().get("SPECPATH", "."))   # the folder this spec is in
ROOT = os.path.abspath(os.path.join(SPEC_DIR, ".."))

a = Analysis(
    [os.path.join(SPEC_DIR, "entry_gui.py")],
    pathex=[ROOT],
    binaries=[],
    datas=[(os.path.join(ROOT, "quarry", "assets"), "quarry/assets")],
    hiddenimports=[
        "quarry",
        "quarry.engine",
        "quarry.cli",
        "quarry.gui",
        "tkinter",
        "tkinter.ttk",
        "tkinter.filedialog",
        "tkinter.messagebox",
        "tkinter.scrolledtext",
        "MetaTrader5",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    # numpy stays: the MetaTrader5 extension builds numpy arrays. These are development only.
    excludes=["pandas", "matplotlib", "scipy", "PIL", "pytest"],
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
    name="Quarry",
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
    icon=os.path.join(ROOT, "images", "app.ico") if WINDOWS else None,
    version=os.path.join(SPEC_DIR, "version_info.txt") if WINDOWS else None,
)
