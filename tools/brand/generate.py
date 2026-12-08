"""Draws the console's artwork in the project's look: the HOME Menu icons and banners.

    uv run --with pillow python tools/brand/generate.py

The outputs are committed, so building the CIAs needs neither Pillow nor this script.
The logo is the README's: a gold clamshell with the wolf's eyes on the top screen and
a bow tie at the hinge, on a 32x32 grid.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[2]
FONTS = Path(__file__).resolve().parent / "fonts"

INK = (12, 11, 9)
CARD = (21, 20, 17)
EDGE = (43, 41, 36)
GOLD = (241, 195, 45)
BLOOD = (194, 21, 47)
CREAM = (239, 231, 214)
DIM = (164, 158, 145)

SUPERSAMPLE = 8

Point = tuple[float, float]
Pen = Callable[[float, float], Point]


def slab(size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONTS / "AlfaSlabOne-Regular.ttf"), size)


def mono(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    weight = "Bold" if bold else "Medium"
    return ImageFont.truetype(str(FONTS / f"JetBrainsMono-{weight}-ascii.woff2"), size)


def circle(draw: ImageDraw.ImageDraw, pen: Pen, x: float, y: float, r: float, fill) -> None:
    (left, top), (right, bottom) = pen(x - r, y - r), pen(x + r, y + r)
    draw.ellipse((left, top, right, bottom), fill=fill)


def logo(
    draw: ImageDraw.ImageDraw,
    pen: Pen,
    unit: float,
    *,
    shell=GOLD,
    eyes=BLOOD,
    screen=INK,
    on_screen: Callable[[ImageDraw.ImageDraw, Pen], None] | None = None,
) -> None:
    """The clamshell; pen maps the 32x32 grid to pixels, unit is one grid step in pixels."""

    def rect(x0, y0, x1, y1, fill, radius=0.0, corners=None):
        draw.rounded_rectangle(
            (*pen(x0, y0), *pen(x1, y1)), radius * unit, fill=fill, corners=corners
        )

    def polygon(points, fill):
        draw.polygon([pen(x, y) for x, y in points], fill=fill)

    rect(4.6, 1, 27.4, 13.4, shell, 2, (True, True, False, False))
    rect(4.6, 16.6, 27.4, 31, shell, 2, (False, False, True, True))
    rect(8, 3.4, 24, 11.4, screen)
    rect(10.4, 18.4, 21.6, 27, screen)
    circle(draw, pen, 9.75, 18.2, 1.35, INK)
    polygon(
        [
            (6.9, 24),
            (7.9, 24),
            (7.9, 23),
            (8.9, 23),
            (8.9, 24),
            (9.9, 24),
            (9.9, 25),
            (8.9, 25),
            (8.9, 26),
            (7.9, 26),
            (7.9, 25),
            (6.9, 25),
        ],
        INK,
    )
    for x, y in [(24.5, 19.2), (24.5, 22), (23.1, 20.6), (25.9, 20.6)]:
        circle(draw, pen, x, y, 0.7, INK)
    if on_screen is None:
        polygon([(10.6, 5.6), (14.6, 7.4), (13.8, 8.6), (10.9, 7.5)], eyes)
        polygon([(21.4, 5.6), (17.4, 7.4), (18.2, 8.6), (21.1, 7.5)], eyes)
    else:
        on_screen(draw, pen)
    polygon([(10.4, 13), (15, 14.3), (15, 15.8), (10.4, 17.1)], BLOOD)
    polygon([(21.6, 13), (17, 14.3), (17, 15.8), (21.6, 17.1)], BLOOD)
    rect(14.7, 14, 17.3, 16.1, BLOOD, 0.5)


def canvas(width: int, height: int, background=INK) -> tuple[Image.Image, ImageDraw.ImageDraw]:
    image = Image.new("RGBA", (width * SUPERSAMPLE, height * SUPERSAMPLE), background)
    return image, ImageDraw.Draw(image)


def finish(image: Image.Image, width: int, height: int) -> Image.Image:
    return image.resize((width, height), Image.Resampling.LANCZOS)


def placed(x: float, y: float, unit: float) -> Pen:
    """A pen for the logo with its grid origin at (x, y) pixels and unit pixels a step."""
    return lambda gx, gy: ((x + gx * unit) * SUPERSAMPLE, (y + gy * unit) * SUPERSAMPLE)


def icon(on_screen=None, shell=GOLD) -> Image.Image:
    """48x48: the logo alone, as large as the frame allows, on ink."""
    image, draw = canvas(48, 48)
    unit = 1.45
    logo(
        draw,
        placed(24 - 16 * unit, 24 - 16 * unit, unit),
        unit * SUPERSAMPLE,
        shell=shell,
        on_screen=on_screen,
    )
    return finish(image, 48, 48)


def play_symbol(draw: ImageDraw.ImageDraw, pen: Pen) -> None:
    """The demo's top screen: a play triangle where the agent has the wolf's eyes."""
    draw.polygon([pen(14, 4.6), pen(14, 10.2), pen(19.2, 7.4)], fill=GOLD)


def banner(title: str, subtitle: str, on_screen=None, shell=GOLD) -> Image.Image:
    """256x128: the logo, the name in the slab face with its blood shadow, a mono subtitle."""
    width, height = 256, 128
    image, draw = canvas(width, height)
    s = SUPERSAMPLE
    draw.rounded_rectangle(
        (3 * s, 3 * s, (width - 3) * s, (height - 3) * s),
        10 * s,
        outline=EDGE,
        width=2 * s,
        fill=CARD,
    )
    unit = 2.55
    logo(draw, placed(14, 64 - 16 * unit, unit), unit * s, shell=shell, on_screen=on_screen)
    x, y, room = 102 * s, 30 * s, 138 * s
    size = 40
    while slab(size * s).getlength(title) > room:
        size -= 1
    face = slab(size * s)
    draw.text((x + 3 * s, y + 3 * s), title, font=face, fill=BLOOD)
    draw.text((x, y), title, font=face, fill=GOLD)
    draw.rectangle((x, 82 * s, x + 44 * s, 85 * s), fill=BLOOD)
    draw.text((x, 92 * s), subtitle, font=mono(13 * s, bold=True), fill=CREAM)
    return finish(image, width, height)


def main() -> None:
    outputs = {
        ROOT / "device/agent/ctr/icon.png": icon(),
        ROOT / "device/agent/ctr/banner.png": banner("RC3DS", "AGENT"),
        ROOT / "examples/probe-demo/icon.png": icon(play_symbol, shell=CREAM),
        ROOT / "examples/probe-demo/banner.png": banner(
            "RC3DS", "PROBE DEMO", play_symbol, shell=CREAM
        ),
    }
    for path, image in outputs.items():
        image.save(path, optimize=True)
        print(f"wrote {path.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
