#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ComfyUI Batch Studio — Standalone Web Console & Remote Gallery Backend
零第三方依赖（仅 Python 标准库），支持：
- Localhost + LAN / Private Mesh VPN (EasyTier, Tailscale, ZeroTier, frp) remote access
- 动态读取 chars.ps1 / themes.ps1 / body-profiles.ps1 词表
- 安全参数校验 + 单卡互斥执行 gen-system/gen.ps1
- SSE 实时日志流、进度追踪、本批出图实时推送与 PNG 元数据解析
- ControlNet 参考图上传 / 复用（refs/）
- ComfyUI 状态探活与安全启停（严防重复启动）
- 同端口远程图库（/gallery）与可选 WebP 缩略图缓存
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
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
import zlib
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

try:
    from PIL import Image as PILImage
except Exception:
    PILImage = None

AI_ROOT = Path(os.environ.get("COMFY_STUDIO_ROOT", str(Path(__file__).resolve().parent.parent)))
UI_ROOT = Path(__file__).resolve().parent
STATIC_ROOT = UI_ROOT / "static"
UPLOAD_ROOT = UI_ROOT / "_uploads"
TMP_ROOT = UI_ROOT / "_tmp"
THUMB_CACHE_ROOT = UI_ROOT / "_thumb_cache"
OUT_ROOT = AI_ROOT / "out"
ARCHIVE_ROOT = Path(os.environ.get("COMFY_STUDIO_ARCHIVE", str(AI_ROOT / "archive")))
REFS_ROOT = AI_ROOT / "refs"
GLOBAL_FAV_PATH = Path.home() / ".comfy_studio_gallery_favs.json"
UI_PREFS_PATH = Path.home() / ".comfy_studio_ui_prefs.json"
EXPORT_META_PS1 = UI_ROOT / "export_meta.ps1"
RUN_GEN_PS1 = UI_ROOT / "run_gen.ps1"
COMFY_URL = "http://127.0.0.1:8188"
GALLERY_PORT = 8190

GALLERY_ROOTS: dict[str, Path] = {
    "out": OUT_ROOT,
    "archive": ARCHIVE_ROOT,
}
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

UPLOAD_ROOT.mkdir(parents=True, exist_ok=True)
TMP_ROOT.mkdir(parents=True, exist_ok=True)
THUMB_CACHE_ROOT.mkdir(parents=True, exist_ok=True)


ALLOWED_IP_PREFIXES = tuple(
    p.strip()
    for p in os.environ.get("UI_ALLOW_PREFIXES", "192.168.,10.,172.16.,100.").split(",")
    if p.strip()
)


def is_allowed_client(ip: str) -> bool:
    """IP whitelist: allows localhost + configured LAN/private-tunnel prefixes (UI_ALLOW_PREFIXES)."""
    raw = (ip or "").strip().lower()
    if raw.startswith("::ffff:"):
        raw = raw[7:]
    if raw in ("127.0.0.1", "::1", "localhost"):
        return True
    if "*" in ALLOWED_IP_PREFIXES:
        return True
    return any(raw.startswith(prefix) for prefix in ALLOWED_IP_PREFIXES)


def now_str() -> str:
    return time.strftime("%H:%M:%S")


def sanitize_filename(name: str) -> str:
    base = Path(name).name
    stem = re.sub(r"[^0-9A-Za-z._-]", "_", Path(base).stem).strip("._") or "ref"
    ext = Path(base).suffix.lower()
    if ext not in IMAGE_EXTS:
        ext = ".png"
    return f"{stem[:48]}{ext}"


def get_network_urls(port: int) -> list[dict[str, str]]:
    """Return localhost + detected LAN/private-tunnel IPv4 URLs matching UI_ALLOW_PREFIXES."""
    urls: list[dict[str, str]] = [
        {"label": "电脑本机 · 出图控制台", "url": f"http://127.0.0.1:{port}/", "kind": "local"},
        {"label": "电脑本机 · 远程图库", "url": f"http://127.0.0.1:{port}/gallery", "kind": "local_gallery"},
    ]
    found_ips: list[str] = []
    try:
        ps_cmd = (
            "Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue | "
            "Where-Object { $_.IPAddress -notlike '127.*' -and $_.IPAddress -notlike '169.254.*' "
            "-and $_.IPAddress -notlike '198.18.*' } | "
            "Select-Object -ExpandProperty IPAddress"
        )
        res = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_cmd],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=4,
        )
        for line in res.stdout.splitlines():
            ip = line.strip()
            if ip and is_allowed_client(ip) and ip not in found_ips:
                found_ips.append(ip)
    except Exception:
        pass
    remote_urls: list[dict[str, str]] = []
    for ip in found_ips[:2]:
        remote_urls.append(
            {"label": f"局域网 / 隧道 · 出图控制台 ({ip})", "url": f"http://{ip}:{port}/", "kind": "lan"}
        )
        remote_urls.append(
            {"label": f"局域网 / 隧道 · 远程图库 ({ip})", "url": f"http://{ip}:{port}/gallery", "kind": "lan"}
        )
    return remote_urls + urls


