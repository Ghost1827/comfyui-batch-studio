# ComfyUI Batch Studio — Web Console & Remote Gallery (`ui/`)

A zero-dependency Python 3 + PWA **Web Console & Remote Gallery** for local ComfyUI batch generation, built for desktop browsers and mobile devices over your **LAN or private mesh VPN / tunnel**.

> 一套零第三方依赖（仅 Python 标准库）的 **可视化出图控制台 + 同端口远程图库**，支持电脑本机与手机/平板通过 **局域网或自建内网穿透 / 虚拟组网** 远程操作。

---

## Network & Security Requirements / 网络与安全须知（必读）

> **IMPORTANT / 重要提示**：
> - This Web Console is designed for **localhost, home/office LAN, or a private mesh VPN / reverse tunnel** (e.g., **EasyTier**, **Tailscale**, **ZeroTier**, **Cloudflare Tunnel**, or **frp**).
> - **Do NOT expose port `8192` directly to the public internet** without authentication and HTTPS reverse proxy protection.
> - By default, `server.py` enforces an **IP whitelist** (`UI_ALLOW_PREFIXES`, defaulting to `192.168.,10.,172.16.,100.`) and rejects all other source IPs with `403 Forbidden`.
> - If you are on a shared campus/dorm LAN, **tighten `UI_ALLOW_PREFIXES`** to your exact VPN subnet (for example `set UI_ALLOW_PREFIXES=100.64.` for Tailscale or your EasyTier subnet) so other people on the same LAN cannot access your console.

---

## Key Features / 核心功能

1. **Visual Batch Console (`/`)**
   - Multi-character & multi-theme picker with search, tag/tier filtering, and smart roulette mode.
   - Quick draft (`-SkipHires`) vs. 2-stage Hires Fix, SFW mode toggle, temporary `-Drop` tags, CFG / Hires Denoise over-bake warnings, ControlNet reference upload/reuse, and DryRun prompt verification.
   - Local recipe presets (`localStorage`) for one-click parameter recall.
2. **Dual-Mode Stop Control (By Count / By Time)**
   - **By Count**: Quick presets (`1/4/6/10/20/30`) or custom `1–2000` images.
   - **By Time**: Stop after a duration (`15m`–`4h` or `1–1439` min) or at a specific clock time (automatically rolls over past midnight). Gracefully finishes the active image before stopping; DryRun automatically samples 6 jobs in timer mode.
3. **Cross-Device Favorites (Pinned + Dedicated `★ 收藏` View)**
   - Starred characters & themes persist in `~/.comfy_studio_ui_prefs.json` and sync automatically across desktop and mobile browsers.
4. **Live SSE Stream, Darkroom Lightbox & One-Click Hires Fix Refine**
   - Real-time logs and streaming thumbnail previews over Server-Sent Events (`/api/stream`).
   - Full-screen lightbox with PNG embedded prompt / LoRA / CFG / Seed inspection, **✨ One-Click Refine** (`POST /api/refine`, re-running exact Seed + Prompt + LoRAs with full Hires Fix), favorites, original download, and Windows Recycle Bin deletion.
5. **Anti-Conflict Prompt Block Builder (`/api/blocks/*`)**
   - 8 structured slots, dual-layer conflict detection, drop-in `block_packs/*.json` manager, **🎰 One-Click Per-Image Blindbox**, optional LoRA binding (3-slot & `<= 2.2` abs-cap guardrails), and **⚡ Live LoRA / Bipolar Slider Weight Tuning** (`-2.0 ~ +2.0` auto-detected for `slider` LoRAs).
6. **Same-Port Remote Gallery (`/gallery`)**
   - Switch between recent outputs (`Output`) and archive folders (`Archive`), filter by batch/character/theme/favorites, serve ~30 KB WebP thumbnails (when Pillow is installed; falls back cleanly to originals otherwise), sync reading-position bookmarks (`🔖`), and trigger **✨ One-Click Refine** directly from the lightbox.
7. **Mobile PWA Ready**
   - Responsive `390×844` mobile layout with `manifest.json` and app icons (`icon-192.png` / `icon-512.png`).

---

## Quick Start / 快速上手

### 1. Start the Console
Double-click `start_console.bat` in the repository root, or run via PowerShell:

```powershell
# Start silently in the background (port 8192)
powershell -NoProfile -ExecutionPolicy Bypass -File .\ui\ui-ctl.ps1 start

# Check status / restart / stop / view logs
powershell -NoProfile -ExecutionPolicy Bypass -File .\ui\ui-ctl.ps1 status
powershell -NoProfile -ExecutionPolicy Bypass -File .\ui\ui-ctl.ps1 restart
powershell -NoProfile -ExecutionPolicy Bypass -File .\ui\ui-ctl.ps1 stop
powershell -NoProfile -ExecutionPolicy Bypass -File .\ui\ui-ctl.ps1 logs
```

- **Localhost**: `http://127.0.0.1:8192/` (Console) | `http://127.0.0.1:8192/gallery` (Gallery)
- **LAN / Private Tunnel (Phone / Tablet)**: `http://<your-lan-or-tunnel-ip>:8192/`

### 2. Optional Environment Variables / 可选环境变量

| Variable | Default | Description |
|---|---|---|
| `COMFY_STUDIO_ROOT` | Parent directory of `ui/` | Root directory containing `gen.ps1`, `gen-system/`, `out/`, `refs/` |
| `COMFY_STUDIO_ARCHIVE` | `<COMFY_STUDIO_ROOT>\archive` | Optional secondary archive directory for `/gallery` |
| `UI_ALLOW_PREFIXES` | `192.168.,10.,172.16.,100.` | Comma-separated allowed client IP prefixes (localhost is always allowed) |
| `COMFY_AUTOSTART_TASK` | `ComfyUI_AutoStart` | Optional Windows Task Scheduler task name used by the Start ComfyUI button |

---

## Troubleshooting / 常见排障

| Symptom | Cause | Fix |
|---|---|---|
| Mobile browser returns `403 Forbidden` | Client IP is outside `UI_ALLOW_PREFIXES` | Set `UI_ALLOW_PREFIXES` to include your LAN or VPN subnet (e.g. `100.64.`) and restart `ui-ctl.ps1 restart` |
| Android 17 Edge shows `ERR_TOO_MANY_RETRIES` on private IPs | Android 17 `ACCESS_LOCAL_NETWORK` permission blocks private LAN/VPN traffic until granted | Enable **Local Network** & **Nearby Devices** permissions for Edge in Android App Settings, then force-close and reopen Edge |
| Connection reset over mesh VPN (`WinError 10053/10054`) | Reusing half-closed HTTP/1.1 keep-alive sockets in Python `BaseHTTPRequestHandler` | `server.py` sends `Connection: close` on normal responses (only `/api/stream` stays open) — keep that header intact when editing |
| Garbled Chinese logs in PowerShell 5.1 | OEM/GBK console pipe encoding | Keep `export_meta.ps1`, `run_gen.ps1`, and `ui-ctl.ps1` saved as **UTF-8 with BOM** |
