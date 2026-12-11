# AI 提示词冲突判定与原始词包转写规则书

> [English Version](./AI_BLOCK_PACK_GUIDE.md) | 简体中文
>
> **这份文档是直接给任意 AI（ChatGPT / Claude / Gemini / DeepSeek 等）阅读与执行的标准作业手册。**
> 当你手里有一份新的原始词包（TXT / CSV / Markdown / Danbooru 标签表 / 灵感清单），只需把本文档（或第 4 节的 Prompt 模板）和你的原始词包一起发给 AI，即可直接生成一份**符合 [Schema v1](./BLOCK_PACK_SPEC_zh-CN.md)、自带防冲突标记、可直接导入控制台**的 `.json` 积木包。

---

## 一、AI 如何判定两条提示词是否冲突？（7 维判定法则）

在把原始词条整理成积木时，AI **必须**按以下 7 个维度逐条审查并打标，禁止只靠感觉乱填 `conflicts`：

### 维度 1：景别范围冲突（`scope:*`）
- **判定标准**：
  - 凡只拍头肩/面部特写（`close-up`, `face focus`, `extreme close-up`, `portrait`）→ 打 `excl_tags: ["scope:closeup"]`。
  - 凡必须露出腿脚、地面、奔跑/跳跃全貌（`full body`, `sitting on floor`, `walking`, `jumping`, `shoes focus`）→ 打 `excl_tags: ["scope:fullbody"]`。
  - **关键原则**：半身（`upper body`）和七分身（`cowboy shot`）兼容性极高，**不要**打 `scope:*`，否则会误杀大量正常姿态！

### 维度 2：肢体姿态与手部资源冲突（`posture:*` + `res:*`）
- **身体体态**：站（`posture:stand`）、坐（`posture:sit`）、卧（`posture:lie`）、大幅跑跳动态（`posture:dynamic`）四者两两互斥。
- **手部占用**（极易导致 SDXL 多手/三只手畸形！）：
  - 凡动作需要**双手**（双手捧杯、双手背后、抱膝、抱花束、比心、双臂交叉）→ 打 `unique_tags: ["res:both_hands"]`。
  - 凡动作/道具占用**一只手**（托腮、撩发、撑伞、持扇、拿杯子、拿书）→ 打 `unique_tags: ["res:one_hand_busy"]`。
  - 引擎会自动拦截 `res:both_hands` 与任何 `res:both_hands` / `res:one_hand_busy` 同时选中；两件单手道具也会因同属 `res:one_hand_busy` 自动避让，极大降低多手废图率！

### 维度 3：空间环境冲突（`env:*`）
- 明确发生在室内的场景、姿态或光影（如 `indoors`, `bedroom`, `cafe`, `window blinds`, `sitting at desk`）→ 打 `env:indoor`。
- 明确发生在室外的场景或道具（如 `outdoors`, `rooftop`, `forest`, `street`, `beach`, `umbrella in rain`）→ 打 `env:outdoor`。
- 纯色无背景摄影棚（`simple background`, `studio backdrop`）→ 打 `env:studio`。
- 室内外皆可的通用词（如逆光、飘落花瓣、自然站姿）**不要**乱打 `env:*`。

### 维度 4：时段与天气冲突（`time:*` + `weather:*`）
- 白天晴朗（`time:day`）、日落黄金时刻（`time:sunset`）、夜晚/霓虹（`time:night`）三者互斥。
- 晴朗（`weather:clear`）、雨天（`weather:rain`）、雪天（`weather:snow`）三者互斥。
- 例：`透明雨伞` 必须同时打 `["env:outdoor", "weather:rain"]`，这样选了室内咖啡馆或晴天海边时会自动避坑。

### 维度 5：明暗基调与色彩体系冲突（`light:*` + `color:*`）
- 明亮高调（`light:highkey`，如白纱晨光、水彩浅色调）与暗场低调（`light:lowkey`，如单一顶光、暗房霓虹）互斥。
- 黑白/单色（`color:monochrome`，如水墨、铅笔素描、漫画网点）与高饱和色彩（`color:vibrant`，如赛博霓虹、冷暖撞色）互斥。

