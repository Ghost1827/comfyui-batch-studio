# AI Conflict Judgment & Raw Prompt-List Conversion Guide

> English | [简体中文](./AI_BLOCK_PACK_GUIDE_zh-CN.md)
>
> **This guide is written to be fed directly to any LLM (ChatGPT, Claude, Gemini, DeepSeek, etc.).**
> Whenever you have a raw word list (TXT, CSV, Markdown, Danbooru tag sheet, or prompt collection), pass this guide (or the copy-paste Prompt Template in Section 3) together with your raw list to any AI to produce a validated, conflict-safe `.json` block pack conforming to [Schema v1](./BLOCK_PACK_SPEC.md).

---

## 1. How Any AI Should Judge Prompt Conflicts (7-Dimension Rulebook)

Evaluate every candidate block across all 7 dimensions below instead of guessing ad-hoc ID lists:

### Dimension 1: Framing Scope (`scope:*`)
- Head/face-only framing (`close-up`, `face focus`, `extreme close-up`) → `excl_tags: ["scope:closeup"]`.
- Poses or framing requiring full legs/floor/running (`full body`, `sitting on floor`, `walking`, `jumping`) → `excl_tags: ["scope:fullbody"]`.
- **Important**: Leave `scope:*` **unset** on `upper body` and `cowboy shot` so they remain broadly compatible.

### Dimension 2: Body Posture & Hand Resources (`posture:*` + `res:*`)
- `posture:stand` / `posture:sit` / `posture:lie` / `posture:dynamic` are mutually exclusive.
- **Hand Occupation** (critical for preventing SDXL extra-hand artifacts):
  - Two-handed actions (holding mug with both hands, hands behind back, hugging knees, holding bouquet) → `unique_tags: ["res:both_hands"]`.
  - Single-hand actions/props (chin rest, hair tuck, umbrella, fan, book) → `unique_tags: ["res:one_hand_busy"]`.
  - The engine automatically blocks `res:both_hands` against both `res:both_hands` and `res:one_hand_busy`, and prevents stacking two `res:one_hand_busy` items.

### Dimension 3: Spatial Environment (`env:*`)
- Indoor-only spaces/lighting (`indoors`, `cafe`, `bedroom`, `window blinds`) → `env:indoor`.
- Outdoor-only spaces/props (`outdoors`, `rooftop`, `forest`, `rainy street`, `umbrella`) → `env:outdoor`.
- Plain studio backdrop (`simple background`, `studio backdrop`) → `env:studio`.
- Leave `env:*` unset on universally usable blocks (e.g., backlighting, drifting petals, natural standing).

### Dimension 4: Time of Day & Weather (`time:*` + `weather:*`)
- `time:day` / `time:sunset` / `time:night` are mutually exclusive.
- `weather:clear` / `weather:rain` / `weather:snow` are mutually exclusive.
- Example: a clear rain umbrella must declare `["env:outdoor", "weather:rain"]`.

### Dimension 5: Lighting Key & Color System (`light:*` + `color:*`)
- `light:highkey` (bright pastel / sheer curtains) conflicts with `light:lowkey` (dark spotlight / chiaroscuro).
- `color:monochrome` (ink / pencil sketch) conflicts with `color:vibrant` (neon / teal-orange contrast).

### Dimension 6: Emotion & Facial State (`mood:*` + `res:eye_state` / `res:mouth_expr`)
- `mood:cheerful` / `mood:melancholic` / `mood:cool` are mutually exclusive.
- Eye-state blocks (wink, sleepy half-lidded, wide sparkling) → `unique_tags: ["res:eye_state"]`.
- Primary mouth expression blocks → `unique_tags: ["res:mouth_expr"]`.
- Stackable accents like `blush` should leave `mood:*` and `res:mouth_expr` unset.

### Dimension 7: Positive vs. Base-Negative Collisions (`neg_off` Mandatory Check)
When **Safety Base** is enabled, the default `base_negative` contains:
```text
lowres, worst quality, low quality, bad quality, bad anatomy, bad hands, extra digits, fewer digits, missing fingers, extra limbs, malformed limbs, mutated hands, fused fingers, poorly drawn hands, poorly drawn face, watermark, signature, username, text, logo, blurry, jpeg artifacts, monochrome, comic, 4koma
```
- **Rule**: Whenever a block's `pos` intentionally requests an artistic trait present in `base_negative`, you **must** list those tokens in `neg_off`:
  - Monochrome / ink / pencil styles → `"neg_off": ["monochrome"]`
  - Comic / manga / 4koma styles → `"neg_off": ["comic", "4koma", "monochrome"]`
  - Soft-focus / heavy bokeh / dreamy bloom → `"neg_off": ["blurry"]`
  - Poster / magazine cover typography → `"neg_off": ["text", "logo"]`

---

## 2. Six-Step SOP: Converting Any Raw Word Pack into a Block Pack

1. **Clean & Atomize**:
   - Strip boilerplate quality/subject tags (`masterpiece`, `best quality`, `absurdres`, `1girl`, `solo`) — injected automatically by Safety Base and Body Profiles.
   - Split multi-concept prompts into atomic blocks of **3–10 focused English tags** each.
2. **Protect Character Identity**:
   - Never put hair color, hairstyle, or eye color inside `outfit` blocks (the engine automatically replaces character `outfit` while keeping `trig` + `look`).
   - Tag explicit hats/headbands with `unique_tags: ["res:headwear"]`.
3. **Assign to the 8 Standard Slots**:
   - Only use: `framing`, `pose`, `outfit`, `scene`, `lighting`, `expression`, `style`, `props`.
