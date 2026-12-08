# ComfyUI Batch Studio

<p align="center">
  <b>English</b> | <a href="./README_zh-CN.md">简体中文</a>
</p>

A lightweight, modular **local + Google Colab hybrid batch image-generation toolkit** for ComfyUI (SDXL / Illustrious), designed for Windows PowerShell + Python workflows.

> 一套轻量级、模块化的 **本地 + Google Colab 云端混合 ComfyUI 批量出图工具集**（面向 SDXL / Illustrious），包含多 LoRA 工作流模板、Colab SSH 稳定跑图与切片脚本、Colab CLI 多账号切换器、**零依赖 Web 出图控制台与远程图库（`ui/`）**，以及轻量本机图库服务。

---

## Key Features / 核心特性

- **Zero-Dependency Web Console & Remote Gallery (`ui/` + `start_console.bat`)**
  - Pure Python stdlib HTTP/SSE backend (`ui/server.py`, port `8192`) + responsive PWA frontend for desktop & mobile browsers.
  - Supports multi-character/theme selection, dual-mode stop (by image count or duration/clock time), cross-device favorites, live SSE preview + darkroom lightbox (PNG prompt/LoRA/CFG metadata inspection), and same-port remote gallery (`/gallery`) with optional Pillow WebP thumbnails.
  - **LAN / Private Tunnel Only**: Built-in IP whitelist (`UI_ALLOW_PREFIXES`). Designed for localhost, LAN, or private mesh VPN / tunneling (**EasyTier**, **Tailscale**, **ZeroTier**, **Cloudflare Tunnel**, **frp**) — **never expose port `8192` directly to the public internet**. See [`ui/README.md`](./ui/README.md) for setup and security details.

- **Multi-LoRA ComfyUI API Workflows (`workflows/`)**
  - Ready-to-use JSON API templates for `0 / 1 / 2 / 3` LoRA stacking, both fast pass (`832x1216`) and 2-stage Hires Fix (`1248x1824`, `dpmpp_2m / karras`, `CFG 5.0`, `denoise 0.40–0.45`).
- **Colab Cloud Runner over SSH + `nohup` (`cloud/`)**
  - `cloud_ssh_run.ps1`: Runs long batch jobs via `colab ssh` + `nohup` instead of fragile Jupyter Kernel `colab exec`, with 30s startup health checks, resilient status polling, tar packaging, PNG magic-byte verification, and separate cleanup.
  - `run_jobs.py`: Headless ComfyUI API job runner supporting per-job seeds, CFG, Hires Fix toggle, multi-LoRA slots, and resumable execution.
  - `colab_via_proxy.py`: Proxy-friendly wrapper for `colab-cli` on Windows (avoids `NO_PROXY` case-sensitivity issues and adds command timeouts).
  - `slice_jobs.py`: Splits large `jobs.json` manifests into safe 25–30 minute chunks.
- **Colab CLI Multi-Account Switcher (`colab_account.py`)**
  - `colab-cli` stores only one active OAuth token in Windows Credential Manager (`google-colab-cli / oauth_token`).
  - `colab_account.py` safely backs up and switches multiple accounts offline via `refresh_token` matching, caches account emails so `list` / `whoami` never break after 1-hour `access_token` expiry, locks file/directory ACLs via `icacls`, and provides a safe `logout` guard.
- **ComfyUI Health Monitor (`comfy-status.ps1`)**
  - Quickly checks local ComfyUI process, port `8188` listener, and `/system_stats` API readiness (with optional `-Wait <seconds>`).
- **Zero-Dependency Local Gallery Server (`gallery/`)**
  - PowerShell HTTP server (`_gallery_server.ps1`) serving local output folders, batch metadata, and favorites persistence without requiring Node.js or Python web frameworks.
- **Modular Preset Architecture (`examples/`)**
  - Clean SFW starter templates (`chars.example.ps1`, `themes.example.ps1`) demonstrating composable character + pose + face + scene prompt pools.

---

## Repository Structure / 目录结构

