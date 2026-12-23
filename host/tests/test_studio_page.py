"""The parts of the studio's page that need no browser, run with Node."""

from __future__ import annotations

import json
import random
import shutil
import subprocess
from importlib import resources
from typing import Any

import lz4.block
import pytest

from rc3ds.protocol.messages import PixelFormat
from rc3ds.screens import pixel_size, screen_image

NODE = shutil.which("node")
HEIGHT = 16
TOP_WIDTH = 32
BOTTOM_WIDTH = 24
STRIPE = 8

pytestmark = pytest.mark.skipif(NODE is None, reason="needs Node")


def run(script: str, given: object) -> Any:
    """What a script prints as JSON, with the page's files at PAGE and the input in given."""
    assert NODE is not None
    page = resources.files("rc3ds.studio").joinpath("page")
    done = subprocess.run(
        [NODE, "--input-type=module", "-e", f"const given = {json.dumps(given)};\n{script}"],
        cwd=str(page),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def differences(pixels: bytes, size: int) -> bytes:
    before = bytes(size) + pixels
    return bytes((byte - earlier) & 0xFF for byte, earlier in zip(pixels, before, strict=False))


def picture(
    pixel_format: PixelFormat, top: bytes, bottom: bytes, changed: list[int]
) -> dict[str, Any]:
    """What the page is sent when these stripes of both screens changed."""
    size = pixel_size(pixel_format)
    stripe = STRIPE * HEIGHT * size
    of_top = TOP_WIDTH // STRIPE
    parts = [
        b"".join(screen[each * stripe : (each + 1) * stripe] for each in stripes)
        for screen, stripes in (
            (top, [each for each in changed if each < of_top]),
            (bottom, [each - of_top for each in changed if each >= of_top]),
        )
    ]
    block = lz4.block.compress(
        b"".join(differences(part, size) for part in parts), store_size=False
    )
    return {
        "told": {
            "height": HEIGHT,
            "top": [TOP_WIDTH, pixel_format.name],
            "bottom": [BOTTOM_WIDTH, pixel_format.name],
            "stripes": [sum(1 << each for each in changed)],
        },
        "block": block.hex(),
    }


SHOW = """
import { Screens } from "./pixels.js";
const screens = new Screens();
const changed = given.map(({ told, block }) =>
  screens.update(told, new Uint8Array(Buffer.from(block, "hex"))));
const hex = ({ rgba }) => Buffer.from(rgba.filter((_, at) => at % 4 !== 3)).toString("hex");
console.log(JSON.stringify({ changed, top: hex(screens.top), bottom: hex(screens.bottom) }));
"""


@pytest.mark.parametrize("pixel_format", list(PixelFormat))
def test_the_page_shows_the_colours_that_a_screenshot_has(pixel_format: PixelFormat) -> None:
    chance = random.Random(3)
    column = HEIGHT * pixel_size(pixel_format)
    top = chance.randbytes(TOP_WIDTH * column // 2) + bytes(TOP_WIDTH * column // 2)
    bottom = chance.randbytes(BOTTOM_WIDTH * column)

    shown = run(SHOW, [picture(pixel_format, top, bottom, list(range(7)))])

    for pixels, width, seen in (
        (top, TOP_WIDTH, shown["top"]),
        (bottom, BOTTOM_WIDTH, shown["bottom"]),
    ):
        assert bytes.fromhex(seen) == screen_image(pixels, pixel_format, width, HEIGHT).rgb


def test_the_page_changes_only_the_columns_that_come() -> None:
    kind = PixelFormat.RGB565
    column = HEIGHT * pixel_size(kind)
    was, now = bytes(TOP_WIDTH * column), b"\xff" * (TOP_WIDTH * column)
    bottom = bytes(BOTTOM_WIDTH * column)

    shown = run(SHOW, [picture(kind, was, bottom, list(range(7))), picture(kind, now, bottom, [2])])

    middle = 2 * STRIPE * column
    mixed = was[:middle] + now[middle : middle + STRIPE * column]
    mixed += was[len(mixed) :]
    assert bytes.fromhex(shown["top"]) == screen_image(mixed, kind, TOP_WIDTH, HEIGHT).rgb
    assert shown["changed"] == [{"top": True, "bottom": True}, {"top": True, "bottom": False}]


PARTS = """
import { partsOf } from "./values.js";
console.log(JSON.stringify(partsOf(...given)));
"""


def test_a_struct_opens_into_its_members() -> None:
    text = r'{at = {x = 1, y = -2}, name = "a, \"b}\"", key = 44 \',\', next = NULL}'.replace(
        r"\'", "'"
    )

    assert run(PARTS, ["player", text]) == [
        {"expression": "player.at", "label": "at", "text": "{x = 1, y = -2}"},
        {"expression": "player.name", "label": "name", "text": r'"a, \"b}\""'},
        {"expression": "player.key", "label": "key", "text": "44 ','"},
        {"expression": "player.next", "label": "next", "text": "NULL"},
    ]


def test_an_array_opens_into_its_elements() -> None:
    assert run(PARTS, ["at", "{{1, 2}, {3, 4}, ... 6 more}"]) == [
        {"expression": "at[0]", "label": "[0]", "text": "{1, 2}"},
        {"expression": "at[1]", "label": "[1]", "text": "{3, 4}"},
        {"expression": None, "label": "", "text": "... 6 more"},
    ]


def test_an_empty_one_has_no_parts() -> None:
    assert run(PARTS, ["nothing", "{}"]) == []
