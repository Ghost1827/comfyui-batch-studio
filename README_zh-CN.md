# ComfyUI Batch Studio

<p align="center">
  <a href="./README.md">English</a> | <b>简体中文</b>
</p>

一套轻量级、模块化的 **本地 + Google Colab 云端混合 ComfyUI 批量出图工具集**（面向 SDXL / Illustrious），基于 Windows PowerShell + Python 工作流构建。

---

## 核心特性

- **零依赖 Web 出图控制台与同端口远程图库（`ui/` + `start_console.bat`）**
  - 纯 Python 标准库 HTTP/SSE 后端（`ui/server.py`，默认端口 `8192`）+ 适配桌面端与手机竖屏的响应式 PWA 前端。
  - 支持多角色/多主题与轮盘选择、双模式停止（按张数 / 按时长或指定时刻优雅停机）、跨设备角色/主题收藏、SSE 实时预览与暗房大图灯箱（纯 Python 解析 PNG 内嵌 Prompt / LoRA / CFG 元数据），以及同端口远程图库（`/gallery`，支持可选 Pillow WebP 省流缩略图与双向收藏）。
  - **仅限局域网 / 私有组网隧道访问**：内置来源 IP 白名单（`UI_ALLOW_PREFIXES`），面向本机、局域网或私有组网/内网穿透工具（**EasyTier**、**Tailscale**、**ZeroTier**、**Cloudflare Tunnel**、**frp**）设计——**严禁将 `8192` 端口直接暴露到公网**。部署与安全细则见 [`ui/README.md`](./ui/README.md)。

- **多 LoRA ComfyUI API 工作流模板（`workflows/`）**
  - 开箱即用的 `0 / 1 / 2 / 3` 槽 LoRA 叠加 API JSON 模板，同时覆盖快速打样（`832x1216`）与二阶段高清修复 Hires Fix（`1248x1824`，`dpmpp_2m / karras`，`CFG 5.0`，`denoise 0.40–0.45`）。

- **基于 SSH + `nohup` 的 Colab 云端跑图套件（`cloud/`）**
  - `cloud_ssh_run.ps1`：通过 `colab ssh` + `nohup` 执行云端长批次任务，规避脆弱的 Jupyter Kernel `colab exec` 静默断连问题，内置 30 秒启动健康检查、稳健状态轮询、tar 打包下载、PNG 魔数校验与独立清理。
  - `run_jobs.py`：无头 ComfyUI API 批量执行器，支持单条作业自定义 Seed、CFG、Hires Fix 开关、多槽 LoRA 与断点续跑。
  - `colab_via_proxy.py`：面向 Windows 代理环境的 `colab-cli` 封装脚本（规避 `NO_PROXY` 大小写碰撞并支持超时控制）。
  - `slice_jobs.py`：将大型 `jobs.json` 作业清单切分为 25–30 分钟的安全分块。

- **Colab CLI 多账号切换器（`colab_account.py`）**
  - `colab-cli` 默认在 Windows 凭据管理器（`google-colab-cli / oauth_token`）中只保存单个活跃 OAuth 令牌。
  - `colab_account.py` 通过 `refresh_token` 精确匹配实现多账号离线安全备份与瞬时切换，缓存账号邮箱使 `list` / `whoami` 不受 1 小时 `access_token` 过期影响，自动通过 `icacls` 收紧凭据目录权限，并提供防误删的 `logout` 保护。

- **ComfyUI 健康状态检测（`comfy-status.ps1`）**
  - 快速核查本机 ComfyUI 进程、`8188` 监听端口与 `/system_stats` API 就绪状态（支持 `-Wait <秒数>` 等待冷启动完成）。

- **零依赖本机图库服务（`gallery/`）**
  - 纯 PowerShell HTTP 服务（`_gallery_server.ps1`），无需 Node.js 或 Python Web 框架即可浏览本地输出目录、查看批次元数据与持久化收藏。

- **模块化预设架构示例（`examples/`）**
  - 简洁的 SFW 模板示例（`chars.example.ps1`、`themes.example.ps1`），展示可组合的角色 + 姿势 + 表情 + 场景词池结构。

---

## 目录结构

