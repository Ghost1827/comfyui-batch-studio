"""Anti-conflict Prompt Block store, dual-layer conflict engine, and pack validator."""

from __future__ import annotations

import json
import os
import random
import re
import threading
import time
from pathlib import Path
from typing import Any

from .paths import get_data_root, get_default_blocks_path


BLOCK_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$")
PACK_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,47}$")
EXCL_TAG_RE = re.compile(r"^[a-z][a-z0-9_]{0,23}:[a-z][a-z0-9_]{0,31}$")

CUSTOM_PACK_ID = "_custom"
STATE_FILENAME = "_state.json"

SLOTS: list[dict[str, Any]] = [
    {
        "key": "framing",
        "label": "景别构图",
        "mode": "single",
        "max_select": 1,
        "order": 1,
        "replaces_char_outfit": False,
        "desc": "决定画面裁切范围与机位（单选互斥）",
    },
    {
        "key": "pose",
        "label": "主姿态动作",
        "mode": "single",
        "max_select": 1,
        "order": 2,
        "replaces_char_outfit": False,
        "desc": "人物主体姿势与动态（单选互斥）",
    },
    {
        "key": "outfit",
        "label": "服装风格",
        "mode": "single",
        "max_select": 1,
        "order": 3,
        "replaces_char_outfit": True,
        "desc": "留空则保留角色默认服装；点选或随机抽中后自动替换角色 outfit 防混穿",
    },
    {
        "key": "scene",
        "label": "场景环境",
        "mode": "single",
        "max_select": 1,
        "order": 4,
        "replaces_char_outfit": False,
        "desc": "所处空间、室内外与背景氛围（单选互斥）",
    },
    {
        "key": "lighting",
        "label": "光影氛围",
        "mode": "multi",
        "max_select": 2,
        "order": 5,
        "replaces_char_outfit": False,
        "desc": "光线方向、色温与环境光效（最多选 2 项）",
    },
    {
        "key": "expression",
        "label": "表情神态",
        "mode": "multi",
        "max_select": 2,
        "order": 6,
        "replaces_char_outfit": False,
        "desc": "眼神、笑容与情绪细节（最多选 2 项）",
    },
    {
        "key": "style",
        "label": "画风质感",
        "mode": "single",
        "max_select": 1,
        "order": 7,
        "replaces_char_outfit": False,
        "desc": "渲染风格、笔触与镜头质感（单选互斥）",
    },
    {
        "key": "props",
        "label": "道具细节",
        "mode": "multi",
        "max_select": 3,
        "order": 8,
        "replaces_char_outfit": False,
        "desc": "手持物、饰品与前景点缀（最多选 3 项）",
    },
]

SLOT_MAP: dict[str, dict[str, Any]] = {s["key"]: s for s in SLOTS}
SLOT_ROLL_ORDER: tuple[str, ...] = (
    "framing",
    "scene",
    "pose",
    "outfit",
    "style",
    "lighting",
    "expression",
    "props",
)

STANDARD_AXES: dict[str, dict[str, Any]] = {
    "env": {
        "label": "空间环境",
        "values": {"indoor": "室内", "outdoor": "室外", "studio": "纯色棚拍"},
    },
    "time": {
        "label": "时段光线",
        "values": {"day": "白天", "sunset": "黄昏日落", "night": "夜晚"},
    },
    "weather": {
        "label": "天气状态",
        "values": {"clear": "晴朗", "rain": "雨天", "snow": "雪天"},
    },
    "light": {
        "label": "明暗基调",
        "values": {"highkey": "明亮高调", "lowkey": "暗场低调"},
    },
    "posture": {
        "label": "身体体态",
        "values": {"stand": "站姿", "sit": "坐姿", "lie": "卧姿", "dynamic": "奔跑/跳跃动态"},
    },
    "scope": {
        "label": "景别范围",
        "values": {"closeup": "面部特写", "fullbody": "需要全身"},
    },
    "mood": {
        "label": "情绪基调",
        "values": {"cheerful": "明快欢愉", "melancholic": "安静忧郁", "cool": "冷峻克制"},
    },
    "color": {
        "label": "色彩体系",
        "values": {"monochrome": "黑白单色", "vibrant": "高饱和色彩"},
    },
}

