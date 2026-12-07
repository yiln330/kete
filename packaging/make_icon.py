"""Generate a 1024x1024 Kete brand icon (mint-green rounded square + white house)."""
from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageDraw


def generate_icon(output: Path) -> None:
    size = 1024
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Rounded square background in Kete mint (#0d9373)
    margin = 64
    radius = 210
    draw.rounded_rectangle(
        [margin, margin, size - margin, size - margin],
        radius=radius,
        fill=(13, 147, 115, 255),
    )

    # Crisp white house silhouette (matching the sidebar SVG mark)
    cx = size // 2
    stroke = 64
    white = (255, 255, 255, 255)

    # Roof
    roof_pts = [(230, 480), (cx, 240), (size - 230, 480)]
    draw.line(roof_pts, fill=white, width=stroke, joint="curve")

    # Walls
    left_x, right_x = 300, size - 300
    top_y, bot_y = 450, 770
    draw.line([(left_x, top_y), (left_x, bot_y), (right_x, bot_y), (right_x, top_y)], fill=white, width=stroke, joint="curve")

    # Door
    door_w, door_h = 150, 200
    draw.line(
        [
            (cx - door_w // 2, bot_y),
            (cx - door_w // 2, bot_y - door_h),
            (cx + door_w // 2, bot_y - door_h),
            (cx + door_w // 2, bot_y),
        ],
        fill=white,
        width=stroke,
        joint="curve",
    )

    output.parent.mkdir(parents=True, exist_ok=True)
    if output.suffix.lower() == ".ico":
        img.save(
            output,
            format="ICO",
            sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
        )
    else:
        img.save(output, format="PNG")


if __name__ == "__main__":
    dest = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("packaging/icon.png")
    generate_icon(dest)
