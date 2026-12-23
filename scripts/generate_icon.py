# -*- coding: utf-8 -*-
"""Tạo icon ứng dụng sắc nét (assets/app_icon.png & assets/app_icon.ico đa kích thước)."""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw


def draw_icon(size: int = 512) -> Image.Image:
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    # Rounded blue background badge
    pad = int(size * 0.06)
    rad = int(size * 0.22)
    d.rounded_rectangle([pad, pad, size - pad, size - pad], radius=rad, fill=(37, 99, 235, 255))

    # Input paper sheet (top)
    d.rounded_rectangle(
        [int(size * 0.30), int(size * 0.17), int(size * 0.70), int(size * 0.44)],
        radius=int(size * 0.03),
        fill=(255, 255, 255, 255),
    )

    # Printer body (middle)
    d.rounded_rectangle(
        [int(size * 0.17), int(size * 0.36), int(size * 0.83), int(size * 0.67)],
        radius=int(size * 0.07),
        fill=(248, 250, 252, 255),
    )

    # Paper slot recess
    d.rounded_rectangle(
        [int(size * 0.27), int(size * 0.54), int(size * 0.73), int(size * 0.62)],
        radius=int(size * 0.02),
        fill=(30, 64, 175, 255),
    )

    # Output paper sheet (bottom)
    d.rounded_rectangle(
        [int(size * 0.30), int(size * 0.57), int(size * 0.70), int(size * 0.84)],
        radius=int(size * 0.03),
        fill=(255, 255, 255, 255),
    )

    # Printed lines
    lw = max(2, int(size * 0.03))
    d.line(
        [(int(size * 0.37), int(size * 0.67)), (int(size * 0.63), int(size * 0.67))],
        fill=(37, 99, 235, 255),
        width=lw,
    )
    d.line(
        [(int(size * 0.37), int(size * 0.75)), (int(size * 0.57), int(size * 0.75))],
        fill=(37, 99, 235, 255),
        width=lw,
    )

    # Green ready LED indicator
    cx, cy, r = int(size * 0.72), int(size * 0.45), int(size * 0.045)
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(34, 197, 94, 255))

    return img


def main() -> None:
    out_dir = Path(__file__).resolve().parent.parent / "assets"
    out_dir.mkdir(parents=True, exist_ok=True)

    master = draw_icon(512)
    png_256 = master.resize((256, 256), Image.Resampling.LANCZOS)
    png_path = out_dir / "app_icon.png"
    png_256.save(png_path, format="PNG")

    ico_path = out_dir / "app_icon.ico"
    sizes = [(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
    master.save(ico_path, format="ICO", sizes=sizes)
    print(f"Generated {png_path} and {ico_path}")


if __name__ == "__main__":
    main()
