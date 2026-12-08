#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Desktop executable entry point (single-instance mutex + embedded HTTP/SSE + Windows Tray)."""

from __future__ import annotations

import argparse
import ctypes
import os
import sys
import threading
import time
import webbrowser
from pathlib import Path

_THIS_FILE = Path(__file__).resolve()
_REPO_ROOT = _THIS_FILE.parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from studio import APP_NAME, __version__
from studio.config import ConfigManager
from studio.paths import get_data_root, is_frozen
from ui.server import create_app_server, get_network_urls


MUTEX_NAME = "Local\\ComfyUIBatchStudio_SingleInstance_v1"
ERROR_ALREADY_EXISTS = 183


def _setup_logging(data_root: Path) -> None:
    """Redirect stdout/stderr to rotating DATA_ROOT/logs/server.log in frozen windowed mode."""
    if not is_frozen() and sys.stdout is not None and sys.stderr is not None:
        return
    log_dir = data_root / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / "server.log"
    prev_path = log_dir / "server.prev.log"
    try:
        if log_path.is_file():
            if prev_path.is_file():
                prev_path.unlink(missing_ok=True)
            log_path.replace(prev_path)
    except OSError:
        pass
    fh = open(log_path, "a", encoding="utf-8", buffering=1)
    sys.stdout = fh
    sys.stderr = fh


def _acquire_single_instance_mutex(name: str) -> tuple[Any, bool]:
    if sys.platform != "win32":
        return None, True
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.CreateMutexW(None, False, name)
    already = kernel32.GetLastError() == ERROR_ALREADY_EXISTS
    return handle, (not already)


def main() -> int:
    parser = argparse.ArgumentParser(description=f"{APP_NAME} v{__version__}")
    parser.add_argument("--host", default="0.0.0.0", help="Bind host (default 0.0.0.0)")
    parser.add_argument("--port", type=int, default=None, help="Bind port (default from config.json)")
    parser.add_argument("--no-browser", action="store_true", help="Do not open browser automatically")
    parser.add_argument("--no-tray", action="store_true", help="Run headless without system tray icon")
    parser.add_argument("--allow-multi", action="store_true", help="Allow multiple instances (for testing)")
    args = parser.parse_args()

    data_root = get_data_root()
    _setup_logging(data_root)

    mutex_handle = None
    if not args.allow_multi:
        mutex_handle, acquired = _acquire_single_instance_mutex(MUTEX_NAME)
        if not acquired:
            cfg = ConfigManager(data_root / "config.json").get()
            target_port = args.port or int(cfg.get("port", 8192))
            if not args.no_browser:
                webbrowser.open(f"http://127.0.0.1:{target_port}/")
            print(f"[INFO] {APP_NAME} 已在后台运行，已唤起浏览器: http://127.0.0.1:{target_port}/", flush=True)
            return 0

    httpd, bound_port, ctx = create_app_server(
        host=args.host,
        port=args.port,
        strict_port=False,
        data_root=data_root,
    )
    cfg = ctx["config"].get()
    urls = get_network_urls(bound_port, cfg.get("allow_ip_prefixes") or [])
    print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {APP_NAME} v{__version__} started on port {bound_port}", flush=True)
    for u in urls:
        print(f"  {u['label']} : {u['url']}", flush=True)

    server_thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    server_thread.start()

    if not args.no_browser and cfg.get("auto_open_browser", True):
        threading.Timer(0.6, lambda: webbrowser.open(f"http://127.0.0.1:{bound_port}/")).start()

    def _shutdown() -> None:
        try:
            ctx["runner"].stop()
        except Exception:
            pass
        try:
            httpd.shutdown()
            httpd.server_close()
        except Exception:
            pass
        if mutex_handle and sys.platform == "win32":
            try:
                ctypes.windll.kernel32.CloseHandle(mutex_handle)
            except Exception:
                pass

    try:
        if args.no_tray:
            while server_thread.is_alive():
                server_thread.join(timeout=0.5)
        else:
            from studio.tray import run_tray
            run_tray(port=bound_port, ctx=ctx, on_quit=_shutdown)
    except KeyboardInterrupt:
        pass
    finally:
        _shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
