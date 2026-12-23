"""Unit & HTTP integration tests for ComfyUI Batch Studio v1.3.0."""

from __future__ import annotations

import json
import random
import struct
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
import zlib
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from studio.blocks import (
    BlockStore,
    SLOTS,
    check_pair_conflict,
    compile_block_prompt,
    evaluate_selection_conflicts,
    resolve_block_lora_slots,
    roll_compatible_blocks,
    validate_block_pack,
)
from studio.config import ConfigManager
from studio.engine import BatchEngine, build_workflow, plan_jobs
from studio.paths import get_default_blocks_path
from studio.presets import PresetStore
from ui.server import create_app_server, extract_png_metadata, is_allowed_client


def _http(url: str, data: dict | None = None, *, origin: str | None = None) -> tuple[int, dict]:
    if data is None:
        req = urllib.request.Request(url, method="GET")
    else:
        req = urllib.request.Request(
            url,
            data=json.dumps(data).encode("utf-8"),
            method="POST",
            headers={"Content-Type": "application/json"},
        )
    if origin is not None:
        req.add_header("Origin", origin)
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return resp.status, (json.loads(raw) if raw.strip().startswith("{") else {"raw": raw})
    except urllib.error.HTTPError as err:
        raw = err.read().decode("utf-8", errors="replace")
        return err.code, (json.loads(raw) if raw.strip().startswith("{") else {"raw": raw})


def _make_png_with_prompt(workflow: dict) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(kind + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", crc)

    return b"".join((
        b"\x89PNG\r\n\x1a\n",
        chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)),
        chunk(b"tEXt", b"prompt\x00" + json.dumps(workflow).encode("utf-8")),
        chunk(b"IDAT", zlib.compress(b"\x00\x00\x00\x00")),
        chunk(b"IEND", b""),
    ))


