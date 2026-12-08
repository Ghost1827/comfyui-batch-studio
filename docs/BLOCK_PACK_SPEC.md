# Prompt Block Pack JSON Specification (Schema v1)

> English | [简体中文](./BLOCK_PACK_SPEC_zh-CN.md)
>
> Want any LLM (ChatGPT / Claude / Gemini / DeepSeek) to automatically convert a raw prompt list into a conflict-safe block pack? Pair this spec with the **[AI Conflict Judgment & Block Pack Authoring Guide](./AI_BLOCK_PACK_GUIDE.md)**.

---

## 1. Storage & Loading

- Block packs are UTF-8 `.json` files stored inside `<DATA_ROOT>/presets/block_packs/` (`%APPDATA%\ComfyUI Batch Studio\presets\block_packs\` for installed builds, or `_userdata/presets/block_packs/` when running from source).
- **Three ways to install a pack**:
  1. Upload a `.json` file via **Web Console → Prompt Blocks → 📦 Pack Manager**;
  2. Paste AI-generated JSON directly into **📦 Pack Manager**, click **Validate** or **Validate & Import**;
  3. Drop `<pack_id>.json` directly into `block_packs/` (auto hot-reloaded on file change).
- The built-in core pack is `core_sfw` (cannot be deleted, can be toggled off). Single blocks added via **+ Custom Block** are stored in `_custom.json`.

---

## 2. Top-Level JSON Schema

```json
{
  "schema_version": 1,
  "pack_id": "my_anime_pack",
  "name": "My Anime Atmosphere Pack",
  "description": "Additional sunset station, rainy season, and film photography blocks.",
  "author": "YourName",
  "version": "1.0.0",
  "sfw": true,
  "blocks": [
    {
      "id": "my_scene_train_station",
      "slot": "scene",
      "label": "Sunset Train Station",
      "desc": "Quiet rural train platform bathed in sunset light",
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

### Top-Level Fields

| Field | Required | Type | Rules |
| :--- | :---: | :--- | :--- |
| `schema_version` | Yes | `int` | Must be `1` |
| `pack_id` | Yes | `string` | Starts with letter/digit, `a-zA-Z0-9_-` only, max 48 chars; cannot be reserved `core_sfw` |
| `name` | Yes | `string` | Human-readable display name (non-empty) |
| `description` | No | `string` | Short pack summary |
| `author` | No | `string` | Author or source attribution |
| `version` | No | `string` | SemVer string (e.g., `"1.0.0"`) |
| `sfw` | No | `bool` | Defaults to `true` |
| `blocks` | Yes | `array` | Non-empty array of block objects |

---

## 3. Block Object (`blocks[]`) Fields

| Field | Required | Type | Description |
| :--- | :---: | :--- | :--- |
| `id` | Yes | `string` | Globally unique ID (`^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$`). Prefix with `<pack>_<slot>_` to avoid collisions |
| `slot` | Yes | `string` | Must match one of the 8 standard slot keys below |
| `label` | Yes | `string` | Short button label shown in UI |
| `desc` | No | `string` | Tooltip description shown on hover |
| `pos` | Yes | `string` | Comma-separated positive tags |
| `neg` | No | `string` | Optional extra negative tags injected when this block is active |
| `neg_off` | No | `string[]` | **Negative Override List**: tokens automatically stripped from `base_negative` when Safety Base is enabled (e.g., `["monochrome"]` for ink sketches, `["blurry"]` for dreamy bokeh) |
| `excl_tags` | No | `string[]` | **Semantic Exclusion Axes** (`axis:value`): any two blocks sharing an axis with **different values** conflict automatically — even across separate packs (custom `axis:value` axes are also supported) |
| `unique_tags` | No | `string[]` | **Exclusive Resource Tags** (e.g., `res:both_hands`): any two blocks sharing the **same** unique tag conflict automatically |
| `conflicts` | No | `string[]` | **Explicit Block ID Conflicts**: automatically symmetric (`A` listing `B` also blocks `B` against `A`). Must not include self ID |
| `lora` | No | `string` | **Optional bound LoRA filename** (e.g., `"watercolor_style_il.safetensors"`, default `""`; 100% backward-compatible if omitted). **NEVER** leave A1111 `<lora:xxx:0.8>` syntax inside `pos` |
| `lora_str` | No | `number` | **Bound LoRA weight** (`0.0 ~ 2.0` for standard LoRAs; `-2.0 ~ 2.0` when `lora` filename contains `slider`; defaults to `0.6` when `lora` is non-empty) |

### Automatic LoRA Mounting, Bipolar Sliders & Anti-Overfit Guardrails (v1.2.0 / v1.3.0+)

- **Character Slot 1 Guarantee + 3-Slot Hard Cap**: Character LoRA always reserves Slot 1; selected LoRA blocks mount into remaining slots up to a hard limit of **3 total LoRAs** (UI blocks overflow clicks, and both per-slot `🎲 Random` and one-click `🎰 Blindbox` rolling automatically skip LoRA blocks that would exceed 3 slots).
- **Total Weight `<= 2.2` Attenuation (`abs()` Sum + Character Priority)**: When the sum of `abs(str)` across mounted LoRAs exceeds `2.2`, the engine preserves the character LoRA weight first and scales block LoRAs proportionally to prevent over-baking while preserving the sign of bipolar sliders.
- **Live Weight & Bipolar Slider Controls (v1.3.0+)**: Selecting any LoRA-bound block opens live tuning sliders right inside the preview panel (`0.0 ~ 1.5` standard, `-2.0 ~ +2.0` auto-detected for filenames containing `slider`, with per-block `↺` reset).
- **Missing-File & Syntax Validation**: Live preview and `/api/blocks/validate` verify whether each `lora` exists in ComfyUI and flag any A1111 `<lora:...>` syntax accidentally left inside `pos`.

---

## 4. Standard 8 Slots (`slot`)

| `slot` Key | Purpose | Mode | Cap | Special Behavior |
| :--- | :--- | :--- | :---: | :--- |
| `framing` | Camera & Framing | `single` | 1 | Shot framing & camera angle |
| `pose` | Main Pose & Action | `single` | 1 | Subject body posture & motion |
| `outfit` | Outfit Style | `single` | 1 | **Empty keeps character's default `outfit`; selecting or rolling an outfit block automatically replaces character `outfit` while preserving `trig` + `look`** |
| `scene` | Scene & Setting | `single` | 1 | Environment & background |
| `lighting` | Lighting & Mood | `multi` | 2 | Light direction, temperature & bloom |
| `expression` | Expression | `multi` | 2 | Eyes, smile & emotional nuance |
| `style` | Art Style & Finish | `single` | 1 | Rendering style, medium & texture |
| `props` | Props & Details | `multi` | 3 | Handheld items & foreground accents |

---

## 5. Standard Semantic Exclusion Axes (`excl_tags`)

Two blocks conflict automatically when they share the **same axis** (left of `:`) with **different values** (right of `:`):

| Axis | Standard Values | Purpose |
| :--- | :--- | :--- |
| `env` | `env:indoor` / `env:outdoor` / `env:studio` | Prevents mixing indoor interiors with outdoor landscapes or clean studio backdrops |
| `time` | `time:day` / `time:sunset` / `time:night` | Prevents noon sunlight clashing with sunset glow or night scenes |
| `weather` | `weather:clear` / `weather:rain` / `weather:snow` | Prevents sunny sky clashing with rain/umbrellas or snow |
| `light` | `light:highkey` / `light:lowkey` | Prevents bright pastel high-key clashing with dark spotlight/chiaroscuro |
| `posture` | `posture:stand` / `posture:sit` / `posture:lie` / `posture:dynamic` | Prevents contradictory body positions |
| `scope` | `scope:closeup` / `scope:fullbody` | Prevents close-up framing from pairing with full-body-only poses; **leave unset on `upper_body` / `cowboy_shot` for maximum compatibility** |
| `mood` | `mood:cheerful` / `mood:melancholic` / `mood:cool` | Prevents conflicting facial expressions |
| `color` | `color:monochrome` / `color:vibrant` | Prevents monochrome ink styles clashing with vibrant neon palettes |

> Custom axes (e.g., `era:modern` vs `era:medieval`) are also supported and enforced automatically with an informational validator notice.

---

## 6. Standard Exclusive Resource Tags (`unique_tags`)

Two blocks sharing the **same** `unique_tags` value conflict automatically. Additionally, `res:both_hands` automatically conflicts with `res:one_hand_busy` (cannot hold an extra prop when both hands are already occupied).

| Tag | Meaning |
| :--- | :--- |
| `res:both_hands` | Both hands occupied (holding mug with both hands, hands behind back, hugging knees, holding bouquet) |
| `res:one_hand_busy` | Single hand action/prop (chin rest, hair tuck, umbrella, fan, book) |
| `res:eye_state` | Mutually exclusive eye states (wink, sleepy half-lidded, wide sparkling) |
| `res:mouth_expr` | Mutually exclusive main mouth/smile expressions |
| `res:camera_angle` | Mutually exclusive camera angles (high angle, low angle, over-shoulder) |
| `res:headwear` | Mutually exclusive headwear (hat, headband, flower crown) |

---

## 7. Validation (UI, API & CLI)

- **Web Console**: Open **Prompt Blocks → 📦 Pack Manager**, paste or choose JSON, and click **Validate**.
- **HTTP API**: `POST /api/blocks/validate` with `{"pack": <pack_json>}`.
- **Python CLI**:

```powershell
python -c "import json; from studio.blocks import validate_block_pack; d=json.load(open('my_pack.json', encoding='utf-8-sig')); print(json.dumps(validate_block_pack(d), ensure_ascii=False, indent=2))"
```

The validator checks schema compliance, ID/slot validity, duplicate IDs, self-conflicts, and automatically flags **positive tags colliding with `base_negative` that are missing from `neg_off`**.
