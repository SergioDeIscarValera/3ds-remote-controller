"""Recording the simulated game and taking it back."""

import asyncio
import shutil
from collections.abc import AsyncIterator, Callable
from pathlib import Path

import pytest

from rc3ds import cli, recording, session, state
from rc3ds.input import parse_steps
from rc3ds.probe import FrameStalledError, Probe
from rc3ds.protocol.messages import RecorderMode
from rc3ds.recording import RecordingError
from rc3ds.reload import Reloader
from tests.integration.test_mcp_server import call, text
from tests.machine import HEAP

GAME = 0x000400000F3D5B00
ELF = Path(__file__).parents[1] / "data" / "variables" / "game.elf"
FRAMES_A_COUNT = 8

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


class HeapWord:
    """A word of the simulated game's heap as a variable; the first counts its frames."""

    def __init__(self, probe: Probe, address: int = HEAP) -> None:
        self._probe = probe
        self._address = address

    async def whereabouts(self, expression: str) -> tuple[int, int]:
        return self._address, 4

    async def show(self, expression: str) -> str:
        return str(int.from_bytes(await self._probe.read_memory(self._address, 4), "little"))


async def record_from_the_first_frame(probe: Probe) -> None:
    """Every value the game watches is then the recording's."""
    await probe.pause()
    await recording.start(probe, GAME, known=ELF, interval=10, room=1 << 20)


async def values_of(probe: Probe) -> dict[str, object]:
    return dict(state.read(await probe.read_state()).values)


async def test_the_game_goes_back_and_plays_the_same_again(probe: Probe) -> None:
    await record_from_the_first_frame(probe)
    start = (await probe.frame_control()).frame
    await probe.play_input(parse_steps(["wait:20", "a", "wait:5", "a"]))
    await probe.step(40)
    end = await values_of(probe)

    held = await recording.rewind(probe, frames=15)

    assert (held.frame, held.came_from, held.last) == (start + 25, start + 40, start + 40)
    assert (await probe.frame_control()).held
    middle = await values_of(probe)
    assert (middle["a_presses"], middle["scene"]) == (1, "playing")
    await recording.rewind(probe, to=start + 5)
    assert (await values_of(probe))["scene"] == "title"
    await probe.step(35)
    assert await values_of(probe) == end
    assert (await probe.recording_status()).mode is RecorderMode.REPLAYS


async def test_the_values_watched_tell_the_frame_that_the_game_went_back_to(probe: Probe) -> None:
    await record_from_the_first_frame(probe)
    await probe.step(30)

    held = await recording.rewind(probe, frames=12)
    assert (await probe.read_state()).frame == held.frame
    await probe.step(5)
    assert (await probe.read_state()).frame == held.frame + 5


async def test_an_excursion_comes_back_to_the_very_frame_and_plays_none_again(
    probe: Probe,
) -> None:
    await record_from_the_first_frame(probe)
    await probe.step(15)

    async with recording.excursion(probe) as now:
        assert (await recording.rewind(probe, to=now - 3)).frame == now - 3

    assert (await probe.frame_control()).frame == now
    assert await probe.go_to_frame(now) == now


async def test_a_game_that_ran_runs_on_after_an_excursion_that_failed(probe: Probe) -> None:
    await record_from_the_first_frame(probe)
    await probe.resume()

    with pytest.raises(OSError, match="the disk is full"):
        async with recording.excursion(probe):
            raise OSError("the disk is full")

    assert await probe.runs_freely()


async def test_a_frame_out_of_the_recording_gives_the_nearest(probe: Probe) -> None:
    await record_from_the_first_frame(probe)
    first = (await probe.frame_control()).frame
    await probe.step(12)

    assert (await recording.rewind(probe, frames=1000)).frame == first
    assert (await recording.rewind(probe, to=first + 1000)).frame == first + 12


async def test_a_game_left_to_go_on_records_anew_from_there(probe: Probe) -> None:
    await record_from_the_first_frame(probe)
    first = (await probe.frame_control()).frame
    await probe.step(40)
    await recording.rewind(probe, to=first + 10)

    await probe.resume()
    await probe.pause()
    await probe.step()

    status = await probe.recording_status()
    assert status.mode is RecorderMode.RECORDS
    assert status.last < first + 40


async def test_the_game_goes_back_out_of_a_crash_and_into_it_again(probe: Probe) -> None:
    await record_from_the_first_frame(probe)
    await probe.play_input(parse_steps(["wait:15", "select"]))
    with pytest.raises(FrameStalledError, match="the game crashed in frame"):
        await probe.step(30)
    crashed = (await probe.frame_control()).frame

    held = await recording.rewind(probe, frames=10)
    assert held.frame == crashed - 10
    assert await probe.crash_report() is None
    again = await recording.replay(probe)

    assert again == recording.Replayed(crashed, crashed=True, strayed=None)
    assert await probe.crash_report() is not None


async def test_a_replay_ends_after_the_last_frame(probe: Probe) -> None:
    await record_from_the_first_frame(probe)
    await probe.step(20)
    last = (await probe.frame_control()).frame
    await recording.rewind(probe, frames=12)

    done = await recording.replay(probe)

    assert done == recording.Replayed(last + 1, crashed=False, strayed=None)


async def test_finds_the_last_frame_that_changed_a_variable(probe: Probe) -> None:
    await record_from_the_first_frame(probe)
    await probe.step(45)
    count = HeapWord(probe)
    after = int(await count.show("count"))

    change = await recording.find_change(probe, count, "count")

    assert (int(change.before), int(change.after)) == (after - 1, after)
    assert (await probe.frame_control()).frame == change.held.frame
    assert await count.show("count") == change.before
    await probe.step()
    assert await count.show("count") == change.after
    earlier = await recording.find_change(probe, count, "count")
    assert earlier.held.frame == change.held.frame
    await recording.rewind(probe, to=change.held.frame)
    assert (
        await recording.find_change(probe, count, "count")
    ).held.frame == change.held.frame - FRAMES_A_COUNT


