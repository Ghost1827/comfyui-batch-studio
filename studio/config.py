"""Thread-safe persistent application configuration (config.json)."""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any

from .paths import get_data_root, get_default_output_dir


DEFAULT_ALLOW_PREFIXES = ["192.168.", "10.", "172.16.", "100."]


def build_default_config() -> dict[str, Any]:
    env_prefixes = os.environ.get("UI_ALLOW_PREFIXES", "").strip()
    prefixes = (
        [p.strip() for p in env_prefixes.split(",") if p.strip()]
        if env_prefixes
        else list(DEFAULT_ALLOW_PREFIXES)
    )
    out_env = os.environ.get("COMFY_STUDIO_OUTPUT_DIR", "").strip()
    arch_env = os.environ.get("COMFY_STUDIO_ARCHIVE", "").strip()
    return {
        "setup_completed": False,
        "comfy_url": os.environ.get("COMFY_STUDIO_COMFY_URL", "http://127.0.0.1:8188").strip().rstrip("/"),
        "comfy_start_cmd": os.environ.get("COMFY_STUDIO_START_CMD", "").strip(),
        "default_checkpoint": "",
        "default_vae": "embedded",
        "output_dir": out_env or str(get_default_output_dir()),
        "archive_dir": arch_env,
        "port": 8192,
        "allow_ip_prefixes": prefixes,
        "default_cfg": 5.0,
        "default_steps": 28,
        "default_sampler": "dpmpp_2m",
        "default_scheduler": "karras",
        "default_hires_denoise": 0.45,
        "default_width": 832,
        "default_height": 1216,
        "auto_open_browser": True,
    }


class ConfigManager:
    """Reads, validates, and persists user configuration in DATA_ROOT/config.json."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or (get_data_root() / "config.json")
        self._lock = threading.Lock()
        self._data = self._load_unlocked()

    def _load_unlocked(self) -> dict[str, Any]:
        cfg = build_default_config()
        if self.path.is_file():
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8-sig"))
                if isinstance(raw, dict):
                    cfg.update(self._sanitize(raw, base=cfg))
            except Exception:
                pass
        else:
            self._write_unlocked(cfg)
        return cfg

    def _sanitize(self, patch: dict[str, Any], base: dict[str, Any]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        if "setup_completed" in patch:
            out["setup_completed"] = bool(patch["setup_completed"])

        if "comfy_url" in patch:
            url = str(patch["comfy_url"] or "").strip().rstrip("/")
            if url and not (url.startswith("http://") or url.startswith("https://")):
                raise ValueError("ComfyUI 地址必须以 http:// 或 https:// 开头")
            out["comfy_url"] = url or "http://127.0.0.1:8188"

        if "comfy_start_cmd" in patch:
            out["comfy_start_cmd"] = str(patch["comfy_start_cmd"] or "").strip()

        if "default_checkpoint" in patch:
            out["default_checkpoint"] = str(patch["default_checkpoint"] or "").strip()

        if "default_vae" in patch:
            v = str(patch["default_vae"] or "").strip()
            out["default_vae"] = v or "embedded"

        if "output_dir" in patch:
            od = str(patch["output_dir"] or "").strip()
            out["output_dir"] = str(Path(od).expanduser()) if od else str(get_default_output_dir())

        if "archive_dir" in patch:
            ad = str(patch["archive_dir"] or "").strip()
            out["archive_dir"] = str(Path(ad).expanduser()) if ad else ""

        if "port" in patch:
            p = int(patch["port"])
            if not (1024 <= p <= 65535):
                raise ValueError("服务端口必须在 1024 ~ 65535 之间")
            out["port"] = p

        if "allow_ip_prefixes" in patch:
            raw_p = patch["allow_ip_prefixes"]
            if isinstance(raw_p, str):
                items = [x.strip() for x in raw_p.split(",") if x.strip()]
            elif isinstance(raw_p, list):
                items = [str(x).strip() for x in raw_p if str(x).strip()]
            else:
                raise ValueError("IP 白名单格式无效")
            out["allow_ip_prefixes"] = items

        if "default_cfg" in patch:
            val = float(patch["default_cfg"])
            if not (1.0 <= val <= 15.0):
                raise ValueError("默认 CFG 必须在 1.0 ~ 15.0 之间")
            out["default_cfg"] = val

        if "default_steps" in patch:
            val = int(patch["default_steps"])
            if not (4 <= val <= 100):
                raise ValueError("默认步数必须在 4 ~ 100 之间")
            out["default_steps"] = val

        if "default_sampler" in patch:
            s = str(patch["default_sampler"] or "").strip()
            if s:
                out["default_sampler"] = s

        if "default_scheduler" in patch:
            s = str(patch["default_scheduler"] or "").strip()
            if s:
                out["default_scheduler"] = s

        if "default_hires_denoise" in patch:
            val = float(patch["default_hires_denoise"])
            if not (0.1 <= val <= 0.95):
                raise ValueError("默认 Hires 重绘幅度必须在 0.1 ~ 0.95 之间")
            out["default_hires_denoise"] = val

        if "default_width" in patch:
            w = int(patch["default_width"])
            if not (512 <= w <= 2048):
                raise ValueError("默认宽度必须在 512 ~ 2048 之间")
            out["default_width"] = w

        if "default_height" in patch:
            h = int(patch["default_height"])
            if not (512 <= h <= 2048):
                raise ValueError("默认高度必须在 512 ~ 2048 之间")
            out["default_height"] = h

        if "auto_open_browser" in patch:
            out["auto_open_browser"] = bool(patch["auto_open_browser"])

        return out

    def _write_unlocked(self, cfg: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)

    def get(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._data)

    def update(self, patch: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            clean = self._sanitize(patch, base=self._data)
            self._data.update(clean)
            self._write_unlocked(self._data)
            return dict(self._data)

    def output_path(self) -> Path:
        p = Path(self.get()["output_dir"]).expanduser()
        p.mkdir(parents=True, exist_ok=True)
        return p

    def archive_path(self) -> Path | None:
        ad = (self.get().get("archive_dir") or "").strip()
        if not ad:
            return None
        return Path(ad).expanduser()
