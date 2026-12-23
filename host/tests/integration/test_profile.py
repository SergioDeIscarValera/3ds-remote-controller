"""Profiling the simulated game, which tells of two functions in every frame."""

import asyncio
import json
import shutil
from collections.abc import AsyncIterator, Callable, Sequence
from pathlib import Path

import pytest

from rc3ds import cli, profiler, recording, session
from rc3ds.calls import TICKS_PER_SECOND, by_function
from rc3ds.connection import ConnectionLostError
from rc3ds.image import Image
from rc3ds.probe import Probe
from rc3ds.profiler import ProfileError
from rc3ds.protocol.messages import MemoryCopy
from rc3ds.reload import Reloader
from tests.integration.test_mcp_server import call, text
from tests.machine import RELOAD_GAMES

GAME = 0x000400000F3D5B00
ELF = RELOAD_GAMES / "first.elf"
OUTER, INNER = 9, 8
INNER_TICKS = 268

Run = Callable[..., tuple[int, str, str]]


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


@pytest.fixture
def run(probe_port: int, capsys: pytest.CaptureFixture[str]) -> Run:
    def command(*arguments: str) -> tuple[int, str, str]:
        code = cli.main(["--host", f"127.0.0.1:{probe_port}", *arguments])
        return code, *capsys.readouterr()

    return command


async def code_of(probe: Probe) -> bytes:
    code = Image.read(ELF).code
    return await probe.read_memory(code.address, len(code.data))


async def record(probe: Probe) -> None:
    await probe.pause()
    await recording.start(probe, GAME, known=ELF, interval=10, room=1 << 20)


async def test_the_next_frames_are_told_call_by_call(probe: Probe) -> None:
    done = await profiler.profile(probe, GAME, known=ELF, frames=3)

    assert [frame.number - done.frames[0].number for frame in done.frames] == [0, 1, 2]
    times = {each.function: each for each in by_function(done.frames)}
    assert times[INNER].calls == 2 * times[OUTER].calls == 6
    assert times[INNER].total == 6 * (INNER_TICKS - 10)
    assert done.names[OUTER].place.startswith("game.c:")


async def test_the_code_is_as_it_was_and_the_game_goes_on(probe: Probe) -> None:
    before = await code_of(probe)

    await profiler.profile(probe, GAME, known=ELF, frames=2)

    assert await code_of(probe) == before
    assert await probe.runs_freely()


async def die_with_the_jumps_in(probe: Probe, monkeypatch: pytest.MonkeyPatch) -> None:
    """Profiles the game as a program does that is killed before it takes its jumps out."""
    patch = Probe.patch_memory
    done: list[Sequence[MemoryCopy]] = []

    async def patch_once(self: Probe, copies: Sequence[MemoryCopy]) -> None:
        if done:
            raise ConnectionLostError("killed")
        done.append(copies)
        await patch(self, copies)

    with monkeypatch.context() as patched:
        patched.setattr(Probe, "patch_memory", patch_once)
        with pytest.raises(ConnectionLostError):
            await profiler.profile(probe, GAME, known=ELF, frames=2)


async def test_the_next_program_takes_out_what_a_killed_one_left(
    probe: Probe, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = await code_of(probe)
    other = RELOAD_GAMES / "second.elf"

    await die_with_the_jumps_in(probe, monkeypatch)
    assert await code_of(probe) != before
    assert await (await Reloader.attach(probe, GAME)).load(ELF) is not None
    assert await code_of(probe) == before

    await die_with_the_jumps_in(probe, monkeypatch)
    await (await Reloader.attach(probe, GAME)).load(other)
    await (await Reloader.attach(probe, GAME)).load(ELF)
    assert await code_of(probe) == before

    await die_with_the_jumps_in(probe, monkeypatch)
    await profiler.profile(probe, GAME, frames=2)
    assert await code_of(probe) == before


async def test_a_held_game_stays_held_after_the_frames_profiled(probe: Probe) -> None:
    held = await probe.pause()

    await profiler.profile(probe, GAME, known=ELF, frames=2)

    after = await probe.pause()
    assert after.frame == held.frame + 2


async def test_a_recorded_frame_is_profiled_and_the_game_is_back(probe: Probe) -> None:
    await record(probe)
    await probe.step(40)
    was = (await probe.pause()).frame

    done = await profiler.profile(probe, GAME, at=was - 25)

    assert [frame.number for frame in done.frames] == [was - 25]
    assert done.came_from == was
    assert (await probe.pause()).frame == was


async def test_the_slowest_frame_is_one_of_those_recorded(probe: Probe) -> None:
    await record(probe)
    await probe.resume()
    while (status := await probe.recording_status()).last < status.first + 30:
        await asyncio.sleep(0.05)

    slowest = await profiler.slowest_frame(probe)

    assert status.first <= slowest <= (await probe.recording_status()).last


async def test_a_game_that_ran_runs_on_after_a_profile_that_failed(
    probe: Probe, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def refuse(*_: object) -> None:
        raise ProfileError("no room")

    monkeypatch.setattr(Probe, "start_profile", refuse)
    with pytest.raises(ProfileError, match="no room"):
        await profiler.profile(probe, GAME, known=ELF)

    assert await probe.runs_freely()


async def test_what_was_not_recorded_cannot_be_profiled(probe: Probe) -> None:
    with pytest.raises(ProfileError, match="not being recorded"):
        await profiler.slowest_frame(probe)
    with pytest.raises(ProfileError, match="not being recorded"):
        await profiler.profile(probe, GAME, known=ELF, at=1)

    await record(probe)

    with pytest.raises(ProfileError, match="was timed"):
        await profiler.slowest_frame(probe)
    with pytest.raises(ProfileError, match="frame 5000 is not recorded"):
        await profiler.profile(probe, GAME, at=5000)


def test_the_command_shows_the_functions_and_saves_a_trace(run: Run, tmp_path: Path) -> None:
    trace = tmp_path / "trace.json"

    code, out, error = run("profile", "2", "--elf", str(ELF), "--out", str(trace))

    assert (code, error) == (0, "")
    assert out.startswith("frames ")
    assert "game.c:" in out
    assert f"saved {trace}" in out
    events = json.loads(trace.read_text(encoding="utf-8"))["traceEvents"]
    waits = [each for each in events if each["name"] == "waiting"]
    assert [round(each["dur"]) for each in waits] == [round(2681e6 / TICKS_PER_SECOND)] * 2
    assert run("profile", "--slowest") == (
        1,
        "",
        "rc3ds: the game is not being recorded, so no earlier frame is known\n",
    )


async def test_agents_profile_the_game(probe_port: int, tmp_path: Path) -> None:
    host = {"host": f"127.0.0.1:{probe_port}"}
    await call("reload_game", {"elf": str(ELF), **host})
    trace = tmp_path / "trace.json"

    shown = await call("profile_game", {"frames": 2, "trace": str(trace), **host})
    refused = await call("profile_game", {"at": "slowest", **host})

    assert text(shown).startswith("frames ")
    assert trace.exists()
    assert refused.is_error
    assert "not being recorded" in text(refused)
