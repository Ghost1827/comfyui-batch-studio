#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ComfyUI Batch Studio — Standalone Web Console & Remote Gallery Backend
零第三方依赖（仅 Python 标准库 + 可选 Pillow WebP 缩略图），支持：
- 纯 Python 通用核心出图引擎（0–3 槽 LoRA / Hires Fix / 底模内置 VAE 自适应 / 定时停机）
- 首次配置向导与持久化 config.json（自动探测本机 ComfyUI 底模、VAE、LoRA）
- Localhost + LAN / Private Mesh VPN (EasyTier, Tailscale, ZeroTier, frp) IP 白名单访问
- SSE 实时日志流、进度追踪、本批出图实时推送与 PNG 元数据解析
- 同端口远程图库（/gallery）双向收藏、书签位置标记、省流缩略图与回收站删除
"""

from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
import hashlib
import json
import math
import mimetypes
import os
import queue
import re
import shlex
import socket
import struct
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

# Ensure repo root is on sys.path when executed directly via `python ui/server.py`
_THIS_FILE = Path(__file__).resolve()
_REPO_ROOT = _THIS_FILE.parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from studio import APP_NAME, __version__
from studio.blocks import (
    BlockStore,
    compile_block_prompt,
    evaluate_selection_conflicts,
    resolve_block_lora_slots,
)
from studio.config import ConfigManager
from studio.engine import BatchEngine, query_comfy_models
from studio.paths import get_bundle_root, get_data_root, get_ui_root, is_frozen
from studio.presets import PresetStore

try:
    from PIL import Image as PILImage
except Exception:
    PILImage = None


GALLERY_SKIP_DIRS = {
    "_work",
    "_crop",
    "_snapshots",
    "00_latest",
    "__pycache__",
    ".git",
}

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}
VALID_CN_TYPES = {
    "auto",
    "openpose",
    "depth",
    "hed/pidi/scribble/ted",
    "canny/lineart/anime_lineart/mlsd",
    "normal",
    "segment",
    "tile",
    "repaint",
}


def now_str() -> str:
    return time.strftime("%H:%M:%S")


def sanitize_filename(name: str) -> str:
    base = Path(name).name
    stem = re.sub(r"[^0-9A-Za-z._-]", "_", Path(base).stem).strip("._") or "ref"
    ext = Path(base).suffix.lower()
    if ext not in IMAGE_EXTS:
        ext = ".png"
    return f"{stem[:48]}{ext}"


def is_allowed_client(ip: str, prefixes: list[str] | tuple[str, ...]) -> bool:
    """IP whitelist: allows localhost + configured LAN/private-tunnel prefixes."""
    raw = (ip or "").strip().lower()
    if raw.startswith("::ffff:"):
        raw = raw[7:]
    if raw in ("127.0.0.1", "::1", "localhost"):
        return True
    if "*" in prefixes:
        return True
    return any(raw.startswith(p) for p in prefixes if p)


def _is_same_origin(origin_header: str, host_header: str) -> bool:
    try:
        origin = urllib.parse.urlsplit(origin_header)
        if origin.scheme not in ("http", "https"):
            return False
        host = urllib.parse.urlsplit(f"{origin.scheme}://{host_header}")
        for url in (origin, host):
            if not url.hostname or url.username is not None or url.path or url.query or url.fragment:
                return False
        default_port = 443 if origin.scheme == "https" else 80
        origin_port = origin.port if origin.port is not None else default_port
        host_port = host.port if host.port is not None else default_port
    except ValueError:
        return False
    local_aliases = {"localhost", "127.0.0.1"}
    return origin_port == host_port and (
        origin.hostname == host.hostname or {origin.hostname, host.hostname} == local_aliases
    )


def get_network_urls(port: int, prefixes: list[str]) -> list[dict[str, str]]:
    """Return localhost + detected LAN/private-tunnel IPv4 URLs matching whitelist."""
    urls: list[dict[str, str]] = [
        {"label": "电脑本机 · 出图控制台", "url": f"http://127.0.0.1:{port}/", "kind": "local"},
        {"label": "电脑本机 · 远程图库", "url": f"http://127.0.0.1:{port}/gallery", "kind": "local_gallery"},
    ]
    found_ips: list[str] = []
    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            ip = str(info[4][0]).strip()
            if (
                ip
                and not ip.startswith("127.")
                and not ip.startswith("169.254.")
                and not ip.startswith("198.18.")
                and is_allowed_client(ip, prefixes)
                and ip not in found_ips
            ):
                found_ips.append(ip)
    except Exception:
        pass

    remote_urls: list[dict[str, str]] = []
    for ip in found_ips[:3]:
        remote_urls.append(
            {"label": f"局域网 / 隧道 · 出图控制台 ({ip})", "url": f"http://{ip}:{port}/", "kind": "lan"}
        )
        remote_urls.append(
            {"label": f"局域网 / 隧道 · 远程图库 ({ip})", "url": f"http://{ip}:{port}/gallery", "kind": "lan"}
        )
    return remote_urls + urls


def extract_png_metadata(path: Path) -> dict[str, Any]:
    """Pure-Python PNG tEXt/iTXt/zTXt parser (zero Pillow dependency)."""
    info: dict[str, str] = {}
    try:
        with path.open("rb") as f:
            sig = f.read(8)
            if sig != b"\x89PNG\r\n\x1a\n":
                return {"raw": {}, "parsed": {}}
            while True:
                hdr = f.read(8)
                if len(hdr) < 8:
                    break
                length, ctype = struct.unpack(">I4s", hdr)
                if ctype == b"IEND":
                    break
                if ctype in (b"tEXt", b"iTXt", b"zTXt") and length <= 4 * 1024 * 1024:
                    data = f.read(length)
                    f.read(4)
                    if ctype == b"tEXt":
                        sep = data.find(b"\x00")
                        if sep != -1:
                            k = data[:sep].decode("latin1", errors="replace")
                            v = data[sep + 1 :].decode("utf-8", errors="replace")
                            info[k] = v
                    elif ctype == b"zTXt":
                        sep = data.find(b"\x00")
                        if sep != -1 and sep + 2 <= len(data):
                            k = data[:sep].decode("latin1", errors="replace")
                            try:
                                v = zlib.decompress(data[sep + 2 :]).decode("utf-8", errors="replace")
                                info[k] = v
                            except Exception:
                                pass
                    elif ctype == b"iTXt":
                        sep = data.find(b"\x00")
                        if sep != -1:
                            k = data[:sep].decode("latin1", errors="replace")
                            rest = data[sep + 1 :]
                            if len(rest) >= 2:
                                comp_flag = rest[0]
                                p = rest.find(b"\x00", 2)
                                if p != -1:
                                    p2 = rest.find(b"\x00", p + 1)
                                    if p2 != -1:
                                        payload = rest[p2 + 1 :]
                                        try:
                                            v = (
                                                zlib.decompress(payload).decode("utf-8", errors="replace")
                                                if comp_flag == 1
                                                else payload.decode("utf-8", errors="replace")
                                            )
                                            info[k] = v
                                        except Exception:
                                            pass
                else:
                    f.seek(length + 4, os.SEEK_CUR)
    except Exception as exc:
        return {"error": str(exc), "parsed": {}}

    parsed: dict[str, Any] = {}
    if "prompt" in info:
        try:
            wf = json.loads(info["prompt"])
            if isinstance(wf, dict):
                n6 = wf.get("6", {}).get("inputs", {})
                n7 = wf.get("7", {}).get("inputs", {})
                n3 = wf.get("3", {}).get("inputs", {})
                n31 = wf.get("31", {}).get("inputs", {})
                n5 = wf.get("5", {}).get("inputs", {})
                n28 = wf.get("28", {}).get("inputs", {})
                hires_denoise = None
                try:
                    denoise = float(n31.get("denoise"))
                    if math.isfinite(denoise) and 0.0 <= denoise <= 1.0:
                        hires_denoise = denoise
                except (TypeError, ValueError, OverflowError):
                    pass
                loras = []
                for lid in ("20", "21", "22", "23", "24"):
                    if lid in wf and isinstance(wf[lid], dict):
                        inp = wf[lid].get("inputs", {})
                        if inp.get("lora_name"):
                            loras.append(
                                {
                                    "name": inp.get("lora_name"),
                                    "strength": inp.get("strength_model"),
                                }
                            )
                parsed = {
                    "positive": n6.get("text", ""),
                    "negative": n7.get("text", ""),
                    "seed": n3.get("seed") if n3 else n31.get("seed"),
                    "steps": n3.get("steps") if n3 else n31.get("steps"),
                    "cfg": n3.get("cfg") if n3 else n31.get("cfg"),
                    "sampler": n3.get("sampler_name") if n3 else n31.get("sampler_name"),
                    "scheduler": n3.get("scheduler") if n3 else n31.get("scheduler"),
                    "width": n5.get("width"),
                    "height": n5.get("height"),
                    "hires": bool(n31),
                    "hires_denoise": hires_denoise,
                    "fast_draft": bool(n28 and n28.get("lora_name")),
                    "fast_draft_lora": n28.get("lora_name") if n28 else None,
                    "loras": loras,
                }
        except Exception:
            pass
    return {"parsed": parsed, "has_prompt": "prompt" in info}


class EventHub:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._clients: list[queue.Queue[tuple[str, Any]]] = []

    def subscribe(self) -> queue.Queue[tuple[str, Any]]:
        q: queue.Queue[tuple[str, Any]] = queue.Queue(maxsize=256)
        with self._lock:
            self._clients.append(q)
        return q

    def unsubscribe(self, q: queue.Queue[tuple[str, Any]]) -> None:
        with self._lock:
            if q in self._clients:
                self._clients.remove(q)

    def broadcast(self, event: str, payload: Any) -> None:
        with self._lock:
            dead = []
            for q in self._clients:
                try:
                    q.put_nowait((event, payload))
                except queue.Full:
                    try:
                        q.get_nowait()
                        q.put_nowait((event, payload))
                    except Exception:
                        dead.append(q)
            for q in dead:
                if q in self._clients:
                    self._clients.remove(q)


class ComfyController:
    def __init__(self, config: ConfigManager) -> None:
        self.config = config

    def _base_url(self) -> str:
        return str(self.config.get().get("comfy_url") or "http://127.0.0.1:8188").rstrip("/")

    def _http_json(self, path: str, method: str = "GET", body: dict[str, Any] | None = None, timeout: float = 2.5) -> Any:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(
            f"{self._base_url()}{path}",
            data=data,
            method=method,
            headers={"Content-Type": "application/json"} if data is not None else {},
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return json.loads(raw) if raw.strip() else {}

    def get_status(self) -> dict[str, Any]:
        try:
            stats = self._http_json("/system_stats", timeout=2.0)
            qinfo = {}
            try:
                qinfo = self._http_json("/queue", timeout=1.5)
            except Exception:
                pass
            sys_info = stats.get("system", {})
            devices = stats.get("devices", [])
            gpu = devices[0] if devices else {}
            vram_total = gpu.get("vram_total", 0)
            vram_free = gpu.get("vram_free", 0)
            return {
                "state": "ok",
                "label": "运行中",
                "comfy_url": self._base_url(),
                "version": sys_info.get("comfyui_version", ""),
                "gpu_name": gpu.get("name", ""),
                "vram_total_gb": round(vram_total / (1024**3), 2) if vram_total else None,
                "vram_used_gb": round((vram_total - vram_free) / (1024**3), 2) if vram_total else None,
                "queue_running": len(qinfo.get("queue_running", [])),
                "queue_pending": len(qinfo.get("queue_pending", [])),
            }
        except Exception:
            return {
                "state": "down",
                "label": "未连接",
                "comfy_url": self._base_url(),
                "detail": "请启动本机 ComfyUI，或在「设置」中核对 ComfyUI 地址与启动脚本",
            }

    def get_models(self) -> dict[str, Any]:
        models = query_comfy_models(self._base_url(), timeout=6.0)
        return {"ok": True, "comfy_url": self._base_url(), **models}

    def start(self) -> dict[str, Any]:
        st = self.get_status()
        if st["state"] == "ok":
            return {"ok": True, "message": "ComfyUI 已在运行中", "status": st}

        cmd_str = str(self.config.get().get("comfy_start_cmd") or "").strip()
        if not cmd_str:
            return {
                "ok": False,
                "message": "尚未配置 ComfyUI 启动脚本。请点击右上角「⚙ 设置」填入你的 run_nvidia_gpu.bat 路径，或先手动启动 ComfyUI。",
            }

        try:
            cand = Path(cmd_str.strip('"'))
            if cand.is_file():
                creationflags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
                if cand.suffix.lower() in (".bat", ".cmd"):
                    subprocess.Popen(["cmd.exe", "/c", str(cand)], cwd=str(cand.parent), creationflags=creationflags)
                else:
                    subprocess.Popen([str(cand)], cwd=str(cand.parent), creationflags=creationflags)
                return {"ok": True, "message": f"已拉起 ComfyUI ({cand.name})，模型加载需约 25–90 秒"}

            parts = shlex.split(cmd_str, posix=False)
            subprocess.Popen(parts, creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))
            return {"ok": True, "message": "已执行 ComfyUI 启动命令，请等待服务就绪"}
        except Exception as exc:
            return {"ok": False, "message": f"启动 ComfyUI 失败: {exc}"}

    def stop(self) -> dict[str, Any]:
        self.interrupt()
        return {"ok": True, "message": "已向 ComfyUI 发送中断并清空待跑队列（如需彻底退出请关闭 ComfyUI 窗口）"}

    def interrupt(self) -> None:
        try:
            self._http_json("/interrupt", method="POST", body={}, timeout=3.0)
        except Exception:
            pass
        try:
            self._http_json("/queue", method="POST", body={"clear": True}, timeout=3.0)
        except Exception:
            pass


class JobRunner:
    def __init__(
        self,
        config: ConfigManager,
        preset_store: PresetStore,
        block_store: BlockStore,
        hub: EventHub,
        comfy: ComfyController,
        upload_root: Path,
        refs_root: Path,
    ) -> None:
        self.config = config
        self.preset_store = preset_store
        self.block_store = block_store
        self.hub = hub
        self.comfy = comfy
        self.upload_root = upload_root
        self.refs_root = refs_root
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._stopping = False
        self._refine_queue: list[dict[str, Any]] = []
        self._state: dict[str, Any] = {
            "running": False,
            "mode": None,
            "stop_mode": "count",
            "stop_time": "",
            "stop_at": None,
            "started_at": None,
            "finished_at": None,
            "exit_code": None,
            "total": 0,
            "done": 0,
            "batch_dir": "",
            "batch_name": "",
            "command_preview": "",
            "logs": [],
            "images": [],
            "dry_jobs": [],
            "error": "",
        }

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return self._snapshot_unlocked()

    def _snapshot_unlocked(self) -> dict[str, Any]:
        return {
            **self._state,
            "logs": list(self._state["logs"][-200:]),
            "images": list(self._state["images"]),
            "dry_jobs": list(self._state["dry_jobs"]),
            "queue_len": len(self._refine_queue),
            "queue_items": [q["file"] for q in self._refine_queue],
        }

    def validate_and_build(self, payload: dict[str, Any]) -> tuple[dict[str, Any], str, dict[str, Any]]:
        meta = self.preset_store.get()
        valid_chars = {c["key"] for c in meta["chars"]}
        valid_themes = {t["key"] for t in meta["themes"]}
        valid_scenes = {s["key"] for s in meta["scenes"]}
        valid_bodies = {b["key"] for b in meta["bodies"]}

        chars = [str(x).strip() for x in (payload.get("chars") or []) if str(x).strip()]
        if not chars:
            raise ValueError("请至少选择 1 个角色")
        bad_chars = [c for c in chars if c not in valid_chars]
        if bad_chars:
            raise ValueError(f"包含未知角色键名: {', '.join(bad_chars)}")

        theme_mode = str(payload.get("theme_mode") or "pick").strip().lower()
        blocks_config: dict[str, Any] | None = None
        if theme_mode == "blocks":
            themes = ["blocks"]
            raw_b = payload.get("blocks_config") or {}
            if not isinstance(raw_b, dict):
                raise ValueError("blocks_config 必须是 JSON 对象")
            cat = self.block_store.get_catalog()
            bmap = cat["block_map"]
            sel_ids = [str(x).strip() for x in (raw_b.get("selected") or []) if str(x).strip()]
            bad_ids = [bid for bid in sel_ids if bid not in bmap]
            if bad_ids:
                raise ValueError(f"包含未加载或已禁用的积木 ID: {', '.join(bad_ids)}")
            rand_slots = [str(x).strip() for x in (raw_b.get("random_slots") or []) if str(x).strip()]
            extra_pos = str(raw_b.get("extra_pos") or "").strip()
            extra_neg = str(raw_b.get("extra_neg") or "").strip()
            safety_base = bool(raw_b.get("safety_base", True))
            allow_conflicts = bool(raw_b.get("allow_conflicts", False))
            if not sel_ids and not rand_slots and not extra_pos:
                raise ValueError("积木模式下请至少点选 1 块积木、开启 1 个「每张随机」槽位或填写补充正向词")
            if not allow_conflicts:
                confs = evaluate_selection_conflicts(sel_ids, bmap)
                if confs:
                    first = confs[0]
                    raise ValueError(
                        f"积木冲突：「{first['a_label']}」与「{first['b_label']}」{first['reason']}（如需强制生成请开启「允许冲突」）"
                    )
            raw_ov = raw_b.get("lora_overrides") or {}
            lora_overrides: dict[str, float] = {}
            if isinstance(raw_ov, dict):
                for k, v in raw_ov.items():
                    try:
                        lora_overrides[str(k).strip()] = max(-2.0, min(2.0, float(v)))
                    except (TypeError, ValueError):
                        pass
            sel_objs = [bmap[bid] for bid in sel_ids if bid in bmap]
            char_map = {c["key"]: c for c in meta["chars"]}
            for ck in chars:
                lchk = resolve_block_lora_slots(char_map.get(ck), sel_objs, lora_overrides=lora_overrides)
                if lchk["errors"]:
                    raise ValueError(lchk["errors"][0])
            blocks_config = {
                "selected": sel_ids,
                "random_slots": rand_slots,
                "lora_overrides": lora_overrides,
                "extra_pos": extra_pos,
                "extra_neg": extra_neg,
                "safety_base": safety_base,
                "allow_conflicts": allow_conflicts,
            }
        elif theme_mode == "roulette":
            themes = ["roulette"]
        else:
            themes = [str(x).strip() for x in (payload.get("themes") or []) if str(x).strip()]
            if not themes:
                themes = [meta["themes"][0]["key"]] if meta["themes"] else ["portrait"]
            bad_themes = [t for t in themes if t != "roulette" and t not in valid_themes]
            if bad_themes:
                raise ValueError(f"包含未知主题键名: {', '.join(bad_themes)}")

        scene_mode = "default" if theme_mode == "blocks" else str(payload.get("scene_mode") or "default").strip()
        scenes: list[str] = []
        if scene_mode == "roulette":
            scenes = ["roulette"]
        elif scene_mode == "pick":
            scenes = [str(x).strip() for x in (payload.get("scenes") or []) if str(x).strip()]
            bad_scenes = [s for s in scenes if s != "roulette" and s not in valid_scenes]
            if bad_scenes:
                raise ValueError(f"包含未知场景键名: {', '.join(bad_scenes)}")

        fast_draft = bool(payload.get("fast_draft", False))
        skip_hires = True if fast_draft else bool(payload.get("skip_hires", False))
        dry_run = bool(payload.get("dry_run", False))

        stop_mode = str(payload.get("stop_mode") or "count").strip().lower()
        if stop_mode not in ("count", "time"):
            raise ValueError("不支持的停止方式，仅支持 count 或 time")

        stop_at_ts: float | None = None
        stop_time = ""
        if stop_mode == "time":
            stop_kind = str(payload.get("stop_kind") or "duration").strip().lower()
            now_ts = time.time()
            if stop_kind == "duration":
                duration_min = int(payload.get("duration_min", 30))
                if duration_min < 1 or duration_min > 1439:
                    raise ValueError("定时时长必须在 1 ~ 1439 分钟之间")
                raw_target = now_ts + duration_min * 60
                stop_at_ts = math.ceil(raw_target / 60.0) * 60.0
                if stop_at_ts - now_ts < 45:
                    stop_at_ts += 60.0
                if stop_at_ts - now_ts >= 24 * 3600 - 60:
                    stop_at_ts = math.floor((now_ts + 24 * 3600 - 120) / 60.0) * 60.0
                stop_time = time.strftime("%H:%M", time.localtime(stop_at_ts))
            elif stop_kind == "clock":
                stop_time = str(payload.get("stop_time") or "").strip()
                if not re.match(r"^(?:[01]\d|2[0-3]):[0-5]\d$", stop_time):
                    raise ValueError("定时停机时刻格式必须为 HH:mm（如 08:55）")
                hh, mm = map(int, stop_time.split(":"))
                lt = time.localtime(now_ts)
                cand_ts = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, hh, mm, 0, lt.tm_wday, lt.tm_yday, lt.tm_isdst))
                if cand_ts <= now_ts + 30:
                    cand_ts += 86400
                stop_at_ts = cand_ts
            else:
                raise ValueError("不支持的定时类型，仅支持 duration 或 clock")

            rem_min = max(1.0, (stop_at_ts - now_ts) / 60.0)
            rate = 10.0 if fast_draft else (5.0 if skip_hires else 2.5)
            auto_count = max(20, min(2000, int(math.ceil(rem_min * rate))))
            count = min(auto_count, 6) if dry_run else auto_count
        else:
            count = int(payload.get("count", 6))
            if count < 1 or count > 2000:
                raise ValueError("张数 Count 必须在 1 ~ 2000 之间")
            stop_time = str(payload.get("stop_time") or "").strip()
            if stop_time and not re.match(r"^(?:[01]\d|2[0-3]):[0-5]\d$", stop_time):
                raise ValueError("定时停止格式必须为 HH:mm")

        seed_raw = payload.get("seed", -1)
        seed = -1 if seed_raw in ("", None) else int(seed_raw)
        if seed < -1 or seed > 2147483646:
            raise ValueError("Seed 必须为 -1（随机）或 0 ~ 2147483646")

        sfw = bool(payload.get("sfw", False))
        body = str(payload.get("body") or "").strip()
        if body and body not in valid_bodies:
            raise ValueError(f"未知体态档位: {body}")
        if sfw and body and body != "sfw":
            raise ValueError("SFW 安全模式与自定义体态档互斥，请留空或设为默认")

        drop_raw = payload.get("drop", "")
        if isinstance(drop_raw, list):
            drops = [str(x).strip() for x in drop_raw if str(x).strip()]
        else:
            drops = [x.strip() for x in str(drop_raw or "").split(",") if x.strip()]

        cfg_val = float(payload.get("cfg", 0) or 0)
        if cfg_val < 0 or cfg_val > 15:
            raise ValueError("CFG 数值超出合理范围 (0 ~ 15)")

        hires_denoise = float(payload.get("hires_denoise", 0) or 0)
        if hires_denoise < 0 or hires_denoise > 1.0:
            raise ValueError("HiresDenoise 必须在 0 ~ 1.0 之间")

        lora_str = float(payload.get("lora_str", -1) if payload.get("lora_str") not in ("", None) else -1)
        if lora_str != -1 and (lora_str < 0 or lora_str > 2.0):
            raise ValueError("动作 LoRA 权重必须在 -1（默认）或 0.0 ~ 2.0 之间")

        ref_path = ""
        cn_type = str(payload.get("cn_type") or "hed/pidi/scribble/ted").strip()
        cn_strength = float(payload.get("cn_strength", 0.7) or 0.7)
        cn_end = float(payload.get("cn_end", 1.0) or 1.0)
        cn_prep = str(payload.get("cn_prep") or "auto").strip().lower()
        if cn_prep not in ("auto", "lineart", "scribble", "pad", "raw"):
            raise ValueError(f"不支持的 ControlNet 预处理模式: {cn_prep}")

        ref_spec = payload.get("ref")
        if isinstance(ref_spec, dict) and ref_spec.get("name"):
            src = str(ref_spec.get("src") or "uploads")
            fname = Path(str(ref_spec["name"])).name
            base_dir = self.refs_root if src == "refs" else self.upload_root
            cand = (base_dir / fname).resolve()
            if not _is_within_root(cand, base_dir) or not cand.is_file():
                raise ValueError(f"ControlNet 参考图不存在: {fname}")
            ref_path = str(cand)
            if cn_type not in VALID_CN_TYPES:
                raise ValueError(f"不支持的 ControlNet 类型: {cn_type}")
            if not (0.1 <= cn_strength <= 1.5):
                raise ValueError("CnStrength 必须在 0.1 ~ 1.5 之间")
            if not (0.05 <= cn_end <= 1.0):
                raise ValueError("CnEnd 必须在 0.05 ~ 1.0 之间")

        args_obj = {
            "chars": chars,
            "theme_mode": theme_mode,
            "themes": themes,
            "blocks_config": blocks_config,
            "scenes": scenes,
            "count": count,
            "seed": seed,
            "stop_time": stop_time,
            "dry_run": dry_run,
            "skip_hires": skip_hires,
            "fast_draft": fast_draft,
            "body": body,
            "drop": drops,
            "sfw": sfw,
            "ref": ref_path,
            "cn_type": cn_type,
            "cn_strength": cn_strength,
            "cn_end": cn_end,
            "cn_prep": cn_prep,
            "cfg": cfg_val,
            "hires_denoise": hires_denoise,
            "lora_str": lora_str,
        }

        if theme_mode == "blocks" and blocks_config:
            summary_parts = [
                f"studio-engine --mode blocks --chars {','.join(chars)}",
                f"--blocks {len(blocks_config['selected'])}sel/{len(blocks_config['random_slots'])}rand",
                f"--count {count}",
            ]
        else:
            summary_parts = [
                f"studio-engine --chars {','.join(chars)}",
                f"--themes {','.join(themes)}",
                f"--count {count}",
            ]
        if scenes:
            summary_parts.append(f"--scenes {','.join(scenes)}")
        if fast_draft:
            summary_parts.append("--fast-draft")
        elif skip_hires:
            summary_parts.append("--skip-hires")
        if dry_run:
            summary_parts.append("--dry-run")
        if sfw:
            summary_parts.append("--sfw")
        if stop_time:
            summary_parts.append(f"--stop-time {stop_time}")
        if cfg_val > 0:
            summary_parts.append(f"--cfg {cfg_val:g}")
        if ref_path:
            summary_parts.append(f"--ref \"{Path(ref_path).name}\" --cn-type \"{cn_type}\" --cn-str {cn_strength:g} --cn-end {cn_end:g}")
            if cn_prep != "auto":
                summary_parts.append(f"--cn-prep {cn_prep}")

        run_meta = {
            "stop_mode": stop_mode,
            "stop_time": stop_time,
            "stop_at": stop_at_ts,
        }
        return args_obj, " ".join(summary_parts), run_meta

    def start(self, payload: dict[str, Any]) -> dict[str, Any]:
        args_obj, preview, run_meta = self.validate_and_build(payload)

        with self._lock:
            if self._stopping or self._state["running"]:
                raise RuntimeError("当前已有正在运行的出图任务（单卡独占保护），请等待结束或先中断当前任务")

            if not args_obj["dry_run"]:
                st = self.comfy.get_status()
                if st["state"] != "ok":
                    raise RuntimeError(f"ComfyUI 当前状态为「{st.get('label', st['state'])}」，请先启动本机 ComfyUI 或点击右上角「⚙ 设置」检查连接")

            self._stop_event.clear()
            init_logs = [{"t": now_str(), "level": "cmd", "text": f"$ {preview}"}]
            if run_meta["stop_mode"] == "time":
                if args_obj["dry_run"]:
                    init_logs.append(
                        {
                            "t": now_str(),
                            "level": "info",
                            "text": f"提示：按时间停止模式下 DryRun 仅抽样校验 {args_obj['count']} 条配方（正式出图将持续至 {run_meta['stop_time']}）。",
                        }
                    )
                else:
                    init_logs.append(
                        {
                            "t": now_str(),
                            "level": "info",
                            "text": f"定时模式已启动：预计于 {run_meta['stop_time']}（画完当前张后）自动停机，安全上限 {args_obj['count']} 张。",
                        }
                    )
            self._state = {
                "running": True,
                "mode": "dryrun" if args_obj["dry_run"] else "generate",
                "stop_mode": run_meta["stop_mode"],
                "stop_time": run_meta["stop_time"],
                "stop_at": run_meta["stop_at"],
                "started_at": time.time(),
                "finished_at": None,
                "exit_code": None,
                "total": args_obj["count"],
                "done": 0,
                "batch_dir": "",
                "batch_name": "",
                "command_preview": preview,
                "logs": init_logs,
                "images": [],
                "dry_jobs": [],
                "error": "",
            }

        self.hub.broadcast("state", self.snapshot())
        t = threading.Thread(
            target=self._run_worker,
            args=(args_obj, run_meta["stop_at"]),
            daemon=True,
        )
        t.start()
        return self.snapshot()

    def start_refine(self, src: Path, hires_denoise: float = 0.45, dry_run: bool = False, mode: str = "auto") -> dict[str, Any]:
        meta_res = extract_png_metadata(src)
        if not meta_res.get("has_prompt"):
            raise ValueError("该图片不含 ComfyUI 内嵌工作流元数据，无法一键精修")
        p = meta_res.get("parsed") or {}
        pos = str(p.get("positive") or "").strip()
        neg = str(p.get("negative") or "").strip()
        if not pos:
            raise ValueError("未能从 PNG 元数据提取到正向 Prompt，无法一键精修")

        cfg = self.config.get()
        is_fast_draft = bool(p.get("fast_draft", False))
        try:
            seed = int(p["seed"]) if p.get("seed") is not None else -1
        except (TypeError, ValueError):
            seed = -1
        try:
            cfg_val = float(cfg.get("default_cfg", 5.0)) if is_fast_draft else (float(p["cfg"]) if p.get("cfg") is not None else float(cfg.get("default_cfg", 5.0)))
        except (TypeError, ValueError):
            cfg_val = float(cfg.get("default_cfg", 5.0))
        try:
            steps = int(cfg.get("default_steps", 28)) if is_fast_draft else (int(p["steps"]) if p.get("steps") is not None else int(cfg.get("default_steps", 28)))
        except (TypeError, ValueError):
            steps = int(cfg.get("default_steps", 28))
        try:
            width = int(p["width"]) if p.get("width") is not None else int(cfg.get("default_width", 832))
            height = int(p["height"]) if p.get("height") is not None else int(cfg.get("default_height", 1216))
        except (TypeError, ValueError):
            width = int(cfg.get("default_width", 832))
            height = int(cfg.get("default_height", 1216))

        sampler = str(cfg.get("default_sampler") or "dpmpp_2m") if is_fast_draft else str(p.get("sampler") or cfg.get("default_sampler") or "dpmpp_2m")
        scheduler = str(cfg.get("default_scheduler") or "karras") if is_fast_draft else str(p.get("scheduler") or cfg.get("default_scheduler") or "karras")
        eff_denoise = max(0.2, min(0.65, float(hires_denoise or cfg.get("default_hires_denoise", 0.45))))

        slots: list[dict[str, Any]] = []
        for l in (p.get("loras") or [])[:3]:
            lname = str(l.get("name") or "").strip()
            if not lname:
                continue
            try:
                lstr = float(l.get("strength") if l.get("strength") is not None else 0.6)
            except (TypeError, ValueError):
                lstr = 0.6
            slots.append({"name": lname, "str": round(lstr, 3)})

        mode_norm = str(mode or "auto").strip().lower()
        is_rerun = mode_norm == "rerun"
        is_reroll = mode_norm == "reroll"
        use_img2img = is_fast_draft and (not is_rerun) and (not is_reroll)
        eff_seed = -1 if is_reroll else seed

        stem = re.sub(r"_00001_$", "", src.stem)
        refine_job = {
            "index": 1,
            "prefix": f"{stem}_reroll_hires" if is_reroll else (f"{stem}_rerun_hires" if is_rerun else (f"{stem}_refine" if use_img2img else f"{stem}_hires")),
            "char": "refine",
            "theme": "refine",
            "scene": "hires_reroll" if is_reroll else ("hires_rerun" if is_rerun else ("refine" if use_img2img else "hires")),
            "body": "refine",
            "prompt": pos,
            "negative": neg,
            "seed": eff_seed,
            "width": width,
            "height": height,
            "steps": steps,
            "cfg": round(cfg_val, 2),
            "sampler": sampler,
            "scheduler": scheduler,
            "hires_denoise": round(eff_denoise, 3),
            "skip_hires": False,
            "fast_draft": False,
            "refine_image": str(src) if use_img2img else "",
            "slots": slots,
        }
        args_obj = {
            "chars": [],
            "theme_mode": "refine",
            "themes": ["refine"],
            "refine_job": refine_job,
            "count": 1,
            "seed": eff_seed,
            "stop_time": "",
            "dry_run": bool(dry_run),
            "skip_hires": False,
            "fast_draft": False,
            "cfg": round(cfg_val, 2),
            "hires_denoise": round(eff_denoise, 3),
        }
        if is_reroll:
            preview = f"🎲 同词换种精修 (相同词/LoRA + 新随机Seed → {steps}步 CFG {cfg_val:g} + 1.5x Hires Fix): {src.name}"
        elif is_rerun:
            preview = f"🔁 同参从零重跑精修 (卸DMD2 → {steps}步 CFG {cfg_val:g} + 1.5x Hires Fix): {src.name} [seed={seed}]"
        elif use_img2img:
            preview = f"✨ 一键精修 (卸DMD2 · 1.5x {steps}步 denoise={eff_denoise:g}): {src.name} [seed={seed}]"
        else:
            preview = f"✨ 一键精修 (Hires Fix denoise={eff_denoise:g}): {src.name} [seed={seed}]"

        queued = False
        queue_pos = 0
        with self._lock:
            if self._stopping or (self._state["running"] and self._stop_event.is_set()):
                raise RuntimeError("当前任务正在中断，请等待结束后再发起精修")
            if self._state["running"] and not dry_run:
                self._refine_queue.append(
                    {
                        "args_obj": args_obj,
                        "preview": preview,
                        "file": src.name,
                        "mode": mode_norm,
                    }
                )
                queued = True
                queue_pos = len(self._refine_queue)
            else:
                if self._state["running"]:
                    raise RuntimeError("当前已有正在运行的出图任务（单卡独占保护），请等待结束或先中断当前任务")
                if not dry_run:
                    st = self.comfy.get_status()
                    if st["state"] != "ok":
                        raise RuntimeError(f"ComfyUI 当前状态为「{st.get('label', st['state'])}」，请先启动本机 ComfyUI 或点击右上角「⚙ 设置」检查连接")

                self._stop_event.clear()
                self._state = {
                    "running": True,
                    "mode": "dryrun" if dry_run else "generate",
                    "stop_mode": "count",
                    "stop_time": "",
                    "stop_at": None,
                    "started_at": time.time(),
                    "finished_at": None,
                    "exit_code": None,
                    "total": 1,
                    "done": 0,
                    "batch_dir": "",
                    "batch_name": "",
                    "command_preview": preview,
                    "logs": [{"t": now_str(), "level": "cmd", "text": f"$ {preview}"}],
                    "images": [],
                    "dry_jobs": [],
                    "error": "",
                }

        if queued:
            self._append_log("info", f"📥 已加入精修队列（当前排队第 {queue_pos} 位）：{preview}")
            self.hub.broadcast("progress", self._progress_payload())
            return {
                "queued": True,
                "queue_pos": queue_pos,
                "queue_len": queue_pos,
                "state": self.snapshot(),
            }

        self.hub.broadcast("state", self.snapshot())
        t = threading.Thread(target=self._run_worker, args=(args_obj, None), daemon=True)
        t.start()
        return {
            "queued": False,
            "queue_pos": 0,
            "queue_len": 0,
            "state": self.snapshot(),
        }

    def stop(self) -> dict[str, Any]:
        with self._lock:
            if self._stopping or (self._state["running"] and self._stop_event.is_set()):
                return {"ok": True, "message": "已发送中断信号"}
            if not self._state["running"]:
                return {"ok": True, "message": "当前没有运行中的任务"}
            dropped_q = len(self._refine_queue)
            self._refine_queue.clear()
            is_gen = self._state["mode"] == "generate"
            self._stopping = True
            self._stop_event.set()

        q_note = f"（已同步清空待跑精修队列 {dropped_q} 张）" if dropped_q > 0 else ""
        try:
            self._append_log("warn", f"已收到手动中断指令，正在停止任务并中断 ComfyUI 当前采样...{q_note}")
            if is_gen:
                self.comfy.interrupt()
        finally:
            with self._lock:
                self._stopping = False
        return {"ok": True, "message": f"已发送中断信号{q_note}"}

    def _append_log(self, level: str, text: str) -> None:
        entry = {"t": now_str(), "level": level, "text": text}
        with self._lock:
            self._state["logs"].append(entry)
            if len(self._state["logs"]) > 600:
                self._state["logs"] = self._state["logs"][-400:]
        self.hub.broadcast("log", entry)

    def _progress_payload(self) -> dict[str, Any]:
        with self._lock:
            return {
                "running": self._state["running"],
                "mode": self._state["mode"],
                "stop_mode": self._state["stop_mode"],
                "stop_time": self._state["stop_time"],
                "stop_at": self._state["stop_at"],
                "done": self._state["done"],
                "total": self._state["total"],
                "started_at": self._state["started_at"],
                "batch_name": self._state["batch_name"],
                "batch_dir": self._state["batch_dir"],
                "queue_len": len(self._refine_queue),
            }

    def _run_worker(self, args_obj: dict[str, Any], stop_at: float | None) -> None:
        def on_batch_created(bdir: Path) -> None:
            with self._lock:
                self._state["batch_dir"] = str(bdir)
                self._state["batch_name"] = bdir.name
            self.hub.broadcast("progress", self._progress_payload())

        def on_progress(done: int, total: int) -> None:
            with self._lock:
                self._state["done"] = done
                self._state["total"] = total
            self.hub.broadcast("progress", self._progress_payload())

        def on_image(fname: str, elapsed: int) -> None:
            img_item = None
            with self._lock:
                bname = self._state["batch_name"]
                if bname:
                    img_item = {
                        "batch": bname,
                        "file": fname,
                        "sec": elapsed,
                        "url": f"/api/batches/image?batch={urllib.parse.quote(bname)}&file={urllib.parse.quote(fname)}",
                    }
                    self._state["images"].append(img_item)
            if img_item:
                self.hub.broadcast("image", img_item)

        while True:
            dry_jobs = []
            exit_code = 0
            error = ""
            try:
                if not self._stop_event.is_set():
                    cfg = self.config.get()
                    presets_raw = self.preset_store.get_raw()
                    out_root = self.config.output_path()
                    engine = BatchEngine(str(cfg.get("comfy_url") or "http://127.0.0.1:8188"))
                    res = engine.run_batch(
                        args_obj=args_obj,
                        presets_raw=presets_raw,
                        cfg=cfg,
                        output_root=out_root,
                        stop_event=self._stop_event,
                        stop_at=stop_at,
                        block_catalog=self.block_store.get_catalog(),
                        on_log=self._append_log,
                        on_batch_created=on_batch_created,
                        on_progress=on_progress,
                        on_image=on_image,
                    )
                    dry_jobs = res.get("dry_jobs") or []
                    with self._lock:
                        self._state["done"] = res["done"]
                        self._state["total"] = res["total"]
                    if res["done"] == 0 and res.get("failed", 0) > 0:
                        exit_code = 1
                        error = "所有已执行作业均失败"
            except Exception as exc:
                exit_code = 1
                error = str(exc)
                self._append_log("error", f"执行异常: {exc}")
            finally:
                with self._lock:
                    stopped = self._stop_event.is_set()
                    if stopped and exit_code == 0:
                        exit_code = 130
                        error = "任务已手动中断"
                    self._state.update(
                        running=False,
                        finished_at=time.time(),
                        exit_code=exit_code,
                        dry_jobs=dry_jobs,
                        error=error,
                    )
                    next_job = None
                    if not stopped and self._refine_queue:
                        next_job = self._refine_queue.pop(0)
                    if next_job is None or exit_code != 0:
                        self.hub.broadcast("done", self._snapshot_unlocked())
                    if next_job is not None:
                        rem_q = len(self._refine_queue)
                        self._state.update(
                            running=True,
                            mode="generate",
                            stop_mode="count",
                            stop_time="",
                            stop_at=None,
                            started_at=time.time(),
                            finished_at=None,
                            exit_code=None,
                            total=1,
                            done=0,
                            batch_dir="",
                            batch_name="",
                            command_preview=next_job["preview"],
                            images=[],
                            dry_jobs=[],
                            error="",
                        )
                        self.hub.broadcast("state", self._snapshot_unlocked())

            if next_job is None:
                break
            self._append_log("cmd", f"▶ 自动续跑精修队列（剩余 {rem_q} 张）：$ {next_job['preview']}")
            args_obj = next_job["args_obj"]
            stop_at = None


class _SHFILEOPSTRUCTW(ctypes.Structure):
    _fields_ = [
        ("hwnd", wintypes.HWND),
        ("wFunc", wintypes.UINT),
        ("pFrom", wintypes.LPCWSTR),
        ("pTo", wintypes.LPCWSTR),
        ("fFlags", ctypes.c_uint16),
        ("fAnyOperationsAborted", wintypes.BOOL),
        ("hNameMappings", ctypes.c_void_p),
        ("lpszProgressTitle", wintypes.LPCWSTR),
    ]


class RecycleBinUnavailableError(RuntimeError):
    pass


def send_to_recycle_bin(target: Path) -> None:
    """Move a file to the platform's recoverable trash."""
    if sys.platform != "win32":
        try:
            from send2trash import send2trash
        except ImportError as exc:
            raise RecycleBinUnavailableError("非 Windows 系统需安装 send2trash 才支持回收站") from exc
        send2trash(str(target))
        return
    FO_DELETE = 3
    FOF_SILENT = 0x0004
    FOF_NOCONFIRMATION = 0x0010
    FOF_ALLOWUNDO = 0x0040
    FOF_NOERRORUI = 0x0400
    op = _SHFILEOPSTRUCTW()
    op.hwnd = None
    op.wFunc = FO_DELETE
    op.pFrom = str(target) + "\0\0"
    op.pTo = None
    op.fFlags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_NOERRORUI | FOF_SILENT
    rc = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    if rc != 0 or op.fAnyOperationsAborted:
        raise OSError(f"移入回收站失败 (code={rc})")


