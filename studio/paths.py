"""Unified path resolution for source, portable, and installed (.exe) modes."""

from __future__ import annotations

import os
import sys
from pathlib import Path


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def get_bundle_root() -> Path:
    """Read-only application resources root (static UI, workflows, default presets)."""
    if is_frozen():
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            return Path(meipass).resolve()
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def get_exec_dir() -> Path:
    """Directory containing the running executable or repo root."""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def get_data_root() -> Path:
    """Writable user data root (config.json, presets, caches, logs)."""
    env_dir = (os.environ.get("COMFY_STUDIO_DATA_DIR") or "").strip()
    if env_dir:
        root = Path(env_dir).expanduser().resolve()
    elif is_frozen():
        exec_dir = get_exec_dir()
        if (exec_dir / "portable.flag").is_file():
            root = exec_dir / "data"
        else:
            appdata = os.environ.get("APPDATA")
            if appdata:
                root = Path(appdata) / "ComfyUI Batch Studio"
            else:
                root = Path.home() / ".comfyui_batch_studio"
    else:
        root = get_bundle_root() / "_userdata"

    for sub in ("", "presets", "presets/block_packs", "_uploads", "_tmp", "_thumb_cache", "logs"):
        (root / sub if sub else root).mkdir(parents=True, exist_ok=True)
    return root


def get_default_output_dir() -> Path:
    """Default image output directory under user Pictures folder."""
    return (Path.home() / "Pictures" / "ComfyUI-Batch-Studio").resolve()


def get_ui_root() -> Path:
    return get_bundle_root() / "ui"


def get_workflows_root() -> Path:
    return get_bundle_root() / "workflows"


def get_default_presets_path() -> Path:
    return get_bundle_root() / "studio" / "default_presets.json"


def get_default_blocks_path() -> Path:
    return get_bundle_root() / "studio" / "default_blocks.json"