STANDARD_UNIQUE_TAGS: dict[str, str] = {
    "res:both_hands": "双手占满（不可与其他手部占用叠放）",
    "res:one_hand_busy": "单手动作占用",
    "res:eye_state": "眼部状态互斥（如眨眼/闭眼/微困）",
    "res:mouth_expr": "嘴部主表情互斥",
    "res:camera_angle": "机位角度互斥（如俯拍/仰拍/背影）",
    "res:headwear": "头饰互斥",
}


def _clean_tag_list(parts: list[str], drops: list[str] | None = None) -> tuple[str, list[str]]:
    """Deduplicate comma-separated tags and return (joined_text, removed_tokens)."""
    drop_low = [d.strip().lower() for d in (drops or []) if d and d.strip()]
    seen: set[str] = set()
    out: list[str] = []
    removed: list[str] = []
    removed_seen: set[str] = set()
    for part in parts:
        if not part:
            continue
        for tok in str(part).split(","):
            t = tok.strip()
            if not t:
                continue
            tl = t.lower()
            if drop_low and any(d in tl for d in drop_low):
                if tl not in removed_seen:
                    removed_seen.add(tl)
                    removed.append(t)
                continue
            if tl in seen:
                continue
            seen.add(tl)
            out.append(t)
    return ", ".join(out), removed


def _parse_axes(excl_tags: list[str]) -> dict[str, str]:
    axes: dict[str, str] = {}
    for tag in excl_tags or []:
        s = str(tag or "").strip().lower()
        if ":" in s:
            ax, val = s.split(":", 1)
            ax, val = ax.strip(), val.strip()
            if ax and val:
                axes[ax] = val
    return axes


def check_pair_conflict(a: dict[str, Any], b: dict[str, Any]) -> str | None:
    """Return a human-readable conflict reason if two blocks conflict, else None."""
    if not a or not b:
        return None
    aid = str(a.get("id") or "")
    bid = str(b.get("id") or "")
    if not aid or not bid or aid == bid:
        return None

    # Rule 1: Explicit symmetric ID conflict
    if bid in (a.get("conflicts") or []) or aid in (b.get("conflicts") or []):
        return "显式规则互斥"

    # Rule 2: Standard semantic mutual-exclusion axes (same axis, different value)
    axes_a = _parse_axes(a.get("excl_tags") or [])
    axes_b = _parse_axes(b.get("excl_tags") or [])
    for ax, va in axes_a.items():
        vb = axes_b.get(ax)
        if vb is not None and vb != va:
            ax_meta = STANDARD_AXES.get(ax)
            if ax_meta:
                ax_cn = ax_meta["label"]
                va_cn = ax_meta["values"].get(va, va)
                vb_cn = ax_meta["values"].get(vb, vb)
                return f"{ax_cn}冲突（{va_cn} vs {vb_cn}）"
            return f"语义轴冲突（{ax}:{va} vs {ax}:{vb}）"

    # Rule 3: Exclusive resource tags (same unique tag, plus both_hands vs one_hand_busy)
    u_a = {str(x).strip().lower() for x in (a.get("unique_tags") or []) if str(x).strip()}
    u_b = {str(x).strip().lower() for x in (b.get("unique_tags") or []) if str(x).strip()}
    shared = u_a & u_b
    if shared:
        first = sorted(shared)[0]
        return f"独占资源冲突（{STANDARD_UNIQUE_TAGS.get(first, first)}）"
    if ("res:both_hands" in u_a and "res:one_hand_busy" in u_b) or (
        "res:one_hand_busy" in u_a and "res:both_hands" in u_b
    ):
        return "手部占用冲突（双手动作无法再叠手持道具）"

    return None


def evaluate_selection_conflicts(
    selected_ids: list[str],
    block_map: dict[str, dict[str, Any]],
) -> list[dict[str, str]]:
    """Return all pairwise conflicts among selected_ids."""
    clean = [bid for bid in selected_ids if bid in block_map]
    conflicts: list[dict[str, str]] = []
    for i in range(len(clean)):
        for j in range(i + 1, len(clean)):
            a = block_map[clean[i]]
            b = block_map[clean[j]]
            reason = check_pair_conflict(a, b)
            if reason:
                conflicts.append(
                    {
                        "a": a["id"],
                        "a_label": a.get("label") or a["id"],
                        "b": b["id"],
                        "b_label": b.get("label") or b["id"],
                        "reason": reason,
                    }
                )
    return conflicts


