"""ControlNet reference image preprocessor for ComfyUI Batch Studio.

Handles:
- Flattening transparent RGBA/LA/P lineart onto clean white/black backgrounds
- Preserving ultra-thin high-resolution strokes before downscaling
- Proportional fit + padding to target canvas (no aspect-ratio stretching)
- Automatic polarity inversion (white-bg black-line -> black-bg white-line) for
  xinsir controlnet-union-sdxl canny/lineart/anime_lineart/mlsd branch
"""
from __future__ import annotations

from pathlib import Path
import shutil

try:
    from PIL import Image, ImageFilter, ImageOps
except Exception:  # pragma: no cover
    Image = None  # type: ignore[assignment]
    ImageFilter = None  # type: ignore[assignment]
    ImageOps = None  # type: ignore[assignment]

try:
    import numpy as np
except Exception:  # pragma: no cover
    np = None  # type: ignore[assignment]


VALID_CN_PREP_MODES = ("auto", "lineart", "scribble", "pad", "raw")

LINEART_TYPES = {
    "canny/lineart/anime_lineart/mlsd",
    "canny",
    "lineart",
    "anime_lineart",
    "mlsd",
}
SCRIBBLE_TYPES = {
    "hed/pidi/scribble/ted",
    "hed",
    "pidi",
    "scribble",
    "ted",
}
DARK_BG_TYPES = {"openpose", "depth", "normal", "segment"}


def _flatten_alpha(im: "Image.Image", bg_rgb: tuple[int, int, int]) -> "Image.Image":
    if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
        rgba = im.convert("RGBA")
        bg = Image.new("RGBA", rgba.size, (*bg_rgb, 255))
        return Image.alpha_composite(bg, rgba).convert("RGB")
    return im.convert("RGB")


def _fit_pad(im: "Image.Image", tw: int, th: int, pad_color) -> "Image.Image":
    scale = min(tw / max(1, im.width), th / max(1, im.height))
    nw = max(1, int(round(im.width * scale)))
    nh = max(1, int(round(im.height * scale)))
    resized = im.resize((nw, nh), Image.Resampling.LANCZOS)
    canvas = Image.new(im.mode, (tw, th), pad_color)
    canvas.paste(resized, ((tw - nw) // 2, (th - nh) // 2))
    return canvas


def _is_low_saturation(rgb: "Image.Image") -> bool:
    hsv = rgb.convert("HSV")
    if np is not None:
        sat = np.asarray(hsv, dtype=np.float32)[:, :, 1]
        return float(sat.mean()) < 28.0
    s_band = list(hsv.getdata(1))
    return (sum(s_band) / max(1, len(s_band))) < 28.0


def _process_line_image(
    im: "Image.Image",
    tw: int,
    th: int,
    invert_to_black_bg: bool,
) -> tuple["Image.Image", str]:
    rgb = _flatten_alpha(im, (255, 255, 255))
    gray = rgb.convert("L")
    if np is not None:
        arr0 = np.asarray(gray, dtype=np.uint8)
        mean0 = float(arr0.mean())
        black_pct0 = float((arr0 < 128).mean() * 100.0)
    else:
        data0 = list(gray.getdata())
        mean0 = sum(data0) / max(1, len(data0))
        black_pct0 = (sum(1 for v in data0 if v < 128) / max(1, len(data0))) * 100.0
    low_sat = _is_low_saturation(rgb)

    if mean0 <= 90.0 and low_sat:
        padded = _fit_pad(gray, tw, th, 0).convert("RGB")
        if not invert_to_black_bg:
            return ImageOps.invert(padded), "dark_lineart->inverted_whitebg"
        return padded, "dark_lineart->pad_blackbg"

    if mean0 >= 160.0 and black_pct0 < 40.0 and low_sat:
        work = gray
        if max(work.width, work.height) > max(tw, th) * 1.6 and black_pct0 < 4.5:
            work = work.filter(ImageFilter.MinFilter(3))
        canvas = _fit_pad(work, tw, th, 255)
        if np is not None:
            arr = np.asarray(canvas, dtype=np.float32)
            arr = np.clip((arr - 180.0) / (250.0 - 180.0) * 255.0, 0.0, 255.0).astype(np.uint8)
            white_bg = Image.fromarray(arr, mode="L").convert("RGB")
        else:
            lut = [max(0, min(255, int(round((v - 180.0) / 70.0 * 255.0)))) for v in range(256)]
            white_bg = canvas.point(lut).convert("RGB")
        if invert_to_black_bg:
            return ImageOps.invert(white_bg), "white_lineart->crisp_blackbg"
        return white_bg, "white_lineart->crisp_whitebg"

    bg = (0, 0, 0) if invert_to_black_bg and mean0 < 128.0 else (255, 255, 255)
    return _fit_pad(rgb, tw, th, bg), "color_ref->pad_only"


def preprocess_ref(
    src: Path,
    dst: Path,
    mode: str = "auto",
    cn_type: str = "hed/pidi/scribble/ted",
    width: int = 832,
    height: int = 1216,
) -> str:
    """Preprocess a ControlNet reference image into dst and return the action tag."""
    mode = (mode or "auto").strip().lower()
    cn_low = (cn_type or "").strip().lower()

    dst.parent.mkdir(parents=True, exist_ok=True)
    if mode == "raw" or Image is None:
        shutil.copy2(src, dst)
        return "raw_copy"

    with Image.open(src) as im:
        im.load()
        if mode == "pad":
            bg = (0, 0, 0) if cn_low in DARK_BG_TYPES else (255, 255, 255)
            out = _fit_pad(_flatten_alpha(im, bg), width, height, bg)
            tag = "pad_only"
        elif mode == "lineart":
            out, tag = _process_line_image(im, width, height, invert_to_black_bg=True)
        elif mode == "scribble":
            out, tag = _process_line_image(im, width, height, invert_to_black_bg=False)
        else:
            if cn_low in LINEART_TYPES:
                out, tag = _process_line_image(im, width, height, invert_to_black_bg=True)
            elif cn_low in SCRIBBLE_TYPES:
                out, tag = _process_line_image(im, width, height, invert_to_black_bg=False)
            else:
                bg = (0, 0, 0) if cn_low in DARK_BG_TYPES else (255, 255, 255)
                out = _fit_pad(_flatten_alpha(im, bg), width, height, bg)
                tag = "auto_pad"

    out.save(dst, format="PNG")
    return tag
