"""Several programs at work on the same simulated game."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Coroutine
from contextvars import Context
from pathlib import Path
from typing import Any

import pytest

from rc3ds import film, recording, session
from rc3ds.builds import Builds
from rc3ds.probe import Probe
from rc3ds.reload import Reloader, load_run
from rc3ds.sharing import Sharing
from rc3ds.turns import TurnError, turn
from tests.integration.test_reload import FIRST, GAME, SECOND, attach, memory_of, simulator_state
from tests.machine import game

__all__ = ["simulator_state"]

HOST = "127.0.0.1"
TWICE_OF_SEVEN = {game("first").digest: 14, game("second").digest: 21}


@pytest.fixture
async def programs(probe_port: int) -> AsyncIterator[tuple[Probe, Probe]]:
    """Two, of which the first shares its connection with the other."""
    async with (
        await session.connect(HOST, probe_port, "one") as one,
        Sharing(one),
        await session.connect(HOST, probe_port, "other") as other,
    ):
        yield Probe(one), Probe(other)


async def apart(work: Coroutine[Any, Any, None]) -> None:
    """Runs it as another program would, which has none of this one's turns."""
    await asyncio.create_task(work, context=Context())


async def test_reloads_at_once_leave_one_build_whole(programs: tuple[Probe, Probe]) -> None:
    async def reload_often(reloader: Reloader, builds: tuple[Path, Path]) -> None:
        for build in builds * 5:
            await reloader.load(build)

    one, other = [await attach(probe) for probe in programs]

    await asyncio.gather(reload_often(one, (SECOND, FIRST)), reload_often(other, (FIRST, SECOND)))

    left = load_run(Builds(GAME), one.run.run)
    assert left is not None
    assert (await memory_of(programs[0])).call("twice", 7) == TWICE_OF_SEVEN[left.loaded]


async def test_nobody_moves_a_game_that_another_took_back(programs: tuple[Probe, Probe]) -> None:
    one, other = programs
    await one.pause()
    await recording.start(one, GAME, known=FIRST, interval=10, room=1 << 20)
    await one.step(20)
    now = (await one.frame_control()).frame

    async with recording.excursion(one):
        there = await recording.rewind(one, frames=10)
        waits = asyncio.create_task(recording.rewind(other, frames=1), context=Context())
        await asyncio.sleep(0.05)
        assert not waits.done()
        assert (await other.frame_control()).frame == there.frame

    assert (await waits).frame == now - 1


async def test_a_film_is_of_what_is_recorded_once_its_turn_comes(
    programs: tuple[Probe, Probe], tmp_path: Path
) -> None:
    one, other = programs
    await one.pause()
    await recording.start(one, GAME, known=FIRST, interval=10, room=1 << 20)
    await one.step(5)

    async with turn(one.connection):
        filming = asyncio.create_task(
            film.film(other, tmp_path / "film.png", frames=3), context=Context()
        )
        await asyncio.sleep(0.05)
        await one.step(20)
        again = await recording.start(one, GAME, known=FIRST, interval=10, room=1 << 20)
        await one.step(4)

    assert (await filming).stretch.last == again.frame + 4


async def test_nobody_runs_a_game_that_another_holds(programs: tuple[Probe, Probe]) -> None:
    one, other = programs
    held = await one.pause()

    async with turn(one.connection):
        waits = [
            asyncio.create_task(work, context=Context()) for work in (other.step(3), other.resume())
        ]
        await asyncio.sleep(0.05)
        assert (await one.frame_control()).frame == held.frame
        await one.step(1)

    await asyncio.gather(*waits)
    assert (await one.frame_control()).frame >= held.frame + 4


async def test_a_program_that_waits_too_long_is_told_why(programs: tuple[Probe, Probe]) -> None:
    one, other = programs
    async with turn(one.connection):

        async def another_program() -> None:
            async with turn(other.connection, wait=0.02):
                pass

        with pytest.raises(TurnError, match="another rc3ds program is at work on this game"):
            await apart(another_program())
        async with turn(one.connection):
            pass

    async with turn(other.connection, wait=0.02):
        pass