```text
comfyui-batch-studio/
├── colab_account.py          # Colab CLI 多账号切换器（Windows 凭据管理器）
├── comfy-status.ps1          # 本机 ComfyUI 健康与就绪检测脚本
├── start_console.bat         # 一键启动 Web 控制台（静默拉起后端 + 打开浏览器）
├── ui/
│   ├── README.md             # Web 控制台部署、局域网/隧道安全与排障说明
│   ├── server.py             # 零依赖 Python HTTP/SSE 后端（8192 端口 + IP 白名单）
│   ├── ui-ctl.ps1            # 后台常驻服务管理（start/stop/restart/status/logs）
│   ├── export_meta.ps1       # 角色/主题动态词表导出器
│   ├── run_gen.ps1           # UTF-8 安全的 JSON → PowerShell 参数桥接器
│   ├── index.html            # 暗黑暗房风 Web 控制台界面
│   ├── gallery.html          # 同端口远程图库页面（/gallery）
│   └── static/               # 前端 JS/CSS 与 PWA 清单/图标
├── cloud/
│   ├── cloud_ssh_run.ps1     # 高可靠 Colab SSH + nohup 调度脚本（run/status/wait/pack/clean）
│   ├── colab_via_proxy.py    # 代理友好的 colab-cli 封装
│   ├── run_jobs.py           # 无头 ComfyUI API 批量执行器（1/2/3 LoRA + Hires Fix）
│   └── slice_jobs.py         # 大型 jobs.json 切块工具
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
│   ├── _gallery_server.ps1   # 零依赖 PowerShell 本机图库后端
│   └── start_gallery.bat     # 一键启动本机图库
└── examples/
    ├── chars.example.ps1     # SFW 角色预设结构示例
    └── themes.example.ps1    # SFW 主题词池结构示例
```

---

## 快速上手

### 1. 检查本机 ComfyUI 状态
```powershell
.\comfy-status.ps1
# 或等待冷启动就绪（最多 120 秒）：
.\comfy-status.ps1 -Wait 120
```

### 2. 管理多个 Colab CLI 账号
```powershell
# 保存当前已登录的 Colab CLI 账号
python colab_account.py save main

# 清理当前凭据以授权第二个账号
python colab_account.py logout
colab usage
python colab_account.py save alt

# 查看已保存账号并随时切换
python colab_account.py list
python colab_account.py use main
python colab_account.py whoami
```

### 3. 通过 SSH + `nohup` 在 Colab 跑批量作业
```powershell
# 在已启动的 Colab 实例后台运行分块任务
.\cloud\cloud_ssh_run.ps1 -Session my_session -Action run `
  -Cmd "python3 -u /content/run_jobs.py --jobs /content/jobs_part01.json"

# 查询状态或等待完成
.\cloud\cloud_ssh_run.ps1 -Session my_session -Action status
.\cloud\cloud_ssh_run.ps1 -Session my_session -Action wait -MaxMinutes 30

# 打包下载到本地并校验 PNG 魔数，确认无误后再清理云端文件
.\cloud\cloud_ssh_run.ps1 -Session my_session -Action pack -OutDir ".\out\batch01" -ArchiveName "part01.tar"
.\cloud\cloud_ssh_run.ps1 -Session my_session -Action clean -ArchiveName "part01.tar"
```

### 4. 启动 Web 出图控制台与远程图库（`ui/`）
```powershell
# 静默拉起后台服务（或直接双击 start_console.bat）
powershell -NoProfile -ExecutionPolicy Bypass -File .\ui\ui-ctl.ps1 start

# 可选：将远程访问严格限制在指定私有组网网段（例如 Tailscale / EasyTier）
$env:UI_ALLOW_PREFIXES = "100.64."
powershell -NoProfile -ExecutionPolicy Bypass -File .\ui\ui-ctl.ps1 restart
```
- 本机访问：`http://127.0.0.1:8192/`（控制台）与 `http://127.0.0.1:8192/gallery`（远程图库）。
- **手机/平板远程访问**：需处于同一**局域网**或通过**私有组网 / 内网穿透隧道**（EasyTier、Tailscale、ZeroTier、Cloudflare Tunnel、frp）连接。切勿将 `8192` 端口直接暴露到公网。详见 [`ui/README.md`](./ui/README.md)。

### 5. 自定义工作流底模
将 `workflows/*.json` 中的 `"your_sdxl_checkpoint.safetensors"` 替换为你本地的 SDXL / Illustrious 底模文件名即可。

---

## 安全说明

- 严禁将 OAuth 凭据（`~/.config/colab-cli/accounts/`）、`.hf_token`、模型权重（`*.safetensors`）或生成图片提交到 Git。
- `colab_account.py` 会自动把保存的凭据 JSON 权限限制为仅当前系统用户可读（Windows 下使用 `icacls`，Unix 下为 `0600`）。
- `ui/server.py` 不内置密码登录，依赖来源 IP 白名单（`UI_ALLOW_PREFIXES`）做访问控制；请仅在可信局域网或加密私有隧道（EasyTier / Tailscale / ZeroTier / Cloudflare Tunnel / frp）中使用。

## 开源协议

[MIT](./LICENSE)
