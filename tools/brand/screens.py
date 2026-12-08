"""Draws the agent's top screen artwork and fonts as C data: device/agent/src/home_assets.c.

    uv run --with pillow python tools/brand/screens.py [--preview DIR]

The background carries everything that never changes: the logo, the name and the panel the
state is written in. The fonts carry the printable ASCII characters as four-bit coverage,
which the agent blends between two colours as it writes. --preview also saves the
background as a PNG.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from generate import (
    BLOOD,
    CARD,
    CREAM,
    DIM,
    EDGE,
    FONTS,
    GOLD,
    INK,
    ROOT,
    SUPERSAMPLE,
    canvas,
    finish,
    logo,
    mono,
    placed,
    slab,
)

OUTPUT = ROOT / "device/agent/src/home_assets.c"

WIDTH, HEIGHT = 400, 240
PANEL = (16, 120, 368, 92)
PANEL_RADIUS = 8
FOOTER = (16, 218, 368, 18)
CODE_CHARACTERS = "0123456789 "


def inter(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    weight = "Bold" if bold else "Medium"
    return ImageFont.truetype(str(FONTS / f"Inter-{weight}-ascii.woff2"), size)


def interior(rect: tuple[int, int, int, int], inset_x: int, inset_y: int) -> tuple[int, ...]:
    x, y, width, height = rect
    return (x + inset_x, y + inset_y, width - 2 * inset_x, height - 2 * inset_y)


def background() -> Image.Image:
    image, draw = canvas(WIDTH, HEIGHT)
    s = SUPERSAMPLE
    unit = 2.75
    logo(draw, placed(20, 14, unit), unit * s)

    title, subtitle = "RC3DS", "AGENT"
    x, room = 122, WIDTH - 122 - 20
    size = 60
    while slab(size * s).getlength(title) > room * s:
        size -= 1
    face = slab(size * s)
    top = 22 - face.getbbox(title)[1] / s
    draw.text(((x + 3) * s, (top + 3) * s), title, font=face, fill=BLOOD)
    draw.text((x * s, top * s), title, font=face, fill=GOLD)
    title_bottom = top + face.getbbox(title)[3] / s
    draw.rectangle((x * s, (title_bottom + 10) * s, (x + 44) * s, (title_bottom + 13) * s), BLOOD)
    draw.text((x * s, (title_bottom + 20) * s), subtitle, font=mono(14 * s, bold=True), fill=CREAM)

    px, py, pw, ph = PANEL
    draw.rounded_rectangle(
        (px * s, py * s, (px + pw) * s - 1, (py + ph) * s - 1),
        PANEL_RADIUS * s,
        fill=CARD,
        outline=EDGE,
        width=2 * s,
    )
    return finish(image, WIDTH, HEIGHT).convert("RGB")


def flat_check(image: Image.Image, rect: tuple[int, ...], colour: tuple[int, int, int]) -> None:
    x, y, width, height = rect
    region = image.crop((x, y, x + width, y + height))
    extrema = region.getextrema()
    if any(low != high or low != wanted for (low, high), wanted in zip(extrema, colour)):
        raise SystemExit(f"{rect} is not flat {colour}: {extrema}")


def colours_of(image: Image.Image) -> list[tuple[int, int, int]]:
    pixels = image.load()
    return [pixels[x, y] for y in range(image.height) for x in range(image.width)]


def palette_runs(image: Image.Image) -> tuple[list[tuple[int, int, int]], list[tuple[int, int]]]:
    """The image's colours and its runs, in the display's order."""
    pixels = image.load()
    palette: dict[tuple[int, int, int], int] = {INK: 0, CARD: 1}
    for colour in colours_of(image):
        palette.setdefault(colour, len(palette))
    if len(palette) > 256:
        quantized = image.quantize(254, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
        flat = quantized.convert("RGB")
        flat_pixels = flat.load()
        for y in range(HEIGHT):
            for x in range(WIDTH):
                if pixels[x, y] not in (INK, CARD):
                    pixels[x, y] = flat_pixels[x, y]
        palette = {INK: 0, CARD: 1}
        for colour in colours_of(image):
            palette.setdefault(colour, len(palette))
    runs: list[tuple[int, int]] = []
    for x in range(WIDTH):
        for y in range(HEIGHT - 1, -1, -1):
            index = palette[pixels[x, y]]
            if runs and runs[-1][1] == index and runs[-1][0] < 256:
                runs[-1] = (runs[-1][0] + 1, index)
            else:
                runs.append((1, index))
    return list(palette), runs


def glyphs(font: ImageFont.FreeTypeFont, characters: str) -> tuple[int, list[tuple], bytes]:
    """The line height, each glyph's metrics and their packed coverage."""
    ascent, descent = font.getmetrics()
    table: list[tuple] = []
    coverage = bytearray()
    for code in range(ord(" "), ord("~") + 1):
        character = chr(code)
        if character not in characters:
            table.append((0, 0, 0, 0, 0, 0))
            continue
        advance = round(font.getlength(character))
        left, top, right, bottom = font.getbbox(character)
        width, height = max(right - left, 0), max(bottom - top, 0)
        if width == 0 or height == 0:
            table.append((len(coverage), 0, 0, 0, 0, advance))
            continue
        mask = Image.new("L", (width, height), 0)
        ImageDraw.Draw(mask).text((-left, -top), character, font=font, fill=255)
        table.append((len(coverage), width, height, left, top, advance))
        for y in range(height):
            row = [(mask.getpixel((x, y)) * 15 + 127) // 255 for x in range(width)]
            row += [0] * (len(row) % 2)
            coverage.extend(row[i] << 4 | row[i + 1] for i in range(0, len(row), 2))
    return ascent + descent, table, bytes(coverage)


def c_bytes(data: bytes) -> str:
    lines = []
    for start in range(0, len(data), 16):
        lines.append("    " + ", ".join(f"0x{b:02x}" for b in data[start : start + 16]) + ",")
    return "\n".join(lines)


def c_font(name: str, font: ImageFont.FreeTypeFont, characters: str) -> str:
    line_height, table, coverage = glyphs(font, characters)
    rows = "\n".join(
        f"    {{{offset}, {width}, {height}, {left}, {top}, {advance}}},"
        for offset, width, height, left, top, advance in table
    )
    lower = name.lower()
    return (
        f"static const rc3ds_glyph {lower}_glyphs[] = {{\n{rows}\n}};\n\n"
        f"static const uint8_t {lower}_coverage[] = {{\n{c_bytes(coverage) or '    0,'}\n}};\n\n"
        f"const rc3ds_font RC3DS_FONT_{name} = {{{line_height}, {lower}_glyphs, "
        f"{lower}_coverage}};\n"
    )


def c_rect(rect: tuple[int, ...]) -> str:
    return "{" + ", ".join(str(value) for value in rect) + "}"


def source(image: Image.Image) -> str:
    panel = interior(PANEL, PANEL_RADIUS, 4)
    flat_check(image, panel, CARD)
    flat_check(image, FOOTER, INK)
    palette, runs = palette_runs(image)
    colours = {
        "INK": INK,
        "CARD": CARD,
        "EDGE": EDGE,
        "GOLD": GOLD,
        "BLOOD": BLOOD,
        "CREAM": CREAM,
        "DIM": DIM,
    }
    palette_rows = "\n".join(f"    {{{r}, {g}, {b}}}," for r, g, b in palette)
    run_bytes = bytes(value for length, index in runs for value in (length - 1, index))
    parts = [
        (
            "/* Generated by tools/brand/screens.py; run it again rather than editing this file.\n"
            "   The glyphs are drawn from Inter and JetBrains Mono, under the SIL Open Font\n"
            "   License 1.1: see tools/brand/fonts. */\n"
        ),
        '#include "rc3ds/home_assets.h"\n',
        "// clang-format off\n",
        *(
            f"const rc3ds_colour RC3DS_BRAND_{name} = {{{r}, {g}, {b}}};"
            for name, (r, g, b) in colours.items()
        ),
        "",
        f"const rc3ds_rect RC3DS_HOME_PANEL = {c_rect(panel)};",
        f"const rc3ds_rect RC3DS_HOME_FOOTER = {c_rect(FOOTER)};\n",
        f"static const rc3ds_colour background_palette[] = {{\n{palette_rows}\n}};\n",
        f"static const uint8_t background_runs[] = {{\n{c_bytes(run_bytes)}\n}};\n",
        (
            f"const rc3ds_rle_image RC3DS_HOME_BACKGROUND = {{{WIDTH}, {HEIGHT}, "
            f"background_palette, background_runs, {len(runs)}}};\n"
        ),
        c_font("TEXT", inter(17), "".join(map(chr, range(32, 127)))),
        c_font("DETAIL", mono(12), "".join(map(chr, range(32, 127)))),
        c_font("CODE", mono(34, bold=True), CODE_CHARACTERS),
        "// clang-format on",
    ]
    return "\n".join(parts) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--preview", type=Path, help="also save the background here as a PNG")
    arguments = parser.parse_args()
    image = background()
    OUTPUT.write_text(source(image))
    print(f"wrote {OUTPUT.relative_to(ROOT)} ({OUTPUT.stat().st_size} bytes)")
    if arguments.preview is not None:
        arguments.preview.mkdir(parents=True, exist_ok=True)
        image.save(arguments.preview / "home-background.png")


if __name__ == "__main__":
    main()
