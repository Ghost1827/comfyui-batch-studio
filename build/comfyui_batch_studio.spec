# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path

ROOT = Path(SPECPATH).resolve().parent

datas = [
    (str(ROOT / "ui" / "index.html"), "ui"),
    (str(ROOT / "ui" / "gallery.html"), "ui"),
    (str(ROOT / "ui" / "static"), "ui/static"),
    (str(ROOT / "workflows"), "workflows"),
    (str(ROOT / "studio" / "default_presets.json"), "studio"),
    (str(ROOT / "studio" / "default_blocks.json"), "studio"),
    (str(ROOT / "LICENSE"), "."),
]

hiddenimports = [
    "pystray._win32",
    "PIL._webp",
]

excludes = [
    "tkinter",
    "_tkinter",
    "matplotlib",
    "numpy",
    "scipy",
    "pandas",
    "pytest",
    "unittest",
]

a = Analysis(
    [str(ROOT / "studio" / "app_entry.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=1,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="ComfyUI-Batch-Studio",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    icon=str(ROOT / "build" / "app.ico"),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="ComfyUI-Batch-Studio",
)
