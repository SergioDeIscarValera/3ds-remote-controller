"""Pictures that a running game presents one after another, taken while nobody talks to the
console.

What the host asks of a game takes time from its frames, which can change what a fault does. So
the host asks once and falls silent, and the game keeps the pictures until it has them all.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from rc3ds import lz4, radio
from rc3ds.connection import Connection
from rc3ds.probe import FrameStalledError, Probe
from rc3ds.protocol.messages import (
    BurstPictureRequest,
    BurstPictureResponse,
    BurstRequest,
    BurstResponse,
    Screen,
)
from rc3ds.screens import Image, pixel_size, screen_image, sheet, undo_difference
from rc3ds.screenshot import read_block
from rc3ds.turns import in_turn

ScreenName = Literal["top", "bottom"]
DEFAULT_FRAMES = 16
MOST_FRAMES = 64
DEFAULT_QUIET = 3.0
MOST_QUIET = 60.0
_SLOWEST_FRAME = 0.2
GRACE = 10.0
"""How long the pictures may take beyond the quiet and the slowest frames."""
_SCREENS: dict[ScreenName, Screen] = {"top": Screen.TOP, "bottom": Screen.BOTTOM}


@dataclass(frozen=True, slots=True)
class Shot:
    image: Image
    number: int
    """How many pictures the game presented from the first to this one."""
    seconds: float
    """How long after the first one it came."""


@dataclass(frozen=True, slots=True)
class Burst:
    shots: tuple[Shot, ...]
    asked: int
    quiet: float
    hurried: bool
    """Whether the game left too little time to copy them, so the copies took some of its own."""

    @property
    def missing(self) -> int:
        """How many pictures between the first and the last were not kept."""
        return self.shots[-1].number + 1 - len(self.shots)

    def image(self) -> Image:
        return sheet([shot.image for shot in self.shots])


@in_turn
async def take(
    probe: Probe,
    *,
    frames: int = DEFAULT_FRAMES,
    quiet: float = DEFAULT_QUIET,
    screen: ScreenName = "top",
) -> Burst:
    """The next so many frames of one screen, once nothing was sent to the console for quiet
    seconds."""
    if (await probe.frame_control()).held:
        raise FrameStalledError("the game is held, so it presents nothing: resume it first")
    order = BurstRequest(_SCREENS[screen], frames, round(quiet * 1000))
    most = quiet + frames * _SLOWEST_FRAME + GRACE
    with radio.silence(probe.connection.peer_address, most):
        try:
            taken = await probe.connection.request(order, BurstResponse, timeout=most)
        except TimeoutError:
            taken = None
    if taken is None:
        raise await _why_it_never_ended(probe, order)
    shots = [await _shot(probe.connection, taken, index) for index in range(taken.pictures)]
    return Burst(tuple(shots), frames, quiet, bool(taken.hurried))


async def _why_it_never_ended(probe: Probe, order: BurstRequest) -> Exception:
    given_up = await probe.connection.request(BurstRequest(order.screen, 0, 0), BurstResponse)
    if await probe.crash_report() is not None:
        return FrameStalledError("the game crashed: rc3ds crash tells more")
    if given_up.began:
        return FrameStalledError(
            f"the game presented {given_up.pictures} whole pictures of {order.pictures} in time"
        )
    if not given_up.presented:
        return FrameStalledError(
            f"the game presents no new pictures on the {order.screen.name.lower()} screen: it may "
            "draw over the one it shows, which a screenshot shows as well"
        )
    return TimeoutError(
        f"the console was never left alone for {order.quiet_ms / 1000:g} s: close the studio and "
        "whatever else uses it"
    )


async def _shot(connection: Connection, taken: BurstResponse, index: int) -> Shot:
    async with connection.picture:
        picture = await connection.request(BurstPictureRequest(index), BurstPictureResponse)
        rest = await read_block(connection, len(picture.data), picture.size)
    size = pixel_size(taken.format)
    differences = lz4.decompress(picture.data + rest, taken.width * taken.height * size)
    pixels = undo_difference(differences, size)
    image = screen_image(pixels, taken.format, taken.width, taken.height)
    return Shot(image, picture.number, picture.us / 1e6)


def describe(burst: Burst) -> str:
    last = burst.shots[-1]
    text = f"{len(burst.shots)} frames"
    if last.number:
        text += f" at {last.number / last.seconds:.1f} fps"
    text += (
        f", once the console was left alone for {burst.quiet:g} s, from left to right and from "
        "the top down"
    )
    if len(burst.shots) < burst.asked:
        text += f"\nthe game's heap has no room for more of the {burst.asked} asked for"
    if burst.missing:
        numbers = ", ".join(str(shot.number) for shot in burst.shots)
        text += f"\nnot in a row, {burst.missing} between them were not kept: these are {numbers}"
    if burst.hurried:
        text += (
            "\nthe game leaves too little time to copy them, so the copies took some of its own "
            "and its frames may have been late"
        )
    return text
