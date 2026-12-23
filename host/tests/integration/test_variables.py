import shutil
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from rc3ds import cli, session
from rc3ds.probe import Probe
from rc3ds.reload import Reloader
from rc3ds.variables import Variables

GAME = 0x000400000F3D5B00
BUILDS = Path(__file__).parents[1] / "data" / "variables"
FIRST = BUILDS / "game.elf"
LATER = BUILDS / "later.elf"


@pytest.fixture
def simulator_state(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The simulated console's files, with the game in its memory."""
    state = tmp_path_factory.mktemp("simulator")
    shutil.copy(FIRST, state / "game.elf")
    return state


@pytest.fixture
async def probe(probe_port: int) -> AsyncIterator[Probe]:
    async with await session.connect("127.0.0.1", probe_port, "rc3ds tests") as connection:
        yield Probe(connection)


async def test_finds_variables_where_a_reload_left_them(probe: Probe) -> None:
    before = await Variables.of(probe, GAME, known=FIRST)
    await before.set("update::count", "77")

    await (await Reloader.attach(probe, GAME)).load(LATER)

    after = await Variables.of(probe, GAME)
    assert await after.show("update::count") == "77"
    assert await after.show("gravity") == "0.5"
    await after.set("gravity", "0.25")
    assert await after.show("gravity") == "0.25"
    assert await after.show("world::players[1].name") == '"Bo"'


def test_peek_and_poke(probe_port: int, capsys: pytest.CaptureFixture[str]) -> None:
    def run(*arguments: str) -> tuple[int, str, str]:
        code = cli.main(["--host", f"127.0.0.1:{probe_port}", *arguments])
        return code, *capsys.readouterr()

    assert run("peek", "update::count", "title", "--elf", str(FIRST))[1].splitlines()[0] == (
        "update::count = 10"
    )
    assert run("poke", "update::count", "12") == (0, "update::count = 12, was 10\n", "")
    listed = run("peek")[1].splitlines()
    assert "update::count = 12" in listed
    assert all(len(line) <= 163 for line in listed)
    code, _, error = run("peek", "nobody")
    assert (code, error) == (1, "rc3ds: the game has no variable nobody\n")
