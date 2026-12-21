"""Render the app icon and the README wordmarks from the same tile grid the UI uses.

    uv run python scripts/make_brand.py
"""

from __future__ import annotations

import re
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"
BLUE = (47, 123, 255)
WHITE = (255, 255, 255)
OFF = (13, 22, 38)


def font() -> dict[str, list[str]]:
    source = (ROOT / "web" / "js" / "mosaic.js").read_text(encoding="utf-8")
    return {
        m.group(1): m.group(2).split(" ")
        for m in re.finditer(r'^\s*"?([A-Z0-9 \-])"?: "([.# ]+)",', source, re.M)
    }


def mark() -> list[list[str | None]]:
    """A 9x9 diamond: blue tiles, a white core, dark joints everywhere else."""
    grid = []
    for y in range(9):
        row = []
        for x in range(9):
            d = abs(x - 4) + abs(y - 4)
            row.append("w" if d <= 1 else "b" if d <= 4 else None)
        grid.append(row)
    return grid


def text_cells(text: str, glyphs: dict[str, list[str]]) -> list[tuple[int, int]]:
    cells, x0 = [], 0
    for ch in text:
        rows = glyphs[ch]
        for y, row in enumerate(rows):
            for x, c in enumerate(row):
                if c == "#":
                    cells.append((x0 + x, y))
        x0 += 6
    return cells


def icon() -> None:
    size, pad = 512, 40
    pitch = (size - 2 * pad) / 9
    gap = max(2, round(pitch * 0.12))
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle((0, 0, size - 1, size - 1), radius=64, fill=(0, 0, 0, 255))
    colors = {"b": BLUE, "w": WHITE, None: OFF}
    for y, row in enumerate(mark()):
        for x, kind in enumerate(row):
            left, top = pad + x * pitch, pad + y * pitch
            draw.rectangle((left, top, left + pitch - gap, top + pitch - gap), fill=colors[kind])
    img.save(ASSETS / "icon.png")
    img.save(ASSETS / "icon.ico", sizes=[(s, s) for s in (16, 24, 32, 48, 64, 128, 256)])


def wordmark(fg: str, off: str, path: Path) -> None:
    glyphs = font()
    tile, pitch = 6, 7
    rects = []
    for y, row in enumerate(mark()):
        for x, kind in enumerate(row):
            color = {"b": "#2f7bff", "w": fg, None: off}[kind]
            rects.append((x * pitch, y * pitch, color))
    text_x, text_y = 9 * pitch + 22, pitch
    for x, y in text_cells("OKAY", glyphs):
        rects.append((text_x + x * pitch, text_y + y * pitch, fg))
    garmin_x = text_x + 5 * 6 * pitch
    for x, y in text_cells("GARMIN", glyphs):
        rects.append((garmin_x + x * pitch, text_y + y * pitch, "#2f7bff"))
    width = garmin_x + (6 * 6 - 1) * pitch
    height = 9 * pitch
    body = "\n".join(f'  <rect x="{x}" y="{y}" width="{tile}" height="{tile}" fill="{c}"/>' for x, y, c in rects)
    path.write_text(
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" role="img" aria-label="Okay-Garmin">\n'
        f"  <title>Okay-Garmin</title>\n{body}\n</svg>\n",
        encoding="utf-8",
    )


def main() -> None:
    icon()
    wordmark("#ffffff", "#0d1626", ASSETS / "wordmark-dark.svg")
    wordmark("#000000", "#e3e9f2", ASSETS / "wordmark-light.svg")
    print("icon.ico, icon.png, wordmark-dark.svg, wordmark-light.svg written")


if __name__ == "__main__":
    main()
