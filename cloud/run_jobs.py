#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
run_jobs.py —— 云端执行器（Colab / L4 · ComfyUI）

本地 gen.ps1 -DryRun 产出 jobs.json，云端只负责「照单拼工作流并提交」，
提示词逻辑一行都不复制到云端。

jobs.json 每项字段：
    prefix, prompt, negative, seed, width, height, body, slots[{name,str}]
    seed == -1 表示随机（与 gen.ps1 语义一致）

用法：
    python run_jobs.py --jobs jobs.json \
        --wf-dir /content/workflows \
        --out-dir /content/output \
        --log-dir /content/logs \
        [--limit N]

只依赖标准库（urllib / json / time / pathlib）。
"""

import argparse
import json
import random
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

# ---------------- 与 gen.ps1 对齐的常量 ----------------
COMFY = "http://127.0.0.1:8188"
BASE_MODEL = "your_sdxl_checkpoint.safetensors"

STEPS = 28
CFG = 5.0
SAMPLER = "dpmpp_2m"
SCHEDULER = "karras"

HIRES_SCALE = 1.5
HIRES_STEPS = 20
HIRES_CFG = 5.0
HIRES_SAMPLER = "dpmpp_2m"
HIRES_SCHEDULER = "karras"
HIRES_DENOISE = 0.45

LORA_NODES = ["20", "22", "23"]

# slots 数量 → 模板文件名（1 / 2 / 3 LoRA）
TEMPLATES = {
    1: "txt2img_hires_lora_api.json",
    2: "txt2img_hires_2lora_api.json",
    3: "txt2img_hires_3lora_api.json",
}

POLL_TIMEOUT = 300      # 单张等待上限（秒）
POLL_INTERVAL = 2.0     # 轮询间隔（秒）
RETRIES = 2             # 每张失败重试次数（总尝试 = 1 + 2）
ABORT_AFTER = 5         # 连续失败这么多次就中止整批


# ---------------- HTTP（只用 urllib） ----------------
def _http_json(url, data=None, timeout=30):
    """GET/POST 返回 JSON。data 非 None 时 POST。"""
    if data is None:
        req = urllib.request.Request(url, method="GET")
    else:
        body = json.dumps(data).encode("utf-8")
        req = urllib.request.Request(
            url, data=body, method="POST",
            headers={"Content-Type": "application/json"},
        )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
    if not raw:
        return {}
    return json.loads(raw.decode("utf-8"))


def _http_download(url, dest_path, timeout=120):
    """把 url 的内容写到 dest_path（先写 .part 再原子改名）。"""
    dest = Path(dest_path)
    tmp = dest.with_suffix(dest.suffix + ".part")
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        with open(tmp, "wb") as f:
            while True:
                chunk = resp.read(1024 * 256)
                if not chunk:
                    break
                f.write(chunk)
    tmp.replace(dest)
    return dest


# ---------------- 工作流拼装 ----------------
def build_workflow(job, template, cfg_override=0.0, denoise_override=0.0, skip_hires_override=False):
    """把一条作业填进模板，返回可直接提交的 workflow dict。返回的是深拷贝，模板可复用。

    找不到必需节点/字段时抛 KeyError（带节点号，方便定位）。
    """
    wf = json.loads(json.dumps(template))  # 深拷贝

    def node(nid):
        if nid not in wf:
            raise KeyError("工作流缺节点 '%s'" % nid)
        if "inputs" not in wf[nid]:
            raise KeyError("节点 '%s' 缺 inputs" % nid)
        return wf[nid]["inputs"]

    slots = job["slots"]
    n = len(slots)
    if n < 1 or n > 3:
        raise ValueError("slots 数量必须是 1~3，实际 %d（prefix=%s）" % (n, job.get("prefix")))

    width = int(job["width"])
    height = int(job["height"])
    seed = int(job["seed"])
    if seed < 0:
        seed = random.randint(1, 2147483646)

    eff_cfg = float(cfg_override) if cfg_override and cfg_override > 0 else float(job.get("cfg") or CFG)
    eff_hires_cfg = float(cfg_override) if cfg_override and cfg_override > 0 else float(job.get("cfg") or HIRES_CFG)
    eff_denoise = float(denoise_override) if denoise_override and denoise_override > 0 else float(job.get("hires_denoise") or HIRES_DENOISE)
    eff_skip_hires = bool(skip_hires_override or job.get("skip_hires", False))

    # 4  checkpoint
    node("4")["ckpt_name"] = BASE_MODEL

    # 20/22/23  LoRA
    for k in range(n):
        inp = node(LORA_NODES[k])
        inp["lora_name"] = slots[k]["name"]
        inp["strength_model"] = float(slots[k]["str"])
        inp["strength_clip"] = float(slots[k]["str"])

    # 6/7  正向 / 负向
    node("6")["text"] = job["prompt"]
    node("7")["text"] = job["negative"]

    # 3  第一遍 KSampler
    s3 = node("3")
    s3["seed"] = seed
    s3["steps"] = STEPS
    s3["cfg"] = eff_cfg
    s3["sampler_name"] = SAMPLER
    s3["scheduler"] = SCHEDULER

    # 5  底图尺寸
    s5 = node("5")
    s5["width"] = width
    s5["height"] = height

    if eff_skip_hires:
        node("8")["samples"] = ["3", 0]
        for hid in ("30", "31", "32", "33"):
            wf.pop(hid, None)
    else:
        # 30/31  第二遍（hires fix）
        s30 = node("30")
        s30["width"] = int(width * HIRES_SCALE)
        s30["height"] = int(height * HIRES_SCALE)

        s31 = node("31")
        s31["seed"] = seed
        s31["steps"] = HIRES_STEPS
        s31["cfg"] = eff_hires_cfg
        s31["sampler_name"] = HIRES_SAMPLER
        s31["scheduler"] = HIRES_SCHEDULER
        s31["denoise"] = eff_denoise

    # 9  文件名前缀
    node("9")["filename_prefix"] = job["prefix"]

    return wf, seed


def cancel_prompt(prompt_id):
    """超时或异常重试前清理 ComfyUI 队列与正在跑的同 ID 任务，防止远端 GPU 叠罗汉堆积。"""
    if not prompt_id:
        return
    try:
        _http_json(COMFY + "/queue", {"delete": [prompt_id]}, timeout=10)
    except Exception:
        pass
    try:
        q = _http_json(COMFY + "/queue", timeout=10)
        for item in (q.get("queue_running") or []):
            if isinstance(item, list) and len(item) > 1 and str(item[1]) == str(prompt_id):
                req = urllib.request.Request(COMFY + "/interrupt", data=b"{}", method="POST",
                                             headers={"Content-Type": "application/json"})
                with urllib.request.urlopen(req, timeout=10):
                    pass
                break
    except Exception:
        pass


# ---------------- 提交与轮询 ----------------
def submit(wf):
    resp = _http_json(COMFY + "/prompt", {"prompt": wf, "client_id": "cloud"})
    if "prompt_id" not in resp:
        raise RuntimeError("提交被拒: %s" % json.dumps(resp, ensure_ascii=False)[:500])
    if resp.get("node_errors"):
        raise RuntimeError("节点报错: %s" % json.dumps(resp["node_errors"], ensure_ascii=False)[:500])
    return resp["prompt_id"]


def wait_outputs(prompt_id, timeout=POLL_TIMEOUT):
    """轮询 /history/<id> 直到出现 outputs，返回 [(filename, subfolder, type), ...]。

    2026-12-04：轮询期间必须持续有输出。colab exec 的 ssh 通道连续 10-15 秒
    没输出就 client_loop: send disconnect，通道一断本地那条 exec 永不返回，
    后面所有 exec 全排在它后面死锁。hires 单张 40-90 秒，原来的实现
    整段静默，必然掉线。这里每 5 秒打一行心跳。
    """
    deadline = time.time() + timeout
    last_err = None
    t_start = time.time()
    last_beat = time.time()
    while time.time() < deadline:
        try:
            hist = _http_json("%s/history/%s" % (COMFY, prompt_id))
        except Exception as e:  # 网络抖动不致命，继续轮询
            last_err = e
            hist = {}
        entry = hist.get(prompt_id)
        if entry:
            status = entry.get("status", {})
            if status.get("status_str") == "error":
                raise RuntimeError("ComfyUI 执行报错: %s" % json.dumps(
                    status.get("messages", []), ensure_ascii=False)[:500])
            outputs = entry.get("outputs") or {}
            images = []
            for nid in sorted(outputs, key=lambda x: str(x)):
                for img in outputs[nid].get("images", []) or []:
                    if img.get("type", "output") == "output":
                        images.append((img["filename"], img.get("subfolder", ""), img.get("type", "output")))
            if images:
                return images
        if time.time() - last_beat >= 5.0:
            print("    ...waiting %ds (prompt %s)" % (time.time() - t_start, prompt_id[:8]), flush=True)
            last_beat = time.time()
        time.sleep(POLL_INTERVAL)
    raise TimeoutError("等待输出超时 %ds（prompt_id=%s, last_err=%s）" % (timeout, prompt_id, last_err))


def fetch_image(filename, subfolder, kind, dest):
    qs = urllib.parse.urlencode({"filename": filename, "subfolder": subfolder, "type": kind})
    return _http_download(COMFY + "/view?" + qs, dest)


# ---------------- 日志 ----------------
def log_line(log_path, text):
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    line = "[%s] %s" % (stamp, text)
    print(line, flush=True)
    # 边跑边能 tail：追加 + 立即 fsync
    with open(log_path, "a", encoding="utf-8") as f:
        f.write(line + "\n")
        f.flush()


def write_status(status_path, done, failed, total, last):
    payload = {
        "done": done,
        "failed": failed,
        "total": total,
        "last": last,
        "updated": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    tmp = status_path.with_suffix(status_path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(status_path)
    return payload


# ---------------- 主流程 ----------------
def main():
    ap = argparse.ArgumentParser(description="云端 jobs.json 执行器（ComfyUI / L4）")
    ap.add_argument("--jobs", required=True, help="jobs.json 路径")
    ap.add_argument("--wf-dir", default="/content/workflows", help="工作流模板目录")
    ap.add_argument("--out-dir", default="/content/output", help="出图目录")
    ap.add_argument("--log-dir", default="/content/logs", help="日志目录")
    ap.add_argument("--limit", type=int, default=0, help="只跑前 N 条（0 = 全部）")
    ap.add_argument("--cfg", type=float, default=0.0, help="覆盖采样 CFG（0 = 沿用 job.cfg 或默认 5.0）")
    ap.add_argument("--hires-denoise", type=float, default=0.0, help="覆盖二阶段 denoise（0 = 沿用 job.hires_denoise 或默认 0.45）")
    ap.add_argument("--skip-hires", action="store_true", help="跳过二阶段放大")
    args = ap.parse_args()

    jobs_path = Path(args.jobs)
    wf_dir = Path(args.wf_dir)
    out_dir = Path(args.out_dir)
    log_dir = Path(args.log_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    log_dir.mkdir(parents=True, exist_ok=True)

    log_path = log_dir / "run.log"
    status_path = log_dir / "status.json"

    # utf-8-sig：gen.ps1 的 Set-Content -Encoding UTF8 在 5.1 下带 BOM
    with open(jobs_path, "r", encoding="utf-8-sig") as f:
        jobs = json.load(f)
    if isinstance(jobs, dict):
        jobs = [jobs]
    # --limit 的正确语义：**限「本次实际要跑」的条数**，不是「jobs 前 N 条」。
    # 2026-12-02 踩过：原来在这里按 jobs[:limit] 切，配合「跑完就下载 + 删云端 png」，
    # 第 2 次 --limit 25 切出来的还是前 25 条（已 SKIP_EXISTS），于是永远不往前走；
    # agent 以为补跑了 51-100，实际把前 50 张删了又重跑，白烧一大截。
    # 现在改成先过滤掉已完成的，再截断。
    jobs_all = jobs

    total = len(jobs_all)
    done = 0
    failed = 0
    consec_fail = 0

    # 模板只读一次，按 slots 数量缓存
    tmpl_cache = {}

    log_line(log_path, "START jobs=%s total=%d out=%s" % (jobs_path, total, out_dir))
    write_status(status_path, done, failed, total, "start")

    to_run = 0
    for idx, job in enumerate(jobs_all, start=1):
        prefix = job.get("prefix", "job_%03d" % idx)
        dest = out_dir / ("%s.png" % prefix)

        # ---- 续跑：目标 png 已存在就跳过 ----
        if dest.exists() and dest.stat().st_size > 0:
            done += 1
            consec_fail = 0
            log_line(log_path, "%d/%d %s 0.0 %s SKIP_EXISTS" % (idx, total, prefix, job.get("seed")))
            write_status(status_path, done, failed, total, prefix)
            continue

        if args.limit and args.limit > 0 and to_run >= args.limit:
            log_line(log_path, "LIMIT 已跑满 --limit %d，停止" % args.limit)
            break
        to_run += 1

        slots = job.get("slots") or []
        n = len(slots)
        if n not in TEMPLATES:
            failed += 1
            consec_fail += 1
            log_line(log_path, "%d/%d %s 0.0 %s FAIL slots=%d 不存在对应模板"
                     % (idx, total, prefix, job.get("seed"), n))
            write_status(status_path, done, failed, total, prefix)
            if consec_fail >= ABORT_AFTER:
                log_line(log_path, "ABORT 连续失败 %d 次，中止整批" % consec_fail)
                break
            continue

        if n not in tmpl_cache:
            tp = wf_dir / TEMPLATES[n]
            with open(tp, "r", encoding="utf-8-sig") as f:
                tmpl_cache[n] = json.load(f)

        t0 = time.time()
        ok = False
        last_err = ""
        used_seed = None

        for attempt in range(RETRIES + 1):
            pid = None
            try:
                wf, used_seed = build_workflow(
                    job, tmpl_cache[n],
                    cfg_override=args.cfg,
                    denoise_override=args.hires_denoise,
                    skip_hires_override=args.skip_hires,
                )
                pid = submit(wf)
                images = wait_outputs(pid)
                fn, sub, kind = images[0]
                fetch_image(fn, sub, kind, dest)
                ok = True
                break
            except Exception as e:
                if pid:
                    cancel_prompt(pid)
                last_err = "%s: %s" % (type(e).__name__, e)
                if attempt < RETRIES:
                    log_line(log_path, "%d/%d %s %.1f %s RETRY %d/%d %s"
                             % (idx, total, prefix, time.time() - t0,
                                used_seed, attempt + 1, RETRIES, last_err.replace("\n", " ")[:200]))
                    time.sleep(2 + attempt * 3)
                else:
                    break

        dt = time.time() - t0
        if ok:
            done += 1
            consec_fail = 0
            log_line(log_path, "%d/%d %s %.1f %s OK -> %s"
                     % (idx, total, prefix, dt, used_seed, dest.name))
            write_status(status_path, done, failed, total, prefix)
        else:
            failed += 1
            consec_fail += 1
            log_line(log_path, "%d/%d %s %.1f %s FAIL %s"
                     % (idx, total, prefix, dt, used_seed, last_err.replace("\n", " ")[:300]))
            write_status(status_path, done, failed, total, prefix)
            if consec_fail >= ABORT_AFTER:
                log_line(log_path, "ABORT 连续失败 %d 次，中止整批" % consec_fail)
                break

    write_status(status_path, done, failed, total, "end")
    log_line(log_path, "END total=%d ok=%d skip/fail_sum=%d failed=%d" % (total, done, total - done, failed))
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