def roll_compatible_blocks(
    locked_ids: list[str],
    random_slots: list[str],
    block_map: dict[str, dict[str, Any]],
    rng: random.Random,
) -> tuple[list[str], dict[str, str]]:
    """Starting from locked_ids, roll 1 conflict-free block per slot in random_slots."""
    chosen: list[str] = []
    seen: set[str] = set()
    for bid in locked_ids:
        if bid in block_map and bid not in seen:
            chosen.append(bid)
            seen.add(bid)

    slot_set = {s for s in random_slots if s in SLOT_MAP}
    ordered_random = [s for s in SLOT_ROLL_ORDER if s in slot_set]
    rolled_map: dict[str, str] = {}

    for slot_key in ordered_random:
        # Respect slot cap if user already locked something in that slot
        slot_def = SLOT_MAP[slot_key]
        already_in_slot = [bid for bid in chosen if block_map[bid].get("slot") == slot_key]
        if len(already_in_slot) >= int(slot_def["max_select"]):
            continue

        candidates = [
            b
            for b in block_map.values()
            if b.get("slot") == slot_key and b["id"] not in seen
        ]
        compatible = []
        for cand in candidates:
            if all(check_pair_conflict(cand, block_map[cid]) is None for cid in chosen):
                compatible.append(cand)

        if compatible:
            pick = rng.choice(compatible)
            chosen.append(pick["id"])
            seen.add(pick["id"])
            rolled_map[slot_key] = pick["id"]

    # Sort chosen by slot order for deterministic, clean prompt ordering
    chosen.sort(key=lambda bid: (SLOT_MAP.get(block_map[bid].get("slot", ""), {}).get("order", 99), bid))
    return chosen, rolled_map


def compile_block_prompt(
    char_obj: dict[str, Any],
    body_obj: dict[str, Any],
    chosen_blocks: list[dict[str, Any]],
    presets_raw: dict[str, Any],
    *,
    extra_pos: str = "",
    extra_neg: str = "",
    safety_base: bool = True,
    drops: list[str] | None = None,
    sfw_only: bool = False,
) -> dict[str, Any]:
    """Compile final positive & negative prompts for Block Mode with outfit replacement and neg_off."""
    quality_prefix = str(presets_raw.get("quality_prefix") or "masterpiece, best quality, highres").strip()
    base_negative = str(presets_raw.get("base_negative") or "lowres, worst quality, bad anatomy, bad hands").strip()

    ordered = sorted(
        chosen_blocks,
        key=lambda b: (SLOT_MAP.get(str(b.get("slot") or ""), {}).get("order", 99), str(b.get("id") or "")),
    )

    has_outfit_block = any(str(b.get("slot") or "") == "outfit" for b in ordered)
    char_outfit = str(char_obj.get("outfit") or "").strip()
    outfit_replaced = bool(has_outfit_block and char_outfit)

    pos_parts: list[str] = []
    if safety_base:
        pos_parts.append(quality_prefix)
    pos_parts.append(str(body_obj.get("pos") or ""))
    pos_parts.append(str(char_obj.get("trig") or ""))
    pos_parts.append(str(char_obj.get("look") or ""))
    if not has_outfit_block and char_outfit:
        pos_parts.append(char_outfit)

    neg_off_tokens: list[str] = []
    block_neg_parts: list[str] = []
    for blk in ordered:
        pos_parts.append(str(blk.get("pos") or ""))
        if blk.get("neg"):
            block_neg_parts.append(str(blk.get("neg") or ""))
        for tok in blk.get("neg_off") or []:
            t = str(tok or "").strip()
            if t:
                neg_off_tokens.append(t)

    if extra_pos:
        pos_parts.append(extra_pos)

    prompt, _ = _clean_tag_list(pos_parts, drops=drops)

    neg_drops = list(drops or []) + neg_off_tokens
    neg_parts: list[str] = []
    if safety_base:
        neg_parts.append(base_negative)
    neg_parts.append(str(body_obj.get("neg") or ""))
    neg_parts.extend(block_neg_parts)
    if extra_neg:
        neg_parts.append(extra_neg)
    if sfw_only:
        neg_parts.append("nsfw, nude, explicit")

    negative, removed_neg = _clean_tag_list(neg_parts, drops=neg_drops)

    # Specifically track which base_negative tokens were stripped by neg_off
    _, removed_by_neg_off = _clean_tag_list([base_negative] if safety_base else [], drops=neg_off_tokens)

    warnings: list[str] = []
    if not safety_base:
        warnings.append("已关闭「防古神安全底座」：未注入默认质量前置词与防多手/畸形基础负面词。")
    if has_outfit_block and not char_outfit and str(char_obj.get("look") or "").strip():
        warnings.append("当前角色未拆分「默认服装 outfit」字段，若 look 中包含旧衣服词建议在「+ 添加角色」中拆分或通过剔除词去重。")

    return {
        "prompt": prompt,
        "negative": negative,
        "removed_neg": removed_by_neg_off,
        "removed_all_neg": removed_neg,
        "outfit_replaced": outfit_replaced,
        "has_outfit_block": has_outfit_block,
        "warnings": warnings,
    }


