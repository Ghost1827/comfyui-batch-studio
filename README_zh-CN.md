# ComfyUI Batch Studio

<p align="center">
  <a href="./README.md">English</a> | <b>简体中文</b>
</p>

<p align="center">
  <a href="https://github.com/Ghost1827/comfyui-batch-studio/releases/latest"><img src="https://img.shields.io/github/v/release/Ghost1827/comfyui-batch-studio?style=flat-square&color=e5953a" alt="Release" /></a>
  <img src="https://img.shields.io/badge/platform-Windows%2010%2F11%20x64-0b0c0e?style=flat-square" alt="Platform" />
  <img src="https://img.shields.io/badge/python-3.10%2B-3776ab?style=flat-square" alt="Python" />
  <a href="./LICENSE"><img src="https://img.shields.io/badge/license-MIT-4ade80?style=flat-square" alt="MIT License" /></a>
</p>

一套轻量级、模块化的 **本地 + Google Colab 云端混合 ComfyUI 批量出图工作室**（面向 SDXL / Illustrious），同时提供**一键安装的 Windows 桌面集成版（`Setup.exe` + 系统托盘常驻）**与独立源码运行模式。

---

## 快速安装（Windows 安装包 — 推荐）

1. 前往 [**GitHub Releases**](https://github.com/Ghost1827/comfyui-batch-studio/releases/latest) 下载最新 **`ComfyUI-Batch-Studio-Setup-v1.6.0.exe`**（默认免管理员权限安装，无需预装 Python）。
2. 启动 **ComfyUI Batch Studio**——程序将以无黑框方式常驻 **Windows 系统托盘**，并自动打开暗黑暗房风 Web 控制台 `http://127.0.0.1:8192/`。
3. 跟随 **30 秒首次配置向导** 完成初始化：
   - 核对本机 ComfyUI 地址（默认 `http://127.0.0.1:8188`），点击 **「一键探测模型」** 自动读取本机已安装的底模、VAE 与 LoRA；
   - 选择默认底模与 VAE（默认选中 **「使用底模内置 VAE」**，避免缺少独立 VAE 文件报错）；
   - 确认输出目录后即可立即出图——内置零 LoRA 即可运行的 `base_model` 初始角色与 8 套 SFW 主题，装好就能验图！

> **关于 Windows SmartScreen 提示**：本项目为免费开源个人作品，未购买商业代码签名证书。首次运行安装程序时若弹出「Windows 已保护你的电脑」，点击 **「更多信息 → 仍要运行」** 即可，也可使用 Release 附带的 `SHA256SUMS.txt` 核验文件哈希。

---

## 核心特性

- **智能 ControlNet 线稿预处理与多槽 LoRA 融合（`v1.6.0`，`studio/cn_prep.py` + `studio/engine.py`）**
  - 直接往控制台拖入透明底（RGBA）精描线稿、超高分辨率细线稿或非 2:3 比例参考图时，默认 **`智能预处理 (auto)`** 自动完成透明铺白、高分辨率细线保线、等比补边防拉伸变形，并在 `canny/lineart` 精细模式下自动反色为 Union 模型偏好的黑底白线（同时提供 `lineart` / `scribble` / `pad` / `raw` 手动档位）。
  - ControlNet Union 节点（40–44）动态挂载在 **0 / 1 / 2 / 3 槽 LoRA** 工作流之上，挂参考图时不再丢弃动作、画风或双极滑块 LoRA。
  - **远程图库零闪烁实时刷新（`/gallery`）**：接入 `/api/stream` SSE 推送 + `<1 ms` 轻量目录签名轮询（`/api/gallery/live_sig`），每生成一张新图自动静默补入列表，同时在灯箱浏览时自动锚定当前图片不跳页。
- **防冲突提示词积木工坊与积木包生态（`v1.5.0`，`studio/blocks.py`）**
  - **8 槽位可视化点选拼装**：单选互斥槽（景别构图 / 主姿态 / 服装风格 / 场景环境 / 画风质感）+ 限额多选槽（光影氛围 ≤2 / 表情神态 ≤2 / 道具细节 ≤3），内置 **72 块精选 SFW 积木**，并附自由补充框与实时提示词预览。
  - **积木可选绑定 LoRA 与双极滑块实时调权（`⚡` 徽标与护栏）**：单块积木支持可选 `lora` / `lora_str`（100% 向后兼容旧积木包）；角色 LoRA 始终保底占第 1 槽、总槽位硬上限 **3 槽**（`🎲 每张随机` 自动避开超槽积木）、总权重按绝对值超 `2.2` 时优先保角色权重并按比例衰减积木 LoRA（保留双极滑块正负号）；选中带 LoRA 积木后自动弹出**实时权重拉杆**（常规 `0.0~1.5`，文件名含 `slider` 自动识别为 `-2.0~+2.0` 双极滑块并带 `↺` 一键还原），实时预览展示完整槽位与缺件告警、「存为自定义主题」一并保留微调后的权重。
  - **双层防冲突引擎**：结合 **8 条标准语义互斥轴**（`env:*` / `time:*` / `weather:*` / `light:*` / `posture:*` / `scope:closeup|upper|fullbody` / `mood:*` / `color:*`，亦支持自定义 `axis:value` 扩展轴）、**独占资源标签**（`res:both_hands` / `res:one_hand_busy` 等）与双向显式 ID 规则——默认软锁置灰冲突按钮并给出悬停冲突原因，同时保留「允许冲突」老手开关。
  - **防古神底座 + 换装零混穿**：可开关的「防古神安全底座」自动注入质量前置与防多手/畸形负面词，并按积木 `neg_off` 自动解除风格冲突负面（如黑白水墨自动移除 `monochrome`）；角色预设拆分为 `look`（发色瞳色）与 `outfit`（默认服装），点选服装积木时自动替换默认服装而不丢角色特征。
  - **一键 `🎰 每张盲盒`、单槽 `🎲 每张随机` 与存为主题**：点击 **「🎰 一键每张盲盒」** 可把所有可用槽位一键切为每张防重样重抽（想固定哪项直接点选对应积木即可），拼好的组合亦可一键保存为自定义主题长期复用。
  - **独立积木包生态 + AI 规则书**：支持在网页端一键导入 / 在线校验 / 启停 / 导出 / 删除 `block_packs/*.json` 分包。配套 [**《积木包格式规范》**](./docs/BLOCK_PACK_SPEC_zh-CN.md) 与 [**《AI 冲突判定与词包转写规则书》**](./docs/AI_BLOCK_PACK_GUIDE_zh-CN.md)（内含可直接发给任意 AI 的 Prompt 模板，一键把新词包转成防冲突 JSON 导入）。
- **纯 Python 通用核心批量出图引擎（`studio/`）**
  - 核心出图链路零第三方运行依赖（纯标准库 `urllib` + `json`）。
  - 支持 **0 / 1 / 2 / 3 槽 LoRA 自动拼装**与总权重上限比例保护（`<= 2.2`）、**三档画质模式**（**⚡ 极速抽卡 8 步**——独立节点 `#28` 挂载 DMD2 加速 LoRA，不占常规 3 槽，8 步 / `CFG 1.5` / `lcm/normal`；**打样快速 28 步** `832x1216`；**精修定稿 1.5x Hires Fix** `1248x1824`，`dpmpp_2m / karras`，`CFG 5.0`，`denoise 0.45`）、底模内置/独立 VAE 自动接线、DryRun 配方干跑、角色列表 **「全选当前」随机打乱轮询均分**与双模式优雅停机（按张数 / 按时长或指定时刻）。
  - 支持热更新的 JSON 预设体系（`%APPDATA%\ComfyUI Batch Studio\presets\presets.json`），内置开箱 SFW 主题包与界面内 **「+ 添加角色」** 弹窗（直接下拉选择本机 ComfyUI LoRA，无需手改任何代码）。
- **Windows 系统托盘程序 + 暗房 Web 控制台与同端口远程图库（`ui/` + `studio/tray.py`）**
  - 单实例互斥托盘程序（`ComfyUI-Batch-Studio.exe`）：重复双击自动唤起浏览器；右键菜单一键打开控制台、远程图库、输出目录、预设目录、免管理员开关登录自启与优雅退出。
  - 适配桌面与手机竖屏的暗黑暗房风 PWA 界面：SSE 实时日志与缩略图预览、PNG 内嵌 Prompt/LoRA/CFG 元数据灯箱支持 **「✨ 智能一键精修 + 🔁 同参重跑 / 🎲 同词换种 + 精修自动排队队列」**（DMD2 极速快图支持保留原姿势的 1.5x 图生图低重绘或卸加速从零 28 步精修，普通图支持同词换随机 Seed 救图，翻图连点自动入队不关灯箱）、**一键复制路径（`📋`）/ 复制原图到剪贴板（`🖼️`）/ 复制 Seed·LoRA·正负词**、**零闪烁隐私防社死模式（`🕶️` / 老板键 `Alt+H`）**（首帧模糊暗罩 + 页签标题伪装）、跨设备收藏、同端口远程图库（`/gallery`，支持 Pillow WebP 省流缩略图、双向「上次看到的位置」书签标记 `🔖` 与安全移入回收站）。
  - **仅限局域网 / 私有组网隧道访问**：内置来源 IP 白名单（`allow_ip_prefixes`），面向本机、局域网或私有组网/内网穿透工具（**EasyTier**、**Tailscale**、**ZeroTier**、**Cloudflare Tunnel**、**frp**）设计——**严禁将 `8192` 端口直接暴露到公网**。详见 [`ui/README.md`](./ui/README.md)。
- **Colab SSH + `nohup` 云端跑图套件（`cloud/`）与多账号切换器（`colab_account.py`）**
  - 稳健的 `colab ssh` + `nohup` 批量调度器（`cloud_ssh_run.ps1`）、无头执行器 `run_jobs.py`、代理封装 `colab_via_proxy.py`、作业切块 `slice_jobs.py` 与多账号离线安全切换器 `colab_account.py`。
- **多 LoRA ComfyUI API 工作流模板（`workflows/`）与服务健康检测（`comfy-status.ps1`）**
  - 开箱即用的 `0 / 1 / 2 / 3` 槽 LoRA API JSON 模板与本机 ComfyUI 探活脚本。

---

## 目录结构

```text
comfyui-batch-studio/
├── studio/
│   ├── paths.py              # 源码 / 便携 / 安装版（%APPDATA%）三态路径解析
│   ├── config.py             # 线程安全的 config.json 持久化配置管理
│   ├── presets.py            # 支持热更新的 JSON 预设库（角色 look/outfit 拆分与自定义主题）
│   ├── default_presets.json  # 开箱 SFW 初始预设包（支持 0 LoRA 直接测试）
│   ├── blocks.py             # 双层防冲突积木引擎、独立分包存储与校验器
│   ├── default_blocks.json   # 8 槽位 72 块内置精选 SFW 积木库（core_sfw）
│   ├── engine.py             # 纯 Python 通用核心出图引擎（主题/积木双模式、0–3 LoRA、Hires）
│   ├── tray.py               # Windows 系统托盘菜单与 HKCU 开机自启开关
│   └── app_entry.py          # 桌面 .exe 入口（单实例互斥锁 + 日志自动轮转）
├── docs/
│   ├── BLOCK_PACK_SPEC_zh-CN.md    # 积木包 JSON Schema v1 格式规范（中/英双语）
│   └── AI_BLOCK_PACK_GUIDE_zh-CN.md # AI 冲突判定 7 维法则与词包转写 Prompt 模板（中/英双语）
├── ui/
│   ├── server.py             # 嵌入式 HTTP/SSE 后端（8192 端口 + IP 白名单 + /api/blocks/*）
│   ├── index.html            # 暗黑暗房控制台 + 积木工坊 + 向导/积木包管理弹窗
│   ├── gallery.html          # 同端口远程图库（/gallery，含双向书签标记）
│   └── static/               # 前端脚本与样式（app.js / blocks.js / setup.js / gallery.js）+ PWA 图标
├── build/
│   ├── make_icon.py          # 多分辨率 Windows .ico 生成器
│   ├── comfyui_batch_studio.spec  # PyInstaller --onedir 打包配置
│   ├── installer.iss         # Inno Setup 6 安装向导脚本
│   └── build_release.ps1     # 一键复现构建 Setup.exe + SHA256SUMS.txt
├── tests/
│   └── test_studio_core.py   # 自动化单元测试与 HTTP 端到端集成测试
├── cloud/                    # Colab SSH + nohup 跑图与切块脚本
├── workflows/                # ComfyUI API JSON 工作流模板（0–3 LoRA + Hires）
├── gallery/                  # 独立 PowerShell 本机图库后端
├── examples/                 # PowerShell 预设结构示例
├── colab_account.py          # Colab CLI 多账号切换器
├── comfy-status.ps1          # 本机 ComfyUI 状态检测脚本
└── THIRD_PARTY_LICENSES.md   # 打包依赖第三方许可证声明（pystray / Pillow）
```

---

## 从源码运行或自行打包

```powershell
# 直接从源码启动 Web 控制台（需 Python 3.10+）
python ui/server.py

# 运行单元测试与 HTTP 集成测试
python -m unittest discover -s tests -v

# 一键构建 Setup.exe 与 SHA256SUMS.txt（需安装 Inno Setup 6）
powershell -NoProfile -ExecutionPolicy Bypass -File .\build\build_release.ps1
```

---

## 安全说明

- 严禁将 OAuth 凭据（`~/.config/colab-cli/accounts/`）、`.hf_token`、模型权重（`*.safetensors`）或生成图片提交到 Git。
- `colab_account.py` 会自动把保存的凭据 JSON 权限限制为仅当前系统用户可读（Windows `icacls` / Unix `0600`）。
- `ui/server.py` 依赖来源 IP 白名单（`allow_ip_prefixes`）控制访问，不内置公网登录鉴权；请仅在本机、可信局域网或加密私有隧道（EasyTier / Tailscale / ZeroTier / Cloudflare Tunnel / frp）中使用。
- **本机管理权限隔离与安全护栏**：修改宿主机敏感配置（`comfy_start_cmd`、`output_dir`、`archive_dir`、`allow_ip_prefixes`）以及拉起 ComfyUI 进程仅限本机回环（`127.0.0.1` / `::1`）调用；所有 `POST` 写接口强制校验浏览器同源 `Origin` / `Host`；非 Windows 源码运行模式下，图库「移入回收站」需安装 `send2trash`（未安装时拒绝删除并返回 `501`，不会静默永久删除文件）。

## 开源协议

[MIT](./LICENSE) · 桌面打包第三方依赖许可详见 [THIRD_PARTY_LICENSES.md](./THIRD_PARTY_LICENSES.md)
