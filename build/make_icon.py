#!/usr/bin/env python3
"""Generate multi-resolution Windows .ico from ui/static/icon-512.png."""

from pathlib import Path
from PIL import Image


def main() -> None:
    root = Path(__file__).resolve().parent.parent
    src = root / "ui" / "static" / "icon-512.png"
    dst = root / "build" / "app.ico"
    dst.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(src) as im:
        im = im.convert("RGBA")
        sizes = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
        im.save(dst, format="ICO", sizes=sizes)
    print(f"Generated {dst} ({dst.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