def extract_png_metadata(path: Path) -> dict[str, Any]:
    """Pure-Python PNG tEXt/iTXt parser (zero Pillow dependency)."""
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
                    f.read(4)  # CRC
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
                                            if comp_flag == 1:
                                                v = zlib.decompress(payload).decode("utf-8", errors="replace")
                                            else:
                                                v = payload.decode("utf-8", errors="replace")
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
                loras = []
                for lid in ("20", "22", "24"):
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
                    "seed": n3.get("seed"),
                    "steps": n3.get("steps"),
                    "cfg": n3.get("cfg"),
                    "sampler": n3.get("sampler_name"),
                    "scheduler": n3.get("scheduler"),
                    "width": n5.get("width"),
                    "height": n5.get("height"),
                    "hires": bool(n31),
                    "hires_denoise": n31.get("denoise") if n31 else None,
                    "loras": loras,
                }
        except Exception:
            pass
    return {"parsed": parsed, "has_prompt": "prompt" in info}


class MetaStore:
    WATCH_FILES = (
        AI_ROOT / "gen-system" / "chars.ps1",
        AI_ROOT / "gen-system" / "chars_auto.ps1",
        AI_ROOT / "gen-system" / "themes.ps1",
        AI_ROOT / "gen-system" / "body-profiles.ps1",
        AI_ROOT / "gen-system" / "操作手册.md",
    )

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._data: dict[str, Any] | None = None
        self._sig: tuple[tuple[int, int], ...] | None = None

    def _signature(self) -> tuple[tuple[int, int], ...]:
        sig = []
        for p in self.WATCH_FILES:
            try:
                st = p.stat()
                sig.append((st.st_mtime_ns, st.st_size))
            except OSError:
                sig.append((0, 0))
        return tuple(sig)

    def get(self, refresh: bool = False) -> dict[str, Any]:
        with self._lock:
            cur_sig = self._signature()
            if self._data is not None and not refresh and cur_sig == self._sig:
                return self._data
            res = subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    str(EXPORT_META_PS1),
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
            )
            if res.returncode != 0:
                raise RuntimeError(f"export_meta.ps1 failed ({res.returncode}): {res.stderr.strip() or res.stdout.strip()}")
            text = res.stdout.strip()
            # In case PowerShell printed anything before JSON, locate first '{'
            idx = text.find("{")
            if idx == -1:
                raise RuntimeError(f"Invalid metadata output: {text[:200]}")
            self._data = json.loads(text[idx:])
            self._sig = cur_sig
            return self._data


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
    def _http_json(self, path: str, method: str = "GET", body: dict[str, Any] | None = None, timeout: float = 2.5) -> Any:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(
            f"{COMFY_URL}{path}",
            data=data,
            method=method,
            headers={"Content-Type": "application/json"} if data is not None else {},
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return json.loads(raw) if raw.strip() else {}

    def get_status(self) -> dict[str, Any]:
        # Fast path: check ComfyUI API directly first
        try:
            stats = self._http_json("/system_stats", timeout=1.8)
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
                "version": sys_info.get("comfyui_version", ""),
                "gpu_name": gpu.get("name", ""),
                "vram_total_gb": round(vram_total / (1024**3), 2) if vram_total else None,
                "vram_used_gb": round((vram_total - vram_free) / (1024**3), 2) if vram_total else None,
                "queue_running": len(qinfo.get("queue_running", [])),
                "queue_pending": len(qinfo.get("queue_pending", [])),
            }
        except Exception:
            pass

        # Slow path: inspect process & port to distinguish down vs starting vs alien
        try:
            ps = (
                "$p=@(Get-CimInstance Win32_Process -Filter \"Name='pythonw.exe'\" -ErrorAction SilentlyContinue | "
                "Where-Object { $_.CommandLine -like '*ComfyUI\\main.py*' });"
                "$l=@(Get-NetTCPConnection -LocalPort 8188 -State Listen -ErrorAction SilentlyContinue);"
                "@{proc=$p.Count;pids=($p.ProcessId -join ',');listen=$l.Count;owner=($l.OwningProcess -join ',')} | ConvertTo-Json -Compress"
            )
            res = subprocess.run(
                ["powershell", "-NoProfile", "-Command", ps],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=6,
            )
            info = json.loads(res.stdout.strip()) if res.stdout.strip().startswith("{") else {}
            proc_n = int(info.get("proc", 0) or 0)
            listen_n = int(info.get("listen", 0) or 0)
            if proc_n > 0:
                return {
                    "state": "starting",
                    "label": "启动中",
                    "pids": info.get("pids", ""),
                    "detail": "正在加载 6.4GB 底模，请勿重复拉起",
                }
            if listen_n > 0:
                return {
                    "state": "alien",
                    "label": "端口异常",
                    "owner": info.get("owner", ""),
                    "detail": f"8188 端口被非 ComfyUI 进程占用 (PID {info.get('owner', '?')})",
                }
            return {"state": "down", "label": "未启动", "detail": "可点击一键拉起服务"}
        except Exception as exc:
            return {"state": "down", "label": "未启动", "detail": str(exc)}

    def start(self) -> dict[str, Any]:
        st = self.get_status()
        if st["state"] == "ok":
            return {"ok": True, "message": "ComfyUI 已在运行中", "status": st}
        if st["state"] == "starting":
            return {"ok": False, "message": "ComfyUI 正在启动加载模型，禁止重复拉起（防止双实例抢显存）", "status": st}
        if st["state"] == "alien":
            return {"ok": False, "message": st.get("detail", "8188 端口被占用"), "status": st}
        res = subprocess.run(
            ["schtasks", "/run", "/tn", os.environ.get("COMFY_AUTOSTART_TASK", "ComfyUI_AutoStart")],
            capture_output=True,
            text=True,
            encoding="gbk",
            errors="replace",
            timeout=10,
        )
        if res.returncode != 0:
            return {"ok": False, "message": f"拉起失败: {(res.stderr or res.stdout).strip()}"}
        return {"ok": True, "message": "已通过计划任务拉起 ComfyUI，热启约 25s / 冷启约 70-90s"}

    def stop(self) -> dict[str, Any]:
        ps = (
            "$procs=@(Get-CimInstance Win32_Process -Filter \"Name='pythonw.exe'\" -ErrorAction SilentlyContinue | "
            "Where-Object { $_.CommandLine -like '*ComfyUI\\main.py*' });"
            "foreach($p in $procs){ Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue };"
            "Write-Output $procs.Count"
        )
        res = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
        )
        cnt = res.stdout.strip()
        return {"ok": True, "message": f"已停止 {cnt or 0} 个 ComfyUI pythonw 进程"}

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
    RE_JOBS_PATH = re.compile(r"作业表:\s*(.+?\\_work\\jobs\.json)", re.IGNORECASE)
    RE_OUT_PATH = re.compile(r"输出:\s*([A-Za-z]:\\.+?out\\.+)", re.IGNORECASE)
    RE_PROGRESS = re.compile(r"(?:^|\s)(\d+)/(\d+)\s+([^\s]+\.png)\s+(\d+)s\s+", re.IGNORECASE)
    RE_DRY = re.compile(r"DRY\s+(\d+)/(\d+)\s+([^\s]+)\s+", re.IGNORECASE)

    def __init__(self, meta_store: MetaStore, hub: EventHub, comfy: ComfyController) -> None:
        self.meta_store = meta_store
        self.hub = hub
        self.comfy = comfy
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[str] | None = None
        self._stop_requested = False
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
            return {
                "running": self._state["running"],
                "mode": self._state["mode"],
                "stop_mode": self._state["stop_mode"],
                "stop_time": self._state["stop_time"],
                "stop_at": self._state["stop_at"],
                "started_at": self._state["started_at"],
                "finished_at": self._state["finished_at"],
                "exit_code": self._state["exit_code"],
                "total": self._state["total"],
                "done": self._state["done"],
                "batch_dir": self._state["batch_dir"],
                "batch_name": self._state["batch_name"],
                "command_preview": self._state["command_preview"],
                "logs": list(self._state["logs"][-200:]),
                "images": list(self._state["images"]),
                "dry_jobs": list(self._state["dry_jobs"]),
                "error": self._state["error"],
            }

    def validate_and_build(self, payload: dict[str, Any]) -> tuple[dict[str, Any], str, dict[str, Any]]:
        meta = self.meta_store.get()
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

        theme_mode = str(payload.get("theme_mode") or "pick").strip()
        if theme_mode == "roulette":
            themes = ["roulette"]
        else:
            themes = [str(x).strip() for x in (payload.get("themes") or []) if str(x).strip()]
            if not themes:
                themes = ["mixed"]
            bad_themes = [t for t in themes if t != "roulette" and t not in valid_themes]
            if bad_themes:
                raise ValueError(f"包含未知主题键名: {', '.join(bad_themes)}")

        scene_mode = str(payload.get("scene_mode") or "default").strip()
        scenes: list[str] = []
        if scene_mode == "roulette":
            scenes = ["roulette"]
        elif scene_mode == "pick":
            scenes = [str(x).strip() for x in (payload.get("scenes") or []) if str(x).strip()]
            bad_scenes = [s for s in scenes if s != "roulette" and s not in valid_scenes]
            if bad_scenes:
                raise ValueError(f"包含未知场景键名: {', '.join(bad_scenes)}")

        skip_hires = bool(payload.get("skip_hires", False))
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
                    raise ValueError("定时时长必须在 1 ~ 1439 分钟（23 小时 59 分）之间")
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
            rate = 5.0 if skip_hires else 2.5
            auto_count = max(20, min(2000, int(math.ceil(rem_min * rate))))
            count = min(auto_count, 6) if dry_run else auto_count
        else:
            count = int(payload.get("count", 6))
            if count < 1 or count > 2000:
                raise ValueError("张数 Count 必须在 1 ~ 2000 之间")
            stop_time = str(payload.get("stop_time") or "").strip()
            if stop_time and not re.match(r"^(?:[01]\d|2[0-3]):[0-5]\d$", stop_time):
                raise ValueError("定时停止格式必须为 HH:mm（如 08:55）")

        seed_raw = payload.get("seed", -1)
        seed = -1 if seed_raw in ("", None) else int(seed_raw)
        if seed < -1 or seed > 2147483646:
            raise ValueError("Seed 必须为 -1（随机）或 0 ~ 2147483646")

        sfw = bool(payload.get("sfw", False))
        body = str(payload.get("body") or "").strip()
        if body and body not in valid_bodies:
            raise ValueError(f"未知体态档位: {body}")
        if sfw and body and body != "sfw":
            raise ValueError("SFW 非性化模式与自定义体态档互斥，请将体态档留空或设为默认")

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

        ref_spec = payload.get("ref")
        if isinstance(ref_spec, dict) and ref_spec.get("name"):
            src = str(ref_spec.get("src") or "uploads")
            fname = Path(str(ref_spec["name"])).name
            base_dir = REFS_ROOT if src == "refs" else UPLOAD_ROOT
            cand = (base_dir / fname).resolve()
            if not str(cand).startswith(str(base_dir.resolve())) or not cand.is_file():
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
            "themes": themes,
            "scenes": scenes,
            "count": count,
            "seed": seed,
            "stop_time": stop_time,
            "dry_run": dry_run,
            "skip_hires": skip_hires,
            "body": body,
            "drop": drops,
            "sfw": sfw,
            "ref": ref_path,
            "cn_type": cn_type,
            "cn_strength": cn_strength,
            "cn_end": cn_end,
            "cfg": cfg_val,
            "hires_denoise": hires_denoise,
            "lora_str": lora_str,
        }

        cmd_parts = [str(AI_ROOT / "gen.ps1"), "-Char", ",".join(chars), "-Theme", ",".join(themes)]
        if scenes:
            cmd_parts += ["-Scene", ",".join(scenes)]
        cmd_parts += ["-Count", str(count)]
        if skip_hires:
            cmd_parts.append("-SkipHires")
        if dry_run:
            cmd_parts.append("-DryRun")
        if sfw:
            cmd_parts.append("-Sfw")
        if body:
            cmd_parts += ["-Body", body]
        if drops:
            cmd_parts += ["-Drop", f'"{",".join(drops)}"']
        if seed >= 0:
            cmd_parts += ["-Seed", str(seed)]
        if stop_time:
            cmd_parts += ["-StopTime", stop_time]
        if cfg_val > 0:
            cmd_parts += ["-Cfg", f"{cfg_val:g}"]
        if hires_denoise > 0:
            cmd_parts += ["-HiresDenoise", f"{hires_denoise:g}"]
        if lora_str >= 0:
            cmd_parts += ["-LoraStr", f"{lora_str:g}"]
        if ref_path:
            cmd_parts += [
                "-Ref",
                f'"{ref_path}"',
                "-CnType",
                f'"{cn_type}"',
                "-CnStrength",
                f"{cn_strength:g}",
                "-CnEnd",
                f"{cn_end:g}",
            ]

        run_meta = {
            "stop_mode": stop_mode,
            "stop_time": stop_time,
            "stop_at": stop_at_ts,
        }
        return args_obj, " ".join(cmd_parts), run_meta

    def start(self, payload: dict[str, Any]) -> dict[str, Any]:
        args_obj, preview, run_meta = self.validate_and_build(payload)

        with self._lock:
            if self._state["running"]:
                raise RuntimeError("当前已有正在运行的出图任务（单卡独占保护），请等待结束或先中断当前任务")

            if not args_obj["dry_run"]:
                st = self.comfy.get_status()
                if st["state"] != "ok":
                    raise RuntimeError(f"ComfyUI 当前状态为「{st.get('label', st['state'])}」，请先在顶部状态栏拉起 ComfyUI 服务并等其就绪")

            self._stop_requested = False
            init_logs = [{"t": now_str(), "level": "cmd", "text": f"$ {preview}"}]
            if run_meta["stop_mode"] == "time":
                if args_obj["dry_run"]:
                    init_logs.append(
                        {
                            "t": now_str(),
                            "level": "info",
                            "text": f"提示：按时间停止模式下 DryRun 仅抽样校验 {args_obj['count']} 条配方（正式出图将持续运行至 {run_meta['stop_time']}）。",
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
        t = threading.Thread(target=self._run_worker, args=(args_obj,), daemon=True)
        t.start()
        return self.snapshot()

    def stop(self) -> dict[str, Any]:
        with self._lock:
            if not self._state["running"]:
                return {"ok": True, "message": "当前没有运行中的任务"}
            self._stop_requested = True
            proc = self._proc
            is_gen = self._state["mode"] == "generate"

        if is_gen:
            self.comfy.interrupt()
        if proc and proc.poll() is None:
            try:
                subprocess.run(
                    ["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                    capture_output=True,
                    timeout=6,
                )
            except Exception:
                try:
                    proc.terminate()
                except Exception:
                    pass
        self._append_log("warn", "已收到手动中断指令，正在停止任务并中断 ComfyUI 当前采样...")
        return {"ok": True, "message": "已发送中断信号"}

    def _append_log(self, level: str, text: str) -> None:
        entry = {"t": now_str(), "level": level, "text": text}
        with self._lock:
            self._state["logs"].append(entry)
            if len(self._state["logs"]) > 600:
                self._state["logs"] = self._state["logs"][-400:]
        self.hub.broadcast("log", entry)

    def _classify_line(self, line: str) -> str:
        low = line.lower()
        if "错误：" in line or "queue-fail" in low or "exec-fail" in low or "download-fail" in low or "offline" in low or "timeout" in low:
            return "error"
        if "警告：" in line or "提示：" in line:
            return "warn"
        if line.startswith("DRY ") or "=== 结束" in line or "=== 到点" in line or "累计" in line:
            return "ok"
        return "info"

    def _run_worker(self, args_obj: dict[str, Any]) -> None:
        tmp_file = TMP_ROOT / f"args_{int(time.time() * 1000)}.json"
        tmp_file.write_text(json.dumps(args_obj, ensure_ascii=False, indent=2), encoding="utf-8")

        try:
            proc = subprocess.Popen(
                [
                    "powershell",
                    "-NoProfile",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    str(RUN_GEN_PS1),
                    "-ArgsFile",
                    str(tmp_file),
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
            )
            with self._lock:
                self._proc = proc

            assert proc.stdout is not None
            for raw_line in proc.stdout:
                line = raw_line.rstrip("\r\n")
                if not line:
                    continue
                lvl = self._classify_line(line)
                self._append_log(lvl, line)

                # Capture batch directory from jobs.json or final output line
                m_jobs = self.RE_JOBS_PATH.search(line)
                if m_jobs:
                    jobs_path = Path(m_jobs.group(1).strip())
                    batch_dir = jobs_path.parent.parent
                    with self._lock:
                        self._state["batch_dir"] = str(batch_dir)
                        self._state["batch_name"] = batch_dir.name
                    self.hub.broadcast("progress", self._progress_payload())

                m_out = self.RE_OUT_PATH.search(line)
                if m_out:
                    batch_dir = Path(m_out.group(1).strip())
                    with self._lock:
                        self._state["batch_dir"] = str(batch_dir)
                        self._state["batch_name"] = batch_dir.name

                m_prog = self.RE_PROGRESS.search(line)
                if m_prog:
                    idx = int(m_prog.group(1))
                    tot = int(m_prog.group(2))
                    fname = m_prog.group(3)
                    sec = int(m_prog.group(4))
                    img_item = None
                    with self._lock:
                        self._state["done"] = idx
                        self._state["total"] = tot
                        bname = self._state["batch_name"]
                        if bname:
                            img_item = {
                                "batch": bname,
                                "file": fname,
                                "sec": sec,
                                "url": f"/api/batches/image?batch={urllib.parse.quote(bname)}&file={urllib.parse.quote(fname)}",
                            }
                            self._state["images"].append(img_item)
                    if img_item:
                        self.hub.broadcast("image", img_item)
                    self.hub.broadcast("progress", self._progress_payload())

                m_dry = self.RE_DRY.search(line)
                if m_dry:
                    idx = int(m_dry.group(1))
                    tot = int(m_dry.group(2))
                    with self._lock:
                        self._state["done"] = idx
                        self._state["total"] = tot
                    self.hub.broadcast("progress", self._progress_payload())

            rc = proc.wait()
            dry_jobs = []
            with self._lock:
                bdir = self._state["batch_dir"]
            if bdir:
                jpath = Path(bdir) / "_work" / "jobs.json"
                if jpath.is_file():
                    try:
                        raw_j = json.loads(jpath.read_text(encoding="utf-8-sig"))
                        dry_jobs = raw_j if isinstance(raw_j, list) else [raw_j]
                    except Exception:
                        pass

            with self._lock:
                self._proc = None
                self._state["running"] = False
                self._state["finished_at"] = time.time()
                self._state["exit_code"] = rc
                self._state["dry_jobs"] = dry_jobs
                if self._stop_requested:
                    self._state["error"] = "任务已手动中断"
                elif rc != 0:
                    self._state["error"] = f"脚本退出码 {rc}，请查看上方日志定位原因"

            self.hub.broadcast("done", self.snapshot())
        except Exception as exc:
            self._append_log("error", f"执行异常: {exc}")
            with self._lock:
                self._proc = None
                self._state["running"] = False
                self._state["finished_at"] = time.time()
                self._state["exit_code"] = -1
                self._state["error"] = str(exc)
            self.hub.broadcast("done", self.snapshot())
        finally:
            try:
                tmp_file.unlink(missing_ok=True)
            except Exception:
                pass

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
            }


def is_port_open(host: str, port: int, timeout: float = 0.5) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def ensure_gallery_server() -> dict[str, Any]:
    url = f"http://127.0.0.1:{GALLERY_PORT}/gallery.html"
    if is_port_open("127.0.0.1", GALLERY_PORT):
        return {"ok": True, "started": False, "url": url}
    script = OUT_ROOT / "_gallery_server.ps1"
    if not script.is_file():
        return {"ok": False, "message": f"找不到图库脚本: {script}"}
    CREATE_NEW_CONSOLE = 0x00000010
    subprocess.Popen(
        [
            "powershell",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(script),
            "-StartPort",
            str(GALLERY_PORT),
        ],
        cwd=str(OUT_ROOT),
        creationflags=CREATE_NEW_CONSOLE,
    )
    for _ in range(16):
        time.sleep(0.25)
        if is_port_open("127.0.0.1", GALLERY_PORT):
            return {"ok": True, "started": True, "url": url}
    return {"ok": True, "started": True, "url": url, "note": "图库服务正在启动中"}


def list_recent_batches(limit: int = 24) -> list[dict[str, Any]]:
    if not OUT_ROOT.is_dir():
        return []
    dirs = []
    for p in OUT_ROOT.iterdir():
        if not p.is_dir():
            continue
        if p.name.startswith("00_") or p.name.startswith("_"):
            continue
        try:
            st = p.stat()
            dirs.append((st.st_mtime, p))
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


def resolve_batch_dir(batch_name: str) -> Path:
    clean = Path(batch_name).name
    if not clean or clean != batch_name or ".." in batch_name:
        raise ValueError("非法批次目录名")
    target = (OUT_ROOT / clean).resolve()
    if not str(target).startswith(str(OUT_ROOT.resolve())) or not target.is_dir():
        raise FileNotFoundError("批次目录不存在")
    return target


def list_batch_files(batch_name: str) -> dict[str, Any]:
    bdir = resolve_batch_dir(batch_name)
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


def send_to_recycle_bin(target: Path) -> None:
    """Move a file to the Windows Recycle Bin (fast, recoverable)."""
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
    """Bidirectional favorite store shared with PC gallery.html (~/.comfy_studio_gallery_favs.json)."""

    def __init__(self, path: Path = GLOBAL_FAV_PATH) -> None:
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


class UiPrefsStore:
    """Cross-device persistent favorite characters & themes (~/.comfy_studio_ui_prefs.json)."""

    def __init__(self, path: Path = UI_PREFS_PATH) -> None:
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
    """Fast multi-root remote gallery indexer, thumbnailer, and file resolver."""

    CACHE_TTL = 25.0

    def __init__(self, meta_store: MetaStore, fav_store: FavStore) -> None:
        self.meta_store = meta_store
        self.fav_store = fav_store
        self._lock = threading.Lock()
        self._cache: dict[str, tuple[float, list[dict[str, Any]]]] = {}

    def invalidate(self, root_key: str | None = None) -> None:
        with self._lock:
            if root_key:
                self._cache.pop(root_key, None)
            else:
                self._cache.clear()

    def _root_path(self, root_key: str) -> Path:
        if root_key not in GALLERY_ROOTS:
            raise ValueError(f"不支持的图库目录: {root_key}")
        return GALLERY_ROOTS[root_key]

    def resolve_item(self, root_key: str, rel_path: str) -> Path:
        base = self._root_path(root_key).resolve()
        clean_rel = (rel_path or "").replace("\\", "/").lstrip("/")
        if not clean_rel or ".." in clean_rel.split("/"):
            raise ValueError("非法图片相对路径")
        target = (base / clean_rel).resolve()
        try:
            target.relative_to(base)
        except ValueError as exc:
            raise ValueError("路径越界拒绝访问") from exc
        if not target.is_file() or target.suffix.lower() not in IMAGE_EXTS:
            raise FileNotFoundError("图片不存在或非支持格式")
        return target

    def _get_match_keys(self) -> tuple[list[str], list[str], dict[str, str], dict[str, str]]:
        try:
            meta = self.meta_store.get()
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
        # Check filename prefix first (e.g. example_001_00001_.png or sfw_example_...)
        stem = fname_low.rsplit(".", 1)[0]
        parts = [p for p in re.split(r"[^a-z0-9_]+", stem) if p]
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
            # Folder format usually: yyyyMMdd_HHmm_<char>_<theme>[_2]
            segs = folder_low.split("/")
            leaf = segs[-1]
            tokens = [t for t in re.split(r"[^a-z0-9_]+", leaf) if t]
            tok_set = set(tokens)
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
            # Prune skipped/system directories in-place
            dirnames[:] = [
                d
                for d in dirnames
                if d.lower() not in GALLERY_SKIP_DIRS and not d.startswith(".")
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
        _, _, char_cn, theme_cn = self._get_match_keys()

        folder_map: dict[str, dict[str, Any]] = {}
        char_counts: dict[str, int] = {}
        theme_counts: dict[str, int] = {}
        fav_total = 0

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
            "folders": folders,
            "chars": chars,
            "themes": themes,
        }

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
        _, _, char_cn, theme_cn = self._get_match_keys()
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
                    "thumb_url": f"/api/gallery/thumb?root={root_key}&rel={q_rel}",
                    "full_url": f"/api/gallery/file?root={root_key}&rel={q_rel}",
                    "download_url": f"/api/gallery/file?root={root_key}&rel={q_rel}&download=1",
                    "meta_url": f"/api/gallery/meta?root={root_key}&rel={q_rel}",
                }
            )
        return {
            "root": root_key,
            "total": total,
            "page": page,
            "pages": pages,
            "page_size": page_size,
            "items": out,
        }

    def get_thumbnail(self, root_key: str, rel_path: str, width: int = 420) -> tuple[Path, str]:
        src = self.resolve_item(root_key, rel_path)
        if PILImage is None:
            return src, mimetypes.guess_type(str(src))[0] or "image/png"
        st = src.stat()
        key = hashlib.sha1(f"{root_key}|{rel_path}|{st.st_mtime_ns}|{st.st_size}|{width}".encode("utf-8")).hexdigest()
        dest = THUMB_CACHE_ROOT / f"{key}.webp"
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


def make_handler(
    meta_store: MetaStore,
    hub: EventHub,
    comfy: ComfyController,
    runner: JobRunner,
    gallery: GalleryManager,
    prefs_store: UiPrefsStore,
    port: int,
):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        timeout = 20

        def log_message(self, fmt: str, *args: Any) -> None:
            return

        def _check_access(self) -> bool:
            ip = self.client_address[0] if self.client_address else ""
            if not is_allowed_client(ip):
                print(f"[{now_str()}] [BLOCKED] 403 <- {ip} {self.path}", flush=True)
                self._send_json(403, {"error": "访问受限：已启用 IP 白名单，仅允许本机与 UI_ALLOW_PREFIXES 允许的局域网/私网隧道网段访问"})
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
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            if path in ("/", "/index.html"):
                self._send_file(UI_ROOT / "index.html", head_only=True)
                return
            if path in ("/gallery", "/gallery.html"):
                self._send_file(UI_ROOT / "gallery.html", head_only=True)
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
                    ua = (self.headers.get("User-Agent") or "")[:64]
                    print(f"[{now_str()}] GET {path} <- {self.client_address[0]} ({ua})", flush=True)
                    self._send_file(UI_ROOT / "index.html")
                    return
                if path in ("/gallery", "/gallery.html"):
                    ua = (self.headers.get("User-Agent") or "")[:64]
                    print(f"[{now_str()}] GET {path} <- {self.client_address[0]} ({ua})", flush=True)
                    self._send_file(UI_ROOT / "gallery.html")
                    return
                if path == "/favicon.ico":
                    self._send_empty(204)
                    return
                if path.startswith("/static/"):
                    rel = path[len("/static/") :]
                    if ".." in rel:
                        self._send_json(403, {"error": "Forbidden"})
                        return
                    target = (STATIC_ROOT / rel).resolve()
                    if not str(target).startswith(str(STATIC_ROOT.resolve())):
                        self._send_json(403, {"error": "Forbidden"})
                        return
                    self._send_file(target)
                    return

                if path == "/api/meta":
                    refresh = qs.get("refresh", ["0"])[0] == "1"
                    self._send_json(200, meta_store.get(refresh=refresh))
                    return

                if path == "/api/prefs":
                    self._send_json(200, prefs_store.get())
                    return

                if path == "/api/network":
                    self._send_json(200, {"port": port, "urls": get_network_urls(port)})
                    return

                if path == "/api/comfy/status":
                    self._send_json(200, comfy.get_status())
                    return

                if path == "/api/run/state":
                    self._send_json(200, runner.snapshot())
                    return

                if path == "/api/refs":
                    items = []
                    for src, folder in (("uploads", UPLOAD_ROOT), ("refs", REFS_ROOT)):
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
                    base = REFS_ROOT if src == "refs" else UPLOAD_ROOT
                    cand = (base / name).resolve()
                    if not name or not str(cand).startswith(str(base.resolve())) or cand.suffix.lower() not in IMAGE_EXTS:
                        self._send_json(404, {"error": "Not found"})
                        return
                    self._send_file(cand, cache="public, max-age=300")
                    return

                if path == "/api/batches":
                    self._send_json(200, {"batches": list_recent_batches()})
                    return

                if path == "/api/batches/files":
                    bname = qs.get("batch", [""])[0]
                    self._send_json(200, list_batch_files(bname))
                    return

                if path == "/api/batches/image":
                    bname = qs.get("batch", [""])[0]
                    fname = Path(qs.get("file", [""])[0]).name
                    bdir = resolve_batch_dir(bname)
                    cand = (bdir / fname).resolve()
                    if not fname or not str(cand).startswith(str(bdir)) or cand.suffix.lower() not in IMAGE_EXTS:
                        self._send_json(404, {"error": "Not found"})
                        return
                    self._send_file(cand, cache="public, max-age=3600")
                    return

                if path == "/api/batches/meta":
                    bname = qs.get("batch", [""])[0]
                    fname = Path(qs.get("file", [""])[0]).name
                    bdir = resolve_batch_dir(bname)
                    cand = (bdir / fname).resolve()
                    if not fname or not str(cand).startswith(str(bdir)) or not cand.is_file():
                        self._send_json(404, {"error": "Not found"})
                        return
                    self._send_json(200, extract_png_metadata(cand))
                    return

                if path == "/api/gallery/folders":
                    root_key = qs.get("root", ["out"])[0]
                    refresh = qs.get("refresh", ["0"])[0] == "1"
                    self._send_json(200, gallery.get_folders(root_key, force=refresh))
                    return

                if path == "/api/gallery/items":
                    root_key = qs.get("root", ["out"])[0]
                    folder = qs.get("folder", [""])[0]
                    char = qs.get("char", [""])[0]
                    theme = qs.get("theme", [""])[0]
                    q_text = qs.get("q", [""])[0]
                    fav_only = qs.get("fav", ["0"])[0] == "1"
                    sort = qs.get("sort", ["newest"])[0]
                    page = int(qs.get("page", ["1"])[0] or "1")
                    page_size = int(qs.get("page_size", ["48"])[0] or "48")
                    refresh = qs.get("refresh", ["0"])[0] == "1"
                    self._send_json(
                        200,
                        gallery.query_items(
                            root_key=root_key,
                            folder=folder,
                            char=char,
                            theme=theme,
                            q=q_text,
                            fav_only=fav_only,
                            sort=sort,
                            page=page,
                            page_size=page_size,
                            force=refresh,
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
                    self._send_json(200, extract_png_metadata(src))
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
                        # Send initial snapshot immediately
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
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path

            try:
                if path == "/api/comfy/start":
                    self._send_json(200, comfy.start())
                    return

                if path == "/api/comfy/stop":
                    self._send_json(200, comfy.stop())
                    return

                if path == "/api/gallery/open":
                    self._send_json(200, ensure_gallery_server())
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
                    dest = UPLOAD_ROOT / final_name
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
            except RuntimeError as exc:
                self._send_json(409, {"error": str(exc)})
            except Exception as exc:
                self._send_json(500, {"error": str(exc)})

    return Handler


def main() -> int:
    parser = argparse.ArgumentParser(description="ComfyUI Batch Studio Web Console")
    parser.add_argument("--host", default="0.0.0.0", help="监听地址（默认 0.0.0.0，配合 IP 白名单支持局域网与私网隧道访问）")
    parser.add_argument("--port", type=int, default=8192, help="起始端口（默认 8192）")
    parser.add_argument("--no-browser", action="store_true", help="不自动打开浏览器")
    parser.add_argument("--strict-port", action="store_true", help="仅绑定指定端口，若已被占用则直接退出（防止后台重复多开）")
    args = parser.parse_args()

    meta_store = MetaStore()
    hub = EventHub()
    comfy = ComfyController()
    runner = JobRunner(meta_store, hub, comfy)
    fav_store = FavStore()
    gallery = GalleryManager(meta_store, fav_store)
    prefs_store = UiPrefsStore()

    # Pre-warm metadata cache
    print("正在加载 gen-system 角色与主题词表...", flush=True)
    try:
        meta = meta_store.get(refresh=True)
        print(
            f"词表已就绪：角色 {len(meta['chars'])} 个 / 主题 {len(meta['themes'])} 个 / 场景 {len(meta['scenes'])} 个 / 体态 {len(meta['bodies'])} 档",
            flush=True,
        )
    except Exception as exc:
        print(f"[WARN] 预加载词表失败，将在首次请求重试: {exc}", flush=True)

    httpd: ThreadingHTTPServer | None = None
    bound_port = args.port
    port_range = [args.port] if args.strict_port else list(range(args.port, args.port + 20))
    for p in port_range:
        try:
            handler_cls = make_handler(meta_store, hub, comfy, runner, gallery, prefs_store, p)
            httpd = QuietThreadingHTTPServer((args.host, p), handler_cls)
            bound_port = p
            break
        except OSError:
            continue

    if httpd is None:
        if args.strict_port:
            print(f"[INFO] 端口 {args.port} 已被占用（服务可能已在运行），退出以避免重复实例。", file=sys.stderr)
            return 0
        print(f"[ERROR] 无法绑定端口 {args.port}..{args.port + 19}", file=sys.stderr)
        return 1

    urls = get_network_urls(bound_port)
    print("=" * 56)
    print("  ComfyUI Batch Studio — Web Console Started")
    for u in urls:
        print(f"  {u['label']:<18} : {u['url']}")
    print("  按 Ctrl+C 或关闭此窗口即可退出")
    print("=" * 56, flush=True)

    if not args.no_browser:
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