async def test_tells_when_nothing_changed_a_variable(probe: Probe) -> None:
    await record_from_the_first_frame(probe)
    now = (await probe.frame_control()).frame + FRAMES_A_COUNT * 2
    await probe.step(FRAMES_A_COUNT * 2)

    with pytest.raises(RecordingError, match="constant has been 0 since frame"):
        await recording.find_change(probe, HeapWord(probe, HEAP + 0x100), "constant")
    assert (await probe.frame_control()).frame == now


async def test_what_the_host_writes_was_always_so(probe: Probe) -> None:
    await record_from_the_first_frame(probe)
    await probe.step(25)
    await probe.write_memory(HEAP + 0x100, b"kept")

    await recording.rewind(probe, frames=20)

    assert await probe.read_memory(HEAP + 0x100, 4) == b"kept"


async def test_a_loop_goes_round_until_the_host_steps_in(probe: Probe) -> None:
    await record_from_the_first_frame(probe)
    await probe.step(30)

    looping = await recording.loop(probe, 8)

    while (await probe.recording_status()).loops < 2:
        await asyncio.sleep(0.02)
    assert looping.frame <= (await probe.frame_control()).frame <= looping.came_from
    await probe.resume()
    await probe.pause()
    await probe.step()
    assert (await probe.recording_status()).mode is RecorderMode.RECORDS


async def test_a_game_that_starts_over_is_recorded_anew(probe: Probe) -> None:
    await record_from_the_first_frame(probe)
    await probe.step(30)

    await (await Reloader.attach(probe, GAME)).start_over(paused=True)
    await probe.step(5)

    status = await probe.recording_status()
    assert (status.first, status.last) == (0, 5)


async def test_nothing_goes_back_without_a_recording(probe: Probe) -> None:
    with pytest.raises(RecordingError, match="not being recorded"):
        await recording.rewind(probe, frames=1)
    with pytest.raises(RecordingError, match="not being recorded"):
        await recording.replay(probe)


def test_the_commands_tell_what_they_do(run: Run) -> None:
    assert run("record", "--status") == (0, "the game is not being recorded\n", "")
    code, out, _ = run("record", "--every", "5", "--room", "1", "--elf", str(ELF))
    assert code == 0
    assert out.startswith("recording from frame ")
    assert ", in 1.0 MiB (started in " in out
    assert run("pause")[0] == 0
    assert run("step", "20")[0] == 0

    code, out, _ = run("rewind", "10")
    assert code == 0
    assert ", 10 back, with 10 more recorded (" in out
    assert run("replay")[1].startswith("held at frame ")
    assert run("replay", "--loop", "4")[1].endswith(" again and again\n")
    status = run("record", "--status")[1]
    assert status.startswith("replaying: frames ")
    assert "of 1.0 MiB for" in status
    code, _, error = run("rewind", "--to-change", "update::count")
    assert code == 1
    assert error.startswith("rc3ds: update::count has been 10 since frame ")
    assert run("record", "--stop")[1] == "stopped recording\n"
    assert run("rewind")[2] == ("rc3ds: the game is not being recorded; start recording it first\n")


@pytest.mark.parametrize("count", ["0", "-3", "many"])
def test_a_count_is_at_least_one(count: str, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        cli.main(["record", f"--every={count}"])
    assert "is not a number of at least 1" in capsys.readouterr().err


def test_a_build_runs_recorded_from_its_first_frame(run: Run) -> None:
    code, out, error = run("run", str(ELF), "--record", "--running", str(ELF))

    assert (code, error) == (0, "")
    started, recorded = out.splitlines()
    assert started.startswith("the game starts over: the same build")
    assert recorded.startswith("recording from frame 0, in ")
    assert run("pause")[0] == 0
    assert run("rewind", "--to", "0")[1].startswith("held at frame 0, ")


async def test_agents_record_rewind_and_replay(probe_port: int) -> None:
    host = {"host": f"127.0.0.1:{probe_port}"}
    await call("reload_game", {"elf": str(ELF), **host})

    started = await call("record_game", {"every": 5, "room_mib": 1, **host})
    await call("step_frames", {"frames": 20, **host})
    back = await call("rewind_game", {"frames": 10, **host})
    unchanged = await call("rewind_game", {"to_change": "update::count", **host})
    again = await call("replay_game", dict(host))
    looping = await call("replay_game", {"loop": 5, **host})
    status = await call("record_game", {"action": "status", **host})
    stopped = await call("record_game", {"action": "stop", **host})
    refused = await call("rewind_game", dict(host))

    assert text(started).startswith("recording from frame ")
    assert text(back).startswith("held at frame ")
    assert unchanged.is_error
    assert "update::count has been 10 since frame" in text(unchanged)
    assert text(again).startswith("held at frame ")
    assert text(looping).startswith("replaying frames ")
    assert text(status).startswith("replaying: frames ")
    assert text(stopped) == "stopped recording"
    assert refused.is_error
    assert "not being recorded" in text(refused)


async def test_agents_run_a_build_recorded(probe_port: int) -> None:
    host = {"host": f"127.0.0.1:{probe_port}"}
    await call("reload_game", {"elf": str(ELF), **host})

    ran = await call("run_game", {"elf": str(ELF), "record": True, "paused": True, **host})

    assert "recording from frame 0, in " in text(ran)
    assert text(await call("rewind_game", dict(host))).startswith("held at frame 0, 0 back")
