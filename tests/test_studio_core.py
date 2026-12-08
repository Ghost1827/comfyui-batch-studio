"""Unit & HTTP integration tests for ComfyUI Batch Studio v1.1.0."""

from __future__ import annotations

import json
import random
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from studio.blocks import (
    BlockStore,
    SLOTS,
    check_pair_conflict,
    compile_block_prompt,
    evaluate_selection_conflicts,
    roll_compatible_blocks,
    validate_block_pack,
)
from studio.config import ConfigManager
from studio.engine import BatchEngine, build_workflow, plan_jobs
from studio.paths import get_default_blocks_path
from studio.presets import PresetStore
from ui.server import create_app_server, is_allowed_client


def _http(url: str, data: dict | None = None) -> tuple[int, dict]:
    if data is None:
        req = urllib.request.Request(url, method="GET")
    else:
        req = urllib.request.Request(
            url,
            data=json.dumps(data).encode("utf-8"),
            method="POST",
            headers={"Content-Type": "application/json"},
        )
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return resp.status, (json.loads(raw) if raw.strip().startswith("{") else {"raw": raw})
    except urllib.error.HTTPError as err:
        raw = err.read().decode("utf-8", errors="replace")
        return err.code, (json.loads(raw) if raw.strip().startswith("{") else {"raw": raw})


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


if __name__ == "__main__":
    unittest.main()