class TestStudioCore(unittest.TestCase):
    def test_config_validation_and_persistence(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "config.json"
            cm = ConfigManager(p)
            self.assertFalse(cm.get()["setup_completed"])
            cm.update({"setup_completed": True, "default_cfg": 5.5, "allow_ip_prefixes": "192.168., 100."})
            cm2 = ConfigManager(p)
            self.assertTrue(cm2.get()["setup_completed"])
            self.assertEqual(cm2.get()["default_cfg"], 5.5)
            self.assertEqual(cm2.get()["allow_ip_prefixes"], ["192.168.", "100."])
            with self.assertRaises(ValueError):
                cm.update({"comfy_url": "ftp://bad"})
            with self.assertRaises(ValueError):
                cm.update({"default_cfg": 99.0})

    def test_presets_seed_and_crud(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            cm = ConfigManager(tdp / "config.json")
            ps = PresetStore(cm, tdp / "presets" / "presets.json")
            meta = ps.get()
            char_keys = [c["key"] for c in meta["chars"]]
            self.assertIn("base_model", char_keys)
            self.assertGreaterEqual(len(meta["themes"]), 6)

            meta2 = ps.upsert_character(
                {
                    "key": "alice_test",
                    "cn": "爱丽丝测试",
                    "lora": "alice_il.safetensors",
                    "str": 0.9,
                    "trig": "alice",
                    "look": "silver hair, blue eyes",
                    "body": "standard",
                }
            )
            self.assertIn("alice_test", [c["key"] for c in meta2["chars"]])

            meta3 = ps.delete_character("alice_test")
            self.assertNotIn("alice_test", [c["key"] for c in meta3["chars"]])

    def test_plan_jobs_and_workflow_variants(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            cm = ConfigManager(tdp / "config.json")
            ps = PresetStore(cm, tdp / "presets" / "presets.json")
            raw = ps.get_raw()
            raw["chars"]["heavy"] = {
                "cn": "重LoRA测试",
                "lora": "char.safetensors",
                "str": 1.4,
                "trig": "heavy_trig",
                "look": "red hair, smile",
                "body": "standard",
            }
            raw["themes"]["heavy_th"] = {
                "cn": "双LoRA测试",
                "desc": "test",
                "sfw": False,
                "poses": ["upper body"],
                "faces": ["smile"],
                "scenes": ["studio"],
                "pos": "clean lighting",
                "neg": "blurry",
                "action_lora": "act.safetensors",
                "action_str": 1.2,
            }

            jobs, warns = plan_jobs(
                {
                    "chars": ["base_model", "heavy"],
                    "themes": ["heavy_th"],
                    "count": 2,
                    "drop": ["red hair"],
                    "cfg": 6.5,
                    "skip_hires": False,
                },
                raw,
                cm.get(),
                rng=random.Random(42),
            )
            self.assertEqual(len(jobs), 2)
            self.assertTrue(any("超过 2.2" in w for w in warns))
            self.assertTrue(any("CFG=6.5" in w for w in warns))
            self.assertNotIn("red hair", jobs[1]["prompt"])
            self.assertLessEqual(sum(s["str"] for s in jobs[1]["slots"]), 2.201)

            # 0-LoRA + embedded VAE + skip_hires
            wf0, seed0 = build_workflow({**jobs[0], "slots": [], "skip_hires": True}, checkpoint="demo.safetensors", vae_name="embedded")
            self.assertGreater(seed0, 0)
            self.assertNotIn("10", wf0)
            self.assertNotIn("20", wf0)
            self.assertNotIn("31", wf0)
            self.assertEqual(wf0["8"]["inputs"]["vae"], ["4", 2])
            self.assertEqual(wf0["3"]["inputs"]["model"], ["4", 0])

            # 2-LoRA + external VAE + Hires Fix
            wf2, _ = build_workflow(jobs[1], checkpoint="demo.safetensors", vae_name="sdxl_vae.safetensors")
            self.assertIn("10", wf2)
            self.assertIn("20", wf2)
            self.assertIn("22", wf2)
            self.assertIn("31", wf2)
            self.assertEqual(wf2["8"]["inputs"]["vae"], ["10", 0])
            self.assertEqual(wf2["31"]["inputs"]["model"], ["22", 0])

    def test_ip_whitelist(self) -> None:
        self.assertTrue(is_allowed_client("127.0.0.1", ["192.168."]))
        self.assertTrue(is_allowed_client("::ffff:192.168.1.5", ["192.168."]))
        self.assertFalse(is_allowed_client("8.8.8.8", ["192.168.", "10."]))

    def test_http_server_e2e_dryrun_and_gallery_mark(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            out_dir = tdp / "out"
            out_dir.mkdir(parents=True, exist_ok=True)
            httpd, port, ctx = create_app_server(host="127.0.0.1", port=18290, strict_port=False, data_root=tdp / "data")
            ctx["config"].update({"output_dir": str(out_dir), "setup_completed": True})
            th = threading.Thread(target=httpd.serve_forever, daemon=True)
            th.start()
            base = f"http://127.0.0.1:{port}"
            try:
                code, cfg_res = _http(f"{base}/api/config")
                self.assertEqual(code, 200)
                self.assertEqual(cfg_res["config"]["output_dir"], str(out_dir))

                code, meta = _http(f"{base}/api/meta")
                self.assertEqual(code, 200)
                self.assertGreaterEqual(len(meta["chars"]), 1)

                # DryRun via pure Python engine
                code, run_res = _http(
                    f"{base}/api/run/start",
                    {
                        "chars": ["base_model"],
                        "theme_mode": "pick",
                        "themes": ["portrait"],
                        "count": 3,
                        "dry_run": True,
                        "skip_hires": True,
                    },
                )
                self.assertEqual(code, 200)
                for _ in range(40):
                    _, st = _http(f"{base}/api/run/state")
                    if not st["running"]:
                        break
                    time.sleep(0.1)
                self.assertFalse(st["running"])
                self.assertEqual(st["exit_code"], 0)
                self.assertEqual(len(st["dry_jobs"]), 3)
                self.assertTrue((Path(st["batch_dir"]) / "_work" / "jobs.json").is_file())

                # Gallery bookmark round-trip on a minimal valid PNG
                sample_dir = out_dir / "20261208_demo_portrait"
                sample_dir.mkdir(parents=True, exist_ok=True)
                sample_png = sample_dir / "base_model_001_00001_.png"
                sample_png.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)

                code, mk = _http(
                    f"{base}/api/gallery/mark",
                    {"root": "out", "rel": "20261208_demo_portrait/base_model_001_00001_.png"},
                )
                self.assertEqual(code, 200)
                self.assertTrue(mk["ok"])

                code, loc = _http(f"{base}/api/gallery/mark_loc?root=out")
                self.assertEqual(code, 200)
                self.assertTrue(loc["found"])
                self.assertEqual(loc["page"], 1)
            finally:
                httpd.shutdown()
                httpd.server_close()

    def test_builtin_blocks_catalog_integrity(self) -> None:
        raw = json.loads(get_default_blocks_path().read_text(encoding="utf-8-sig"))
        # Temporarily rename pack_id for validator check since core_sfw is reserved for builtin
        test_copy = dict(raw)
        test_copy["pack_id"] = "core_sfw_check"
        res = validate_block_pack(
            test_copy,
            base_negative="lowres, worst quality, blurry, monochrome, comic, 4koma",
        )
        self.assertTrue(res["ok"], f"Builtin blocks validation errors: {res['errors']}")
        self.assertEqual(len(res["warnings"]), 0, f"Unexpected builtin warnings: {res['warnings']}")
        slots_covered = set(res["stats"]["slots"].keys())
        self.assertEqual(slots_covered, {s["key"] for s in SLOTS})
        self.assertGreaterEqual(res["stats"]["block_count"], 65)

    def test_dual_layer_conflict_detection(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            bs = BlockStore(Path(td) / "block_packs")
            bmap = bs.get_catalog()["block_map"]

            # 1) Same semantic axis, different value (scope:closeup vs scope:fullbody)
            r1 = check_pair_conflict(bmap["frame_closeup"], bmap["pose_sit_floor"])
            self.assertIsNotNone(r1)
            self.assertIn("景别范围", r1)

            # 2) Environment axis conflict (env:indoor vs env:outdoor)
            r2 = check_pair_conflict(bmap["scene_cafe"], bmap["scene_forest"])
            self.assertIsNotNone(r2)
            self.assertIn("空间环境", r2)

            # 3) Exclusive resource conflict (both_hands vs one_hand_busy)
            r3 = check_pair_conflict(bmap["pose_hands_behind"], bmap["prop_book"])
            self.assertIsNotNone(r3)
            self.assertIn("手部", r3)

            # 4) Explicit symmetric ID conflict (pose_lean_railing vs scene_studio)
            r4 = check_pair_conflict(bmap["scene_studio"], bmap["pose_lean_railing"])
            self.assertIsNotNone(r4)

            # 5) Compatible pair (upper body + cafe + gentle smile)
            self.assertIsNone(check_pair_conflict(bmap["frame_upper"], bmap["scene_cafe"]))
            self.assertIsNone(check_pair_conflict(bmap["scene_cafe"], bmap["expr_gentle_smile"]))

    def test_block_compile_outfit_replacement_and_neg_off(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            cm = ConfigManager(tdp / "config.json")
            ps = PresetStore(cm, tdp / "presets" / "presets.json")
            bs = BlockStore(tdp / "presets" / "block_packs", ps)
            bmap = bs.get_catalog()["block_map"]
            raw = ps.get_raw()
            ch = raw["chars"]["example_mage"]
            bp = raw["bodies"]["standard"]

            # Without outfit block -> keeps character default outfit
            c_keep = compile_block_prompt(ch, bp, [bmap["frame_upper"], bmap["style_ink_mono"]], raw, safety_base=True)
            self.assertFalse(c_keep["outfit_replaced"])
            self.assertIn("witch hat", c_keep["prompt"])
            self.assertIn("blue hair", c_keep["prompt"])
            self.assertIn("monochrome", c_keep["removed_neg"])
            self.assertNotIn("monochrome", c_keep["negative"])

            # With outfit block -> replaces default outfit while keeping hair/eyes look
            c_swap = compile_block_prompt(
                ch,
                bp,
                [bmap["frame_upper"], bmap["outfit_yukata"]],
                raw,
                safety_base=True,
            )
            self.assertTrue(c_swap["outfit_replaced"])
            self.assertNotIn("witch hat", c_swap["prompt"])
            self.assertIn("blue hair", c_swap["prompt"])
            self.assertIn("yukata", c_swap["prompt"])

            # Safety base off -> omits quality prefix and base_negative
            c_raw = compile_block_prompt(ch, bp, [bmap["frame_upper"]], raw, safety_base=False)
            self.assertNotIn("masterpiece", c_raw["prompt"])
            self.assertNotIn("bad anatomy", c_raw["negative"])

    def test_random_slots_batch_rolling_is_conflict_free(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            cm = ConfigManager(tdp / "config.json")
            ps = PresetStore(cm, tdp / "presets" / "presets.json")
            bs = BlockStore(tdp / "presets" / "block_packs", ps)
            cat = bs.get_catalog()
            bmap = cat["block_map"]

            jobs, _ = plan_jobs(
                {
                    "chars": ["base_model"],
                    "theme_mode": "blocks",
                    "count": 20,
                    "blocks_config": {
                        "selected": ["frame_closeup", "scene_rainy_window"],
                        "random_slots": ["pose", "lighting", "expression", "style", "props"],
                        "safety_base": True,
                        "allow_conflicts": False,
                    },
                },
                ps.get_raw(),
                cm.get(),
                rng=random.Random(123),
                block_catalog=cat,
            )
            self.assertEqual(len(jobs), 20)
            for job in jobs:
                confs = evaluate_selection_conflicts(job["blocks"], bmap)
                self.assertEqual(confs, [], f"Rolled job had conflicts: {confs}")
                self.assertNotIn("pose_sit_floor", job["blocks"])

    def test_validator_catches_missing_neg_off_and_bad_schema(self) -> None:
        bad = {
            "schema_version": 1,
            "pack_id": "test_pack",
            "name": "测试包",
            "blocks": [
                {
                    "id": "tp_style_comic",
                    "slot": "style",
                    "label": "四格漫画",
                    "pos": "monochrome, comic, 4koma",
                    "neg_off": [],
                }
            ],
        }
        res = validate_block_pack(bad, base_negative="lowres, monochrome, comic, 4koma")
        self.assertTrue(res["ok"])
        self.assertTrue(any("neg_off" in w for w in res["warnings"]))

        reserved = dict(bad, pack_id="core_sfw")
        res2 = validate_block_pack(reserved)
        self.assertFalse(res2["ok"])

    def test_http_blocks_pack_lifecycle_and_dryrun_e2e(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            out_dir = tdp / "out"
            out_dir.mkdir(parents=True, exist_ok=True)
            httpd, port, ctx = create_app_server(host="127.0.0.1", port=18310, strict_port=False, data_root=tdp / "data")
            ctx["config"].update({"output_dir": str(out_dir), "setup_completed": True})
            th = threading.Thread(target=httpd.serve_forever, daemon=True)
            th.start()
            base = f"http://127.0.0.1:{port}"
            try:
                # 1. GET /api/blocks
                code, cat = _http(f"{base}/api/blocks")
                self.assertEqual(code, 200)
                self.assertEqual(len(cat["slots"]), 8)
                self.assertGreaterEqual(len(cat["blocks"]), 65)

                # 2. Import custom pack
                pack_payload = {
                    "schema_version": 1,
                    "pack_id": "demo_ext",
                    "name": "外部测试积木包",
                    "blocks": [
                        {
                            "id": "demo_scene_train",
                            "slot": "scene",
                            "label": "黄昏车站",
                            "pos": "outdoors, rural train station at sunset",
                            "excl_tags": ["env:outdoor", "time:sunset"],
                        }
                    ],
                }
                code, vres = _http(f"{base}/api/blocks/validate", {"pack": pack_payload})
                self.assertEqual(code, 200)
                self.assertTrue(vres["ok"])

                code, ires = _http(f"{base}/api/blocks/pack/import", {"pack": pack_payload})
                self.assertEqual(code, 200)
                self.assertTrue(any(b["id"] == "demo_scene_train" for b in ires["catalog"]["blocks"]))

                # 3. Preview endpoint + conflict rejection
                code, prev = _http(
                    f"{base}/api/blocks/preview",
                    {
                        "chars": ["example_mage"],
                        "selected": ["frame_upper", "outfit_yukata", "demo_scene_train"],
                        "safety_base": True,
                    },
                )
                self.assertEqual(code, 200)
                self.assertTrue(prev["outfit_replaced"])
                self.assertEqual(prev["conflicts"], [])
                self.assertIn("rural train station", prev["prompt"])

                # 4. Block Mode DryRun E2E
                code, _ = _http(
                    f"{base}/api/run/start",
                    {
                        "chars": ["example_mage"],
                        "theme_mode": "blocks",
                        "count": 3,
                        "dry_run": True,
                        "skip_hires": True,
                        "blocks_config": {
                            "selected": ["frame_upper", "outfit_yukata", "demo_scene_train"],
                            "random_slots": ["expression"],
                            "safety_base": True,
                            "allow_conflicts": False,
                        },
                    },
                )
                self.assertEqual(code, 200)
                for _ in range(40):
                    _, st = _http(f"{base}/api/run/state")
                    if not st["running"]:
                        break
                    time.sleep(0.1)
                self.assertFalse(st["running"])
                self.assertEqual(st["exit_code"], 0)
                self.assertEqual(len(st["dry_jobs"]), 3)
                self.assertTrue(st["dry_jobs"][0]["outfit_replaced"])

                # 5. Add single custom block, save custom theme, toggle & delete pack
                code, cb = _http(
                    f"{base}/api/blocks/item",
                    {"slot": "props", "label": "纸风车", "pos": "holding small paper pinwheel"},
                )
                self.assertEqual(code, 200)
                custom_id = cb["block"]["id"]

                code, th_res = _http(
                    f"{base}/api/presets/theme",
                    {
                        "key": "saved_station_yukata",
                        "cn": "车站浴衣",
                        "pos": "upper body, summer yukata",
                        "scenes": ["outdoors, rural train station at sunset"],
                        "replace_outfit": True,
                    },
                )
                self.assertEqual(code, 200)
                self.assertTrue(any(t["key"] == "saved_station_yukata" and t["custom"] for t in th_res["meta"]["themes"]))

                code, _ = _http(f"{base}/api/blocks/item/delete", {"id": custom_id})
                self.assertEqual(code, 200)

                code, tog = _http(f"{base}/api/blocks/pack/toggle", {"pack_id": "demo_ext", "enabled": False})
                self.assertEqual(code, 200)
                self.assertFalse(any(b["id"] == "demo_scene_train" for b in tog["catalog"]["blocks"]))

                code, dl = _http(f"{base}/api/blocks/pack/export?pack_id=demo_ext")
                self.assertEqual(code, 200)
                self.assertEqual(dl["pack_id"], "demo_ext")

                code, _ = _http(f"{base}/api/blocks/pack/delete", {"pack_id": "demo_ext"})
                self.assertEqual(code, 200)
            finally:
                httpd.shutdown()
                httpd.server_close()

    def test_block_lora_slots_cap_char_priority_ban_and_a1111_validator(self) -> None:
        # 1. Validator catches A1111 <lora:...> in pos + missing LoRA file
        pack = {
            "schema_version": 1,
            "pack_id": "style_lora_pack",
            "name": "风格 LoRA 测试包",
            "blocks": [
                {
                    "id": "sl_style_a",
                    "slot": "style",
                    "label": "水彩风",
                    "pos": "watercolor, <lora:bad_inline:0.8>",
                    "lora": "style_a.safetensors",
                    "lora_str": 0.9,
                },
                {
                    "id": "sl_light_b",
                    "slot": "lighting",
                    "label": "丁达尔强化",
                    "pos": "god rays",
                    "lora": "light_b.safetensors",
                    "lora_str": 0.9,
                },
                {
                    "id": "sl_prop_c",
                    "slot": "props",
                    "label": "缺失LoRA道具",
                    "pos": "magic orb",
                    "lora": "missing_orb.safetensors",
                    "lora_str": 0.7,
                },
            ],
        }
        vres = validate_block_pack(pack, available_loras=["style_a.safetensors", "light_b.safetensors"])
        self.assertTrue(vres["ok"])
        self.assertEqual(vres["stats"]["lora_block_count"], 3)
        self.assertTrue(any("A1111" in w for w in vres["warnings"]))
        self.assertTrue(any("missing_orb.safetensors" in w for w in vres["warnings"]))

        # 2. Char LoRA priority + <= 2.2 attenuation (char 0.95 stays 0.95, blocks 0.9 + 0.9 scale to 1.25)
        ch = {"key": "hero", "cn": "测试角色", "lora": "hero_char.safetensors", "str": 0.95, "ban_action": ["forbidden"]}
        b1 = {"id": "sl_style_a", "slot": "style", "label": "水彩风", "pos": "watercolor", "lora": "style_a.safetensors", "lora_str": 0.9}
        b2 = {"id": "sl_light_b", "slot": "lighting", "label": "丁达尔强化", "pos": "god rays", "lora": "light_b.safetensors", "lora_str": 0.9}
        b3 = {"id": "sl_prop_c", "slot": "props", "label": "道具3", "pos": "orb", "lora": "orb.safetensors", "lora_str": 0.6}
        b_ban = {"id": "sl_ban", "slot": "pose", "label": "禁用动作", "pos": "pose", "lora": "forbidden_act.safetensors", "lora_str": 0.7}

        info = resolve_block_lora_slots(ch, [b1, b2], available_loras=["hero_char.safetensors", "style_a.safetensors"])
        self.assertEqual(len(info["slots"]), 3)
        self.assertTrue(info["scaled"])
        self.assertEqual(info["slots"][0]["str"], 0.95)  # char preserved!
        self.assertFalse(info["slots"][0]["scaled"])
        self.assertTrue(info["slots"][1]["scaled"])
        self.assertLessEqual(info["total_str"], 2.201)
        by_name = {s["name"]: s for s in info["slots"]}
        self.assertTrue(by_name["light_b.safetensors"]["missing"])  # light_b missing from available_loras
        self.assertFalse(by_name["style_a.safetensors"]["missing"])

        # 3. 3-slot overflow & ban_action error
        over = resolve_block_lora_slots(ch, [b1, b2, b3])
        self.assertGreaterEqual(len(over["errors"]), 1)
        self.assertEqual(len(over["slots"]), 3)

        banned = resolve_block_lora_slots(ch, [b_ban])
        self.assertGreaterEqual(len(banned["errors"]), 1)

        # 4. Random slot rolling automatically skips LoRA blocks that would exceed 3 slots
        bmap = {
            "sl_style_a": b1,
            "sl_light_b": b2,
            "sl_prop_c": b3,
            "sl_prop_free": {"id": "sl_prop_free", "slot": "props", "label": "无LoRA花瓣", "pos": "petals", "lora": "", "lora_str": 0.0},
        }
        chosen, rolled = roll_compatible_blocks(["sl_style_a", "sl_light_b"], ["props"], bmap, random.Random(7), char_obj=ch)
        self.assertEqual(rolled.get("props"), "sl_prop_free")
        self.assertNotIn("sl_prop_c", chosen)

    def test_block_lora_saved_to_custom_theme_and_engine_plan(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            cm = ConfigManager(tdp / "config.json")
            ps = PresetStore(cm, tdp / "presets" / "presets.json")
            ps.upsert_character(
                {
                    "key": "hero_lora",
                    "cn": "角色LoRA测试",
                    "lora": "hero.safetensors",
                    "str": 0.9,
                    "trig": "hero",
                    "look": "black hair",
                    "outfit": "jacket",
                    "body": "standard",
                }
            )
            ps.upsert_theme(
                {
                    "key": "custom_watercolor_theme",
                    "cn": "水彩风格自定义主题",
                    "pos": "upper body, watercolor",
                    "sfw": True,
                    "action_lora": "watercolor_il.safetensors",
                    "action_str": 0.7,
                }
            )
            jobs, _ = plan_jobs(
                {
                    "chars": ["hero_lora"],
                    "themes": ["custom_watercolor_theme"],
                    "count": 1,
                    "sfw": True,
                },
                ps.get_raw(),
                cm.get(),
                rng=random.Random(1),
            )
            self.assertEqual(len(jobs[0]["slots"]), 2)
            self.assertEqual(jobs[0]["slots"][0]["name"], "hero.safetensors")
            self.assertEqual(jobs[0]["slots"][1]["name"], "watercolor_il.safetensors")

    def test_bipolar_slider_lora_overrides_and_abs_cap(self) -> None:
        # 1. Validator accepts negative lora_str on slider LoRAs, rejects on normal LoRAs
        good_pack = {
            "schema_version": 1,
            "pack_id": "slider_test_pack",
            "name": "Slider Test Pack",
            "blocks": [
                {
                    "id": "sl_bipolar",
                    "slot": "lighting",
                    "label": "细节滑块",
                    "pos": "detailed shading",
                    "lora": "detail_slider_il.safetensors",
                    "lora_str": -0.8,
                }
            ],
        }
        res_ok = validate_block_pack(good_pack)
        self.assertTrue(res_ok["ok"], res_ok["errors"])

        bad_pack = {
            "schema_version": 1,
            "pack_id": "bad_neg_pack",
            "name": "Bad Neg Pack",
            "blocks": [
                {
                    "id": "sl_bad_neg",
                    "slot": "style",
                    "label": "普通负权",
                    "pos": "watercolor",
                    "lora": "normal_style.safetensors",
                    "lora_str": -0.5,
                }
            ],
        }
        res_bad = validate_block_pack(bad_pack)
        self.assertFalse(res_bad["ok"])

        # 2. Live lora_overrides + abs() <= 2.2 cap preserves char Slot 1 and negative slider sign
        ch = {"key": "hero", "cn": "测试角色", "lora": "hero_char.safetensors", "str": 0.95}
        b_slider = {
            "id": "sl_bipolar",
            "slot": "lighting",
            "label": "细节滑块",
            "pos": "detailed shading",
            "lora": "detail_slider_il.safetensors",
            "lora_str": 0.5,
        }
        b_style = {
            "id": "sl_style",
            "slot": "style",
            "label": "油画",
            "pos": "oil painting",
            "lora": "oil_style.safetensors",
            "lora_str": 0.6,
        }
        info = resolve_block_lora_slots(
            ch,
            [b_slider, b_style],
            lora_overrides={"sl_bipolar": -1.5, "sl_style": 0.8},
        )
        self.assertTrue(info["scaled"])
        self.assertEqual(info["slots"][0]["str"], 0.95)  # char preserved
        by_name = {s["name"]: s for s in info["slots"]}
        self.assertTrue(by_name["detail_slider_il.safetensors"]["is_slider"])
        self.assertLess(by_name["detail_slider_il.safetensors"]["str"], 0.0)  # negative sign preserved!
        self.assertLessEqual(info["total_str"], 2.201)

    def test_http_one_click_refine_from_png_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            out_dir = tdp / "out"
            batch_dir = out_dir / "20261208_demo_batch"
            batch_dir.mkdir(parents=True, exist_ok=True)
            sample_wf = {
                "3": {"inputs": {"seed": 987654321, "steps": 28, "cfg": 5.2, "sampler_name": "dpmpp_2m", "scheduler": "karras"}},
                "5": {"inputs": {"width": 832, "height": 1216}},
                "6": {"inputs": {"text": "masterpiece, 1girl, silver hair, sunset rooftop"}},
                "7": {"inputs": {"text": "lowres, worst quality"}},
                "20": {"inputs": {"lora_name": "hero_char.safetensors", "strength_model": 0.9}},
                "22": {"inputs": {"lora_name": "detail_slider_il.safetensors", "strength_model": -0.6}},
            }
            img_path = batch_dir / "hero_001_00001_.png"
            img_path.write_bytes(_make_png_with_prompt(sample_wf))

            srv, port, _ctx = create_app_server(host="127.0.0.1", port=18320, strict_port=False, data_root=tdp / "data")
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            base = f"http://127.0.0.1:{port}"
            try:
                def _post(path: str, payload: dict) -> dict:
                    req = urllib.request.Request(
                        f"{base}{path}",
                        data=json.dumps(payload).encode("utf-8"),
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    with urllib.request.urlopen(req, timeout=5) as r:
                        return json.loads(r.read().decode("utf-8"))

                _post("/api/config", {"output_dir": str(out_dir), "archive_dir": str(out_dir)})
                res = _post(
                    "/api/refine",
                    {"root": "out", "rel": "20261208_demo_batch/hero_001_00001_.png", "hires_denoise": 0.42, "dry_run": True},
                )
                self.assertTrue(res["ok"])

                st = {}
                for _ in range(40):
                    with urllib.request.urlopen(f"{base}/api/run/state", timeout=5) as r:
                        st = json.loads(r.read().decode("utf-8"))
                    if not st.get("running"):
                        break
                    time.sleep(0.1)
                self.assertEqual(st.get("exit_code"), 0, st)
                jobs = st.get("dry_jobs") or []
                self.assertEqual(len(jobs), 1)
                self.assertEqual(jobs[0]["seed"], 987654321)
                self.assertFalse(jobs[0]["skip_hires"])
                self.assertAlmostEqual(jobs[0]["hires_denoise"], 0.42, places=2)
                self.assertEqual(len(jobs[0]["slots"]), 2)
                self.assertEqual(jobs[0]["slots"][1]["str"], -0.6)
            finally:
                srv.shutdown()
                srv.server_close()

    def test_fast_draft_node_28_and_smart_img2img_refine(self) -> None:
        presets = {
            "chars": {"hero": {"cn": "Hero", "trig": "hero_char", "look": "blue hair", "lora": "hero.safetensors", "str": 0.85, "body": "standard"}},
            "themes": {"portrait": {"cn": "Portrait", "sfw": True, "poses": ["standing"], "pos": "portrait", "neg": ""}},
            "bodies": {"standard": {"cn": "Standard", "pos": "1girl", "neg": ""}},
            "scenes": {},
        }
        cfg = {"default_cfg": 5.0, "default_steps": 28, "default_width": 832, "default_height": 1216}
        jobs, _ = plan_jobs(
            {"chars": ["hero"], "themes": ["portrait"], "count": 1, "fast_draft": True},
            presets,
            cfg,
        )
        self.assertEqual(len(jobs), 1)
        j = jobs[0]
        self.assertTrue(j["fast_draft"])
        self.assertTrue(j["skip_hires"])
        self.assertEqual(j["steps"], 8)
        self.assertAlmostEqual(j["cfg"], 1.5, places=2)
        self.assertEqual(j["sampler"], "lcm")
        self.assertEqual(j["scheduler"], "normal")

        wf, _ = build_workflow(j, checkpoint="base.safetensors")
        self.assertIn("20", wf)
        self.assertIn("28", wf)
        self.assertEqual(wf["28"]["inputs"]["strength_model"], 1.0)
        self.assertEqual(wf["28"]["inputs"]["strength_clip"], 0.0)
        self.assertEqual(wf["3"]["inputs"]["model"], ["28", 0])
        self.assertNotIn("31", wf)

        # Smart refine img2img graph drops #28 DMD2 and uses LoadImage #45 -> ImageScale #30 -> VAEEncode #33 -> KSampler #31
        refine_job = {
            "prompt": "hero_char, portrait",
            "negative": "lowres",
            "seed": 42,
            "width": 832,
            "height": 1216,
            "steps": 28,
            "cfg": 5.0,
            "sampler": "dpmpp_2m",
            "scheduler": "karras",
            "hires_denoise": 0.45,
            "skip_hires": False,
            "fast_draft": False,
            "refine_image_name": "draft.png",
            "slots": [{"name": "hero.safetensors", "str": 0.85}],
        }
        rwf, _ = build_workflow(refine_job, checkpoint="base.safetensors")
        self.assertNotIn("28", rwf)
        self.assertNotIn("5", rwf)
        self.assertIn("45", rwf)
        self.assertEqual(rwf["45"]["inputs"]["image"], "draft.png")
        self.assertEqual(rwf["30"]["inputs"]["width"], 1248)
        self.assertEqual(rwf["30"]["inputs"]["height"], 1824)
        self.assertEqual(rwf["31"]["inputs"]["denoise"], 0.45)
        self.assertEqual(rwf["31"]["inputs"]["steps"], 28)

    def test_block_pack_export_delete_path_traversal_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            store = BlockStore(root / "packs")
            outside = root / "evil.json"
            outside.write_text('{"pack_id": "evil"}', encoding="utf-8")
            for pack_id in ("../evil", r"..\evil", str(outside.with_suffix(""))):
                for operation in (store.export_pack, store.delete_pack):
                    with self.subTest(pack_id=pack_id, operation=operation.__name__):
                        with self.assertRaises(ValueError):
                            operation(pack_id)
            self.assertEqual(json.loads(outside.read_text(encoding="utf-8")), {"pack_id": "evil"})

            store.upsert_custom_block(
                {"id": "custom_light", "slot": "lighting", "label": "Soft light", "pos": "soft light"},
            )
            filename, pack = store.export_pack("_custom")
            self.assertEqual((filename, pack["pack_id"]), ("_custom.json", "_custom"))
            self.assertTrue(store.delete_pack("_custom")["ok"])
            with self.assertRaises(FileNotFoundError):
                store.export_pack("_custom")

            with self.assertRaises(ValueError):
                store.delete_pack("core_sfw")
            filename, pack = store.export_pack("core_sfw")
            self.assertEqual((filename, pack["pack_id"]), ("core_sfw.json", "core_sfw"))

    def test_png_metadata_hires_denoise_xss_sanitized(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            image = Path(td) / "sample.png"
            for value, expected in (('"><img src=x onerror=alert(1)>', None), (0.45, 0.45)):
                with self.subTest(denoise=value):
                    image.write_bytes(_make_png_with_prompt({"31": {"inputs": {"denoise": value}}}))
                    parsed = extract_png_metadata(image)["parsed"]
                    self.assertTrue(parsed["hires"])
                    self.assertEqual(parsed["hires_denoise"], expected)

    def test_bipolar_negative_lora_saved_to_theme_and_planned(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            config = ConfigManager(root / "config.json")
            store = PresetStore(config, root / "presets.json")
            sliders = {
                "action_lora": "detail_slider_il.safetensors",
                "action_str": -0.8,
                "extra_lora": "lighting_slider_il.safetensors",
                "extra_str": -0.4,
            }
            store.upsert_theme({"key": "slider_portrait", "pos": "portrait", **sliders})
            raw = store.get_raw(refresh=True)
            theme = raw["themes"]["slider_portrait"]
            self.assertEqual({key: theme[key] for key in sliders}, sliders)

            jobs, _ = plan_jobs(
                {"theme_mode": "pick", "chars": ["base_model"], "themes": ["slider_portrait"], "count": 1},
                raw,
                config.get(),
                rng=random.Random(1),
            )
            self.assertEqual(len(jobs), 1)
            self.assertEqual(jobs[0]["theme"], "slider_portrait")
            self.assertEqual(jobs[0]["slots"], [
                {"name": sliders["action_lora"], "str": -0.8},
                {"name": sliders["extra_lora"], "str": -0.4},
            ])

    def test_workflow_templates_contain_no_private_lora_names(self) -> None:
        old_names = (
            "breastfeeding_action_il",
            "breast_slider_il",
            "certified_breeder_tattoo_il",
            "furina_3in1_il_v30",
            "tattoo_ext_il",
        )
        templates = sorted((ROOT / "workflows").glob("txt2img_*lora_api.json"))
        self.assertTrue(templates)
        for path in templates:
            with self.subTest(template=path.name):
                workflow = json.loads(path.read_text(encoding="utf-8"))
                self.assertIsInstance(workflow, dict)
                text = json.dumps(workflow).casefold()
                self.assertEqual([name for name in old_names if name in text], [])

    def test_http_origin_check_and_bookmark_compat(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            out_dir = root / "out"
            out_dir.mkdir()
            image = out_dir / "sample.png"
            image.write_bytes(_make_png_with_prompt({}))
            httpd, _, ctx = create_app_server(host="127.0.0.1", port=0, data_root=root / "data")
            with httpd:
                ctx["config"].update({"output_dir": str(out_dir)})
                base = f"http://127.0.0.1:{httpd.server_port}"
                worker = threading.Thread(target=httpd.serve_forever, daemon=True)
                worker.start()
                try:
                    mark_url = f"{base}/api/gallery/mark"
                    items_url = f"{base}/api/gallery/items?root=out"
                    bookmark = {"root": "out", "rel": image.name}
                    status, response = _http(mark_url, bookmark, origin="https://evil.example")
                    self.assertEqual(status, 403, response)
                    status, items = _http(items_url)
                    self.assertEqual(status, 200, items)
                    self.assertIs(items["has_mark"], False)

                    for clear_fields in ({"clear": True}, {"mark": False}):
                        with self.subTest(clear_fields=clear_fields):
                            status, response = _http(mark_url, bookmark, origin=base)
                            self.assertEqual(status, 200, response)
                            status, items = _http(items_url)
                            self.assertEqual(status, 200, items)
                            self.assertIs(items["has_mark"], True)

                            status, response = _http(mark_url, {**bookmark, **clear_fields}, origin=base)
                            self.assertEqual(status, 200, response)
                            self.assertIs(response["cleared"], True)
                            status, items = _http(items_url)
                            self.assertEqual(status, 200, items)
                            self.assertIs(items["has_mark"], False)
                finally:
                    httpd.shutdown()
                    worker.join()

    def test_refine_missing_source_image_reports_failure(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            source = root / "missing.png"
            engine = BatchEngine("http://127.0.0.1:8188")
            with (
                patch.object(engine, "_upload_image", side_effect=AssertionError("Unexpected upload")) as upload,
                patch.object(engine, "_submit", side_effect=AssertionError("Unexpected submission")) as submit,
            ):
                result = engine.run_batch(
                    {"theme_mode": "refine", "refine_job": {"prompt": "portrait", "refine_image": str(source)}},
                    presets_raw={},
                    cfg={"default_checkpoint": "base.safetensors"},
                    output_root=root / "out",
                    stop_event=threading.Event(),
                )
            self.assertGreaterEqual(result["failed"], 1)
            self.assertEqual(result["done"], 0)
            upload.assert_not_called()
            submit.assert_not_called()

    def test_cn_prep_rgba_lineart_and_multi_lora_workflow(self) -> None:
        from PIL import Image, ImageDraw
        from studio.cn_prep import preprocess_ref

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src = root / "rgba_sketch.png"
            # Transparent RGBA canvas with thin black lines (non-2:3 aspect ratio)
            im = Image.new("RGBA", (1200, 1200), (0, 0, 0, 0))
            draw = ImageDraw.Draw(im)
            draw.rectangle([200, 150, 1000, 1050], outline=(0, 0, 0, 255), width=4)
            im.save(src)

            dst_lineart = root / "out_lineart.png"
            tag_l = preprocess_ref(src, dst_lineart, mode="auto", cn_type="canny/lineart/anime_lineart/mlsd", width=832, height=1216)
            self.assertEqual(tag_l, "white_lineart->crisp_blackbg")
            with Image.open(dst_lineart) as out_l:
                self.assertEqual(out_l.size, (832, 1216))
                # Corner background should be black (0) after inversion
                self.assertEqual(out_l.convert("L").getpixel((5, 5)), 0)

            dst_scribble = root / "out_scribble.png"
            tag_s = preprocess_ref(src, dst_scribble, mode="auto", cn_type="hed/pidi/scribble/ted", width=832, height=1216)
            self.assertEqual(tag_s, "white_lineart->crisp_whitebg")
            with Image.open(dst_scribble) as out_s:
                self.assertEqual(out_s.size, (832, 1216))
                self.assertEqual(out_s.convert("L").getpixel((5, 5)), 255)

        # Multi-LoRA (3 slots) + ControlNet Union workflow wiring
        wf, _ = build_workflow(
            {
                "prompt": "1girl, solo",
                "negative": "lowres",
                "width": 832,
                "height": 1216,
                "slots": [
                    {"name": "char.safetensors", "str": 0.85},
                    {"name": "action.safetensors", "str": 0.6},
                    {"name": "style.safetensors", "str": 0.5},
                ],
                "cn_image_name": "studio_ref.png",
                "cn_type": "canny/lineart/anime_lineart/mlsd",
                "cn_strength": 0.85,
                "cn_end": 0.8,
            },
            checkpoint="base.safetensors",
        )
        for nid in ("20", "22", "24", "40", "41", "42", "43", "44"):
            self.assertIn(nid, wf)
        self.assertEqual(wf["3"]["inputs"]["positive"], ["44", 0])
        self.assertEqual(wf["31"]["inputs"]["positive"], ["44", 0])
        self.assertEqual(wf["43"]["inputs"]["type"], "canny/lineart/anime_lineart/mlsd")
        self.assertAlmostEqual(wf["44"]["inputs"]["strength"], 0.85)
        self.assertAlmostEqual(wf["44"]["inputs"]["end_percent"], 0.8)


if __name__ == "__main__":
    unittest.main()
