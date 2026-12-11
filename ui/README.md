# ComfyUI Batch Studio — Web Console & Remote Gallery (`ui/`)

A zero-dependency Python 3 + PWA **Web Console & Remote Gallery** for local ComfyUI batch generation, built for desktop browsers and mobile devices over your **LAN or private mesh VPN / tunnel**.

> 一套零第三方依赖（仅 Python 标准库）的 **可视化出图控制台 + 同端口远程图库**，支持电脑本机与手机/平板通过 **局域网或自建内网穿透 / 虚拟组网** 远程操作。

---

## Network & Security Requirements / 网络与安全须知（必读）

> **IMPORTANT / 重要提示**：
> - This Web Console is designed for **localhost, home/office LAN, or a private mesh VPN / reverse tunnel** (e.g., **EasyTier**, **Tailscale**, **ZeroTier**, **Cloudflare Tunnel**, or **frp**).
> - **Do NOT expose port `8192` directly to the public internet** without authentication and HTTPS reverse proxy protection.
> - **IP Whitelist (`allow_ip_prefixes`)**: Stored in persistent `config.json` (initialized from `UI_ALLOW_PREFIXES`, defaulting to `192.168.,10.,172.16.,100.`). For existing installations, tighten or update allowed IP prefixes in the **Settings modal** (on localhost) rather than only editing environment variables.
> - **Loopback-Only Host Administration**: Changing sensitive host settings (`comfy_start_cmd`, `output_dir`, `archive_dir`, `allow_ip_prefixes`) and calling `POST /api/comfy/start` are restricted to loopback (`127.0.0.1` / `::1`) clients. All mutating `POST` routes also enforce same-origin `Origin` / `Host` checks.
> - **Safe Deletion**: Windows uses native Recycle Bin (`FOF_ALLOWUNDO`). On non-Windows source deployments, Recycle Bin deletion requires `send2trash` and returns `501` if unavailable (never silently unlinks files).

---

## Key Features / 核心功能

1. **Visual Batch Console (`/`)**
   - Multi-character & multi-theme picker with search, tag/tier filtering, **Shuffled Select-All** round-robin balancing, and smart roulette mode.
   - **3-Tier Quality Modes**: ⚡ 8-step DMD2 Fast Draft (dedicated node `#28`, `CFG 1.5 / lcm / normal`), 28-step Fast Preview, and 1.5× 2-stage Hires Fix (`dpmpp_2m / karras`, `CFG 5.0`, `denoise 0.45`), plus SFW toggle, temporary `-Drop` tags, CFG / Hires Denoise over-bake warnings, and DryRun prompt verification.
   - Local recipe presets (`localStorage`) for one-click parameter recall.
2. **Dual-Mode Stop Control (By Count / By Time)**
   - **By Count**: Quick presets (`1/4/6/10/20/30`) or custom `1–2000` images.
   - **By Time**: Stop after a duration (`15m`–`4h` or `1–1439` min) or at a specific clock time (automatically rolls over past midnight). Gracefully finishes the active image before stopping; DryRun automatically samples 6 jobs in timer mode.