class FavStore:
    """Persistent gallery favorites and synced reading-position marks."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()

    def _read_unlocked(self) -> tuple[set[str], dict[str, list[str]]]:
        favs: set[str] = set()
        marks: dict[str, list[str]] = {}
        if self.path.is_file():
            try:
                obj = json.loads(self.path.read_text(encoding="utf-8-sig"))
                if isinstance(obj, dict):
                    for k in obj.get("favs") or []:
                        if k:
                            favs.add(str(k))
                    raw_m = obj.get("marks")
                    if isinstance(raw_m, dict):
                        for mk, mv in raw_m.items():
                            if isinstance(mv, list):
                                marks[str(mk)] = [str(x) for x in mv if x]
            except Exception:
                pass
        return favs, marks

    def _write_unlocked(self, favs: set[str], marks: dict[str, list[str]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"favs": sorted(favs), "marks": marks}
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        os.replace(tmp, self.path)

    def get_set(self) -> set[str]:
        with self._lock:
            favs, _ = self._read_unlocked()
            return favs

    def set_fav(self, key: str, enabled: bool) -> bool:
        with self._lock:
            favs, marks = self._read_unlocked()
            if enabled:
                favs.add(key)
            else:
                favs.discard(key)
            self._write_unlocked(favs, marks)
            return enabled

    def get_marks(self, root_leaf: str) -> set[str]:
        with self._lock:
            _, marks = self._read_unlocked()
            return set(marks.get(root_leaf) or [])

    def set_marks(self, root_leaf: str, keys: list[str]) -> list[str]:
        clean = [str(x).strip() for x in keys if str(x).strip()]
        with self._lock:
            favs, marks = self._read_unlocked()
            marks[root_leaf] = clean
            self._write_unlocked(favs, marks)
            return clean


class UiPrefsStore:
    """Persistent favorite characters & themes."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()

    def _read_unlocked(self) -> dict[str, list[str]]:
        data: dict[str, list[str]] = {"fav_chars": [], "fav_themes": []}
        if self.path.is_file():
            try:
                obj = json.loads(self.path.read_text(encoding="utf-8-sig"))
                if isinstance(obj, dict):
                    for field in ("fav_chars", "fav_themes"):
                        raw = obj.get(field)
                        if isinstance(raw, list):
                            seen: set[str] = set()
                            clean: list[str] = []
                            for x in raw:
                                s = str(x).strip()
                                if s and s not in seen:
                                    seen.add(s)
                                    clean.append(s)
                            data[field] = clean
            except Exception:
                pass
        return data

    def _write_unlocked(self, data: dict[str, list[str]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)

    def get(self) -> dict[str, list[str]]:
        with self._lock:
            return self._read_unlocked()

    def set_fav(self, kind: str, key: str, enabled: bool) -> dict[str, Any]:
        k = (key or "").strip()
        if not k:
            raise ValueError("收藏键名不能为空")
        if kind == "char":
            field = "fav_chars"
        elif kind == "theme":
            field = "fav_themes"
        else:
            raise ValueError("收藏类型仅支持 char 或 theme")

        with self._lock:
            data = self._read_unlocked()
            cur = [x for x in data[field] if x != k]
            if enabled:
                cur.insert(0, k)
            data[field] = cur
            self._write_unlocked(data)
            return {"ok": True, "kind": kind, "key": k, "fav": enabled, **data}


class GalleryManager:
    """Fast multi-root remote gallery indexer, thumbnailer, bookmarking, and file resolver."""

    CACHE_TTL = 25.0

    def __init__(
        self,
        config: ConfigManager,
        preset_store: PresetStore,
        fav_store: FavStore,
        thumb_cache_root: Path,
    ) -> None:
        self.config = config
        self.preset_store = preset_store
        self.fav_store = fav_store
        self.thumb_cache_root = thumb_cache_root
        self._lock = threading.Lock()
        self._cache: dict[str, tuple[float, list[dict[str, Any]]]] = {}

    def invalidate(self, root_key: str | None = None) -> None:
        with self._lock:
            if root_key:
                self._cache.pop(root_key, None)
            else:
                self._cache.clear()

    def _root_path(self, root_key: str) -> Path:
        if root_key == "out":
            return self.config.output_path()
        if root_key == "archive":
            ap = self.config.archive_path()
            if ap is None:
                return Path("__nonexistent_archive__")
            return ap
        raise ValueError(f"不支持的图库目录: {root_key}")

    def resolve_item(self, root_key: str, rel_path: str) -> Path:
        base = self._root_path(root_key)
        clean_rel = (rel_path or "").replace("\\", "/").lstrip("/")
        if not clean_rel or ".." in clean_rel.split("/"):
            raise ValueError("非法图片相对路径")
        try:
            target = _resolve_within(base, clean_rel)
        except ValueError as exc:
            raise ValueError("路径越界拒绝访问") from exc
        if not target.is_file() or target.suffix.lower() not in IMAGE_EXTS:
            raise FileNotFoundError("图片不存在或非支持格式")
        return target

    def _get_match_keys(self) -> tuple[list[str], list[str], dict[str, str], dict[str, str]]:
        try:
            meta = self.preset_store.get()
        except Exception:
            return [], [], {}, {}
        chars = sorted([c["key"] for c in meta.get("chars", [])], key=len, reverse=True)
        themes = sorted([t["key"] for t in meta.get("themes", [])], key=len, reverse=True)
        char_cn = {c["key"]: (c.get("cn") or c["key"]) for c in meta.get("chars", [])}
        theme_cn = {t["key"]: (t.get("cn") or t["key"]) for t in meta.get("themes", [])}
        return chars, themes, char_cn, theme_cn

    def _guess_char_theme(
        self,
        fname_low: str,
        folder_low: str,
        char_keys: list[str],
        theme_keys: list[str],
    ) -> tuple[str, str]:
        char_hit = ""
        stem = fname_low.rsplit(".", 1)[0]
        for ck in char_keys:
            if stem.startswith(ck + "_") or stem == ck or f"_{ck}_" in f"_{stem}_":
                char_hit = ck
                break
        if not char_hit and folder_low:
            f_toks = set(re.split(r"[^a-z0-9_]+", folder_low))
            for ck in char_keys:
                if ck in f_toks:
                    char_hit = ck
                    break

        theme_hit = ""
        if folder_low:
            leaf = folder_low.split("/")[-1]
            tok_set = set(t for t in re.split(r"[^a-z0-9_]+", leaf) if t)
            for tk in theme_keys:
                if tk in tok_set or leaf.endswith("_" + tk) or f"_{tk}_" in leaf:
                    theme_hit = tk
                    break
        return char_hit, theme_hit

    def _scan_root(self, root_key: str, force: bool = False) -> list[dict[str, Any]]:
        now = time.time()
        with self._lock:
            cached = self._cache.get(root_key)
            if cached and not force and (now - cached[0]) < self.CACHE_TTL:
                return cached[1]

        base = self._root_path(root_key)
        if not base.is_dir():
            return []

        char_keys, theme_keys, _, _ = self._get_match_keys()
        items: list[dict[str, Any]] = []
        base_str = str(base)
        base_len = len(base_str.rstrip("\\/")) + 1

        for dirpath, dirnames, filenames in os.walk(base_str):
            dirnames[:] = [
                d for d in dirnames if d.lower() not in GALLERY_SKIP_DIRS and not d.startswith(".")
            ]
            rel_dir = dirpath[base_len:].replace("\\", "/") if len(dirpath) > base_len else ""
            folder_low = rel_dir.lower()
            top = rel_dir.split("/")[0] if rel_dir else "(根目录)"

            for fn in filenames:
                ext = os.path.splitext(fn)[1].lower()
                if ext not in IMAGE_EXTS:
                    continue
                full = os.path.join(dirpath, fn)
                try:
                    st = os.stat(full)
                except OSError:
                    continue
                rel = f"{rel_dir}/{fn}" if rel_dir else fn
                fn_low = fn.lower()
                ck, tk = self._guess_char_theme(fn_low, folder_low, char_keys, theme_keys)
                items.append(
                    {
                        "root": root_key,
                        "rel": rel,
                        "folder": rel_dir or "(根目录)",
                        "top": top,
                        "name": fn,
                        "size": st.st_size,
                        "mtime": int(st.st_mtime * 1000),
                        "fav_key": f"f:{st.st_size}|{fn_low}",
                        "char": ck,
                        "theme": tk,
                    }
                )

        items.sort(key=lambda x: x["mtime"], reverse=True)
        with self._lock:
            self._cache[root_key] = (now, items)
        return items

    def get_folders(self, root_key: str, force: bool = False) -> dict[str, Any]:
        items = self._scan_root(root_key, force=force)
        favs = self.fav_store.get_set()
        mark_set = self.fav_store.get_marks(self._root_path(root_key).name)
        _, _, char_cn, theme_cn = self._get_match_keys()

        folder_map: dict[str, dict[str, Any]] = {}
        char_counts: dict[str, int] = {}
        theme_counts: dict[str, int] = {}
        fav_total = 0
        has_mark = False

        for it in items:
            f = it["folder"]
            rec = folder_map.get(f)
            if rec is None:
                rec = {"folder": f, "top": it["top"], "count": 0, "mtime": it["mtime"]}
                folder_map[f] = rec
            rec["count"] += 1
            if it["mtime"] > rec["mtime"]:
                rec["mtime"] = it["mtime"]
            if it["char"]:
                char_counts[it["char"]] = char_counts.get(it["char"], 0) + 1
            if it["theme"]:
                theme_counts[it["theme"]] = theme_counts.get(it["theme"], 0) + 1
            if it["fav_key"] in favs:
                fav_total += 1
            if not has_mark and it["fav_key"] in mark_set:
                has_mark = True

        folders = sorted(folder_map.values(), key=lambda x: x["mtime"], reverse=True)
        chars = [
            {"key": k, "cn": char_cn.get(k, k), "count": cnt}
            for k, cnt in sorted(char_counts.items(), key=lambda kv: (-kv[1], kv[0]))
        ]
        themes = [
            {"key": k, "cn": theme_cn.get(k, k), "count": cnt}
            for k, cnt in sorted(theme_counts.items(), key=lambda kv: (-kv[1], kv[0]))
        ]
        return {
            "root": root_key,
            "total": len(items),
            "fav_total": fav_total,
            "has_mark": has_mark,
            "folders": folders,
            "chars": chars,
            "themes": themes,
        }

    def _filter_and_sort(
        self,
        items: list[dict[str, Any]],
        favs: set[str],
        char_cn: dict[str, str],
        theme_cn: dict[str, str],
        folder: str = "",
        char: str = "",
        theme: str = "",
        q: str = "",
        fav_only: bool = False,
        sort: str = "newest",
    ) -> list[dict[str, Any]]:
        ql = q.strip().lower()
        filtered: list[dict[str, Any]] = []
        for it in items:
            is_fav = it["fav_key"] in favs
            if fav_only and not is_fav:
                continue
            if folder and it["folder"] != folder:
                continue
            if char and it["char"] != char:
                continue
            if theme and it["theme"] != theme:
                continue
            if ql:
                ccn = char_cn.get(it["char"], "").lower() if it["char"] else ""
                tcn = theme_cn.get(it["theme"], "").lower() if it["theme"] else ""
                if (
                    ql not in it["name"].lower()
                    and ql not in it["folder"].lower()
                    and ql not in it["char"]
                    and ql not in it["theme"]
                    and ql not in ccn
                    and ql not in tcn
                ):
                    continue
            filtered.append(it)

        if sort == "oldest":
            filtered.sort(key=lambda x: x["mtime"])
        elif sort == "name":
            filtered.sort(key=lambda x: (x["folder"].lower(), x["name"].lower()))
        else:
            filtered.sort(key=lambda x: x["mtime"], reverse=True)
        return filtered

    def query_items(
        self,
        root_key: str,
        folder: str = "",
        char: str = "",
        theme: str = "",
        q: str = "",
        fav_only: bool = False,
        sort: str = "newest",
        page: int = 1,
        page_size: int = 48,
        force: bool = False,
    ) -> dict[str, Any]:
        items = self._scan_root(root_key, force=force)
        favs = self.fav_store.get_set()
        mark_set = self.fav_store.get_marks(self._root_path(root_key).name)
        _, _, char_cn, theme_cn = self._get_match_keys()

        filtered = self._filter_and_sort(
            items, favs, char_cn, theme_cn,
            folder=folder, char=char, theme=theme, q=q, fav_only=fav_only, sort=sort,
        )

        page_size = max(12, min(120, page_size))
        total = len(filtered)
        pages = max(1, math.ceil(total / page_size))
        page = max(1, min(pages, page))
        start = (page - 1) * page_size
        slice_items = filtered[start : start + page_size]

        out = []
        for it in slice_items:
            q_rel = urllib.parse.quote(it["rel"])
            out.append(
                {
                    "root": it["root"],
                    "rel": it["rel"],
                    "folder": it["folder"],
                    "name": it["name"],
                    "size": it["size"],
                    "mtime": it["mtime"],
                    "char": it["char"],
                    "char_cn": char_cn.get(it["char"], "") if it["char"] else "",
                    "theme": it["theme"],
                    "theme_cn": theme_cn.get(it["theme"], "") if it["theme"] else "",
                    "is_fav": it["fav_key"] in favs,
                    "is_mark": it["fav_key"] in mark_set,
                    "thumb_url": f"/api/gallery/thumb?root={root_key}&rel={q_rel}",
                    "full_url": f"/api/gallery/file?root={root_key}&rel={q_rel}",
                    "download_url": f"/api/gallery/file?root={root_key}&rel={q_rel}&download=1",
                    "meta_url": f"/api/gallery/meta?root={root_key}&rel={q_rel}",
                }
            )
        mark_rel = next((it["rel"] for it in items if it["fav_key"] in mark_set), "") if mark_set else ""
        return {
            "root": root_key,
            "total": total,
            "page": page,
            "pages": pages,
            "page_size": page_size,
            "has_mark": bool(mark_rel),
            "items": out,
        }

    def get_live_signature(self, root_key: str) -> dict[str, Any]:
        """Fast <1ms signature for detecting new/updated images without full os.walk."""
        base = self._root_path(root_key)
        if not base.is_dir():
            return {"root": root_key, "sig": "missing"}
        try:
            root_mtime_ns = base.stat().st_mtime_ns
        except OSError:
            root_mtime_ns = 0

        dirs: list[tuple[int, str, Path]] = []
        root_img_count = 0
        root_img_mtime = 0
        try:
            with os.scandir(base) as it:
                for entry in it:
                    name = entry.name
                    low = name.lower()
                    if low in GALLERY_SKIP_DIRS or name.startswith("."):
                        continue
                    try:
                        st = entry.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        dirs.append((st.st_mtime_ns, name, Path(entry.path)))
                    elif entry.is_file(follow_symlinks=False):
                        if os.path.splitext(name)[1].lower() in IMAGE_EXTS:
                            root_img_count += 1
                            if st.st_mtime_ns > root_img_mtime:
                                root_img_mtime = st.st_mtime_ns
        except OSError:
            return {"root": root_key, "sig": f"err:{root_mtime_ns}"}

        dirs.sort(key=lambda x: x[0], reverse=True)
        top_parts: list[str] = []
        for dmtime, dname, dpath in dirs[:5]:
            cnt = 0
            max_f_mtime = 0
            try:
                with os.scandir(dpath) as sub:
                    for fe in sub:
                        if not fe.is_file(follow_symlinks=False):
                            continue
                        if os.path.splitext(fe.name)[1].lower() not in IMAGE_EXTS:
                            continue
                        cnt += 1
                        try:
                            fm = fe.stat(follow_symlinks=False).st_mtime_ns
                            if fm > max_f_mtime:
                                max_f_mtime = fm
                        except OSError:
                            pass
            except OSError:
                pass
            top_parts.append(f"{dname}:{dmtime}:{cnt}:{max_f_mtime}")

        sig = f"{len(dirs)}|{root_mtime_ns}|{root_img_count}:{root_img_mtime}|" + ";".join(top_parts)
        return {"root": root_key, "sig": sig}

    def set_mark(self, root_key: str, rel_path: str, clear: bool = False) -> dict[str, Any]:
        leaf = self._root_path(root_key).name
        if clear or not rel_path:
            self.fav_store.set_marks(leaf, [])
            return {"ok": True, "cleared": True}
        src = self.resolve_item(root_key, rel_path)
        st = src.stat()
        keys = [f"f:{st.st_size}|{src.name.lower()}", f"s:{rel_path.replace(chr(92), '/').lower()}"]
        self.fav_store.set_marks(leaf, keys)
        return {"ok": True, "cleared": False, "rel": rel_path, "keys": keys}

    def locate_mark(
        self,
        root_key: str,
        folder: str = "",
        char: str = "",
        theme: str = "",
        q: str = "",
        fav_only: bool = False,
        sort: str = "newest",
        page_size: int = 48,
    ) -> dict[str, Any]:
        items = self._scan_root(root_key)
        favs = self.fav_store.get_set()
        mark_set = self.fav_store.get_marks(self._root_path(root_key).name)
        if not mark_set:
            return {"found": False, "reason": "empty"}
        _, _, char_cn, theme_cn = self._get_match_keys()
        page_size = max(12, min(120, page_size))

        filtered = self._filter_and_sort(
            items, favs, char_cn, theme_cn,
            folder=folder, char=char, theme=theme, q=q, fav_only=fav_only, sort=sort,
        )
        for idx, it in enumerate(filtered):
            if it["fav_key"] in mark_set:
                return {"found": True, "cleared_filters": False, "page": idx // page_size + 1, "rel": it["rel"]}

        all_sorted = self._filter_and_sort(items, favs, char_cn, theme_cn, sort=sort)
        for idx, it in enumerate(all_sorted):
            if it["fav_key"] in mark_set:
                return {"found": True, "cleared_filters": True, "page": idx // page_size + 1, "rel": it["rel"]}
        return {"found": False, "reason": "missing"}

    def get_thumbnail(self, root_key: str, rel_path: str, width: int = 420) -> tuple[Path, str]:
        src = self.resolve_item(root_key, rel_path)
        if PILImage is None:
            return src, mimetypes.guess_type(str(src))[0] or "image/png"
        st = src.stat()
        key = hashlib.sha1(f"{root_key}|{rel_path}|{st.st_mtime_ns}|{st.st_size}|{width}".encode("utf-8")).hexdigest()
        dest = self.thumb_cache_root / f"{key}.webp"
        if dest.is_file():
            return dest, "image/webp"
        try:
            with PILImage.open(src) as im:
                if im.mode not in ("RGB", "RGBA"):
                    im = im.convert("RGB")
                im.thumbnail((width, width * 2), PILImage.Resampling.LANCZOS)
                tmp = dest.with_suffix(f".{threading.get_ident()}.tmp")
                im.save(tmp, format="WEBP", quality=80, method=4)
                os.replace(tmp, dest)
            return dest, "image/webp"
        except Exception:
            return src, mimetypes.guess_type(str(src))[0] or "image/png"

    def toggle_fav(self, root_key: str, rel_path: str, enabled: bool) -> dict[str, Any]:
        src = self.resolve_item(root_key, rel_path)
        st = src.stat()
        fav_key = f"f:{st.st_size}|{src.name.lower()}"
        self.fav_store.set_fav(fav_key, enabled)
        return {"ok": True, "is_fav": enabled, "fav_key": fav_key}

    def trash_item(self, root_key: str, rel_path: str) -> dict[str, Any]:
        src = self.resolve_item(root_key, rel_path)
        send_to_recycle_bin(src)
        self.invalidate(root_key)
        return {"ok": True, "rel": rel_path}


class QuietThreadingHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 64

    def handle_error(self, request: Any, client_address: Any) -> None:
        exc = sys.exc_info()[1]
        if isinstance(exc, (ConnectionResetError, ConnectionAbortedError, BrokenPipeError, TimeoutError, OSError)):
            return
        super().handle_error(request, client_address)


def _list_recent_batches(out_root: Path, limit: int = 24) -> list[dict[str, Any]]:
    if not out_root.is_dir():
        return []
    dirs = []
    for p in out_root.iterdir():
        if not p.is_dir() or p.name.startswith("00_") or p.name.startswith("_"):
            continue
        try:
            dirs.append((p.stat().st_mtime, p))
        except OSError:
            continue
    dirs.sort(key=lambda x: x[0], reverse=True)
    result = []
    for mtime, p in dirs[:limit]:
        imgs = [f for f in p.iterdir() if f.is_file() and f.suffix.lower() in IMAGE_EXTS]
        result.append(
            {
                "name": p.name,
                "count": len(imgs),
                "mtime": int(mtime * 1000),
                "has_jobs": (p / "_work" / "jobs.json").is_file(),
            }
        )
    return result


def _resolve_within(base: Path, name: str) -> Path:
    base = base.resolve()
    target = (base / name).resolve()
    target.relative_to(base)
    return target


def _resolve_batch_dir(out_root: Path, batch_name: str) -> Path:
    clean = Path(batch_name).name
    if not clean or clean != batch_name or ".." in batch_name:
        raise ValueError("非法批次目录名")
    try:
        target = _resolve_within(out_root, clean)
    except ValueError as exc:
        raise FileNotFoundError("批次目录不存在") from exc
    if not target.is_dir():
        raise FileNotFoundError("批次目录不存在")
    return target


def _list_batch_files(out_root: Path, batch_name: str) -> dict[str, Any]:
    bdir = _resolve_batch_dir(out_root, batch_name)
    files = []
    for f in sorted(bdir.iterdir(), key=lambda x: x.name):
        if f.is_file() and f.suffix.lower() in IMAGE_EXTS:
            st = f.stat()
            files.append(
                {
                    "batch": bdir.name,
                    "file": f.name,
                    "size": st.st_size,
                    "mtime": int(st.st_mtime * 1000),
                    "url": f"/api/batches/image?batch={urllib.parse.quote(bdir.name)}&file={urllib.parse.quote(f.name)}",
                }
            )
    return {"batch": bdir.name, "path": str(bdir), "files": files}


def _open_local_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        os.startfile(str(path))
    else:
        subprocess.Popen(["xdg-open", str(path)])


def make_handler(
    config: ConfigManager,
    preset_store: PresetStore,
    block_store: BlockStore,
    hub: EventHub,
    comfy: ComfyController,
    runner: JobRunner,
    gallery: GalleryManager,
    prefs_store: UiPrefsStore,
    ui_root: Path,
    upload_root: Path,
    refs_root: Path,
    data_root: Path,
    port: int,
):
    static_root = ui_root / "static"

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        timeout = 20

        def log_message(self, fmt: str, *args: Any) -> None:
            return

        def _check_access(self) -> bool:
            ip = self.client_address[0] if self.client_address else ""
            prefixes = config.get().get("allow_ip_prefixes") or []
            if not is_allowed_client(ip, prefixes):
                print(f"[{now_str()}] [BLOCKED] 403 <- {ip} {self.path}", flush=True)
                self._send_json(403, {"error": "访问受限：已启用 IP 白名单，仅允许本机与允许的局域网/私网隧道网段访问"})
                return False
            return True

        def _send_json(self, code: int, obj: Any) -> None:
            body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.close_connection = True
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)

        def _send_empty(self, code: int) -> None:
            self.close_connection = True
            self.send_response(code)
            self.send_header("Content-Length", "0")
            self.send_header("Connection", "close")
            self.end_headers()

        def _send_file(
            self,
            path: Path,
            cache: str = "no-cache",
            head_only: bool = False,
            content_type: str | None = None,
            download_name: str | None = None,
        ) -> None:
            if not path.is_file():
                self._send_json(404, {"error": "Not found"})
                return
            data = path.read_bytes()
            ctype = content_type or mimetypes.guess_type(str(path))[0] or "application/octet-stream"
            if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
                ctype += "; charset=utf-8"
            self.close_connection = True
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", cache)
            if download_name:
                safe_dl = urllib.parse.quote(download_name)
                self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{safe_dl}")
            self.send_header("Connection", "close")
            self.end_headers()
            if not head_only:
                self.wfile.write(data)

        def do_HEAD(self) -> None:
            if not self._check_access():
                return
            path = urllib.parse.urlparse(self.path).path
            if path in ("/", "/index.html"):
                self._send_file(ui_root / "index.html", head_only=True)
                return
            if path in ("/gallery", "/gallery.html"):
                self._send_file(ui_root / "gallery.html", head_only=True)
                return
            if path == "/favicon.ico":
                self._send_empty(204)
                return
            self._send_empty(200)

        def do_OPTIONS(self) -> None:
            if not self._check_access():
                return
            self._send_empty(204)

        def _read_json_body(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0") or "0")
            if length <= 0:
                return {}
            if length > 2 * 1024 * 1024:
                raise ValueError("请求体过大")
            raw = self.rfile.read(length)
            return json.loads(raw.decode("utf-8"))

        def do_GET(self) -> None:
            if not self._check_access():
                return
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            qs = urllib.parse.parse_qs(parsed.query)

            try:
                if path in ("/", "/index.html"):
                    self._send_file(ui_root / "index.html")
                    return
                if path in ("/gallery", "/gallery.html"):
                    self._send_file(ui_root / "gallery.html")
                    return
                if path == "/favicon.ico":
                    self._send_empty(204)
                    return
                if path.startswith("/static/"):
                    rel = path[len("/static/") :]
                    if ".." in rel:
                        self._send_json(403, {"error": "Forbidden"})
                        return
                    try:
                        target = _resolve_within(static_root, rel)
                    except ValueError:
                        self._send_json(403, {"error": "Forbidden"})
                        return
                    self._send_file(target)
                    return

                if path == "/api/config":
                    self._send_json(
                        200,
                        {
                            "version": __version__,
                            "frozen": is_frozen(),
                            "data_root": str(data_root),
                            "presets_file": str(preset_store.path),
                            "config": config.get(),
                        },
                    )
                    return

                if path == "/api/meta":
                    refresh = qs.get("refresh", ["0"])[0] == "1"
                    self._send_json(200, preset_store.get(refresh=refresh))
                    return

                if path == "/api/blocks":
                    refresh = qs.get("refresh", ["0"])[0] == "1"
                    self._send_json(200, block_store.get_public_payload(refresh=refresh))
                    return

                if path == "/api/blocks/loras":
                    try:
                        loras = comfy.get_models().get("loras") or []
                    except Exception:
                        loras = []
                    self._send_json(200, {"ok": True, "loras": loras})
                    return

                if path == "/api/blocks/pack/export":
                    pack_id = qs.get("pack_id", [""])[0]
                    fname, pack_data = block_store.export_pack(pack_id)
                    raw_bytes = json.dumps(pack_data, ensure_ascii=False, indent=2).encode("utf-8")
                    self.close_connection = True
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json; charset=utf-8")
                    self.send_header("Content-Length", str(len(raw_bytes)))
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{urllib.parse.quote(fname)}")
                    self.send_header("Connection", "close")
                    self.end_headers()
                    self.wfile.write(raw_bytes)
                    return

                if path == "/api/prefs":
                    self._send_json(200, prefs_store.get())
                    return

                if path == "/api/network":
                    prefixes = config.get().get("allow_ip_prefixes") or []
                    self._send_json(200, {"port": port, "urls": get_network_urls(port, prefixes)})
                    return

                if path == "/api/comfy/status":
                    self._send_json(200, comfy.get_status())
                    return

                if path == "/api/comfy/models":
                    self._send_json(200, comfy.get_models())
                    return

                if path == "/api/run/state":
                    self._send_json(200, runner.snapshot())
                    return

                if path == "/api/refs":
                    items = []
                    for src, folder in (("uploads", upload_root), ("refs", refs_root)):
                        if folder.is_dir():
                            for f in sorted(folder.iterdir(), key=lambda x: x.stat().st_mtime, reverse=True):
                                if f.is_file() and f.suffix.lower() in IMAGE_EXTS:
                                    items.append(
                                        {
                                            "src": src,
                                            "name": f.name,
                                            "size": f.stat().st_size,
                                            "url": f"/api/refs/file?src={src}&name={urllib.parse.quote(f.name)}",
                                        }
                                    )
                    self._send_json(200, {"items": items[:40]})
                    return

                if path == "/api/refs/file":
                    src = qs.get("src", ["uploads"])[0]
                    name = Path(qs.get("name", [""])[0]).name
                    base = refs_root if src == "refs" else upload_root
                    try:
                        cand = _resolve_within(base, name)
                    except ValueError:
                        self._send_json(404, {"error": "Not found"})
                        return
                    if not name or cand.suffix.lower() not in IMAGE_EXTS:
                        self._send_json(404, {"error": "Not found"})
                        return
                    self._send_file(cand, cache="public, max-age=300")
                    return

                if path == "/api/batches":
                    self._send_json(200, {"batches": _list_recent_batches(config.output_path())})
                    return

                if path == "/api/batches/files":
                    bname = qs.get("batch", [""])[0]
                    self._send_json(200, _list_batch_files(config.output_path(), bname))
                    return

                if path == "/api/batches/image":
                    bname = qs.get("batch", [""])[0]
                    fname = Path(qs.get("file", [""])[0]).name
                    bdir = _resolve_batch_dir(config.output_path(), bname)
                    try:
                        cand = _resolve_within(bdir, fname)
                    except ValueError:
                        self._send_json(404, {"error": "Not found"})
                        return
                    if not fname or cand.suffix.lower() not in IMAGE_EXTS:
                        self._send_json(404, {"error": "Not found"})
                        return
                    self._send_file(cand, cache="public, max-age=3600")
                    return

                if path == "/api/batches/meta":
                    bname = qs.get("batch", [""])[0]
                    fname = Path(qs.get("file", [""])[0]).name
                    bdir = _resolve_batch_dir(config.output_path(), bname)
                    try:
                        cand = _resolve_within(bdir, fname)
                    except ValueError:
                        self._send_json(404, {"error": "Not found"})
                        return
                    if not fname or not cand.is_file():
                        self._send_json(404, {"error": "Not found"})
                        return
                    meta_out = extract_png_metadata(cand)
                    meta_out["abs_path"] = str(cand)
                    self._send_json(200, meta_out)
                    return

                if path == "/api/gallery/folders":
                    root_key = qs.get("root", ["out"])[0]
                    refresh = qs.get("refresh", ["0"])[0] == "1"
                    self._send_json(200, gallery.get_folders(root_key, force=refresh))
                    return

                if path == "/api/gallery/live_sig":
                    root_key = qs.get("root", ["out"])[0]
                    self._send_json(200, gallery.get_live_signature(root_key))
                    return

                if path == "/api/gallery/items":
                    self._send_json(
                        200,
                        gallery.query_items(
                            root_key=qs.get("root", ["out"])[0],
                            folder=qs.get("folder", [""])[0],
                            char=qs.get("char", [""])[0],
                            theme=qs.get("theme", [""])[0],
                            q=qs.get("q", [""])[0],
                            fav_only=qs.get("fav", ["0"])[0] == "1",
                            sort=qs.get("sort", ["newest"])[0],
                            page=int(qs.get("page", ["1"])[0] or "1"),
                            page_size=int(qs.get("page_size", ["48"])[0] or "48"),
                            force=qs.get("refresh", ["0"])[0] == "1",
                        ),
                    )
                    return

                if path == "/api/gallery/mark_loc":
                    self._send_json(
                        200,
                        gallery.locate_mark(
                            root_key=qs.get("root", ["out"])[0],
                            folder=qs.get("folder", [""])[0],
                            char=qs.get("char", [""])[0],
                            theme=qs.get("theme", [""])[0],
                            q=qs.get("q", [""])[0],
                            fav_only=qs.get("fav", ["0"])[0] == "1",
                            sort=qs.get("sort", ["newest"])[0],
                            page_size=int(qs.get("page_size", ["48"])[0] or "48"),
                        ),
                    )
                    return

                if path == "/api/gallery/thumb":
                    root_key = qs.get("root", ["out"])[0]
                    rel = qs.get("rel", [""])[0]
                    tpath, ctype = gallery.get_thumbnail(root_key, rel)
                    self._send_file(tpath, cache="public, max-age=86400", content_type=ctype)
                    return

                if path == "/api/gallery/file":
                    root_key = qs.get("root", ["out"])[0]
                    rel = qs.get("rel", [""])[0]
                    dl = qs.get("download", ["0"])[0] == "1"
                    src = gallery.resolve_item(root_key, rel)
                    self._send_file(
                        src,
                        cache="public, max-age=3600",
                        download_name=src.name if dl else None,
                    )
                    return

                if path == "/api/gallery/meta":
                    root_key = qs.get("root", ["out"])[0]
                    rel = qs.get("rel", [""])[0]
                    src = gallery.resolve_item(root_key, rel)
                    meta_out = extract_png_metadata(src)
                    meta_out["abs_path"] = str(src)
                    self._send_json(200, meta_out)
                    return

                if path == "/api/stream":
                    self.connection.settimeout(None)
                    self.close_connection = True
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                    self.send_header("Cache-Control", "no-cache")
                    self.send_header("Connection", "keep-alive")
                    self.send_header("X-Accel-Buffering", "no")
                    self.end_headers()

                    q = hub.subscribe()
                    try:
                        init_msg = f"event: state\ndata: {json.dumps(runner.snapshot(), ensure_ascii=False)}\n\n"
                        self.wfile.write(init_msg.encode("utf-8"))
                        self.wfile.flush()
                        while True:
                            try:
                                ev, data = q.get(timeout=15)
                                msg = f"event: {ev}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
                                self.wfile.write(msg.encode("utf-8"))
                                self.wfile.flush()
                            except queue.Empty:
                                self.wfile.write(b": keepalive\n\n")
                                self.wfile.flush()
                    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                        pass
                    finally:
                        hub.unsubscribe(q)
                    return

                self._send_json(404, {"error": f"Unknown route: {path}"})
            except FileNotFoundError as exc:
                self._send_json(404, {"error": str(exc)})
            except ValueError as exc:
                self._send_json(400, {"error": str(exc)})
            except Exception as exc:
                self._send_json(500, {"error": str(exc)})

        def do_POST(self) -> None:
            if not self._check_access():
                return
            origin = self.headers.get("Origin")
            if origin is not None and not _is_same_origin(origin, self.headers.get("Host", "")):
                self._send_json(403, {"error": "禁止跨站请求（Origin 与 Host 不一致）"})
                return
            is_local = self.client_address[0] in ("127.0.0.1", "::1")
            path = urllib.parse.urlparse(self.path).path

            try:
                if path == "/api/config":
                    payload = self._read_json_body()
                    host_fields = {"comfy_start_cmd", "output_dir", "archive_dir", "allow_ip_prefixes"}
                    if not is_local and host_fields.intersection(payload):
                        self._send_json(403, {"error": "仅允许本机修改宿主机路径与启动命令"})
                        return
                    updated = config.update(payload)
                    gallery.invalidate()
                    self._send_json(200, {"ok": True, "config": updated})
                    return

                if path == "/api/presets/char":
                    payload = self._read_json_body()
                    meta = preset_store.upsert_character(payload)
                    self._send_json(200, {"ok": True, "meta": meta})
                    return

                if path == "/api/presets/char/delete":
                    payload = self._read_json_body()
                    meta = preset_store.delete_character(str(payload.get("key") or ""))
                    self._send_json(200, {"ok": True, "meta": meta})
                    return

                if path == "/api/presets/theme":
                    payload = self._read_json_body()
                    meta = preset_store.upsert_theme(payload)
                    self._send_json(200, {"ok": True, "meta": meta})
                    return

                if path == "/api/presets/theme/delete":
                    payload = self._read_json_body()
                    meta = preset_store.delete_theme(str(payload.get("key") or ""))
                    self._send_json(200, {"ok": True, "meta": meta})
                    return

                if path == "/api/blocks/preview":
                    payload = self._read_json_body()
                    cat = block_store.get_catalog()
                    bmap = cat["block_map"]
                    presets_raw = preset_store.get_raw()
                    chars_map = presets_raw.get("chars") or {}
                    bodies_map = presets_raw.get("bodies") or {}
                    req_chars = payload.get("chars") or []
                    char_key = str(req_chars[0]).strip() if isinstance(req_chars, list) and req_chars else ""
                    ch = chars_map.get(char_key) or (next(iter(chars_map.values()), {}) if chars_map else {})
                    sfw_only = bool(payload.get("sfw", False))
                    body_key = str(payload.get("body") or "").strip() or (
                        "sfw" if sfw_only and "sfw" in bodies_map else str(ch.get("body") or "standard")
                    )
                    bp = bodies_map.get(body_key) or {}
                    sel_ids = [str(x).strip() for x in (payload.get("selected") or []) if str(x).strip()]
                    chosen_objs = [bmap[bid] for bid in sel_ids if bid in bmap]
                    confs = evaluate_selection_conflicts(sel_ids, bmap)
                    drop_raw = payload.get("drop", "")
                    drops = (
                        [str(x).strip() for x in drop_raw if str(x).strip()]
                        if isinstance(drop_raw, list)
                        else [x.strip() for x in str(drop_raw or "").split(",") if x.strip()]
                    )
                    try:
                        avail_loras = comfy.get_models().get("loras") or []
                    except Exception:
                        avail_loras = []
                    raw_ov = payload.get("lora_overrides") or {}
                    lora_overrides: dict[str, float] = {}
                    if isinstance(raw_ov, dict):
                        for k, v in raw_ov.items():
                            try:
                                lora_overrides[str(k).strip()] = max(-2.0, min(2.0, float(v)))
                            except (TypeError, ValueError):
                                pass
                    compiled = compile_block_prompt(
                        ch,
                        bp,
                        chosen_objs,
                        presets_raw,
                        extra_pos=str(payload.get("extra_pos") or "").strip(),
                        extra_neg=str(payload.get("extra_neg") or "").strip(),
                        safety_base=bool(payload.get("safety_base", True)),
                        drops=drops,
                        sfw_only=sfw_only,
                        available_loras=avail_loras if avail_loras else None,
                        lora_overrides=lora_overrides,
                    )
                    self._send_json(200, {"ok": True, "conflicts": confs, **compiled})
                    return

                if path == "/api/blocks/validate":
                    payload = self._read_json_body()
                    pack_obj = payload.get("pack", payload) if isinstance(payload, dict) and "pack" in payload else payload
                    try:
                        avail_loras = comfy.get_models().get("loras") or []
                    except Exception:
                        avail_loras = []
                    self._send_json(200, block_store.validate_pack(pack_obj, available_loras=avail_loras if avail_loras else None))
                    return

                if path == "/api/blocks/pack/import":
                    payload = self._read_json_body()
                    pack_obj = payload.get("pack", payload) if isinstance(payload, dict) and "pack" in payload else payload
                    try:
                        avail_loras = comfy.get_models().get("loras") or []
                    except Exception:
                        avail_loras = []
                    self._send_json(200, block_store.import_pack(pack_obj, available_loras=avail_loras if avail_loras else None))
                    return

                if path == "/api/blocks/pack/toggle":
                    payload = self._read_json_body()
                    self._send_json(
                        200,
                        block_store.toggle_pack(str(payload.get("pack_id") or ""), bool(payload.get("enabled", True))),
                    )
                    return

                if path == "/api/blocks/pack/delete":
                    payload = self._read_json_body()
                    self._send_json(200, block_store.delete_pack(str(payload.get("pack_id") or "")))
                    return

                if path == "/api/blocks/item":
                    payload = self._read_json_body()
                    self._send_json(200, block_store.upsert_custom_block(payload))
                    return

                if path == "/api/blocks/item/delete":
                    payload = self._read_json_body()
                    self._send_json(200, block_store.delete_custom_block(str(payload.get("id") or "")))
                    return

                if path == "/api/system/open_dir":
                    payload = self._read_json_body()
                    which = str(payload.get("which") or "output").strip()
                    if which == "output":
                        target = config.output_path()
                    elif which == "presets":
                        target = preset_store.path.parent
                    elif which == "block_packs":
                        target = block_store.packs_dir
                    elif which == "data":
                        target = data_root
                    else:
                        raise ValueError("不支持打开的目录类型")
                    _open_local_dir(target)
                    self._send_json(200, {"ok": True, "path": str(target)})
                    return

                if path == "/api/comfy/start":
                    if not is_local:
                        self._send_json(403, {"error": "仅允许本机启动 ComfyUI"})
                        return
                    self._send_json(200, comfy.start())
                    return

                if path == "/api/comfy/stop":
                    self._send_json(200, comfy.stop())
                    return

                if path == "/api/gallery/fav":
                    payload = self._read_json_body()
                    self._send_json(
                        200,
                        gallery.toggle_fav(
                            str(payload.get("root") or "out"),
                            str(payload.get("rel") or ""),
                            bool(payload.get("fav", True)),
                        ),
                    )
                    return

                if path == "/api/gallery/mark":
                    payload = self._read_json_body()
                    self._send_json(
                        200,
                        gallery.set_mark(
                            str(payload.get("root") or "out"),
                            str(payload.get("rel") or ""),
                            clear=bool(payload.get("clear", False)) or payload.get("mark") is False,
                        ),
                    )
                    return

                if path == "/api/refine":
                    payload = self._read_json_body()
                    root_key = str(payload.get("root") or "out")
                    rel = str(payload.get("rel") or "")
                    denoise = float(payload.get("hires_denoise", 0.45) or 0.45)
                    dry_run = bool(payload.get("dry_run", False))
                    mode = str(payload.get("mode") or "auto").strip().lower()
                    if mode not in ("auto", "rerun", "reroll"):
                        mode = "auto"
                    src = gallery.resolve_item(root_key, rel)
                    res = runner.start_refine(src, hires_denoise=denoise, dry_run=dry_run, mode=mode)
                    self._send_json(
                        200,
                        {
                            "ok": True,
                            "queued": res["queued"],
                            "queue_pos": res["queue_pos"],
                            "queue_len": res["queue_len"],
                            "state": res["state"],
                            "file": src.name,
                            "mode": mode,
                        },
                    )
                    return

                if path == "/api/gallery/trash":
                    payload = self._read_json_body()
                    self._send_json(
                        200,
                        gallery.trash_item(
                            str(payload.get("root") or "out"),
                            str(payload.get("rel") or ""),
                        ),
                    )
                    return

                if path == "/api/prefs/fav":
                    payload = self._read_json_body()
                    self._send_json(
                        200,
                        prefs_store.set_fav(
                            str(payload.get("kind") or ""),
                            str(payload.get("key") or ""),
                            bool(payload.get("fav", True)),
                        ),
                    )
                    return

                if path == "/api/run/start":
                    payload = self._read_json_body()
                    snap = runner.start(payload)
                    self._send_json(200, {"ok": True, "state": snap})
                    return

                if path == "/api/run/stop":
                    self._send_json(200, runner.stop())
                    return

                if path == "/api/refs/upload":
                    length = int(self.headers.get("Content-Length", "0") or "0")
                    if length <= 0 or length > 25 * 1024 * 1024:
                        raise ValueError("上传文件大小需在 1B ~ 25MB 之间")
                    raw_name = urllib.parse.unquote(self.headers.get("X-Filename", "sketch.png"))
                    safe = sanitize_filename(raw_name)
                    stamp = time.strftime("%Y%m%d_%H%M%S")
                    final_name = f"cn_{stamp}_{safe}"
                    dest = upload_root / final_name
                    dest.write_bytes(self.rfile.read(length))
                    self._send_json(
                        200,
                        {
                            "ok": True,
                            "src": "uploads",
                            "name": final_name,
                            "url": f"/api/refs/file?src=uploads&name={urllib.parse.quote(final_name)}",
                        },
                    )
                    return

                self._send_json(404, {"error": f"Unknown route: {path}"})
            except ValueError as exc:
                self._send_json(400, {"error": str(exc)})
            except RecycleBinUnavailableError as exc:
                self._send_json(501, {"error": str(exc)})
            except RuntimeError as exc:
                self._send_json(409, {"error": str(exc)})
            except Exception as exc:
                self._send_json(500, {"error": str(exc)})

    return Handler


def create_app_server(
    host: str = "0.0.0.0",
    port: int | None = None,
    strict_port: bool = False,
    data_root: Path | None = None,
) -> tuple[QuietThreadingHTTPServer, int, dict[str, Any]]:
    """Build and bind the HTTP/SSE server; reusable by both CLI and Windows Tray app."""
    droot = data_root or get_data_root()
    ui_root = get_ui_root()
    upload_root = droot / "_uploads"
    refs_root = droot / "refs"
    thumb_root = droot / "_thumb_cache"
    for p in (upload_root, refs_root, thumb_root):
        p.mkdir(parents=True, exist_ok=True)

    config = ConfigManager(droot / "config.json")
    preset_store = PresetStore(config, droot / "presets" / "presets.json")
    block_store = BlockStore(droot / "presets" / "block_packs", preset_store)
    hub = EventHub()
    comfy = ComfyController(config)
    runner = JobRunner(config, preset_store, block_store, hub, comfy, upload_root, refs_root)
    fav_store = FavStore(droot / "gallery_favs.json")
    gallery = GalleryManager(config, preset_store, fav_store, thumb_root)
    prefs_store = UiPrefsStore(droot / "ui_prefs.json")

    start_port = port if port is not None else int(config.get().get("port", 8192))
    port_range = [start_port] if strict_port else list(range(start_port, start_port + 20))

    httpd: QuietThreadingHTTPServer | None = None
    bound_port = start_port
    for p in port_range:
        try:
            handler_cls = make_handler(
                config=config,
                preset_store=preset_store,
                block_store=block_store,
                hub=hub,
                comfy=comfy,
                runner=runner,
                gallery=gallery,
                prefs_store=prefs_store,
                ui_root=ui_root,
                upload_root=upload_root,
                refs_root=refs_root,
                data_root=droot,
                port=p,
            )
            httpd = QuietThreadingHTTPServer((host, p), handler_cls)
            bound_port = p
            break
        except OSError:
            continue

    if httpd is None:
        raise OSError(f"无法绑定端口 {start_port}" + ("" if strict_port else f"..{start_port + 19}"))

    ctx = {
        "config": config,
        "preset_store": preset_store,
        "block_store": block_store,
        "hub": hub,
        "comfy": comfy,
        "runner": runner,
        "gallery": gallery,
        "prefs_store": prefs_store,
        "data_root": droot,
    }
    return httpd, bound_port, ctx


def main() -> int:
    parser = argparse.ArgumentParser(description=f"{APP_NAME} v{__version__} Web Console")
    parser.add_argument("--host", default="0.0.0.0", help="监听地址（默认 0.0.0.0）")
    parser.add_argument("--port", type=int, default=None, help="监听端口（默认读取 config.json，初始 8192）")
    parser.add_argument("--no-browser", action="store_true", help="不自动打开浏览器")
    parser.add_argument("--strict-port", action="store_true", help="仅绑定指定端口，若被占用则直接退出")
    args = parser.parse_args()

    try:
        httpd, bound_port, ctx = create_app_server(
            host=args.host,
            port=args.port,
            strict_port=args.strict_port,
        )
    except OSError as exc:
        print(f"[INFO/ERROR] {exc}", file=sys.stderr)
        return 0 if args.strict_port else 1

    cfg = ctx["config"].get()
    urls = get_network_urls(bound_port, cfg.get("allow_ip_prefixes") or [])
    print("=" * 56)
    print(f"  {APP_NAME} v{__version__} — Web Console Started")
    print(f"  数据目录           : {ctx['data_root']}")
    for u in urls:
        print(f"  {u['label']:<18} : {u['url']}")
    print("  按 Ctrl+C 关闭")
    print("=" * 56, flush=True)

    if not args.no_browser and cfg.get("auto_open_browser", True):
        threading.Timer(0.6, lambda: webbrowser.open(f"http://127.0.0.1:{bound_port}/")).start()

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n正在关闭出图控制台...")
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
