"""Generate multi-resolution ClipWheel .ico and PNG brand assets."""

from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw


def render_wheel_icon(size: int = 256) -> Image.Image:
    """Render a crisp anti-aliased radial wheel icon at `size` x `size`."""
    # Draw at 4x supersampling for clean anti-aliased edges.
    ss = size * 4
    img = Image.new("RGBA", (ss, ss), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    cx = cy = ss / 2.0
    outer_r = ss * 0.45
    ring_r = ss * 0.33
    hub_r = ss * 0.13

    # Dark liquid-glass circular backing
    d.ellipse(
        (cx - outer_r, cy - outer_r, cx + outer_r, cy + outer_r),
        fill=(20, 28, 44, 245),
        outline=(110, 185, 255, 220),
        width=max(2, ss // 48),
    )

    # Aqua-blue glowing radial ring
    ring_w = max(4, ss // 12)
    d.ellipse(
        (cx - ring_r, cy - ring_r, cx + ring_r, cy + ring_r),
        outline=(78, 172, 255, 255),
        width=ring_w,
    )

    # 8 radial spokes along slice boundaries (offset by 22.5 deg from 12 o'clock)
    spoke_w = max(2, ss // 42)
    for k in range(8):
        ang = math.radians(k * 45.0 + 22.5)
        r1 = hub_r * 1.15
        r2 = ring_r + ring_w * 0.25
        x1 = cx + r1 * math.sin(ang)
        y1 = cy - r1 * math.cos(ang)
        x2 = cx + r2 * math.sin(ang)
        y2 = cy - r2 * math.cos(ang)
        d.line((x1, y1, x2, y2), fill=(232, 242, 255, 220), width=spoke_w)

    # Highlighted top slice accent arc (between -112.5 and -67.5 deg)
    d.arc(
        (cx - ring_r, cy - ring_r, cx + ring_r, cy + ring_r),
        start=-110,
        end=-70,
        fill=(165, 228, 255, 255),
        width=ring_w + max(2, ss // 64),
    )

    # Center hub dot
    d.ellipse(
        (cx - hub_r, cy - hub_r, cx + hub_r, cy + hub_r),
        fill=(92, 182, 255, 255),
        outline=(255, 255, 255, 200),
        width=max(1, ss // 96),
    )

    return img.resize((size, size), Image.Resampling.LANCZOS)


def main() -> None:
    assets_dir = Path(__file__).resolve().parent.parent / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)
    master = render_wheel_icon(256)
    master.save(assets_dir / "clipwheel.png", format="PNG")
    master.save(
        assets_dir / "clipwheel.ico",
        format="ICO",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )
    print("Generated:", assets_dir / "clipwheel.ico")


if __name__ == "__main__":
    main()