def _normalize_block(raw: Any, pack_id: str, idx: int) -> tuple[dict[str, Any] | None, list[str]]:
    errors: list[str] = []
    if not isinstance(raw, dict):
        return None, [f"blocks[{idx}] 必须是 JSON 对象"]

    bid = str(raw.get("id") or "").strip()
    if not BLOCK_ID_RE.match(bid):
        errors.append(f"blocks[{idx}].id 非法（须以字母/数字开头，仅含字母/数字/_/-，最多 64 字符）: {bid!r}")

    slot = str(raw.get("slot") or "").strip()
    if slot not in SLOT_MAP:
        errors.append(f"blocks[{idx}] ({bid}) 的 slot 非法: {slot!r}，允许值: {', '.join(SLOT_MAP.keys())}")

    label = str(raw.get("label") or "").strip()
    if not label:
        errors.append(f"blocks[{idx}] ({bid}) 缺少 label（按钮显示名称）")

    pos = str(raw.get("pos") or "").strip()
    if not pos:
        errors.append(f"blocks[{idx}] ({bid}) 缺少 pos（正向提示词）")

    neg = str(raw.get("neg") or "").strip()
    desc = str(raw.get("desc") or "").strip()

    def _str_list(val: Any, field: str) -> list[str]:
        if val is None or val == "":
            return []
        if isinstance(val, str):
            return [x.strip() for x in val.split(",") if x.strip()]
        if isinstance(val, list):
            return [str(x).strip() for x in val if str(x).strip()]
        errors.append(f"blocks[{idx}] ({bid}).{field} 必须是字符串数组")
        return []

    neg_off = _str_list(raw.get("neg_off"), "neg_off")
    excl_tags = [t.lower() for t in _str_list(raw.get("excl_tags"), "excl_tags")]
    unique_tags = [t.lower() for t in _str_list(raw.get("unique_tags"), "unique_tags")]
    conflicts = _str_list(raw.get("conflicts"), "conflicts")

    for et in excl_tags:
        if not EXCL_TAG_RE.match(et):
            errors.append(f"blocks[{idx}] ({bid}).excl_tags 含非法标签 {et!r}（须为 axis:value 格式，如 env:indoor）")

    if bid and bid in conflicts:
        errors.append(f"blocks[{idx}] ({bid}).conflicts 不能包含自身 ID")

    if errors:
        return None, errors

    return (
        {
            "id": bid,
            "slot": slot,
            "label": label,
            "desc": desc,
            "pos": pos,
            "neg": neg,
            "neg_off": neg_off,
            "excl_tags": excl_tags,
            "unique_tags": unique_tags,
            "conflicts": conflicts,
            "pack_id": pack_id,
        },
        [],
    )


