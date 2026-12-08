"""Windows System Tray controller + HKCU autostart management."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import webbrowser
from pathlib import Path
from typing import Any, Callable

from PIL import Image
import pystray

from . import APP_NAME, __version__
from .paths import get_bundle_root, is_frozen


RUN_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_REG_NAME = "ComfyUIBatchStudio"


def get_autostart_enabled() -> bool:
    if sys.platform != "win32":
        return False
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_REG_PATH, 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, RUN_REG_NAME)
            return bool(val)
    except OSError:
        return False


def set_autostart_enabled(enabled: bool) -> bool:
    if sys.platform != "win32":
        return False
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_REG_PATH, 0, winreg.KEY_SET_VALUE) as key:
        if enabled:
            if is_frozen():
                cmd = f'"{sys.executable}" --no-browser'
            else:
                entry = get_bundle_root() / "studio" / "app_entry.py"
                cmd = f'"{sys.executable}" "{entry}" --no-browser'
            winreg.SetValueEx(key, RUN_REG_NAME, 0, winreg.REG_SZ, cmd)
        else:
            try:
                winreg.DeleteValue(key, RUN_REG_NAME)
            except FileNotFoundError:
                pass
    return enabled


def _open_folder(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        os.startfile(str(path))
    else:
        subprocess.Popen(["xdg-open", str(path)])


def _load_tray_image() -> Image.Image:
    candidates = [
        get_bundle_root() / "ui" / "static" / "icon-192.png",
        get_bundle_root() / "ui" / "static" / "icon-512.png",
    ]
    for p in candidates:
        if p.is_file():
            with Image.open(p) as im:
                return im.convert("RGBA").resize((64, 64), Image.Resampling.LANCZOS)
    return Image.new("RGBA", (64, 64), (229, 149, 58, 255))


def run_tray(
    port: int,
    ctx: dict[str, Any],
    on_quit: Callable[[], None],
) -> None:
    """Run blocking system tray event loop until user selects Quit."""
    console_url = f"http://127.0.0.1:{port}/"
    gallery_url = f"http://127.0.0.1:{port}/gallery"
    config = ctx["config"]
    preset_store = ctx["preset_store"]
    data_root: Path = ctx["data_root"]

    def _open_console(_icon: Any, _item: Any) -> None:
        webbrowser.open(console_url)

    def _open_gallery(_icon: Any, _item: Any) -> None:
        webbrowser.open(gallery_url)

    def _open_out(_icon: Any, _item: Any) -> None:
        _open_folder(config.output_path())

    def _open_data(_icon: Any, _item: Any) -> None:
        _open_folder(preset_store.path.parent)

    def _toggle_autostart(icon: Any, _item: Any) -> None:
        try:
            set_autostart_enabled(not get_autostart_enabled())
            icon.update_menu()
        except Exception:
            pass

    def _quit(icon: Any, _item: Any) -> None:
        icon.stop()
        threading.Thread(target=on_quit, daemon=True).start()

    menu = pystray.Menu(
        pystray.MenuItem(f"打开出图控制台 (:{port})", _open_console, default=True),
        pystray.MenuItem("打开远程图库 (/gallery)", _open_gallery),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("打开出图目录", _open_out),
        pystray.MenuItem("打开预设目录", _open_data),
        pystray.MenuItem("打开数据与日志目录", lambda _i, _m: _open_folder(data_root)),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem(
            "开机自动启动（托盘常驻）",
            _toggle_autostart,
            checked=lambda _item: get_autostart_enabled(),
        ),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem(f"退出 {APP_NAME}", _quit),
    )

    icon = pystray.Icon(
        name="comfyui_batch_studio",
        icon=_load_tray_image(),
        title=f"{APP_NAME} v{__version__} (:{port})",
        menu=menu,
    )
    icon.run()
