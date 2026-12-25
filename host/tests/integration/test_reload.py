import asyncio
import shutil
import struct
import subprocess
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from rc3ds import cli, reload, running_code, session, symbols
from rc3ds.builds import Builds
from rc3ds.image import Image, Item, Key, Relocation
from rc3ds.input import parse_steps
from rc3ds.probe import Probe
from rc3ds.protocol.messages import Role
from rc3ds.relink import Relink
from rc3ds.reload import Reloader, ReloadError
from tests.integration.test_scenarios import consoles_come_back
from tests.machine import HEAP, ISLANDS, ISLANDS_SIZE, RELOAD_GAMES, Machine, game
from tests.test_cia import build_cia

GAME = 0x000400000F3D5B00
FIRST = RELOAD_GAMES / "first.elf"
SECOND = RELOAD_GAMES / "second.elf"
STAMPED = RELOAD_GAMES / "stamped.elf"
ARENA = HEAP + 0x8000


@pytest.fixture
def simulator_state(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The simulated console's files, with the first build of the game in its memory."""
    state = tmp_path_factory.mktemp("simulator")
    shutil.copy(FIRST, state / "game.elf")
    return state


@pytest.fixture
async def probe(probe_port: int) -> AsyncIterator[Probe]:
    async with await session.connect("127.0.0.1", probe_port, "rc3ds tests") as connection:
        yield Probe(connection)


async def attach(probe: Probe) -> Reloader:
    return await Reloader.attach(probe, GAME, known=FIRST)


async def memory_of(probe: Probe) -> Machine:
    """The simulated game's memory, with a processor to run it."""
    machine = Machine(game("first"))
    for segment in machine.image.segments:
        machine.write(
            segment.address, await probe.read_memory(segment.address, segment.memory_size)
        )
    machine.write(ARENA, await probe.read_memory(ARENA, reload.ARENA_SIZE))
    machine.write(ISLANDS, await probe.read_memory(ISLANDS, ISLANDS_SIZE))
    return machine


async def set_word(probe: Probe, name: str, value: int) -> None:
    address = game("first").by_key[Key(name)].address
    await probe.write_memory(address, struct.pack("<I", value))


def names(keys: tuple[Key, ...]) -> set[str]:
    return {str(key) for key in keys}


async def test_a_new_build_runs_in_the_games_memory(probe: Probe) -> None:
    await set_word(probe, "score", 40)

    done = await (await attach(probe)).load(SECOND)

    machine = await memory_of(probe)
    assert {"twice", "prizes"} <= names(done.edited)
    assert "extra" in names(done.added)
    assert machine.word("score") == 40
    assert machine.call("twice", 7) == 21
    assert machine.call("prize", 2) == 30


async def test_only_what_the_game_never_set_gets_a_new_initial_value(probe: Probe) -> None:
    await set_word(probe, "lives", 1)

    done = await (await attach(probe)).load(SECOND)

    machine = await memory_of(probe)
    assert names(done.set_anew) == {"speed", "title"}
    assert names(done.kept) == {"lives"}
    assert (machine.word("speed"), machine.word("lives")) == (5, 1)


async def test_a_variable_named_to_be_reset_gets_its_initial_value(probe: Probe) -> None:
    await set_word(probe, "lives", 1)

    done = await (await attach(probe)).load(SECOND, reset=["lives"])

    assert "lives" in names(done.set_anew)
    assert (await memory_of(probe)).word("lives") == 9


async def test_a_variable_the_game_lacks_cannot_be_reset(probe: Probe) -> None:
    with pytest.raises(ReloadError, match="no variable health"):
        await (await attach(probe)).load(SECOND, reset=["health"])


async def test_another_process_goes_on_where_the_last_left_it(probe: Probe) -> None:
    await (await attach(probe)).load(SECOND)

    later = await Reloader.attach(probe, GAME)
    assert not await later.load(SECOND)
    await later.load(FIRST)

    machine = await memory_of(probe)
    code = machine.image.code
    assert machine.read(code.address, len(code.data)) == code.data


async def test_the_build_that_runs_is_recognised_among_those_known(probe: Probe) -> None:
    builds = Builds(GAME)
    builds.keep(SECOND)
    builds.keep(FIRST)
    builds.keep(RELOAD_GAMES / "loop.elf")

    running = await builds.running(probe)

    assert running is not None
    assert running.digest == game("first").digest


@pytest.fixture
def digested(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """How much the console was asked to read each time, to compare it."""
    sizes = []
    digest = Probe.digest_memory

    async def noted(probe: Probe, address: int, size: int) -> int:
        sizes.append(size)
        return await digest(probe, address, size)

    monkeypatch.setattr(Probe, "digest_memory", noted)
    return sizes


async def test_a_game_is_compared_in_pieces_that_do_not_hold_it_up(
    probe: Probe, digested: list[int], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("rc3ds.builds._PIECE_SIZE", 64)
    builds = Builds(GAME)
    builds.keep(FIRST)

    assert await builds.running(probe) is not None

    fixed = [each for each in game("first").segments if not each.writable]
    assert max(digested) == 64
    assert sum(digested) == sum(len(each.data) for each in fixed)


class TestStamped:
    """A game whose builds the linker stamped."""

    @pytest.fixture
    def simulator_state(self, tmp_path: Path) -> Path:
        shutil.copy(STAMPED, tmp_path / "game.elf")
        return tmp_path

    async def test_its_constants_are_not_read(self, probe: Probe, digested: list[int]) -> None:
        builds = Builds(GAME)
        for name in ("stamped", "stamped_second", "stamped_again", "second"):
            builds.keep(RELOAD_GAMES / f"{name}.elf")

        running = await builds.running(probe)

        assert running is not None
        assert running.stamp is not None
        assert running.stamp == game("stamped").stamp
        stamp, code, other_code = (
            len(running.stamp.data),
            len(running.code.data),
            len(game("second").code.data),
        )
        assert set(digested) == {stamp, code, other_code}

    async def test_another_stamp_alone_changes_nothing(self, probe: Probe) -> None:
        reloader = await Reloader.attach(probe, GAME, known=STAMPED)

        done = await reloader.load(RELOAD_GAMES / "stamped_again.elf")

        assert not done
        assert done.size == 0

    async def test_a_change_is_the_same_as_without_stamps(self, probe: Probe) -> None:
        reloader = await Reloader.attach(probe, GAME, known=STAMPED)

        done = await reloader.load(RELOAD_GAMES / "stamped_second.elf")

        relink = Relink(game("first"), game("second"))
        assert names(done.edited) == names(relink.edited)
        assert names(done.added) == names(relink.added)


async def test_a_game_of_an_unknown_build_is_left_alone(probe: Probe) -> None:
    with pytest.raises(ReloadError, match="--running"):
        await Reloader.attach(probe, GAME, build=SECOND)


async def test_a_function_the_main_loop_is_in_is_told_to_wait(probe: Probe) -> None:
    await set_return_address_into_main(probe)

    done = await (await attach(probe)).load(RELOAD_GAMES / "loop.elf")

    assert names(done.waiting) == {"main"}


async def set_return_address_into_main(probe: Probe) -> None:
    address = return_address_in(game("first").by_key[Key("main")])
    stack = (await probe.live_info()).stack
    await probe.write_memory(stack + 8, struct.pack("<I", address))


def return_address_in(function: Item) -> int:
    """Where the first call of a function of the first build returns to."""
    return 4 + next(
        at
        for at, kind, _ in game("first").relocations_in(function.address, function.size)
        if kind is Relocation.BRANCH
    )


async def test_a_crashed_game_goes_on_with_the_new_code(probe: Probe) -> None:
    await probe.play_input(parse_steps(["select"]))
    while await probe.crash_report() is None:
        await asyncio.sleep(0.01)
    frame = (await probe.frame_control()).frame

    done = await (await attach(probe)).load(SECOND)

    assert done.crash is not None
    assert await probe.crash_report() is None
    while (await probe.frame_control()).frame <= frame:
        await asyncio.sleep(0.01)
    assert "goes on" in reload.describe(done)


async def test_code_in_the_arena_is_found_in_the_elf_it_came_from(probe: Probe) -> None:
    reloader = await attach(probe)
    await reloader.load(SECOND)
    new = Image.read(SECOND)
    twice = new.by_key[Key("twice")]

    placed = next(each for each in reloader.run.functions if each.elf_address == twice.address)

    assert reloader.run.locate(placed.address + 4) == (new.digest, twice.address + 4)
    assert reloader.run.locate(0x00100004) == (game("first").digest, 0x00100004)


async def test_a_crash_in_reloaded_code_is_found_in_its_source(probe: Probe) -> None:
    assert await running_code.of(probe, GAME) is None
    reloader = await attach(probe)
    await reloader.load(SECOND)
    second = game("second")
    twice, main = second.by_key[Key("twice")], game("first").by_key[Key("main")]
    placed = next(each for each in reloader.run.functions if each.elf_address == twice.address)

    code = await running_code.of(probe, GAME)

    assert code is not None
    places = code.places([placed.address, main.address])
    assert places[placed.address] == symbols.locate(second.path, [twice.address])[twice.address]
    assert places[placed.address][0].function == "twice"
    assert places[main.address][-1].function == "main"
    assert code.follows_call(return_address_in(main))
    assert not code.follows_call(placed.address + 4)


def test_the_command_says_what_changed(probe_port: int, capsys: pytest.CaptureFixture[str]) -> None:
    host = ["--host", f"127.0.0.1:{probe_port}"]

    assert cli.main([*host, "reload", str(SECOND), "--running", str(FIRST)]) == 0
    first = capsys.readouterr().out
    assert cli.main([*host, "reload", str(SECOND)]) == 0

    assert first.startswith("reloaded: changed ")
    assert "twice" in first
    assert capsys.readouterr().out.startswith("nothing changed")


async def test_a_game_starts_over_with_the_new_build(probe: Probe) -> None:
    await set_word(probe, "score", 40)
    reloader = await attach(probe)

    done = await reloader.start_over(SECOND)

    machine = await memory_of(probe)
    assert (await probe.live_info()).starts == 2
    assert (machine.word("score"), machine.word("lives")) == (0, 9)
    assert machine.call("twice", 7) == 21
    assert done.crash is None
    assert "changed" in reload.describe_start(done)
    assert reload.describe_start(await reloader.start_over(SECOND)).startswith(
        "the game starts over: the same build"
    )


async def test_a_reload_goes_on_from_a_game_that_started_over(probe: Probe) -> None:
    await (await attach(probe)).start_over(SECOND)
    await set_word(probe, "score", 40)

    done = await (await Reloader.attach(probe, GAME)).load(FIRST)

    machine = await memory_of(probe)
    assert names(done.set_anew) == {"speed", "title", "lives"}
    assert (machine.word("score"), machine.call("twice", 7)) == (40, 14)


async def test_starting_over_again_and_again_takes_no_more_memory(
    probe: Probe, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(reload, "ARENA_SIZE", 4096)
    reloader = await attach(probe)

    for turn in range(16):
        await reloader.start_over(SECOND if turn % 2 else RELOAD_GAMES / "wider.elf")

    assert (await probe.live_info()).reserved == 4096
    assert (await memory_of(probe)).call("twice", 7) == 21


async def test_a_crashed_game_starts_over(probe: Probe) -> None:
    await probe.play_input(parse_steps(["select"]))
    while await probe.crash_report() is None:
        await asyncio.sleep(0.01)

    done = await (await attach(probe)).start_over(SECOND)

    assert await probe.crash_report() is None
    assert "out of its crash" in reload.describe_start(done)


def test_the_run_command_starts_a_build_from_its_beginning(
    probe_port: int, capsys: pytest.CaptureFixture[str]
) -> None:
    host = ["--host", f"127.0.0.1:{probe_port}"]
    wider = str(RELOAD_GAMES / "wider.elf")

    assert cli.main([*host, "run", wider, "--running", str(FIRST)]) == 0

    assert capsys.readouterr().out.startswith("the game starts over: changed ")


def game_to_run(directory: Path, build: str = "second") -> Path:
    """An ELF with its .cia beside it, as a build leaves them."""
    shutil.copy(RELOAD_GAMES / f"{build}.elf", directory / "game.elf")
    (directory / "game.cia").write_bytes(build_cia(GAME))
    return directory / "game.elf"


def test_the_run_command_installs_what_cannot_start_over(
    probe_process: subprocess.Popen[str],
    probe_port: int,
    simulator_port: int,
    simulator_state: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    waited = consoles_come_back(monkeypatch, simulator_port, probe_port, probe_process)

    code = cli.main(["--host", f"127.0.0.1:{probe_port}", "run", str(game_to_run(tmp_path))])

    assert code == 0
    assert waited == [(Role.AGENT, None), (Role.PROBE, GAME)]
    assert (simulator_state / "installed.cia").read_bytes() == (tmp_path / "game.cia").read_bytes()
    assert "since the running game is none of the builds" in capsys.readouterr().out


def test_the_run_command_needs_a_package_when_no_game_runs(
    simulator_port: int, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["--host", f"127.0.0.1:{simulator_port}", "run", str(SECOND)]) == 1

    assert "there is no" in capsys.readouterr().err


def test_a_build_that_cannot_go_in_is_refused_with_a_way_out(
    probe_port: int, capsys: pytest.CaptureFixture[str]
) -> None:
    host = ["--host", f"127.0.0.1:{probe_port}"]
    wider = str(RELOAD_GAMES / "wider.elf")

    assert cli.main([*host, "reload", wider, "--running", str(FIRST)]) == 1

    assert "score takes 8 bytes now" in capsys.readouterr().err


async def test_watching_waits_for_whole_builds(tmp_path: Path) -> None:
    elf = tmp_path / "game.elf"
    builds = reload.builds_of(elf)
    seen = asyncio.ensure_future(anext(builds))
    elf.write_bytes(FIRST.read_bytes()[:5000])
    await asyncio.sleep(0.2)
    assert not seen.done()

    shutil.copy(FIRST, elf)

    assert await asyncio.wait_for(seen, 2) == elf