4. **Prefer Semantic Tags Over Hardcoded IDs**:
   - Express ~90% of conflicts via `excl_tags` and `unique_tags` so your pack interoperates automatically with built-in `core_sfw` and any other user packs.
   - Use explicit `conflicts: [...]` only for pair-specific exceptions not covered by axes.
5. **Extract LoRA Syntax (NEVER Leave A1111 `<lora:...>` in `pos`!)**:
   - > **⚠️ Hard Anti-Pollution Rule**: **NEVER leave A1111/WebUI-style `<lora:xxx:0.8>` syntax inside `pos`!** ComfyUI's `CLIPTextEncode` does not parse `<lora:...>` — leaving it in `pos` fails to load the LoRA and pollutes CLIP tokens.
   - Whenever a raw prompt contains `<lora:my_style:0.75>` or specifies a `.safetensors` LoRA dependency, strip it completely from `pos` and place it into `"lora": "my_style.safetensors"` and `"lora_str": 0.75` (`0.0 ~ 2.0` for standard LoRAs, `-2.0 ~ 2.0` for bipolar LoRAs with `slider` in the filename (case-insensitive); omit or leave `""` if no LoRA is needed).
6. **Fill `neg_off` & Keep `neg` Minimal**:
   - Check Dimension 7 (plus any extra tags in the user's `[Optional: Custom Extra base_negative Reference]` section) for `neg_off`. Leave `neg` empty (`""`) unless suppressing a direct opposite (e.g., `neg: "from below"` on a high-angle shot). Never copy the full `base_negative` into blocks.
7. **Prefix IDs & Self-Audit**:
   - Choose a unique `pack_id` (not `core_sfw`) and prefix every block `id` with `<pack>_<slot>_`.
   - Verify: valid JSON, `schema_version == 1`, valid slot keys, unique IDs, no self-conflicts, valid `axis:value` format in `excl_tags`, **zero `<lora:...>` strings left in `pos`**, and `lora_str` within the applicable range. Bipolar LoRAs with `slider` in the filename (case-insensitive) allow `-2.0 ~ 2.0`. Standard LoRAs allow `0.0 ~ 2.0`. Both ranges include their endpoints.

---

## 3. Copy-Paste Prompt Template for Any AI

Send this prompt + your raw tag sheet (and optional extra `base_negative` list) to ChatGPT / Claude / Gemini / DeepSeek:

```markdown
You are a Prompt Block Pack architect for ComfyUI Batch Studio (Schema v1 / v1.2.0+).
Convert the [RAW WORD LIST] below into a strictly valid, conflict-safe JSON block pack ready for one-click import.

### Hard Requirements
1. Output a single valid JSON code block (no extra prose) matching:
   {"schema_version": 1, "pack_id": "<lowercase_snake_id, not core_sfw>", "name": "<Pack Name>", "description": "<Short summary>", "author": "AI-Converted", "version": "1.0.0", "sfw": true, "blocks": [...]}
2. Every block must contain: id, slot, label, desc, pos, neg, neg_off, excl_tags, unique_tags, conflicts. If a block depends on a LoRA, also include optional fields lora (filename e.g. "xxx.safetensors") and lora_str (default weight 0.6). Bipolar LoRAs with slider in the filename (case-insensitive) allow -2.0 ~ 2.0. Standard LoRAs allow 0.0 ~ 2.0. Both ranges include their endpoints.
   - id: unique, prefixed with pack_id (e.g., mypack_scene_xxx), matching ^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$.
   - slot: one of framing / pose / outfit / scene / lighting / expression / style / props.
   - Strip boilerplate (masterpiece, best quality, 1girl, solo) from pos; never put hair/eye colors in outfit blocks.
   - [NO A1111 LoRA SYNTAX]: NEVER leave <lora:xxx:0.8> inside pos (ComfyUI ignores it and it pollutes prompts)! Always strip it from pos and split it into lora and lora_str.
   - Keep neg empty "" unless suppressing a direct opposite; never duplicate base_negative.
3. Annotate conflicts strictly using the 7-Dimension Rulebook:
   - excl_tags (same axis, different value conflicts):
     * Prefer the 8 built-in standard axes:
       - env:indoor | env:outdoor | env:studio
       - time:day | time:sunset | time:night
       - weather:clear | weather:rain | weather:snow
       - light:highkey | light:lowkey
       - posture:stand | posture:sit | posture:lie | posture:dynamic
       - scope:closeup | scope:fullbody (omit on upper body / cowboy shot)
       - mood:cheerful | mood:melancholic | mood:cool
       - color:monochrome | color:vibrant
     * You MAY invent custom extension axes as needed (strictly lowercase axis:value format, e.g. era:modern vs era:medieval, season:summer vs season:winter) — the engine enforces them automatically!
   - unique_tags (same tag conflicts; res:both_hands also conflicts with res:one_hand_busy):
     * res:both_hands | res:one_hand_busy | res:eye_state | res:mouth_expr | res:camera_angle | res:headwear
   - neg_off: list any base_negative token intentionally used in pos (monochrome, comic, 4koma, blurry, text, logo, or any token matching [CUSTOM EXTRA base_negative] below).
   - conflicts: explicit peer block IDs only for pair-specific exceptions (never self ID).

### [OPTIONAL: CUSTOM EXTRA base_negative REFERENCE]
(Paste any extra global negative tags used in your local environment so the AI can accurately populate neg_off; leave blank if using default Safety Base only)

### [RAW WORD LIST]
(Paste your TXT / CSV / prompt list here)
```