### 维度 6：情绪与五官状态冲突（`mood:*` + `res:eye_state` / `res:mouth_expr`）
- 欢快明朗（`mood:cheerful`）、安静忧郁（`mood:melancholic`）、冷峻克制（`mood:cool`）三者互斥。
- 涉及眼部闭合/眨眼/半眯的积木打 `unique_tags: ["res:eye_state"]`；涉及明确嘴部笑/抿嘴主表情的打 `unique_tags: ["res:mouth_expr"]`。
- 脸红（`blush`）这类可与多种表情叠放的修饰词**不打** `mood:*` 也不打 `res:mouth_expr`，以保留自由叠放能力。

### 维度 7：正向词 vs 基础负面词冲突（`neg_off` 必查！）
系统开启「防古神安全底座」时，默认基础负面词包含：
```text
lowres, worst quality, low quality, bad quality, bad anatomy, bad hands, extra digits, fewer digits, missing fingers, extra limbs, malformed limbs, mutated hands, fused fingers, poorly drawn hands, poorly drawn face, watermark, signature, username, text, logo, blurry, jpeg artifacts, monochrome, comic, 4koma
```
- **强制规则**：只要某块积木的 `pos` 意图包含以上任一艺术效果词，**必须**把对应词写入 `neg_off`：
  - 黑白/水墨/素描风格 → `"neg_off": ["monochrome"]`
  - 漫画分镜/四格/网点风格 → `"neg_off": ["comic", "4koma", "monochrome"]`
  - 强柔焦/大光圈虚化/胶片朦胧 → `"neg_off": ["blurry"]`
  - 杂志封面文字/海报排版 → `"neg_off": ["text", "logo"]`

---

## 二、原始词包 → 积木包 6 步转写 SOP

当用户丢给你一份杂乱的原始词包（TXT / CSV / 表格 / Prompt 集合）时，请严格按以下 6 步转换：

1. **清洗与拆原子**：
   - 去掉质量套话（`masterpiece`, `best quality`, `absurdres`, `1girl`, `solo`）—— 这些由系统安全底座和体态档自动注入，严禁写进积木。
   - 若原始词条是一整段“服装 + 场景 + 表情 + 光影”大杂烩，先拆解为对应槽位的独立原子积木（每块积木控制在 **3–10 个核心英文标签**，防止词数过多互相稀释）。
2. **保护角色外观主权**：
   - `outfit`（服装风格）槽位的积木**严禁包含发色、发型、瞳色**（如 `silver hair`, `blue eyes`），因为服装积木在换装时会自动替换角色的 `outfit` 而保留角色的 `look`（发色瞳色）。
   - 如果服装包含明确头饰（如 `witch hat`, `beret`），请顺手打上 `unique_tags: ["res:headwear"]`。
3. **精准归入 8 个标准槽位**：
   - 仅允许使用：`framing` / `pose` / `outfit` / `scene` / `lighting` / `expression` / `style` / `props`。
4. **优先用语义标签，少用硬编码 ID**：
   - 90% 的冲突优先通过 `excl_tags`（8 大标准轴）和 `unique_tags`（6 大资源标签）解决，这样新词包导入后能**无缝和内置 `core_sfw` 及其他第三方包自动避坑**。
   - 仅当两块积木存在语义轴覆盖不到的特殊语义冲突（例如「双手捧杯」与「拿铁杯」重复、或「倚靠栏杆」与「纯色棚拍」违和）时，才补写显式 `conflicts: ["other_id"]`。
5. **拆解 LoRA 语法（严禁 A1111 语法污染 `pos`！）**：
   - > **⚠️ 强制防呆红线**：**严禁把 A1111 / WebUI 风格的 `<lora:xxx:0.8>` 语法留在 `pos` 里！** ComfyUI 的 `CLIPTextEncode` 不识别 `<lora:...>`，留在 `pos` 里既不会加载模型，还会严重污染提示词 Token。
   - 若原始词条包含 `<lora:my_style:0.75>` 或注明依赖某个 `.safetensors` 文件，必须把它彻底从 `pos` 中剥离，分别填入该积木的 `"lora": "my_style.safetensors"` 与 `"lora_str": 0.75`（常规 LoRA 权重 `0.0 ~ 2.0`；文件名含 `slider`（不区分大小写）的双极滑块 LoRA 支持 `-2.0 ~ 2.0`；无 LoRA 的积木省略这两个字段或留 `""` 即可）。
6. **补全 `neg_off` 与必要 `neg`**：
   - 逐条对照「维度 7」（以及用户在 Prompt 里提供的自定义环境额外 `base_negative` 对照区）检查是否需要 `neg_off`；只在确需抑制误画（如俯拍加 `neg: "from below"`）时写简短 `neg`，切忌把整段基础负面抄进每块积木的 `neg`！
