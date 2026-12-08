"""Unit & HTTP integration tests for ComfyUI Batch Studio v1.0.0."""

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

from studio.config import ConfigManager
from studio.engine import BatchEngine, build_workflow, plan_jobs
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


if __name__ == "__main__":
    unittest.main()
