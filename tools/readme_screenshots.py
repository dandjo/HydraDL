"""Generate screenshots for the README: downloads view in Breeze Light and Dark.

Usage (in the project folder):  python3 tools/readme_screenshots.py
Result: docs/screenshot-light.png and docs/screenshot-dark.png (double pixel density, rounded corners, shadow).
Uses tests/ui_screenshot.py with sample data in a temporary profile: no network traffic, the real
profile stays untouched. Needs Pillow (apt: python3-pil).
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
SCALE = 2  # pixel density: sharp on HiDPI screens
SIZE = "1400x540"  # logical window size
RADIUS = 8 * SCALE  # corner radius of the window
MARGIN = 24 * SCALE  # room for the shadow
BORDER = {"light": (0, 0, 0, 46), "dark": (255, 255, 255, 30)}  # border so the window stands out


def shoot(mode: str, target: Path) -> Path:
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", QML_DISABLE_DISK_CACHE="1", LC_ALL="en_US.UTF-8",
               QT_SCALE_FACTOR=str(SCALE), HYDRADL_SHOT_SIZE=SIZE)
    subprocess.run([sys.executable, str(ROOT / "tests" / "ui_screenshot.py"), str(target), "en", f"breeze-{mode}"],
                   env=env, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120)
    return target / "downloads.png"


def frame(shot: Image.Image, variant: str) -> Image.Image:
    """Window with rounded corners, a fine border and a soft shadow on a transparent background."""
    w, h = shot.size
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, w - 1, h - 1), RADIUS, fill=255)
    canvas = Image.new("RGBA", (w + 2 * MARGIN, h + 2 * MARGIN), (0, 0, 0, 0))
    shadow = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    box = (MARGIN, MARGIN + 3 * SCALE, MARGIN + w - 1, MARGIN + h - 1 + 3 * SCALE)
    ImageDraw.Draw(shadow).rounded_rectangle(box, RADIUS, fill=(0, 0, 0, 90))
    canvas.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(8 * SCALE)))
    window = shot.convert("RGBA")
    window.putalpha(mask)
    canvas.alpha_composite(window, (MARGIN, MARGIN))
    # separate layer: ImageDraw replaces pixels instead of blending semi-transparent colors
    border = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    ImageDraw.Draw(border).rounded_rectangle((MARGIN, MARGIN, MARGIN + w - 1, MARGIN + h - 1), RADIUS,
                                             outline=BORDER[variant], width=max(1, SCALE // 2))
    canvas.alpha_composite(border)
    return canvas


def main() -> None:
    DOCS.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="hydradl-readme-") as tmp:
        for variant in ("light", "dark"):
            shot = Image.open(shoot(variant, Path(tmp) / variant))
            target = DOCS / f"screenshot-{variant}.png"
            frame(shot, variant).save(target, optimize=True)
            print(f"{target.relative_to(ROOT)}: {target.stat().st_size // 1024} KiB")


if __name__ == "__main__":
    main()