7. **规范命名与输出前自检**：
   - `pack_id` 用简短英文下划线（如 `cyberpunk_city`），每块积木 `id` 带包前缀（如 `cp_scene_alley`），防止覆盖内置积木。
   - 自检清单：合法 JSON 无尾逗号、`schema_version == 1`、8 槽位名无拼错、无重名 `id`、无自身 `conflicts`、所有 `excl_tags` 均符合 `axis:value` 格式、**`pos` 中零 `<lora:...>` 残留**、`lora_str` 符合对应范围（文件名含 `slider`（不区分大小写）的双极滑块 LoRA 为 `-2.0 ~ 2.0`，常规 LoRA 为 `0.0 ~ 2.0`，均包含端点）。

---

## 三、可直接复制给任意 AI 的转写 Prompt 模板

把下面整段话复制发给 ChatGPT / Claude / Gemini / DeepSeek，按需填入你的自定义 `base_negative` 对照词并在最后粘贴你的原始词包，就能直接得到可一键导入的 JSON：

```markdown
你现在是 ComfyUI Batch Studio（Schema v1 / v1.2.0+）的提示词积木包架构师。
请把我在文末提供的【原始词包】整理并转换为一份严格合法、可直接导入的 JSON 积木包。

### 硬性规范
1. 输出纯 JSON（不要夹杂多余解释，直接给单个 json 代码块），顶层结构必须为：
   {"schema_version": 1, "pack_id": "<英文小写下划线，不能叫core_sfw>", "name": "<中文包名>", "description": "<简介>", "author": "AI-Converted", "version": "1.0.0", "sfw": true, "blocks": [...]}
2. 每块积木必须包含字段：id, slot, label, desc, pos, neg, neg_off, excl_tags, unique_tags, conflicts；若该积木需要挂载 LoRA，则额外包含可选字段 lora（文件名如 "xxx.safetensors"）与 lora_str（默认权重 0.6。文件名含 slider（不区分大小写）的双极滑块 LoRA 支持 -2.0 ~ 2.0，常规 LoRA 支持 0.0 ~ 2.0，均包含端点）。
   - id 规则：以包前缀开头（如 mypack_scene_xxx），仅含字母/数字/_/-，不可重复。
   - slot 仅允许：framing / pose / outfit / scene / lighting / expression / style / props。
   - pos 中严禁包含 masterpiece, best quality, 1girl, solo 等底座词；outfit 槽严禁包含发色/瞳色。
   - 【严禁 A1111 LoRA 语法】：严禁把 <lora:xxx:0.8> 留在 pos 里（ComfyUI 不识别且会污染提示词）！遇到此类语法必须彻底删除并拆解写入 lora 与 lora_str 字段。
   - neg 默认留空 ""，只在必须抑制对立元素时填 1–3 个词，禁止复制整段通用负面词。
3. 必须严格按 7 维法则标注防冲突字段：
   - excl_tags（同轴异值互斥）：
     * 优先使用内置 8 条标准轴：
       - env:indoor | env:outdoor | env:studio
       - time:day | time:sunset | time:night
       - weather:clear | weather:rain | weather:snow
       - light:highkey | light:lowkey
       - posture:stand | posture:sit | posture:lie | posture:dynamic
       - scope:closeup | scope:fullbody（半身/七分身不打此标签）
       - mood:cheerful | mood:melancholic | mood:cool
       - color:monochrome | color:vibrant
     * 允许按需自创扩展互斥轴（须严格满足小写 axis:value 格式，如 era:modern vs era:medieval、season:summer vs season:winter），系统会自动按「同轴异值互斥」生效！
   - unique_tags（同标签互斥，且 both_hands 与 one_hand_busy 互斥）：
     * res:both_hands | res:one_hand_busy | res:eye_state | res:mouth_expr | res:camera_angle | res:headwear
   - neg_off：若 pos 含 monochrome / comic / 4koma / blurry / text / logo，或命中下方【自定义环境额外 base_negative 对照区】里的词，必须把对应词填入 neg_off！
   - conflicts：仅在语义标签覆盖不到的特殊互斥时填对方积木 ID，不能填自身 ID。

### 自定义环境额外 base_negative 对照区（可选，供 AI 精准补全 neg_off）
（如果你的本地环境除了默认基础负面外，还有额外的全局负面词，请贴在这里；没有可直接留空）

### 原始词包如下
（在这里粘贴你的 TXT / CSV / 提示词清单）
```
