# ComfyUI Batch Studio

<p align="center">
  <b>English</b> | <a href="./README_zh-CN.md">简体中文</a>
</p>

<p align="center">
  <a href="https://github.com/Ghost1827/comfyui-batch-studio/releases/latest"><img src="https://img.shields.io/github/v/release/Ghost1827/comfyui-batch-studio?style=flat-square&color=e5953a" alt="Release" /></a>
  <img src="https://img.shields.io/badge/platform-Windows%2010%2F11%20x64-0b0c0e?style=flat-square" alt="Platform" />
  <img src="https://img.shields.io/badge/python-3.10%2B-3776ab?style=flat-square" alt="Python" />
  <a href="./LICENSE"><img src="https://img.shields.io/badge/license-MIT-4ade80?style=flat-square" alt="MIT License" /></a>
</p>

A lightweight, modular **local + Google Colab hybrid batch image-generation studio** for ComfyUI (SDXL / Illustrious), available both as a **one-click Windows Installer (`Setup.exe`)** with system tray integration and as standalone Python/PowerShell source scripts.

---

## Install (Windows One-Click Installer — Recommended)

1. Download **`ComfyUI-Batch-Studio-Setup-v1.6.0.exe`** from [**GitHub Releases**](https://github.com/Ghost1827/comfyui-batch-studio/releases/latest) (no Python installation or admin privileges required by default).
2. Launch **ComfyUI Batch Studio** — it runs silently in the **Windows System Tray** and opens the darkroom Web Console at `http://127.0.0.1:8192/`.
3. Complete the **30-second First-Run Setup Wizard**:
   - Point to your running ComfyUI URL (default `http://127.0.0.1:8188`) and click **Probe Models** to auto-detect your installed Checkpoints, VAEs, and LoRAs;
   - Choose your default Checkpoint & VAE (defaults to **Checkpoint Embedded VAE** to avoid missing-VAE errors);
   - Pick your output directory and start generating right away — includes a zero-LoRA `base_model` starter preset so you can test immediately!

> **SmartScreen Note**: Because this is a free, unsigned open-source release, Windows Defender SmartScreen may show *"Windows protected your PC"* on first run. Click **More info → Run anyway**, and feel free to verify the file hash against `SHA256SUMS.txt` attached to the release.

---

## Key Features

- **Smart ControlNet Lineart Preprocessor & Multi-LoRA Support (`v1.6.0`, `studio/cn_prep.py` + `studio/engine.py`)**
  - Drop transparent RGBA sketches, ultra-high-res thin lineart, or arbitrary aspect-ratio references straight into the Web Console — **`auto` preprocessing** flattens transparency cleanly, preserves thin strokes before downscaling, proportionally pads to canvas without stretching, and automatically inverts white-bg lineart into crisp black-bg white-line for `canny/lineart/anime_lineart/mlsd` (with manual `lineart` / `scribble` / `pad` / `raw` overrides).
  - ControlNet Union nodes (`40–44`) are dynamically injected on top of **0 / 1 / 2 / 3-LoRA** workflows (no longer dropping action/style/slider LoRA slots).
  - **Zero-Flicker Live Gallery Auto-Refresh (`/gallery`)**: subscribes to `/api/stream` SSE events plus a lightweight `<1 ms` directory signature probe (`/api/gallery/live_sig`) so new images appear automatically as they finish while keeping the currently open lightbox image anchored.
- **Anti-Conflict Prompt Block Builder & Pack Ecosystem (`v1.5.0`, `studio/blocks.py`)**
  - Click-to-assemble **8 structured slots** (mutually-exclusive single-select: Framing, Pose, Outfit, Scene, Art Style; capped multi-select: Lighting ≤2, Expression ≤2, Props ≤3) with **72 curated SFW starter blocks**.
  - **Optional LoRA Binding & Live Bipolar Slider Tuning (`⚡` Badge & Guardrails)**: any block can bind an optional `lora` + `lora_str` (100% backward-compatible). Character LoRA always reserves Slot 1, total LoRAs are hard-capped at **3 slots** (including `🎲 Random` rolling), total weight `> 2.2` (evaluated by `abs()` so bipolar `-2.0 ~ +2.0` slider LoRAs keep their sign) automatically scales block LoRAs while prioritizing character weight; selected LoRA blocks expose **live weight sliders** (`0.0~1.5` standard / `-2.0~+2.0` auto-detected `slider` LoRAs with `↺` reset), live preview shows every slot + missing-file warnings, and **Save as Custom Theme** preserves your tuned weights.
  - **Dual-Layer Conflict Engine**: combines **8 standard semantic exclusion axes** (`env:*`, `time:*`, `weather:*`, `light:*`, `posture:*`, `scope:closeup/upper/fullbody`, `mood:*`, `color:*`, plus custom `axis:value` extensions), **exclusive resource tags** (`res:both_hands`, `res:one_hand_busy`, etc.), and symmetric explicit ID rules — soft-locking conflicting chips with instant tooltips plus a power-user override switch.
  - **Anti-Collapse Guard & Smart Outfit Replacement**: toggleable Safety Base (quality prefix + anti-deformity negative + automatic `neg_off` stripping for styles like monochrome ink); characters split `look` (hair/eyes) from `outfit`, so picking an Outfit block cleanly replaces clothing without identity clash.
  - **One-Click `🎰 Per-Image Blindbox`, Per-Slot `🎲 Random` & Save as Theme**: click **🎰 Per-Image Blindbox** to enable conflict-free per-image rolling across all active slots (pin any chip to lock that slot), or save any combo as a reusable custom theme.
  - **Drop-In Block Packs & AI Authoring Rulebook**: import/validate/toggle/export modular `block_packs/*.json` packs right in the Web UI. Read the [**Block Pack Spec**](./docs/BLOCK_PACK_SPEC.md) and the [**AI Conflict Judgment & Conversion Guide**](./docs/AI_BLOCK_PACK_GUIDE.md) (with a copy-paste prompt template to let any LLM convert raw word lists into conflict-safe packs).
- **Pure-Python Core Batch Engine (`studio/`)**
  - Zero third-party runtime dependencies for generation (`urllib` + standard library).
  - Supports **0 / 1 / 2 / 3 LoRA stacking** with automatic total-weight cap attenuation (`<= 2.2`), **3-tier quality modes** (**⚡ 8-Step Fast Draft** via dedicated DMD2 acceleration node `#28` at `CFG 1.5 / lcm / normal` without occupying regular LoRA slots, **28-Step Fast Preview** `832x1216`, and **2-Stage Hires Fix** `1248x1824` at `dpmpp_2m / karras`, `CFG 5.0`, `denoise 0.45`), embedded/external VAE auto-wiring, DryRun job inspection, **One-Click Shuffled Select-All** for fair round-robin overnight batches, and graceful dual-mode stop (by count or duration/clock time).
  - Hot-reloading JSON preset system (`%APPDATA%\ComfyUI Batch Studio\presets\presets.json`) with built-in SFW starter themes & in-UI **+ Add Character** modal populated directly from your ComfyUI LoRAs.
- **System Tray Desktop App + Zero-Dependency Web Console & Remote Gallery (`ui/` + `studio/tray.py`)**
  - Single-instance Windows tray daemon (`ComfyUI-Batch-Studio.exe`) with right-click quick actions (Open Console, Open Gallery, Open Output/Presets folders, Windows logon autostart toggle, Quit).
  - Responsive darkroom PWA frontend for desktop & mobile browsers, SSE live progress/preview, PNG prompt/LoRA/CFG metadata lightbox with **✨ Smart One-Click Refine + 🔁 Rerun / 🎲 Reroll + Auto Refine Queue** (keep pose via 1.5x low-denoise img2img for DMD2 fast drafts, or rerun from scratch at 28-step Hires Fix / reroll a fresh seed for structural fixes; click continuously across images to auto-queue jobs without closing the lightbox), **one-click Copy Path (`📋`), Copy Image to Clipboard (`🖼️`), and Copy Seed / LoRA / Prompt / Negative**, **zero-flash Privacy / Boss-Key Mode (`🕶️`, `Alt+H`)** with tab-title disguise and heavy blur mask across both Console and Gallery, cross-device favorites, and same-port remote gallery (`/gallery`) with Pillow WebP thumbnails, synced reading-position bookmarks (`🔖`), and Recycle Bin deletion.
  - **LAN / Private Tunnel Only**: Built-in IP whitelist (`allow_ip_prefixes`). Designed for localhost, LAN, or private mesh VPN / tunneling (**EasyTier**, **Tailscale**, **ZeroTier**, **Cloudflare Tunnel**, **frp**) — **never expose port `8192` directly to the public internet**. See [`ui/README.md`](./ui/README.md).
- **Colab Cloud Runner over SSH + `nohup` (`cloud/`) & Multi-Account Switcher (`colab_account.py`)**
  - Resilient `colab ssh` + `nohup` batch runner (`cloud_ssh_run.ps1`), headless `run_jobs.py`, proxy wrapper `colab_via_proxy.py`, chunk slicer `slice_jobs.py`, and offline multi-account OAuth switcher `colab_account.py`.
- **ComfyUI API Workflow Templates (`workflows/`) & Health Monitor (`comfy-status.ps1`)**
  - Ready-to-use `0 / 1 / 2 / 3` LoRA ComfyUI API JSON templates and local ComfyUI readiness checker.

---

## Repository Structure

```text
comfyui-batch-studio/
├── studio/
│   ├── paths.py              # Source / portable / installed (%APPDATA%) path resolver
│   ├── config.py             # Thread-safe persistent config.json manager
│   ├── presets.py            # Hot-reloading JSON preset store (chars look/outfit, custom themes)
│   ├── default_presets.json  # Clean SFW starter pack (works with 0 LoRAs out of the box)
│   ├── blocks.py             # Dual-layer anti-conflict block engine, validator & pack store
│   ├── default_blocks.json   # 72 curated SFW blocks across 8 slots (core_sfw)
│   ├── engine.py             # Pure-Python ComfyUI batch engine (Theme & Block modes, 0-3 LoRA, Hires)
│   ├── tray.py               # Windows system tray menu & HKCU autostart toggle
│   └── app_entry.py          # Desktop .exe entry point (single-instance mutex + log rotation)
├── docs/
│   ├── BLOCK_PACK_SPEC.md          # Block Pack JSON Schema v1 (EN / zh-CN)
│   └── AI_BLOCK_PACK_GUIDE.md      # 7-Dimension Conflict Rulebook & LLM Prompt Template (EN / zh-CN)
├── ui/
│   ├── server.py             # Embedded HTTP/SSE backend (port 8192 + IP whitelist + /api/blocks/*)
│   ├── index.html            # Darkroom Web Console + Prompt Block Builder + Setup/Pack Modals
│   ├── gallery.html          # Same-port Remote Gallery (/gallery) with synced bookmarks
│   └── static/               # Frontend JS/CSS (app.js, blocks.js, setup.js, gallery.js) + PWA assets
├── build/
│   ├── make_icon.py          # Multi-size Windows .ico generator
│   ├── comfyui_batch_studio.spec  # PyInstaller --onedir build spec
│   ├── installer.iss         # Inno Setup 6 installer script
│   └── build_release.ps1     # One-click reproducible Setup.exe + SHA256SUMS build script
├── tests/
│   └── test_studio_core.py   # Automated unit & HTTP E2E test suite
├── cloud/                    # Colab SSH + nohup runner & helpers
├── workflows/                # ComfyUI API JSON templates (0–3 LoRA + Hires Fix)
├── gallery/                  # Standalone PowerShell local gallery server
├── examples/                 # Example PowerShell preset schemas
├── colab_account.py          # Colab CLI multi-account switcher
├── comfy-status.ps1          # Local ComfyUI health & readiness checker
└── THIRD_PARTY_LICENSES.md   # Third-party license notices for bundled dependencies
```

---

## Run or Build from Source

```powershell
# Run Web Console directly from Python source (Python 3.10+)
python ui/server.py

# Run automated unit & integration tests
python -m unittest discover -s tests -v

# Build Setup.exe & SHA256SUMS.txt (requires Inno Setup 6)
powershell -NoProfile -ExecutionPolicy Bypass -File .\build\build_release.ps1
```

---

## Security Notes

- Never commit OAuth tokens (`~/.config/colab-cli/accounts/`), `.hf_token`, model weights (`*.safetensors`), or generated images to Git.
- `colab_account.py` restricts saved credential JSON permissions to the current OS user (`icacls` on Windows / `0600` on Unix).
- `ui/server.py` relies on its IP whitelist (`allow_ip_prefixes`) rather than public authentication; use it only on localhost, trusted LANs, or encrypted private tunnels (EasyTier / Tailscale / ZeroTier / Cloudflare Tunnel / frp).
- **Localhost Admin Isolation & Safety Guardrails**: Modifying sensitive host settings (`comfy_start_cmd`, `output_dir`, `archive_dir`, `allow_ip_prefixes`) and launching ComfyUI (`POST /api/comfy/start`) are restricted to loopback (`127.0.0.1` / `::1`) clients; mutating `POST` routes enforce same-origin `Origin` / `Host` validation; on non-Windows source deployments, Recycle Bin deletion requires `send2trash` (returns `501` instead of silently unlinking files when unavailable).

## License

[MIT](./LICENSE) · See [THIRD_PARTY_LICENSES.md](./THIRD_PARTY_LICENSES.md) for bundled third-party notices.
