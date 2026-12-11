# -*- mode: python ; coding: utf-8 -*-
import sys
from importlib.metadata import PackageNotFoundError, files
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
    (str(ROOT / "THIRD_PARTY_LICENSES.md"), "."),
]

for package, filenames in (
    ("pystray", {"COPYING", "COPYING.LGPL"}),
    ("Pillow", {"LICENSE", "LICENSE.txt"}),
):
    try:
        package_files = files(package) or ()
    except PackageNotFoundError:
        continue
    for entry in package_files:
        if entry.name in filenames and entry.locate().is_file():
            datas.append((str(entry.locate()), f"licenses/{package}"))

python_license = Path(sys.base_prefix) / "LICENSE.txt"
if python_license.is_file():
    datas.append((str(python_license), "licenses/Python"))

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
