# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for a single-file Quarry.exe.

    pyinstaller --noconfirm --clean packaging/quarry.spec

Produces `dist/Quarry.exe`: one file, no console, no Python on the target machine, no pip. Quarry
keeps its `.env` and its window state beside the exe when frozen, which is why `config_dir()` in
`quarry/engine.py` looks at `sys.executable`.
"""
import os
import sys

from PyInstaller.utils.hooks import collect_all

WINDOWS = sys.platform.startswith("win")
# A spec is evaluated with its own folder as the working directory, so every path here is
# built from the repository root rather than assumed.
SPEC_DIR = os.path.abspath(globals().get("SPECPATH", "."))   # the folder this spec is in
ROOT = os.path.abspath(os.path.join(SPEC_DIR, ".."))

# numpy is a dependency of the MetaTrader5 extension, which calls into the numpy C API at import
# time. PyInstaller's dependency scan does not read a compiled .pyd, so a plain "hiddenimports"
# entry misses numpy's compiled core and its shared libraries, and the terminal fails to import
# with "numpy._core.multiarray failed to import". collect_all takes the data, the binaries and
# every submodule, which is what a binary extension needs.
numpy_datas, numpy_binaries, numpy_hidden = collect_all("numpy")

a = Analysis(
    [os.path.join(SPEC_DIR, "entry_gui.py")],
    pathex=[ROOT],
    binaries=numpy_binaries,
    datas=[(os.path.join(ROOT, "quarry", "assets"), "quarry/assets")] + numpy_datas,
    hiddenimports=numpy_hidden + [
        "numpy",
        "numpy._core",
        "numpy._core.multiarray",
        "numpy.core.multiarray",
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
