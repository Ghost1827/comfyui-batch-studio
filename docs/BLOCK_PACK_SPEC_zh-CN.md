# 积木包 JSON 格式规范（Schema v1）

> [English Version](./BLOCK_PACK_SPEC.md) | 简体中文
>
> 想让任意 AI（ChatGPT / Claude / Gemini / DeepSeek）帮你把一份原始词包自动转换成合规、防冲突的积木包？请配合阅读 **[《AI 冲突判定与词包转写规则书》](./AI_BLOCK_PACK_GUIDE_zh-CN.md)**。

---

## 1. 文件存放与加载机制

- 积木包是标准的 UTF-8 `.json` 文件，存放于用户数据目录下的 `presets/block_packs/`（安装版默认路径为 `%APPDATA%\ComfyUI Batch Studio\presets\block_packs\`，源码运行模式为 `_userdata/presets/block_packs/`）。
- 支持**三种导入方式**：
  1. 在 Web 控制台「积木拼装 → 📦 积木包管理」中上传 `.json` 文件；
  2. 直接把 AI 生成的 JSON 粘贴进「📦 积木包管理」文本框，点击「仅校验格式与冲突」或「校验并导入」；
  3. 手动把 `<pack_id>.json` 丢进 `block_packs/` 文件夹（服务自动按文件修改时间热加载）。
- 系统内置核心包为 `core_sfw`（不可删除，可停用）；通过网页「+ 自定义积木」创建的单块积木自动保存在 `_custom.json`。

---

## 2. 顶层 JSON 结构

```json
{
  "schema_version": 1,
  "pack_id": "my_anime_pack",
  "name": "我的二次元氛围包",
  "description": "补充校园、雨季与胶片摄影风格的防冲突积木。",
  "author": "YourName",
  "version": "1.0.0",
  "sfw": true,
  "blocks": [
    {
      "id": "scene_train_station",
      "slot": "scene",
      "label": "黄昏无人车站",
      "desc": "落日余晖下的乡间电车站台与铁轨",
      "pos": "outdoors, quiet rural train station platform at sunset, glowing tracks, warm breeze",
      "neg": "crowded, busy street",
      "neg_off": [],
      "excl_tags": ["env:outdoor", "time:sunset", "weather:clear"],
      "unique_tags": [],
      "conflicts": []
    }
  ]
}
```

### 顶层字段说明

| 字段 | 必填 | 类型 | 规则 |
| :--- | :---: | :--- | :--- |
| `schema_version` | 是 | `int` | 固定为 `1` |
| `pack_id` | 是 | `string` | 字母/数字开头，仅含 `a-zA-Z0-9_-`，最长 48 字符；禁止使用内置保留名 `core_sfw` |
| `name` | 是 | `string` | 积木包显示名称（非空） |
| `description` | 否 | `string` | 简短用途说明 |
| `author` | 否 | `string` | 作者名或来源 |
| `version` | 否 | `string` | 语义化版本号（如 `"1.0.0"`） |
| `sfw` | 否 | `bool` | 默认 `true` |
| `blocks` | 是 | `array` | 非空积木对象数组 |

---

## 3. 单块积木（`blocks[]`）字段说明

| 字段 | 必填 | 类型 | 说明 |
| :--- | :---: | :--- | :--- |
| `id` | 是 | `string` | 全局唯一 ID，字母/数字开头，仅含 `a-zA-Z0-9_-`，最长 64 字符。建议以 `<包前缀>_<槽位>_<语义>` 命名防重名 |
| `slot` | 是 | `string` | 必须为下方 8 个标准槽位键名之一 |
| `label` | 是 | `string` | 控制台按钮上显示的简短中文/英文标题（建议 2–8 字） |
| `desc` | 否 | `string` | 鼠标悬停提示说明（建议一句话讲清画面效果） |
| `pos` | 是 | `string` | 逗号分隔的正向提示词（英文 Danbooru / 自然语言标签） |
| `neg` | 否 | `string` | 逗号分隔的追加负面词（仅在需要排除特定干扰元素时填写） |
| `neg_off` | 否 | `string[]` | **负面避让表**：开启「防古神安全底座」时，自动从 `base_negative` 中剔除这些词（例如黑白线稿必写 `["monochrome"]`，柔焦光晕可写 `["blurry"]`） |
| `excl_tags` | 否 | `string[]` | **语义互斥轴标签**（格式 `axis:value`）：同轴不同值的两块积木会自动互斥，**支持跨积木包自动生效**（也支持按需自创扩展轴） |
| `unique_tags` | 否 | `string[]` | **独占资源标签**（如 `res:both_hands`）：带相同标签的两块积木会自动互斥 |
| `conflicts` | 否 | `string[]` | **显式互斥积木 ID 列表**：自动双向对称（A 写了 B，则 B 也会自动互斥 A），禁止包含自身 ID |
| `lora` | 否 | `string` | **可选绑定 LoRA 文件名**（如 `"watercolor_style_il.safetensors"`，支持相对子目录，默认 `""`；旧积木包不写时 100% 向后兼容）。**严禁**把 A1111 风格的 `<lora:xxx:0.8>` 写在 `pos` 里 |
| `lora_str` | 否 | `number` | **绑定 LoRA 权重**（常规 LoRA 范围 `0.0 ~ 2.0`，文件名含 `slider` 的双极滑块 LoRA 支持 `-2.0 ~ 2.0`；填写了 `lora` 时默认 `0.6`） |

### LoRA 绑定自动挂载、双极滑块与防炸图护栏（v1.2.0 / v1.3.0+）

- **角色保底第 1 槽 + 3 槽硬上限**：角色预设自带的 LoRA 始终占第 1 槽；选中的带 LoRA 积木自动挂载至剩余槽位，总槽位数严格不超过 **3 槽**（超槽时前端自动置灰拦截，单槽 `🎲 每张随机` 与「🎰 一键每张盲盒」抽选时自动跳过会超槽位的 LoRA 积木）。
- **总权重 `<= 2.2` 保护（按绝对值计算 + 角色优先）**：所有已挂载 LoRA 权重按 `abs()` 合计超过 `2.2` 时，引擎优先保住角色 LoRA 原权重，再按比例衰减积木 LoRA 权重防止过拟合（保留双极滑块的正负号）。
- **双极滑块实时调权（v1.3.0+）**：选中带 LoRA 积木后，预览区自动展开实时权重拉杆（常规 `0.0 ~ 1.5`，文件名含 `slider` 自动识别为 `-2.0 ~ +2.0` 双极滑块并支持 `↺` 恢复默认，无需改 JSON 即可临时微调）。
- **缺件与语法校验**：校验器与实时预览会检查 `lora` 文件是否已安装，并自动拦截/警告残留在 `pos` 里的 `<lora:xxx:0.8>` A1111 语法。

---

## 4. 8 个标准槽位（`slot`）

| `slot` 键名 | 中文名 | 模式 | 上限 | 特殊行为 |
| :--- | :--- | :--- | :---: | :--- |
| `framing` | 景别构图 | `single` 单选互斥 | 1 | 决定画面裁切范围与机位 |
| `pose` | 主姿态动作 | `single` 单选互斥 | 1 | 人物主体姿势与动态 |
| `outfit` | 服装风格 | `single` 单选互斥 | 1 | **留空保留角色原装；选中或随机抽中时自动替换角色 `outfit` 字段，保留 `trig` + `look`** |
| `scene` | 场景环境 | `single` 单选互斥 | 1 | 所处空间、室内外与背景氛围 |
| `lighting` | 光影氛围 | `multi` 限额多选 | 2 | 光线方向、色温与环境光效 |
| `expression` | 表情神态 | `multi` 限额多选 | 2 | 眼神、笑容与情绪细节 |
| `style` | 画风质感 | `single` 单选互斥 | 1 | 渲染风格、笔触与镜头质感 |
| `props` | 道具细节 | `multi` 限额多选 | 3 | 手持物、饰品与前景点缀 |

---

## 5. 标准语义互斥轴字典（`excl_tags`）

凡属于**同一轴（冒号左侧）**但**值不同（冒号右侧）**的两块积木，引擎与前端都会自动判定冲突并置灰拦截：

| 轴名 | 可选标准值 | 含义与避坑作用 |
| :--- | :--- | :--- |
| `env` | `env:indoor` / `env:outdoor` / `env:studio` | 空间互斥：防止室内家具/窗帘与室外森林/纯色棚拍同时出现 |
| `time` | `time:day` / `time:sunset` / `time:night` | 时段互斥：防止正午强光与黄昏夕阳、深夜霓虹冲突 |
| `weather` | `weather:clear` / `weather:rain` / `weather:snow` | 天气互斥：防止晴空万里与雨伞/雨滴/雪景冲突 |
| `light` | `light:highkey` / `light:lowkey` | 明暗互斥：防止明亮高调白纱与暗场单一顶光冲突 |
| `posture` | `posture:stand` / `posture:sit` / `posture:lie` / `posture:dynamic` | 身体体态互斥：防止站、坐、卧、奔跑跳跃打架 |
| `scope` | `scope:closeup` / `scope:fullbody` | 景别范围互斥：特写镜头与强制全身姿态（如席地坐、全身走）互斥；**半身/七分身不打此标签以保持最大兼容性** |
| `mood` | `mood:cheerful` / `mood:melancholic` / `mood:cool` | 情绪基调互斥：防止大笑与忧郁/冷漠叠在一起出扭曲表情 |
| `color` | `color:monochrome` / `color:vibrant` | 色彩体系互斥：防止黑白水墨线稿与高饱和霓虹/冷暖撞色打架 |

> 提示：除内置 8 轴外，你也允许在外部包里定义自定义扩展轴（如 `era:modern` vs `era:medieval`），校验器会给出友好提示但同样按「同轴异值互斥」自动生效。

---

## 6. 标准独占资源标签（`unique_tags`）

凡带有**相同 `unique_tags`** 的两块积木自动互斥；此外引擎内置一条复合规则：`res:both_hands` 与 `res:one_hand_busy` 自动互斥（双手被占满时不能再叠单手道具）。

| 标签 | 含义 |
| :--- | :--- |
| `res:both_hands` | 双手占满（如双手捧杯、双手背后、席地抱膝、抱花束） |
| `res:one_hand_busy` | 单手占用（如托腮、撩发、持伞、持扇、拿咖啡杯） |
| `res:eye_state` | 眼部状态互斥（如眨眼、微困半眯、星光高光） |
| `res:mouth_expr` | 嘴部主表情互斥（如温柔微笑、灿笑、冷静淡然、忧郁） |
| `res:camera_angle` | 机位角度互斥（如俯拍、仰拍、背影回眸） |
| `res:headwear` | 头饰互斥（如巫师帽、贝雷帽、花环、发箍） |

---

## 7. 在线与命令行校验

- **Web 控制台**：打开「积木拼装 → 📦 积木包管理」，粘贴或选择 JSON 后点「仅校验格式与冲突」。
- **HTTP API**：`POST /api/blocks/validate`，Body 为 `{"pack": <你的JSON>}`。
- **Python 一行命令**：

```powershell
python -c "import json, sys; from studio.blocks import validate_block_pack; d=json.load(open('my_pack.json', encoding='utf-8-sig')); print(json.dumps(validate_block_pack(d), ensure_ascii=False, indent=2))"
```

校验器会自动检查：顶层结构、`pack_id`/`id`/`slot` 合法性、包内重名、自身冲突、以及 **正向词命中基础负面却漏配 `neg_off`** 的常见隐形坑！