def validate_block_pack(
    pack_obj: Any,
    base_negative: str = "",
    existing_ids: set[str] | None = None,
) -> dict[str, Any]:
    """Validate a block pack JSON object and return structured errors, warnings, and stats."""
    errors: list[str] = []
    warnings: list[str] = []
    existing_ids = existing_ids or set()

    if not isinstance(pack_obj, dict):
        return {"ok": False, "errors": ["顶层必须是 JSON 对象"], "warnings": [], "stats": {}}

    schema_ver = pack_obj.get("schema_version", 1)
    if schema_ver != 1:
        errors.append(f"不支持的 schema_version: {schema_ver!r}（当前仅支持 1）")

    pack_id = str(pack_obj.get("pack_id") or "").strip()
    if pack_id == CUSTOM_PACK_ID:
        pass
    elif not PACK_ID_RE.match(pack_id):
        errors.append(f"pack_id 非法（须以字母/数字开头，仅含字母/数字/_/-，最多 48 字符）: {pack_id!r}")
    elif pack_id == "core_sfw":
        errors.append("pack_id 不能使用内置保留名 'core_sfw'，请换一个自定义包名")

    name = str(pack_obj.get("name") or "").strip()
    if not name:
        errors.append("缺少 name（积木包显示名称）")

    raw_blocks = pack_obj.get("blocks")
    if not isinstance(raw_blocks, list) or len(raw_blocks) == 0:
        errors.append("blocks 必须是非空数组")
        return {"ok": False, "errors": errors, "warnings": warnings, "stats": {}}

    base_neg_tokens = {t.strip().lower() for t in base_negative.split(",") if t.strip()}
    seen_ids: set[str] = set()
    normalized: list[dict[str, Any]] = []
    slot_counts: dict[str, int] = {}

    for idx, rb in enumerate(raw_blocks):
        blk, b_errs = _normalize_block(rb, pack_id or "unnamed", idx)
        if b_errs:
            errors.extend(b_errs)
            continue
        assert blk is not None
        bid = blk["id"]
        if bid in seen_ids:
            errors.append(f"包内存在重复积木 ID: {bid}")
            continue
        seen_ids.add(bid)
        if bid in existing_ids:
            warnings.append(f"积木 ID '{bid}' 与已加载的其他积木包重名，导入后将覆盖同名 ID。")

        # Smart warning: check if pos tokens collide with base_negative without neg_off
        neg_off_low = {t.lower() for t in blk["neg_off"]}
        pos_tokens = [t.strip().lower() for t in blk["pos"].split(",") if t.strip()]
        for pt in pos_tokens:
            if pt in base_neg_tokens and not any(no in pt or pt in no for no in neg_off_low):
                warnings.append(
                    f"积木 '{bid}'（{blk['label']}）的正向词 '{pt}' 命中基础负面词，建议在 neg_off 中加入 '{pt}' 防画面打架。"
                )

        # Smart warning: check unrecognized custom excl_tags axes
        for et in blk["excl_tags"]:
            ax, val = et.split(":", 1)
            if ax not in STANDARD_AXES:
                warnings.append(f"积木 '{bid}' 使用了扩展互斥轴 '{et}'（非内置 8 轴，但仍会在同轴异值时自动生效）。")
            elif val not in STANDARD_AXES[ax]["values"]:
                warnings.append(f"积木 '{bid}' 的标签 '{et}' 使用了扩展轴值 '{val}'（仍会与该轴其他值自动互斥）。")

        slot_counts[blk["slot"]] = slot_counts.get(blk["slot"], 0) + 1
        normalized.append(blk)

    all_known = seen_ids | existing_ids
    for blk in normalized:
        for cid in blk["conflicts"]:
            if cid not in all_known:
                warnings.append(f"积木 '{blk['id']}' 的显式冲突目标 '{cid}' 当前未加载（若为可选包 ID 可忽略）。")

    return {
        "ok": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
        "stats": {
            "pack_id": pack_id,
            "name": name,
            "block_count": len(normalized),
            "slots": slot_counts,
        },
        "normalized": {
            "schema_version": 1,
            "pack_id": pack_id,
            "name": name,
            "description": str(pack_obj.get("description") or "").strip(),
            "author": str(pack_obj.get("author") or "").strip(),
            "version": str(pack_obj.get("version") or "1.0.0").strip(),
            "sfw": bool(pack_obj.get("sfw", True)),
            "blocks": [
                {k: v for k, v in b.items() if k != "pack_id"}
                for b in normalized
            ],
        }
        if len(errors) == 0
        else None,
    }


