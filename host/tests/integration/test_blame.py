"""Finding out which function of the simulated game changed a variable."""

import asyncio
import shutil
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from rc3ds import blame, cli, profiler, recording, session, symbols
from rc3ds.blame import BlameError
from rc3ds.image import Image, Key
from rc3ds.probe import Probe
from rc3ds.recording import RecordingError
from rc3ds.variables import Variables
from tests.integration.test_mcp_server import call, text
from tests.machine import HEAP, RELOAD_GAMES
from tests.test_symbols import fake_addr2line

GAME = 0x000400000F3D5B00
ELF = RELOAD_GAMES / "first.elf"
COUNT = "*title"
"""A pointer of the game that the tests have point to what the simulator counts in."""


@pytest.fixture(autouse=True)
def devkitarm_is_not_needed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(symbols.ADDR2LINE_VARIABLE, str(fake_addr2line(tmp_path)))


@pytest.fixture
def simulator_state(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The simulated console's files, with the game in its memory."""
    files = tmp_path_factory.mktemp("simulator")
    shutil.copy(ELF, files / "game.elf")
    return files


@pytest.fixture
async def probe(probe_port: int) -> AsyncIterator[Probe]:
    async with await session.connect("127.0.0.1", probe_port, "rc3ds tests") as connection:
        yield Probe(connection)


async def record_the_count(probe: Probe) -> None:
    await probe.pause()
    await (await Variables.of(probe, GAME, known=ELF)).set("title", hex(HEAP))
    await recording.start(probe, GAME, known=ELF, interval=10, room=1 << 20)
    await probe.step(40)


async def test_the_line_that_changed_a_variable_is_named(probe: Probe) -> None:
    await record_the_count(probe)
    was = (await probe.pause()).frame

    found = await blame.blame(probe, GAME, COUNT)

    (write,) = found.writes
    (change,) = write.changes
    assert found.changes == (change,)
    assert int(change.became) == int(change.was) + 1
    assert [Path(place.file or "").name for place in write.lines] == ["game.c"]
    frame = Image.read(ELF).by_key[Key("frame")]
    assert write.function.function == f"function_{frame.address:x}"
    assert len(write.callers) == 2
    assert write.callers[-1] == "main loop"
    assert (await probe.pause()).frame == was == found.came_from
    assert found.frame < was


async def test_without_a_place_that_wrote_it_the_function_is_named(
    probe: Probe, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(profiler, "writing_places", lambda code, is_code: ([], False))
    await record_the_count(probe)

    (write,) = (await blame.blame(probe, GAME, COUNT)).writes

    assert not write.lines
    assert write.function.place.startswith("game.c:")


async def test_a_variable_that_stayed_the_same_is_blamed_on_nobody(probe: Probe) -> None:
    await record_the_count(probe)

    with pytest.raises(RecordingError, match="has been 0 since"):
        await blame.blame(probe, GAME, "score")


async def test_what_is_too_long_to_watch_is_refused(
    probe: Probe, monkeypatch: pytest.MonkeyPatch
) -> None:
    await record_the_count(probe)
    monkeypatch.setattr(blame, "MOST_SIZE", 2)

    with pytest.raises(BlameError, match="score takes 4 bytes, and at most 2"):
        await blame.blame(probe, GAME, "score")


async def test_a_game_that_ran_goes_on(probe: Probe) -> None:
    await record_the_count(probe)
    await probe.resume()
    await asyncio.sleep(0.2)

    await blame.blame(probe, GAME, COUNT)

    assert await probe.runs_freely()


async def test_the_command_and_the_tool_tell_the_same(
    probe_port: int, capsys: pytest.CaptureFixture[str]
) -> None:
    async with await session.connect("127.0.0.1", probe_port, "rc3ds tests") as connection:
        await record_the_count(Probe(connection))
    address = f"127.0.0.1:{probe_port}"

    code = await asyncio.to_thread(cli.main, ["--host", address, "blame", COUNT])
    shown = await call("blame_variable", {"variable": COUNT, "host": address})
    refused = await call("blame_variable", {"variable": "nothing", "host": address})

    out = capsys.readouterr().out
    assert code == 0
    assert out.startswith("frame ")
    assert out.strip() == text(shown)
    assert refused.is_error
    assert "no variable nothing" in text(refused)
