"""Hot-reloading JSON preset store (characters, themes, scenes, bodies)."""

from __future__ import annotations

import json
import os
import re
import shutil
import threading
import time
from pathlib import Path
from typing import Any

from .config import ConfigManager
from .paths import get_data_root, get_default_presets_path


KEY_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,47}$")


class PresetStore:
    """Manages DATA_ROOT/presets/presets.json with automatic mtime hot-reload."""

    def __init__(self, config: ConfigManager, path: Path | None = None) -> None:
        self.config = config
        self.path = path or (get_data_root() / "presets" / "presets.json")
        self._lock = threading.Lock()
        self._raw: dict[str, Any] | None = None
        self._meta_cache: dict[str, Any] | None = None
        self._sig: tuple[int, int] | None = None
        self._ensure_initialized()

    def _ensure_initialized(self) -> None:
        if not self.path.is_file():
            self.path.parent.mkdir(parents=True, exist_ok=True)
            src = get_default_presets_path()
            if src.is_file():
                shutil.copy2(src, self.path)
            else:
                self.path.write_text(
                    json.dumps(
                        {
                            "quality_prefix": "masterpiece, best quality, highres",
                            "base_negative": "lowres, worst quality, bad anatomy, bad hands, watermark",
                            "bodies": {"standard": {"cn": "标准", "desc": "Standard", "pos": "1girl, solo", "neg": ""}},
                            "scenes": {"studio": {"cn": "摄影棚", "tags": "studio background, soft lighting"}},
                            "chars": {"base_model": {"cn": "纯底模", "lora": "", "str": 0.0, "trig": "", "look": "", "body": "standard"}},
                            "themes": {"portrait": {"cn": "肖像", "desc": "Portrait", "sfw": True, "poses": ["upper body"], "faces": ["smile"], "scenes": ["studio"], "pos": "", "neg": ""}},
                        },
                        ensure_ascii=False,
                        indent=2,
                    ),
                    encoding="utf-8",
                )

    def _file_sig(self) -> tuple[int, int]:
        try:
            st = self.path.stat()
            return (st.st_mtime_ns, st.st_size)
        except OSError:
            return (0, 0)

    def _load_raw_unlocked(self, force: bool = False) -> dict[str, Any]:
        sig = self._file_sig()
        if self._raw is not None and not force and sig == self._sig:
            return self._raw
        self._ensure_initialized()
        raw = json.loads(self.path.read_text(encoding="utf-8-sig"))
        if not isinstance(raw, dict):
            raise ValueError("presets.json 顶层必须为 JSON 对象")
        raw.setdefault("quality_prefix", "masterpiece, best quality, highres")
        raw.setdefault("base_negative", "lowres, worst quality, bad anatomy, bad hands, watermark")
        raw.setdefault("bodies", {})
        raw.setdefault("scenes", {})
        raw.setdefault("chars", {})
        raw.setdefault("themes", {})
        self._raw = raw
        self._sig = self._file_sig()
        self._meta_cache = None
        return raw

    def _write_raw_unlocked(self, raw: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)
        self._raw = raw
        self._sig = self._file_sig()
        self._meta_cache = None

    def get_raw(self, refresh: bool = False) -> dict[str, Any]:
        with self._lock:
            return json.loads(json.dumps(self._load_raw_unlocked(force=refresh)))

    def get(self, refresh: bool = False) -> dict[str, Any]:
        """Return /api/meta payload compatible with the Web Console frontend."""
        with self._lock:
            sig = self._file_sig()
            if self._meta_cache is not None and not refresh and sig == self._sig:
                return self._meta_cache

            raw = self._load_raw_unlocked(force=refresh)
            cfg = self.config.get()

            chars_list = []
            for key in sorted(raw["chars"].keys()):
                c = raw["chars"][key] or {}
                chars_list.append(
                    {
                        "key": key,
                        "cn": str(c.get("cn") or key),
                        "body": str(c.get("body") or "standard"),
                        "lora": str(c.get("lora") or ""),
                        "str": float(c.get("str") or 0.0),
                        "trig": str(c.get("trig") or ""),
                        "look": str(c.get("look") or ""),
                        "outfit": str(c.get("outfit") or ""),
                        "ban_action": list(c.get("ban_action") or []),
                        "is_auto": key.startswith("hf_"),
                    }
                )

            themes_list = []
            for key in sorted(raw["themes"].keys()):
                t = raw["themes"][key] or {}
                desc = str(t.get("desc") or "")
                cn = str(t.get("cn") or (desc.split("。")[0] if desc else key))
                themes_list.append(
                    {
                        "key": key,
                        "cn": cn,
                        "desc": desc,
                        "sfw": bool(t.get("sfw", True)),
                        "custom": bool(t.get("custom", False)),
                        "no_roulette": bool(t.get("no_roulette", False)),
                        "for_body": list(t.get("for_body") or []),
                        "force_body": str(t.get("force_body") or ""),
                        "has_action_lora": bool(t.get("action_lora")),
                        "extra_lora": str(t.get("extra_lora") or ""),
                    }
                )

            bodies_list = []
            for key, b in raw["bodies"].items():
                b = b or {}
                bodies_list.append(
                    {
                        "key": key,
                        "cn": str(b.get("cn") or key),
                        "desc": str(b.get("desc") or ""),
                        "pos": str(b.get("pos") or ""),
                    }
                )

            scenes_list = []
            for key in sorted(raw["scenes"].keys()):
                s = raw["scenes"][key]
                if isinstance(s, str):
                    scenes_list.append({"key": key, "cn": key, "tags": s})
                else:
                    s = s or {}
                    scenes_list.append(
                        {
                            "key": key,
                            "cn": str(s.get("cn") or key),
                            "tags": str(s.get("tags") or ""),
                        }
                    )

            first_char = chars_list[0]["key"] if chars_list else ""
            meta = {
                "updated_at": int(time.time() * 1000),
                "chars": chars_list,
                "themes": themes_list,
                "bodies": bodies_list,
                "scenes": scenes_list,
                "defaults": {
                    "cfg": float(cfg.get("default_cfg", 5.0)),
                    "hires_denoise": float(cfg.get("default_hires_denoise", 0.45)),
                    "cn_strength": 0.7,
                    "cn_end": 1.0,
                    "cn_type": "hed/pidi/scribble/ted",
                    "test_char": first_char,
                },
            }
            self._meta_cache = meta
            return meta

    def upsert_character(self, payload: dict[str, Any]) -> dict[str, Any]:
        key = str(payload.get("key") or "").strip()
        if not KEY_RE.match(key):
            raise ValueError("角色键名须为字母/数字开头，仅含字母、数字、下划线或短横线（最多 48 字符）")

        lora = str(payload.get("lora") or "").strip()
        strength = float(payload.get("str", 0.85 if lora else 0.0))
        if not (0.0 <= strength <= 2.0):
            raise ValueError("LoRA 权重必须在 0.0 ~ 2.0 之间")

        with self._lock:
            raw = self._load_raw_unlocked(force=True)
            body = str(payload.get("body") or "standard").strip()
            if body not in raw["bodies"]:
                body = next(iter(raw["bodies"].keys()), "standard")
            raw["chars"][key] = {
                "cn": str(payload.get("cn") or key).strip(),
                "lora": lora,
                "str": strength if lora else 0.0,
                "trig": str(payload.get("trig") or "").strip(),
                "look": str(payload.get("look") or "").strip(),
                "outfit": str(payload.get("outfit") or "").strip(),
                "body": body,
            }
            self._write_raw_unlocked(raw)
        return self.get(refresh=True)

    def delete_character(self, key: str) -> dict[str, Any]:
        k = (key or "").strip()
        if not k:
            raise ValueError("角色键名不能为空")
        with self._lock:
            raw = self._load_raw_unlocked(force=True)
            if k not in raw["chars"]:
                raise ValueError(f"角色不存在: {k}")
            if len(raw["chars"]) <= 1:
                raise ValueError("至少需要保留 1 个角色预设")
            del raw["chars"][k]
            self._write_raw_unlocked(raw)
        return self.get(refresh=True)

    def upsert_theme(self, payload: dict[str, Any]) -> dict[str, Any]:
        key = str(payload.get("key") or "").strip()
        if not KEY_RE.match(key):
            raise ValueError("主题键名须为字母/数字开头，仅含字母、数字、下划线或短横线（最多 48 字符）")

        cn = str(payload.get("cn") or key).strip()
        desc = str(payload.get("desc") or "").strip()
        pos = str(payload.get("pos") or "").strip()
        neg = str(payload.get("neg") or "").strip()
        poses = [str(x).strip() for x in (payload.get("poses") or []) if str(x).strip()]
        faces = [str(x).strip() for x in (payload.get("faces") or []) if str(x).strip()]
        scenes = [str(x).strip() for x in (payload.get("scenes") or []) if str(x).strip()]
        neg_off = [str(x).strip() for x in (payload.get("neg_off") or []) if str(x).strip()]
        replace_outfit = bool(payload.get("replace_outfit", False))
        action_lora = str(payload.get("action_lora") or "").strip()
        action_weight = payload.get("action_str")
        action_str = 0.6 if action_weight in (None, "") else float(action_weight)
        extra_lora = str(payload.get("extra_lora") or "").strip()
        extra_weight = payload.get("extra_str")
        extra_str = 0.6 if extra_weight in (None, "") else float(extra_weight)

        if action_lora and not (-2.0 <= action_str <= 2.0):
            raise ValueError("主题 LoRA 权重必须在 -2.0 ~ 2.0 之间")
        if extra_lora and not (-2.0 <= extra_str <= 2.0):
            raise ValueError("主题附加 LoRA 权重必须在 -2.0 ~ 2.0 之间")

        if not (pos or poses or faces or scenes):
            raise ValueError("主题至少需要包含一组正向词、姿态、表情或场景内容")

        with self._lock:
            raw = self._load_raw_unlocked(force=True)
            entry: dict[str, Any] = {
                "cn": cn,
                "desc": desc or "由提示词积木保存的自定义主题",
                "sfw": bool(payload.get("sfw", True)),
                "custom": True,
                "poses": poses,
                "faces": faces,
                "scenes": scenes,
                "pos": pos,
                "neg": neg,
            }
            if neg_off:
                entry["neg_off"] = neg_off
            if replace_outfit:
                entry["replace_outfit"] = True
            if action_lora and abs(action_str) > 1e-6:
                entry["action_lora"] = action_lora
                entry["action_str"] = round(action_str, 3)
            if extra_lora and abs(extra_str) > 1e-6:
                entry["extra_lora"] = extra_lora
                entry["extra_str"] = round(extra_str, 3)
            raw["themes"][key] = entry
            self._write_raw_unlocked(raw)
        return self.get(refresh=True)

    def delete_theme(self, key: str) -> dict[str, Any]:
        k = (key or "").strip()
        if not k:
            raise ValueError("主题键名不能为空")
        with self._lock:
            raw = self._load_raw_unlocked(force=True)
            if k not in raw["themes"]:
                raise ValueError(f"主题不存在: {k}")
            if len(raw["themes"]) <= 1:
                raise ValueError("至少需要保留 1 个主题预设")
            del raw["themes"][k]
            self._write_raw_unlocked(raw)
        return self.get(refresh=True)