class BlockStore:
    """Manages built-in default_blocks.json + hot-reloading DATA_ROOT/presets/block_packs/*.json."""

    def __init__(self, packs_dir: Path | None = None, preset_store: Any | None = None) -> None:
        self.packs_dir = packs_dir or (get_data_root() / "presets" / "block_packs")
        self.packs_dir.mkdir(parents=True, exist_ok=True)
        self.preset_store = preset_store
        self.state_path = self.packs_dir / STATE_FILENAME
        self.custom_path = self.packs_dir / f"{CUSTOM_PACK_ID}.json"
        self._lock = threading.Lock()
        self._sig: tuple[Any, ...] | None = None
        self._cache: dict[str, Any] | None = None

    def _base_negative(self) -> str:
        if self.preset_store is not None:
            try:
                return str(self.preset_store.get_raw().get("base_negative") or "")
            except Exception:
                pass
        return "lowres, worst quality, monochrome, comic, blurry"

    def _dir_sig(self) -> tuple[Any, ...]:
        items: list[tuple[str, int, int]] = []
        builtin = get_default_blocks_path()
        try:
            st = builtin.stat()
            items.append(("__builtin__", st.st_mtime_ns, st.st_size))
        except OSError:
            pass
        if self.packs_dir.is_dir():
            for p in sorted(self.packs_dir.glob("*.json")):
                try:
                    st = p.stat()
                    items.append((p.name, st.st_mtime_ns, st.st_size))
                except OSError:
                    pass
        return tuple(items)

    def _read_state_unlocked(self) -> dict[str, Any]:
        if self.state_path.is_file():
            try:
                obj = json.loads(self.state_path.read_text(encoding="utf-8-sig"))
                if isinstance(obj, dict):
                    dis = obj.get("disabled_packs")
                    if isinstance(dis, list):
                        return {"disabled_packs": [str(x).strip() for x in dis if str(x).strip()]}
            except Exception:
                pass
        return {"disabled_packs": []}

    def _write_state_unlocked(self, disabled_packs: list[str]) -> None:
        self.packs_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.state_path.with_suffix(".json.tmp")
        tmp.write_text(
            json.dumps({"disabled_packs": sorted(set(disabled_packs))}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        os.replace(tmp, self.state_path)

    def _load_pack_file(self, path: Path, builtin: bool = False) -> dict[str, Any] | None:
        try:
            raw = json.loads(path.read_text(encoding="utf-8-sig"))
            if not isinstance(raw, dict):
                return None
            pack_id = str(raw.get("pack_id") or path.stem).strip()
            blocks: list[dict[str, Any]] = []
            for idx, rb in enumerate(raw.get("blocks") or []):
                blk, errs = _normalize_block(rb, pack_id, idx)
                if blk and not errs:
                    blocks.append(blk)
            return {
                "pack_id": pack_id,
                "name": str(raw.get("name") or pack_id),
                "description": str(raw.get("description") or ""),
                "author": str(raw.get("author") or ""),
                "version": str(raw.get("version") or "1.0.0"),
                "sfw": bool(raw.get("sfw", True)),
                "builtin": builtin,
                "is_custom": pack_id == CUSTOM_PACK_ID,
                "file": path.name,
                "blocks": blocks,
            }
        except Exception:
            return None

    def get_catalog(self, refresh: bool = False) -> dict[str, Any]:
        """Return full block catalog (slots, axes, packs metadata, active merged blocks)."""
        with self._lock:
            sig = self._dir_sig()
            if self._cache is not None and not refresh and sig == self._sig:
                return self._cache

            disabled = set(self._read_state_unlocked().get("disabled_packs") or [])
            loaded_packs: list[dict[str, Any]] = []

            builtin_path = get_default_blocks_path()
            if builtin_path.is_file():
                bp = self._load_pack_file(builtin_path, builtin=True)
                if bp:
                    loaded_packs.append(bp)

            if self.packs_dir.is_dir():
                for p in sorted(self.packs_dir.glob("*.json")):
                    if p.name == STATE_FILENAME:
                        continue
                    pk = self._load_pack_file(p, builtin=False)
                    if pk:
                        loaded_packs.append(pk)

            # Merge active blocks in pack order (later packs override duplicate IDs)
            block_map: dict[str, dict[str, Any]] = {}
            packs_meta: list[dict[str, Any]] = []
            for pk in loaded_packs:
                enabled = pk["pack_id"] not in disabled
                packs_meta.append(
                    {
                        "pack_id": pk["pack_id"],
                        "name": pk["name"],
                        "description": pk["description"],
                        "author": pk["author"],
                        "version": pk["version"],
                        "sfw": pk["sfw"],
                        "builtin": pk["builtin"],
                        "is_custom": pk["is_custom"],
                        "enabled": enabled,
                        "block_count": len(pk["blocks"]),
                        "file": pk["file"],
                    }
                )
                if enabled:
                    for blk in pk["blocks"]:
                        block_map[blk["id"]] = dict(blk)

            # Make explicit conflicts symmetric in memory for fast O(1) lookup
            for bid, blk in block_map.items():
                for cid in list(blk.get("conflicts") or []):
                    other = block_map.get(cid)
                    if other is not None and bid not in other["conflicts"]:
                        other["conflicts"] = list(other["conflicts"]) + [bid]

            blocks_list = sorted(
                block_map.values(),
                key=lambda b: (SLOT_MAP.get(b["slot"], {}).get("order", 99), b["pack_id"] != "core_sfw", b["id"]),
            )

            catalog = {
                "updated_at": int(time.time() * 1000),
                "packs_dir": str(self.packs_dir),
                "slots": SLOTS,
                "axes": STANDARD_AXES,
                "unique_tags": STANDARD_UNIQUE_TAGS,
                "packs": packs_meta,
                "blocks": blocks_list,
                "block_map": block_map,
            }
            self._cache = catalog
            self._sig = sig
            return catalog

    def get_public_payload(self, refresh: bool = False) -> dict[str, Any]:
        cat = self.get_catalog(refresh=refresh)
        return {k: v for k, v in cat.items() if k != "block_map"}

    def validate_pack(self, pack_obj: Any) -> dict[str, Any]:
        cat = self.get_catalog()
        pack_id = str(pack_obj.get("pack_id") or "").strip() if isinstance(pack_obj, dict) else ""
        other_ids = {
            b["id"]
            for b in cat["blocks"]
            if b.get("pack_id") != pack_id
        }
        res = validate_block_pack(pack_obj, base_negative=self._base_negative(), existing_ids=other_ids)
        return {k: v for k, v in res.items() if k != "normalized"}

    def import_pack(self, pack_obj: Any) -> dict[str, Any]:
        cat = self.get_catalog()
        pack_id = str(pack_obj.get("pack_id") or "").strip() if isinstance(pack_obj, dict) else ""
        other_ids = {b["id"] for b in cat["blocks"] if b.get("pack_id") != pack_id}
        res = validate_block_pack(pack_obj, base_negative=self._base_negative(), existing_ids=other_ids)
        if not res["ok"] or not res["normalized"]:
            raise ValueError("积木包校验失败：" + "；".join(res["errors"][:5]))

        norm = res["normalized"]
        pid = norm["pack_id"]
        with self._lock:
            self.packs_dir.mkdir(parents=True, exist_ok=True)
            dest = self.packs_dir / f"{pid}.json"
            tmp = dest.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(norm, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, dest)
            # Auto-enable on import
            st = self._read_state_unlocked()
            dis = [x for x in st["disabled_packs"] if x != pid]
            self._write_state_unlocked(dis)
            self._cache = None
        return {
            "ok": True,
            "pack_id": pid,
            "warnings": res["warnings"],
            "stats": res["stats"],
            "catalog": self.get_public_payload(refresh=True),
        }

    def toggle_pack(self, pack_id: str, enabled: bool) -> dict[str, Any]:
        pid = (pack_id or "").strip()
        cat = self.get_catalog()
        if not any(p["pack_id"] == pid for p in cat["packs"]):
            raise ValueError(f"积木包不存在: {pid}")
        with self._lock:
            st = self._read_state_unlocked()
            dis = [x for x in st["disabled_packs"] if x != pid]
            if not enabled:
                dis.append(pid)
            self._write_state_unlocked(dis)
            self._cache = None
        return {"ok": True, "pack_id": pid, "enabled": enabled, "catalog": self.get_public_payload(refresh=True)}

    def delete_pack(self, pack_id: str) -> dict[str, Any]:
        pid = (pack_id or "").strip()
        if not pid or pid == "core_sfw":
            raise ValueError("内置核心积木包不可删除（可点击禁用开关停用）")
        target = self.packs_dir / f"{pid}.json"
        if not target.is_file():
            raise ValueError(f"未找到可删除的积木包文件: {pid}")
        with self._lock:
            target.unlink()
            st = self._read_state_unlocked()
            dis = [x for x in st["disabled_packs"] if x != pid]
            self._write_state_unlocked(dis)
            self._cache = None
        return {"ok": True, "pack_id": pid, "catalog": self.get_public_payload(refresh=True)}

    def export_pack(self, pack_id: str) -> tuple[str, dict[str, Any]]:
        pid = (pack_id or "").strip()
        if pid == "core_sfw":
            src = get_default_blocks_path()
            if not src.is_file():
                raise FileNotFoundError("未找到内置积木包")
            return "core_sfw.json", json.loads(src.read_text(encoding="utf-8-sig"))
        target = self.packs_dir / f"{pid}.json"
        if not target.is_file():
            raise FileNotFoundError(f"积木包不存在: {pid}")
        return f"{pid}.json", json.loads(target.read_text(encoding="utf-8-sig"))

    def upsert_custom_block(self, payload: dict[str, Any]) -> dict[str, Any]:
        bid = str(payload.get("id") or "").strip()
        if not bid:
            slug = re.sub(r"[^a-zA-Z0-9]+", "_", str(payload.get("slot") or "blk")).strip("_")
            bid = f"custom_{slug}_{int(time.time()) % 100000}"
        blk_in = {
            "id": bid,
            "slot": payload.get("slot"),
            "label": payload.get("label"),
            "desc": payload.get("desc", ""),
            "pos": payload.get("pos"),
            "neg": payload.get("neg", ""),
            "neg_off": payload.get("neg_off", []),
            "excl_tags": payload.get("excl_tags", []),
            "unique_tags": payload.get("unique_tags", []),
            "conflicts": payload.get("conflicts", []),
        }
        norm_blk, errs = _normalize_block(blk_in, CUSTOM_PACK_ID, 0)
        if errs or not norm_blk:
            raise ValueError("自定义积木校验失败：" + "；".join(errs))

        clean_blk = {k: v for k, v in norm_blk.items() if k != "pack_id"}
        with self._lock:
            if self.custom_path.is_file():
                try:
                    pack_raw = json.loads(self.custom_path.read_text(encoding="utf-8-sig"))
                except Exception:
                    pack_raw = {}
            else:
                pack_raw = {}
            blocks = [b for b in (pack_raw.get("blocks") or []) if isinstance(b, dict) and b.get("id") != bid]
            blocks.append(clean_blk)
            out_pack = {
                "schema_version": 1,
                "pack_id": CUSTOM_PACK_ID,
                "name": "我的自定义积木",
                "description": "在 Web 控制台通过「+ 自定义积木」创建的个人积木。",
                "author": "User",
                "version": "1.0.0",
                "sfw": True,
                "blocks": blocks,
            }
            tmp = self.custom_path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(out_pack, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, self.custom_path)
            self._cache = None
        return {"ok": True, "block": norm_blk, "catalog": self.get_public_payload(refresh=True)}

    def delete_custom_block(self, block_id: str) -> dict[str, Any]:
        bid = (block_id or "").strip()
        if not bid or not self.custom_path.is_file():
            raise ValueError(f"未找到自定义积木: {bid}")
        with self._lock:
            pack_raw = json.loads(self.custom_path.read_text(encoding="utf-8-sig"))
            orig = list(pack_raw.get("blocks") or [])
            kept = [b for b in orig if isinstance(b, dict) and b.get("id") != bid]
            if len(kept) == len(orig):
                raise ValueError(f"自定义积木不存在: {bid}")
            if kept:
                pack_raw["blocks"] = kept
                tmp = self.custom_path.with_suffix(".json.tmp")
                tmp.write_text(json.dumps(pack_raw, ensure_ascii=False, indent=2), encoding="utf-8")
                os.replace(tmp, self.custom_path)
            else:
                self.custom_path.unlink()
            self._cache = None
        return {"ok": True, "id": bid, "catalog": self.get_public_payload(refresh=True)}