```text
comfyui-batch-studio/
├── colab_account.py          # Colab CLI multi-account switcher (Windows Credential Manager)
├── comfy-status.ps1          # Local ComfyUI health & readiness checker
├── start_console.bat         # One-click Web Console launcher (starts backend + opens browser)
├── ui/
│   ├── README.md             # Web Console setup, LAN/tunnel security & troubleshooting guide
│   ├── server.py             # Zero-dependency Python HTTP/SSE backend (port 8192 + IP whitelist)
│   ├── ui-ctl.ps1            # Background service manager (start/stop/restart/status/logs)
│   ├── export_meta.ps1       # Dynamic character/theme metadata exporter
│   ├── run_gen.ps1           # UTF-8 safe JSON-to-PowerShell bridge
│   ├── index.html            # Darkroom Web Console UI
│   ├── gallery.html          # Same-port Remote Gallery UI (/gallery)
│   └── static/               # Frontend JS/CSS + PWA manifest & icons
├── cloud/
│   ├── cloud_ssh_run.ps1     # Resilient Colab SSH + nohup runner (run/status/wait/pack/clean)
│   ├── colab_via_proxy.py    # Proxy-aware wrapper for colab-cli
│   ├── run_jobs.py           # Headless ComfyUI API batch runner (1/2/3 LoRA + Hires Fix)
│   └── slice_jobs.py         # Split large jobs.json into chunked manifests
├── workflows/
│   ├── txt2img_sdxl_api.json
│   ├── txt2img_lora_api.json
│   ├── txt2img_2lora_api.json
│   ├── txt2img_3lora_api.json
│   ├── txt2img_hires_lora_api.json
│   ├── txt2img_hires_2lora_api.json
│   ├── txt2img_hires_3lora_api.json
│   └── txt2img_hires_face_api.json
├── gallery/
│   ├── _gallery_server.ps1   # Zero-dependency PowerShell gallery backend
│   └── start_gallery.bat     # One-click gallery launcher
└── examples/
    ├── chars.example.ps1     # Starter SFW character preset schema
    └── themes.example.ps1    # Starter SFW theme pool schema
```

---

## Quick Start / 快速上手

### 1. Check Local ComfyUI Status
```powershell
.\comfy-status.ps1
# Or wait up to 120s for cold boot:
.\comfy-status.ps1 -Wait 120
```

### 2. Manage Multiple Colab CLI Accounts
```powershell
# Save current active Colab CLI login
python colab_account.py save main

# Clear current credential to authorize a second account
python colab_account.py logout
colab usage
python colab_account.py save alt

# List saved accounts & switch instantly
python colab_account.py list
python colab_account.py use main
python colab_account.py whoami
```

### 3. Run Batch Jobs on Colab via SSH + `nohup`
```powershell
# Start a background chunk on a running Colab VM
.\cloud\cloud_ssh_run.ps1 -Session my_session -Action run `
  -Cmd "python3 -u /content/run_jobs.py --jobs /content/jobs_part01.json"

# Check status or wait until completion
.\cloud\cloud_ssh_run.ps1 -Session my_session -Action status
.\cloud\cloud_ssh_run.ps1 -Session my_session -Action wait -MaxMinutes 30

# Download, unpack, and verify PNG headers locally before cleaning remote output
.\cloud\cloud_ssh_run.ps1 -Session my_session -Action pack -OutDir ".\out\batch01" -ArchiveName "part01.tar"
.\cloud\cloud_ssh_run.ps1 -Session my_session -Action clean -ArchiveName "part01.tar"
```

### 4. Launch the Web Console & Remote Gallery (`ui/`)
```powershell
# Start silently in the background (or double-click start_console.bat)
powershell -NoProfile -ExecutionPolicy Bypass -File .\ui\ui-ctl.ps1 start

# Optional: restrict remote access strictly to your private VPN subnet (e.g., Tailscale / EasyTier)
$env:UI_ALLOW_PREFIXES = "100.64."
powershell -NoProfile -ExecutionPolicy Bypass -File .\ui\ui-ctl.ps1 restart
```
- Local access: `http://127.0.0.1:8192/` (Console) and `http://127.0.0.1:8192/gallery` (Remote Gallery).
- **Remote mobile/tablet access**: Requires being on the same **LAN** or using a **private mesh VPN / tunnel** (EasyTier, Tailscale, ZeroTier, Cloudflare Tunnel, frp). Do **not** expose port `8192` directly to the public internet. Full instructions in [`ui/README.md`](./ui/README.md).

### 5. Customize Workflows
Replace `"your_sdxl_checkpoint.safetensors"` in `workflows/*.json` with your local SDXL / Illustrious checkpoint filename.

---

## Security Notes / 安全说明

- Never commit OAuth tokens (`~/.config/colab-cli/accounts/`), `.hf_token`, model weights (`*.safetensors`), or generated images to Git.
- `colab_account.py` automatically restricts saved credential JSON permissions to the current OS user (`icacls` on Windows / `0600` on Unix).
- `ui/server.py` has no built-in password login and relies on its IP whitelist (`UI_ALLOW_PREFIXES`); use it only on trusted LANs or private encrypted tunnels (EasyTier / Tailscale / ZeroTier / Cloudflare Tunnel / frp).

## License

[MIT](./LICENSE)
