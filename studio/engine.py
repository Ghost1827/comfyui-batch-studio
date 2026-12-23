"""Pure-Python ComfyUI batch generation engine (zero third-party dependencies)."""

from __future__ import annotations

import json
import math
import random
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

from .blocks import (
    compile_block_prompt,
    evaluate_selection_conflicts,
    resolve_block_lora_slots,
    roll_compatible_blocks,
)


LORA_TOTAL_CAP = 2.2
FAST_DRAFT_LORA_DEFAULT = "dmd2_sdxl_4step_lora_fp16.safetensors"
POLL_INTERVAL = 1.2
POLL_TIMEOUT = 360.0


def _http_json(url: str, data: dict[str, Any] | None = None, timeout: float = 25.0) -> Any:
    if data is None:
        req = urllib.request.Request(url, method="GET")
    else:
        body = json.dumps(data).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=body,
            method="POST",
            headers={"Content-Type": "application/json"},
        )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
    return json.loads(raw.decode("utf-8", errors="replace")) if raw else {}


def _http_download(url: str, dest: Path, timeout: float = 120.0) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        with tmp.open("wb") as f:
            while True:
                chunk = resp.read(256 * 1024)
                if not chunk:
                    break
                f.write(chunk)
    tmp.replace(dest)
    return dest


def _clean_tags(parts: list[str], drops: list[str] | None = None) -> str:
    drop_low = [d.strip().lower() for d in (drops or []) if d and d.strip()]
    seen: set[str] = set()
    out: list[str] = []
    for part in parts:
        if not part:
            continue
        for tok in str(part).split(","):
            t = tok.strip()
            if not t:
                continue
            tl = t.lower()
            if drop_low and any(d in tl for d in drop_low):
                continue
            if tl in seen:
                continue
            seen.add(tl)
            out.append(t)
    return ", ".join(out)


def _safe_slug(text: str, max_len: int = 36) -> str:
    s = re.sub(r"[^a-zA-Z0-9_-]+", "-", text).strip("-_")
    return (s or "batch")[:max_len]


def _pick_nonempty(pool: Any, rng: random.Random) -> str:
    if not pool:
        return ""
    if isinstance(pool, str):
        return pool.strip()
    if isinstance(pool, list):
        items = [str(x).strip() for x in pool if str(x).strip()]
        return rng.choice(items) if items else ""
    return str(pool).strip()