3. **Cross-Device Favorites (Pinned + Dedicated `★ 收藏` View)**
   - Starred characters & themes persist under the Studio data directory (`_userdata/` in source mode, `%APPDATA%\ComfyUI Batch Studio\` in installed mode) and sync automatically across desktop and mobile browsers.
4. **Live SSE Stream, Darkroom Lightbox & Smart Refine Queue**
   - Real-time logs and streaming thumbnail previews over Server-Sent Events (`/api/stream`).
   - Full-screen lightbox with sanitized PNG embedded prompt / LoRA / CFG / Seed inspection, **✨ Smart One-Click Refine (`mode=auto`) + 🔁 Rerun (`mode=rerun`) + 🎲 Reroll (`mode=reroll`)** with **automatic FIFO refine queue**, one-click **Copy Path (`📋`) / Copy Image (`🖼️`) / Copy Metadata**, favorites, original download, and Recycle Bin deletion.
5. **Anti-Conflict Prompt Block Builder (`/api/blocks/*`)**
   - 8 structured slots (72 built-in SFW blocks), dual-layer conflict detection (`scope:closeup|upper|fullbody` etc.), drop-in `block_packs/*.json` manager with strict pack ID & directory boundary validation, **🎰 One-Click Per-Image Blindbox** (including `style` slot), optional LoRA binding (3-slot & `<= 2.2` abs-cap guardrails), and **⚡ Live LoRA / Bipolar Slider Weight Tuning** (`-2.0 ~ +2.0` supported end-to-end including saving to custom themes).
6. **Same-Port Remote Gallery (`/gallery`) & Zero-Flash Privacy Mode (`🕶️` / `Alt+H`)**
   - Switch between recent outputs (`Output`) and archive folders (`Archive`), filter by batch/character/theme/favorites, serve ~30 KB WebP thumbnails (when Pillow is installed; falls back cleanly to originals otherwise), sync reading-position bookmarks (`🔖`), and trigger refine directly from the lightbox.
   - **Zero-Flash Privacy Mode** (`Alt+H` or top-bar `🕶️`) initializes in `<head>` before first paint, blurs & masks all previews/gallery cards/lightboxes/ControlNet previews, and disguises browser tab titles.
7. **Mobile PWA Ready**
   - Responsive `390×844` mobile layout with `manifest.json` and app icons (`icon-192.png` / `icon-512.png`).

---

## Quick Start / 快速上手

### 1. Run Directly from Source (Recommended / 推荐)

```powershell
# Start Web Console on port 8192 (auto-increments if port is occupied)
python ui/server.py
```

Or use the Windows background helpers (`start_console.bat` / `ui/ui-ctl.ps1`):

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\ui\ui-ctl.ps1 start
powershell -NoProfile -ExecutionPolicy Bypass -File .\ui\ui-ctl.ps1 status
powershell -NoProfile -ExecutionPolicy Bypass -File .\ui\ui-ctl.ps1 restart
powershell -NoProfile -ExecutionPolicy Bypass -File .\ui\ui-ctl.ps1 stop
powershell -NoProfile -ExecutionPolicy Bypass -File .\ui\ui-ctl.ps1 logs
```

- **Localhost**: `http://127.0.0.1:8192/` (Console) | `http://127.0.0.1:8192/gallery` (Gallery)
- **LAN / Private Tunnel (Phone / Tablet)**: `http://<your-lan-or-tunnel-ip>:8192/`

### 2. Configuration & Persistence / 配置与持久化说明

- **Persistent Config (`config.json`)**: Managed via the in-UI Settings modal (on localhost). Stores `comfy_url`, `comfy_start_cmd`, `output_dir`, `archive_dir`, `allow_ip_prefixes`, default checkpoint/VAE, and Hires parameters.
- **Initial Environment Defaults** (used only when initializing a fresh `config.json`): `UI_ALLOW_PREFIXES` (defaults to `192.168.,10.,172.16.,100.`).
- **Prerequisites for First Image**: A running ComfyUI instance, at least one installed SDXL/Illustrious checkpoint, optional Pillow for WebP gallery thumbnails, and the DMD2 LoRA file if using ⚡ 8-step Fast Draft.

---

## Troubleshooting / 常见排障

| Symptom | Cause | Fix |
|---|---|---|
| Mobile browser returns `403 Forbidden` | Client IP is outside `allow_ip_prefixes` | Open **Settings** on localhost (`127.0.0.1:8192`), add your LAN/VPN prefix (e.g. `100.64.`) to `allow_ip_prefixes`, and save |
| Remote settings save or Start ComfyUI returns `403` | Host admin operations are restricted to localhost for security | Perform host path / `comfy_start_cmd` changes and ComfyUI startup from `http://127.0.0.1:8192/` |
| Non-Windows Recycle Bin returns `501` | `send2trash` is not installed | Install `pip install send2trash` if you want safe trash support on Linux/macOS |
| Android 17 Edge shows `ERR_TOO_MANY_RETRIES` on private IPs | Android 17 `ACCESS_LOCAL_NETWORK` permission blocks private LAN/VPN traffic until granted | Enable **Local Network** & **Nearby Devices** permissions for Edge in Android App Settings, then force-close and reopen Edge |
| Connection reset over mesh VPN (`WinError 10053/10054`) | Reusing half-closed HTTP/1.1 keep-alive sockets in Python `BaseHTTPRequestHandler` | `server.py` sends `Connection: close` on normal responses (only `/api/stream` stays open) — keep that header intact when editing |
