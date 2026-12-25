"""Bursts of the simulated game, whose first pixel of the top screen counts its frames."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from mcp.types import ImageContent

from rc3ds import burst, cli, session
from rc3ds.golden import read_png
from rc3ds.input import parse_steps
from rc3ds.probe import FrameStalledError, Probe
from rc3ds.sharing import Sharing
from tests.integration.test_film import count_on
from tests.integration.test_mcp_server import call, text

HOST = "127.0.0.1"
QUIET = 0.2
ROOM_OF_THE_SIMULATOR = 40


@pytest.fixture
async def probe(probe_port: int) -> AsyncIterator[Probe]:
    async with await session.connect(HOST, probe_port, "rc3ds tests") as connection:
        yield Probe(connection)


async def test_the_frames_come_in_a_row_after_the_quiet(probe: Probe) -> None:
    before = (await probe.read_state()).frame

    taken = await burst.take(probe, frames=5, quiet=QUIET)

    frames = [count_on(shot.image) for shot in taken.shots]
    assert frames == list(range(frames[0], frames[0] + 5))
    assert frames[0] - before >= QUIET / 0.02
    assert [shot.number for shot in taken.shots] == [0, 1, 2, 3, 4]
    assert taken.missing == 0
    assert not taken.hurried


async def test_takes_the_bottom_screen_too(probe: Probe) -> None:
    taken = await burst.take(probe, frames=2, quiet=0, screen="bottom")

    assert {(shot.image.width, shot.image.height) for shot in taken.shots} == {(320, 240)}


async def test_another_burst_can_follow(probe: Probe) -> None:
    first = await burst.take(probe, frames=2, quiet=0)
    second = await burst.take(probe, frames=9, quiet=0)

    assert count_on(second.shots[0].image) > count_on(first.shots[-1].image)
    assert len(second.shots) == 9


async def test_takes_as_many_as_the_game_has_room_for(probe: Probe) -> None:
    taken = await burst.take(probe, frames=burst.MOST_FRAMES, quiet=0)

    assert (len(taken.shots), taken.missing) == (ROOM_OF_THE_SIMULATOR, 0)
    assert "no room for more of the 64 asked for" in burst.describe(taken)


async def test_a_held_game_presents_nothing(probe: Probe) -> None:
    await probe.pause()

    with pytest.raises(FrameStalledError, match="held"):
        await burst.take(probe, frames=2, quiet=0)


async def test_tells_that_the_console_was_never_quiet(
    probe: Probe, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(burst, "GRACE", 0.0)

    async def talk() -> None:
        while True:
            await probe.read_state()
            await asyncio.sleep(QUIET / 10)

    talking = asyncio.create_task(talk())
    with pytest.raises(TimeoutError, match=r"left alone for 0\.2 s"):
        await burst.take(probe, frames=1, quiet=QUIET)
    talking.cancel()

    assert len((await burst.take(probe, frames=1, quiet=0)).shots) == 1


async def test_tells_that_the_game_crashed(probe: Probe, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(burst, "GRACE", 0.0)
    await probe.play_input(parse_steps(["select"]))
    await asyncio.sleep(0.1)

    with pytest.raises(FrameStalledError, match="crashed"):
        await burst.take(probe, frames=2, quiet=0)


async def test_a_guest_of_a_shared_connection_gets_its_own_pictures(probe_port: int) -> None:
    async with (
        await session.connect(HOST, probe_port, "the one") as owner,
        Sharing(owner),
        await session.connect(HOST, probe_port, "the guest") as guest,
    ):
        assert guest.borrowed
        taken = await burst.take(Probe(guest), frames=3, quiet=0)
        await Probe(owner).screenshot()

    frames = [count_on(shot.image) for shot in taken.shots]
    assert frames == list(range(frames[0], frames[0] + 3))


def test_the_command_saves_them_side_by_side(
    probe_port: int, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "burst.png"
    arguments = ["burst", str(out), "--frames", "6", "--quiet", "0.1"]

    assert cli.main(["--host", f"{HOST}:{probe_port}", *arguments]) == 0

    sheet = read_png(out.read_bytes())
    assert (sheet.width, sheet.height) == (4 * 400, 2 * 240)
    assert "6 frames at" in capsys.readouterr().out


async def test_the_tool_shows_them(probe_port: int) -> None:
    arguments = {"host": f"{HOST}:{probe_port}", "count": 2, "quiet_seconds": 0}

    shown = await call("burst_frames", arguments)

    assert not shown.is_error
    assert "2 frames at" in text(shown)
    assert isinstance(shown.content[1], ImageContent)