def plan_jobs(
    args_obj: dict[str, Any],
    presets_raw: dict[str, Any],
    cfg: dict[str, Any],
    rng: random.Random | None = None,
    block_catalog: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Expand high-level UI arguments + presets (or prompt blocks) into concrete per-image jobs."""
    rng = rng or random.Random()
    warnings: list[str] = []

    chars_map: dict[str, Any] = presets_raw.get("chars") or {}
    themes_map: dict[str, Any] = presets_raw.get("themes") or {}
    bodies_map: dict[str, Any] = presets_raw.get("bodies") or {}
    scenes_map: dict[str, Any] = presets_raw.get("scenes") or {}
    quality_prefix = str(presets_raw.get("quality_prefix") or "masterpiece, best quality, highres").strip()
    base_negative = str(presets_raw.get("base_negative") or "lowres, worst quality, bad anatomy, bad hands").strip()

    theme_mode = str(args_obj.get("theme_mode") or "pick").strip().lower()

    # ---- One-Click Hires Fix Refine Mode ----
    if theme_mode == "refine":
        rjob = args_obj.get("refine_job")
        if not isinstance(rjob, dict) or not str(rjob.get("prompt") or "").strip():
            raise ValueError("一键精修作业缺少有效的正向提示词")
        job_copy = dict(rjob)
        job_copy.setdefault("index", 1)
        job_copy.setdefault("theme", "refine")
        job_copy.setdefault("skip_hires", False)
        return [job_copy], warnings

    char_keys = [c for c in (args_obj.get("chars") or []) if c in chars_map]
    if not char_keys:
        raise ValueError("未找到有效角色预设，请检查角色选择或 presets.json")

    req_themes = list(args_obj.get("themes") or [])
    sfw_only = bool(args_obj.get("sfw", False))
    body_override = str(args_obj.get("body") or "").strip()
    req_scenes = list(args_obj.get("scenes") or [])
    drops = list(args_obj.get("drop") or [])

    count = max(1, int(args_obj.get("count") or 6))
    base_seed = int(args_obj.get("seed", -1))
    fast_draft = bool(args_obj.get("fast_draft", False))
    skip_hires = True if fast_draft else bool(args_obj.get("skip_hires", False))
    eff_cfg = 1.5 if fast_draft else (float(args_obj.get("cfg") or 0) or float(cfg.get("default_cfg", 5.0)))
    eff_denoise = float(args_obj.get("hires_denoise") or 0) or float(cfg.get("default_hires_denoise", 0.45))
    lora_str_override = float(args_obj.get("lora_str", -1))
    fast_draft_lora = str(cfg.get("fast_draft_lora") or FAST_DRAFT_LORA_DEFAULT).strip()

    width = int(cfg.get("default_width", 832))
    height = int(cfg.get("default_height", 1216))
    steps = 8 if fast_draft else int(cfg.get("default_steps", 28))
    sampler = "lcm" if fast_draft else str(cfg.get("default_sampler", "dpmpp_2m"))
    scheduler = "normal" if fast_draft else str(cfg.get("default_scheduler", "karras"))

    # ---- Block Builder Mode ----
    if theme_mode == "blocks":
        bcfg = args_obj.get("blocks_config") or {}
        block_map: dict[str, dict[str, Any]] = {}
        if block_catalog:
            if isinstance(block_catalog.get("block_map"), dict):
                block_map = block_catalog["block_map"]
            elif isinstance(block_catalog.get("blocks"), list):
                block_map = {b["id"]: b for b in block_catalog["blocks"] if isinstance(b, dict) and b.get("id")}

        selected_ids = [str(x).strip() for x in (bcfg.get("selected") or []) if str(x).strip()]
        unknown_ids = [bid for bid in selected_ids if bid not in block_map]
        if unknown_ids:
            raise ValueError(f"包含未加载或已禁用的积木 ID: {', '.join(unknown_ids)}")

        random_slots = [str(x).strip() for x in (bcfg.get("random_slots") or []) if str(x).strip()]
        extra_pos = str(bcfg.get("extra_pos") or "").strip()
        extra_neg = str(bcfg.get("extra_neg") or "").strip()
        safety_base = bool(bcfg.get("safety_base", True))
        allow_conflicts = bool(bcfg.get("allow_conflicts", False))
        raw_ov = bcfg.get("lora_overrides") or {}
        lora_overrides: dict[str, float] = {}
        if isinstance(raw_ov, dict):
            for k, v in raw_ov.items():
                try:
                    lora_overrides[str(k).strip()] = max(-2.0, min(2.0, float(v)))
                except (TypeError, ValueError):
                    pass

        if not selected_ids and not random_slots and not extra_pos:
            raise ValueError("积木模式下请至少点选 1 块积木、开启 1 个「每张随机」槽位，或填写自由补充正向词")

        sel_conflicts = evaluate_selection_conflicts(selected_ids, block_map)
        if sel_conflicts and not allow_conflicts:
            first = sel_conflicts[0]
            raise ValueError(
                f"所选积木存在冲突：「{first['a_label']}」与「{first['b_label']}」{first['reason']}。请调整或开启「允许冲突」。"
            )
        if sel_conflicts and allow_conflicts:
            warnings.append(f"提示：已开启「允许冲突」老手模式，当前包含 {len(sel_conflicts)} 组冲突积木，请留意画面稳定性。")
        if not safety_base:
            warnings.append("提示：已关闭「防古神安全底座」，未注入默认质量前置与防畸形基础负面词。")

        jobs = []
        cap_scaled = 0
        locked_objs = [block_map[bid] for bid in selected_ids if bid in block_map]
        for ck in char_keys:
            chk = resolve_block_lora_slots(chars_map[ck] or {}, locked_objs, lora_overrides=lora_overrides)
            if chk["errors"]:
                raise ValueError(chk["errors"][0])

        for idx in range(count):
            ck = char_keys[idx % len(char_keys)]
            ch = chars_map[ck] or {}
            char_body = body_override or ("sfw" if sfw_only and "sfw" in bodies_map else str(ch.get("body") or "standard"))
            bp = bodies_map.get(char_body) or {}

            chosen_ids, rolled_map = roll_compatible_blocks(selected_ids, random_slots, block_map, rng, char_obj=ch)
            chosen_objs = [block_map[bid] for bid in chosen_ids if bid in block_map]

            compiled = compile_block_prompt(
                ch,
                bp,
                chosen_objs,
                presets_raw,
                extra_pos=extra_pos,
                extra_neg=extra_neg,
                safety_base=safety_base,
                drops=drops,
                sfw_only=sfw_only,
                lora_overrides=lora_overrides,
            )
            if compiled["lora_errors"]:
                raise ValueError(compiled["lora_errors"][0])
            if compiled["lora_scaled"]:
                cap_scaled += 1

            slots_list = [{"name": s["name"], "str": s["str"]} for s in compiled["lora_slots"]]

            scene_lbl = next((b.get("label") or b["id"] for b in chosen_objs if b.get("slot") == "scene"), "blocks")
            job_seed = (base_seed + idx) if base_seed >= 0 else -1
            prefix = f"{ck}_{idx + 1:03d}"
            jobs.append(
                {
                    "index": idx + 1,
                    "prefix": prefix,
                    "char": ck,
                    "theme": "blocks",
                    "scene": scene_lbl,
                    "body": char_body,
                    "blocks": chosen_ids,
                    "rolled": rolled_map,
                    "outfit_replaced": compiled["outfit_replaced"],
                    "removed_neg": compiled["removed_neg"],
                    "prompt": compiled["prompt"],
                    "negative": compiled["negative"],
                    "seed": job_seed,
                    "width": width,
                    "height": height,
                    "steps": steps,
                    "cfg": round(eff_cfg, 2),
                    "sampler": sampler,
                    "scheduler": scheduler,
                    "hires_denoise": round(eff_denoise, 3),
                    "skip_hires": skip_hires,
                    "fast_draft": fast_draft,
                    "fast_draft_lora": fast_draft_lora if fast_draft else "",
                    "slots": slots_list,
                }
            )

        if cap_scaled > 0:
            warnings.append(f"提示：有 {cap_scaled} 条作业 LoRA 权重合计超过 {LORA_TOTAL_CAP}，已优先保住角色 LoRA 权重并按比例衰减积木 LoRA。")
        if eff_cfg >= 6.5:
            warnings.append(f"警告：当前 CFG={eff_cfg:g} 偏高（SDXL/Illustrious 建议 5.0–6.0 以免画面过烤）。")
        return jobs, warnings

    all_scene_keys = list(scenes_map.keys())

    def _scene_tags(sk: str) -> str:
        val = scenes_map.get(sk)
        if isinstance(val, dict):
            return str(val.get("tags") or "")
        return str(val or "")

    def _candidate_themes(char_body: str) -> list[str]:
        if not req_themes or req_themes == ["roulette"]:
            pool = [
                tk
                for tk, tv in themes_map.items()
                if not bool((tv or {}).get("no_roulette", False))
            ]
        else:
            pool = [tk for tk in req_themes if tk in themes_map]

        filtered: list[str] = []
        for tk in pool:
            tv = themes_map.get(tk) or {}
            if sfw_only and not bool(tv.get("sfw", False)):
                continue
            for_body = tv.get("for_body") or []
            if for_body and char_body not in for_body:
                continue
            filtered.append(tk)
        return filtered

    jobs: list[dict[str, Any]] = []
    cap_scaled = 0

    for idx in range(count):
        ck = char_keys[idx % len(char_keys)]
        ch = chars_map[ck] or {}
        char_body = body_override or ("sfw" if sfw_only and "sfw" in bodies_map else str(ch.get("body") or "standard"))

        cand_themes = _candidate_themes(char_body)
        if not cand_themes:
            raise ValueError(f"角色 '{ck}'（体态 {char_body}）在当前筛选下没有可用主题")
        tk = rng.choice(cand_themes)
        th = themes_map[tk] or {}

        if not body_override and th.get("force_body") and th["force_body"] in bodies_map:
            char_body = str(th["force_body"])
        bp = bodies_map.get(char_body) or {}

        pose = _pick_nonempty(th.get("poses"), rng)
        face = _pick_nonempty(th.get("faces"), rng)
        extra = _pick_nonempty(th.get("extras"), rng)

        if req_scenes == ["roulette"] and all_scene_keys:
            scene_key = rng.choice(all_scene_keys)
            scene_text = _scene_tags(scene_key)
        elif req_scenes:
            scene_key = rng.choice(req_scenes)
            scene_text = _scene_tags(scene_key) or scene_key
        else:
            th_scenes = th.get("scenes") or []
            picked_scene = _pick_nonempty(th_scenes, rng)
            scene_text = _scene_tags(picked_scene) if picked_scene in scenes_map else picked_scene

        replace_outfit = bool(th.get("replace_outfit", False))
        char_outfit = "" if replace_outfit else str(ch.get("outfit") or "")

        pos_parts = [
            quality_prefix,
            str(bp.get("pos") or ""),
            str(ch.get("trig") or ""),
            str(ch.get("look") or ""),
            char_outfit,
            pose,
            face,
            extra,
            scene_text,
            str(th.get("pos") or ""),
        ]
        neg_parts = [
            base_negative,
            str(bp.get("neg") or ""),
            str(th.get("neg") or ""),
        ]
        if sfw_only:
            neg_parts.append("nsfw, nude, explicit")

        th_neg_off = [str(x).strip() for x in (th.get("neg_off") or []) if str(x).strip()]
        prompt = _clean_tags(pos_parts, drops=drops)
        negative = _clean_tags(neg_parts, drops=list(drops) + th_neg_off)

        slots: list[dict[str, Any]] = []
        char_lora = str(ch.get("lora") or "").strip()
        char_str = float(ch.get("str") or 0.0)
        if char_lora and abs(char_str) > 1e-6:
            slots.append({"name": char_lora, "str": round(char_str, 3), "role": "char"})

        if not sfw_only or bool(th.get("sfw", False)):
            act_lora = str(th.get("action_lora") or "").strip()
            if act_lora:
                act_weight = th.get("action_str")
                act_str = 0.6 if act_weight in (None, "") else float(act_weight)
                eff_act_str = lora_str_override if lora_str_override >= 0 else act_str
                if abs(eff_act_str) > 1e-6:
                    slots.append({"name": act_lora, "str": round(eff_act_str, 3), "role": "action"})

            ext_lora = str(th.get("extra_lora") or "").strip()
            if ext_lora and len(slots) < 3:
                ext_weight = th.get("extra_str")
                ext_str = 0.6 if ext_weight in (None, "") else float(ext_weight)
                if abs(ext_str) > 1e-6:
                    slots.append({"name": ext_lora, "str": round(ext_str, 3), "role": "extra"})

        total_str = sum(abs(s["str"]) for s in slots)
        if total_str > LORA_TOTAL_CAP:
            scale = LORA_TOTAL_CAP / total_str
            for s in slots:
                s["str"] = round(s["str"] * scale, 3)
            excess = round(sum(abs(s["str"]) for s in slots) - LORA_TOTAL_CAP, 3)
            if excess > 0:
                largest = max(slots, key=lambda s: abs(s["str"]))
                largest["str"] = math.copysign(round(abs(largest["str"]) - excess, 3), largest["str"])
            cap_scaled += 1

        job_seed = (base_seed + idx) if base_seed >= 0 else -1
        prefix = f"{ck}_{idx + 1:03d}"
        jobs.append(
            {
                "index": idx + 1,
                "prefix": prefix,
                "char": ck,
                "theme": tk,
                "body": char_body,
                "prompt": prompt,
                "negative": negative,
                "seed": job_seed,
                "width": width,
                "height": height,
                "steps": steps,
                "cfg": round(eff_cfg, 2),
                "sampler": sampler,
                "scheduler": scheduler,
                "hires_denoise": round(eff_denoise, 3),
                "skip_hires": skip_hires,
                "fast_draft": fast_draft,
                "fast_draft_lora": fast_draft_lora if fast_draft else "",
                "slots": [{"name": s["name"], "str": s["str"]} for s in slots],
            }
        )

    if cap_scaled > 0:
        warnings.append(f"提示：有 {cap_scaled} 条作业 LoRA 权重合计超过 {LORA_TOTAL_CAP}，已按比例自动衰减防止过拟合。")
    if eff_cfg >= 6.5:
        warnings.append(f"警告：当前 CFG={eff_cfg:g} 偏高（SDXL/Illustrious 建议 5.0–6.0 以免画面过烤）。")
    return jobs, warnings


def build_workflow(
    job: dict[str, Any],
    checkpoint: str,
    vae_name: str = "embedded",
    hires_scale: float = 1.5,
    hires_steps: int = 20,
) -> tuple[dict[str, Any], int]:
    """Build a self-contained vanilla ComfyUI API workflow supporting 0–3 LoRAs, optional Hires Fix, and embedded/external VAE."""
    if not checkpoint:
        raise ValueError("未指定底模（Checkpoint），请先在「设置」中选择本机 ComfyUI 底模")

    slots = list(job.get("slots") or [])[:3]
    seed = int(job.get("seed", -1))
    if seed < 0:
        seed = random.randint(1, 2147483646)

    width = int(job.get("width", 832))
    height = int(job.get("height", 1216))
    steps = int(job.get("steps", 28))
    cfg = float(job.get("cfg", 5.0))
    sampler = str(job.get("sampler", "dpmpp_2m"))
    scheduler = str(job.get("scheduler", "karras"))
    hires_denoise = float(job.get("hires_denoise", 0.45))
    fast_draft = bool(job.get("fast_draft", False))
    fast_draft_lora = str(job.get("fast_draft_lora") or FAST_DRAFT_LORA_DEFAULT).strip()
    refine_image_name = str(job.get("refine_image_name") or "").strip()
    skip_hires = True if fast_draft else bool(job.get("skip_hires", False))
    prefix = str(job.get("prefix") or "studio")

    wf: dict[str, Any] = {
        "4": {
            "class_type": "CheckpointLoaderSimple",
            "inputs": {"ckpt_name": checkpoint},
        },
    }
    if not refine_image_name:
        wf["5"] = {
            "class_type": "EmptyLatentImage",
            "inputs": {"width": width, "height": height, "batch_size": 1},
        }

    use_external_vae = bool(vae_name and vae_name.lower() != "embedded")
    if use_external_vae:
        wf["10"] = {
            "class_type": "VAELoader",
            "inputs": {"vae_name": vae_name},
        }
        vae_ref: list[Any] = ["10", 0]
    else:
        vae_ref = ["4", 2]

    model_ref: list[Any] = ["4", 0]
    clip_ref: list[Any] = ["4", 1]
    lora_node_ids = ("20", "22", "24")
    for slot, nid in zip(slots, lora_node_ids):
        wf[nid] = {
            "class_type": "LoraLoader",
            "inputs": {
                "lora_name": str(slot["name"]),
                "strength_model": float(slot["str"]),
                "strength_clip": float(slot["str"]),
                "model": model_ref,
                "clip": clip_ref,
            },
        }
        model_ref = [nid, 0]
        clip_ref = [nid, 1]

    if fast_draft and (not refine_image_name) and fast_draft_lora:
        wf["28"] = {
            "class_type": "LoraLoader",
            "inputs": {
                "lora_name": fast_draft_lora,
                "strength_model": 1.0,
                "strength_clip": 0.0,
                "model": model_ref,
                "clip": clip_ref,
            },
        }
        model_ref = ["28", 0]
        clip_ref = ["28", 1]

    wf["6"] = {
        "class_type": "CLIPTextEncode",
        "inputs": {"text": str(job.get("prompt") or ""), "clip": clip_ref},
    }
    wf["7"] = {
        "class_type": "CLIPTextEncode",
        "inputs": {"text": str(job.get("negative") or ""), "clip": clip_ref},
    }

    pos_ref: list[Any] = ["6", 0]
    neg_ref: list[Any] = ["7", 0]
    cn_image_name = str(job.get("cn_image_name") or "").strip()
    if cn_image_name and (not refine_image_name):
        cn_model = str(job.get("cn_model") or "controlnet-union-sdxl-promax.safetensors").strip()
        cn_type = str(job.get("cn_type") or "hed/pidi/scribble/ted").strip()
        cn_strength = float(job.get("cn_strength", 0.7) or 0.7)
        cn_end = float(job.get("cn_end", 1.0) or 1.0)
        wf["40"] = {
            "class_type": "ControlNetLoader",
            "inputs": {"control_net_name": cn_model},
        }
        wf["41"] = {
            "class_type": "LoadImage",
            "inputs": {"image": cn_image_name},
        }
        wf["42"] = {
            "class_type": "ImageScale",
            "inputs": {
                "image": ["41", 0],
                "upscale_method": "lanczos",
                "width": width,
                "height": height,
                "crop": "disabled",
            },
        }
        wf["43"] = {
            "class_type": "SetUnionControlNetType",
            "inputs": {
                "control_net": ["40", 0],
                "type": cn_type,
            },
        }
        wf["44"] = {
            "class_type": "ControlNetApplyAdvanced",
            "inputs": {
                "positive": ["6", 0],
                "negative": ["7", 0],
                "control_net": ["43", 0],
                "image": ["42", 0],
                "strength": cn_strength,
                "start_percent": 0.0,
                "end_percent": cn_end,
            },
        }
        pos_ref = ["44", 0]
        neg_ref = ["44", 1]

    if refine_image_name:
        up_w = int(round(width * hires_scale / 8.0) * 8)
        up_h = int(round(height * hires_scale / 8.0) * 8)
        wf["45"] = {
            "class_type": "LoadImage",
            "inputs": {"image": refine_image_name},
        }
        wf["30"] = {
            "class_type": "ImageScale",
            "inputs": {
                "image": ["45", 0],
                "upscale_method": "lanczos",
                "width": up_w,
                "height": up_h,
                "crop": "disabled",
            },
        }
        wf["33"] = {
            "class_type": "VAEEncode",
            "inputs": {"pixels": ["30", 0], "vae": vae_ref},
        }
        wf["31"] = {
            "class_type": "KSampler",
            "inputs": {
                "seed": seed,
                "steps": steps,
                "cfg": cfg,
                "sampler_name": sampler,
                "scheduler": scheduler,
                "denoise": hires_denoise,
                "model": model_ref,
                "positive": ["6", 0],
                "negative": ["7", 0],
                "latent_image": ["33", 0],
            },
        }
        wf["8"] = {
            "class_type": "VAEDecode",
            "inputs": {"samples": ["31", 0], "vae": vae_ref},
        }
    else:
        wf["3"] = {
            "class_type": "KSampler",
            "inputs": {
                "seed": seed,
                "steps": steps,
                "cfg": cfg,
                "sampler_name": sampler,
                "scheduler": scheduler,
                "denoise": 1.0,
                "model": model_ref,
                "positive": pos_ref,
                "negative": neg_ref,
                "latent_image": ["5", 0],
            },
        }

        if skip_hires:
            wf["8"] = {
                "class_type": "VAEDecode",
                "inputs": {"samples": ["3", 0], "vae": vae_ref},
            }
        else:
            up_w = int(round(width * hires_scale / 8.0) * 8)
            up_h = int(round(height * hires_scale / 8.0) * 8)
            wf["32"] = {
                "class_type": "VAEDecode",
                "inputs": {"samples": ["3", 0], "vae": vae_ref},
            }
            wf["30"] = {
                "class_type": "ImageScale",
                "inputs": {
                    "image": ["32", 0],
                    "upscale_method": "lanczos",
                    "width": up_w,
                    "height": up_h,
                    "crop": "disabled",
                },
            }
            wf["33"] = {
                "class_type": "VAEEncode",
                "inputs": {"pixels": ["30", 0], "vae": vae_ref},
            }
            wf["31"] = {
                "class_type": "KSampler",
                "inputs": {
                    "seed": seed,
                    "steps": hires_steps,
                    "cfg": cfg,
                    "sampler_name": sampler,
                    "scheduler": scheduler,
                    "denoise": hires_denoise,
                    "model": model_ref,
                    "positive": pos_ref,
                    "negative": neg_ref,
                    "latent_image": ["33", 0],
                },
            }
            wf["8"] = {
                "class_type": "VAEDecode",
                "inputs": {"samples": ["31", 0], "vae": vae_ref},
            }

    wf["9"] = {
        "class_type": "SaveImage",
        "inputs": {"filename_prefix": prefix, "images": ["8", 0]},
    }
    return wf, seed


def query_comfy_models(comfy_url: str, timeout: float = 5.0) -> dict[str, list[str]]:
    """Query live ComfyUI /object_info to list installed checkpoints, VAEs, and LoRAs."""
    base = comfy_url.rstrip("/")

    def _extract(node_name: str, field_name: str) -> list[str]:
        try:
            obj = _http_json(f"{base}/object_info/{node_name}", timeout=timeout)
            choices = obj.get(node_name, {}).get("input", {}).get("required", {}).get(field_name, [[]])[0]
            if isinstance(choices, list):
                return [str(x) for x in choices if x]
        except Exception:
            pass
        return []

    return {
        "checkpoints": _extract("CheckpointLoaderSimple", "ckpt_name"),
        "vaes": _extract("VAELoader", "vae_name"),
        "loras": _extract("LoraLoader", "lora_name"),
    }


class BatchEngine:
    """Executes planned jobs directly against ComfyUI HTTP API with live callbacks."""

    def __init__(self, comfy_url: str) -> None:
        self.comfy_url = comfy_url.rstrip("/")

    def _submit(self, wf: dict[str, Any]) -> str:
        resp = _http_json(
            f"{self.comfy_url}/prompt",
            data={"prompt": wf, "client_id": "comfyui-batch-studio"},
            timeout=30.0,
        )
        if "prompt_id" not in resp:
            raise RuntimeError(f"ComfyUI 拒绝提交: {json.dumps(resp, ensure_ascii=False)[:400]}")
        if resp.get("node_errors"):
            raise RuntimeError(f"节点校验失败: {json.dumps(resp['node_errors'], ensure_ascii=False)[:400]}")
        return str(resp["prompt_id"])

    def _wait_outputs(self, prompt_id: str, stop_event: threading.Event, timeout: float = POLL_TIMEOUT) -> list[tuple[str, str, str]]:
        deadline = time.time() + timeout
        while time.time() < deadline:
            if stop_event.is_set():
                raise InterruptedError("任务已手动中断")
            try:
                hist = _http_json(f"{self.comfy_url}/history/{prompt_id}", timeout=10.0)
            except Exception:
                hist = {}
            entry = hist.get(prompt_id) if isinstance(hist, dict) else None
            if isinstance(entry, dict):
                status = entry.get("status") or {}
                if status.get("status_str") == "error":
                    raise RuntimeError(f"ComfyUI 执行失败: {json.dumps(status.get('messages', []), ensure_ascii=False)[:400]}")
                outputs = entry.get("outputs") or {}
                imgs: list[tuple[str, str, str]] = []
                for nid in sorted(outputs.keys(), key=str):
                    for im in outputs[nid].get("images") or []:
                        if im.get("type", "output") == "output":
                            imgs.append((im["filename"], im.get("subfolder", ""), im.get("type", "output")))
                if imgs:
                    return imgs
            time.sleep(POLL_INTERVAL)
        raise TimeoutError(f"等待 ComfyUI 出图超时（>{int(timeout)}s）")

    def _fetch_image(self, filename: str, subfolder: str, kind: str, dest: Path) -> Path:
        qs = urllib.parse.urlencode({"filename": filename, "subfolder": subfolder, "type": kind})
        return _http_download(f"{self.comfy_url}/view?{qs}", dest)

    def _upload_image(self, local_path: Path) -> str:
        """Upload a local PNG to ComfyUI /upload/image and return its server filename."""
        boundary = f"----StudioBoundary{int(time.time() * 1000)}"
        fname = f"studio_refine_{int(time.time())}_{local_path.name}"
        raw_bytes = local_path.read_bytes()
        body = (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="image"; filename="{fname}"\r\n'
            f"Content-Type: image/png\r\n\r\n"
        ).encode("utf-8") + raw_bytes + (
            f"\r\n--{boundary}\r\n"
            f'Content-Disposition: form-data; name="overwrite"\r\n\r\ntrue\r\n'
            f"--{boundary}--\r\n"
        ).encode("utf-8")
        req = urllib.request.Request(
            f"{self.comfy_url}/upload/image",
            data=body,
            method="POST",
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        )
        with urllib.request.urlopen(req, timeout=60.0) as resp:
            res = json.loads(resp.read().decode("utf-8", errors="replace"))
        return str(res.get("name") or fname)

    def run_batch(
        self,
        args_obj: dict[str, Any],
        presets_raw: dict[str, Any],
        cfg: dict[str, Any],
        output_root: Path,
        stop_event: threading.Event,
        stop_at: float | None = None,
        block_catalog: dict[str, Any] | None = None,
        on_log: Callable[[str, str], None] | None = None,
        on_batch_created: Callable[[Path], None] | None = None,
        on_progress: Callable[[int, int], None] | None = None,
        on_image: Callable[[str, int], None] | None = None,
    ) -> dict[str, Any]:
        log = on_log or (lambda _lvl, _msg: None)

        jobs, warnings = plan_jobs(args_obj, presets_raw, cfg, block_catalog=block_catalog)
        for w in warnings:
            log("warn", w)

        dry_run = bool(args_obj.get("dry_run", False))
        checkpoint = str(cfg.get("default_checkpoint") or "").strip()
        vae_name = str(cfg.get("default_vae") or "embedded").strip()

        if not dry_run and not checkpoint:
            models = query_comfy_models(self.comfy_url)
            if models["checkpoints"]:
                checkpoint = models["checkpoints"][0]
                log("warn", f"提示：未设置默认底模，已自动选用 ComfyUI 首个可用底模: {checkpoint}")
            else:
                raise RuntimeError("未检测到可用底模（Checkpoint），请确认 ComfyUI 已加载模型并在「设置」中选择默认底模")

        stamp = time.strftime("%Y%m%d_%H%M")
        mode_low = str(args_obj.get("theme_mode") or "").lower()
        if mode_low == "refine":
            rjob = args_obj.get("refine_job") or {}
            ref_slug = _safe_slug(str(rjob.get("prefix") or "refine"), max_len=28)
            batch_name = f"{stamp}_refine_{ref_slug}"
        else:
            char_tag = _safe_slug("-".join(args_obj.get("chars") or ["batch"]), max_len=24)
            if mode_low == "blocks":
                theme_tag = "blocks"
            else:
                theme_tag = _safe_slug("-".join(args_obj.get("themes") or ["mix"]), max_len=20)
            batch_name = f"{stamp}_{char_tag}_{theme_tag}"
        batch_dir = output_root / batch_name
        suffix_idx = 2
        while batch_dir.exists():
            batch_dir = output_root / f"{batch_name}_{suffix_idx}"
            suffix_idx += 1

        work_dir = batch_dir / "_work"
        work_dir.mkdir(parents=True, exist_ok=True)
        jobs_path = work_dir / "jobs.json"
        jobs_path.write_text(json.dumps(jobs, ensure_ascii=False, indent=2), encoding="utf-8")

        if on_batch_created:
            on_batch_created(batch_dir)

        log("info", f"作业表: {jobs_path}")
        log("info", f"输出目录: {batch_dir}")

        cn_ref_raw = str(args_obj.get("ref") or "").strip()
        cn_type = str(args_obj.get("cn_type") or "hed/pidi/scribble/ted").strip()
        cn_strength = float(args_obj.get("cn_strength", 0.7) or 0.7)
        cn_end = float(args_obj.get("cn_end", 1.0) or 1.0)
        cn_prep = str(args_obj.get("cn_prep") or "auto").strip().lower()
        cn_uploaded_name = ""
        if cn_ref_raw and mode_low != "refine":
            cn_src = Path(cn_ref_raw)
            if not cn_src.is_file():
                raise FileNotFoundError(f"ControlNet 参考图不存在: {cn_src}")
            if not dry_run:
                from .cn_prep import preprocess_ref

                tw = int(jobs[0].get("width", 832)) if jobs else 832
                th = int(jobs[0].get("height", 1216)) if jobs else 1216
                cn_dst = work_dir / ("cn_ref" + (cn_src.suffix if cn_prep == "raw" else ".png"))
                action = preprocess_ref(cn_src, cn_dst, mode=cn_prep, cn_type=cn_type, width=tw, height=th)
                log("info", f"ControlNet 预处理: mode={cn_prep} type={cn_type} action={action}")
                cn_uploaded_name = self._upload_image(cn_dst)

        total = len(jobs)
        done = 0
        failed = 0
        for job in jobs:
            if stop_event.is_set():
                log("warn", "已收到中断信号，停止后续作业。")
                break
            if not dry_run and stop_at is not None and time.time() >= stop_at:
                log("ok", f"=== 到点自动停机：已完成 {done}/{total} 张 ===")
                break

            t0 = time.time()
            try:
                ref_img_path = str(job.get("refine_image") or "").strip()
                src = Path(ref_img_path) if ref_img_path else None
                if src is not None and not src.is_file():
                    raise FileNotFoundError(f"精修源图文件不存在: {src}")
                if dry_run:
                    slots_txt = ", ".join(f"{s['name']}@{s['str']}" for s in job["slots"]) or "无LoRA(纯底模)"
                    cn_tag = f" CN={cn_type}@{cn_strength:g}({cn_prep})" if cn_ref_raw and mode_low != "refine" else ""
                    log("ok", f"DRY {job['index']}/{total} {job['prefix']} [{job['theme']}] LoRA={slots_txt}{cn_tag}")
                    done += 1
                    if on_progress:
                        on_progress(done, total)
                    continue
                if src is not None:
                    job["refine_image_name"] = self._upload_image(src)
                if cn_uploaded_name and src is None:
                    job["cn_image_name"] = cn_uploaded_name
                    job["cn_type"] = cn_type
                    job["cn_strength"] = cn_strength
                    job["cn_end"] = cn_end
                wf, used_seed = build_workflow(job, checkpoint=checkpoint, vae_name=vae_name)
                job["seed"] = used_seed
                if stop_event.is_set():
                    raise InterruptedError("任务已手动中断")
                pid = self._submit(wf)
                outs = self._wait_outputs(pid, stop_event=stop_event)
                if not outs:
                    raise RuntimeError("ComfyUI 未返回输出图像")
                saved_name = ""
                for oi, (fname, sub, kind) in enumerate(outs):
                    ext = Path(fname).suffix or ".png"
                    local_name = f"{job['prefix']}_{oi + 1:05d}_{ext}"
                    dest = batch_dir / local_name
                    self._fetch_image(fname, sub, kind, dest)
                    saved_name = dest.name
                elapsed = max(1, int(round(time.time() - t0)))
                done += 1
                log("info", f"{done}/{total} {saved_name} {elapsed}s [{job['theme']}] seed={used_seed}")
                if on_image and saved_name:
                    on_image(saved_name, elapsed)
                if on_progress:
                    on_progress(done, total)
            except InterruptedError:
                log("warn", "当前采样已中断。")
                break
            except Exception as exc:
                failed += 1
                log("error", f"第 {job['index']}/{total} 张生成失败: {exc}")
                if failed >= 5:
                    log("error", f"累计失败 {failed} 次，已自动中止批次")
                    break

        if dry_run:
            log("ok", f"=== 干跑结束：共 {done} 条配方（未占用 GPU） ===")
        else:
            jobs_path.write_text(json.dumps(jobs, ensure_ascii=False, indent=2), encoding="utf-8")
            log("ok", f"=== 结束：共完成 {done}/{total} 张（失败 {failed} 张） ===")
        return {"batch_dir": str(batch_dir), "done": done, "total": total, "failed": failed, "dry_jobs": jobs}
