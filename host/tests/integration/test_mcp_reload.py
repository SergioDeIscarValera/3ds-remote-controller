"""The tools that change a game while it runs, on the simulated console."""

import shutil
from pathlib import Path

import pytest

from tests.integration.test_mcp_server import call, text
from tests.machine import RELOAD_GAMES

VARIABLES = Path(__file__).parents[1] / "data" / "variables"


@pytest.fixture
def simulator_state(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The simulated console's files, with a build in the game's memory."""
    state = tmp_path_factory.mktemp("simulator")
    shutil.copy(VARIABLES / "game.elf", state / "game.elf")
    return state


@pytest.fixture
def game(probe_port: int) -> str:
    return f"127.0.0.1:{probe_port}"


async def test_a_build_goes_into_the_running_game(game: str) -> None:
    first = await call("reload_game", {"elf": str(VARIABLES / "game.elf"), "host": game})
    second = await call("reload_game", {"elf": str(VARIABLES / "later.elf"), "host": game})

    assert text(first).startswith("nothing changed")
    assert text(second).startswith("reloaded: changed ")


async def test_a_build_that_cannot_go_in_is_refused_with_the_reason(game: str) -> None:
    unknown = await call("reload_game", {"elf": str(RELOAD_GAMES / "first.elf"), "host": game})

    assert unknown.is_error
    assert "none of the builds this host knows" in text(unknown)


async def test_a_game_starts_over(game: str) -> None:
    result = await call("run_game", {"elf": str(VARIABLES / "game.elf"), "host": game})

    assert text(result).startswith("the game starts over: the same build")


async def test_a_game_that_runs_nowhere_needs_its_package(
    simulator_port: int, simulator_state: Path, tmp_path: Path
) -> None:
    elf = Path(shutil.copy(VARIABLES / "game.elf", tmp_path))
    agent = f"127.0.0.1:{simulator_port}"

    refused = await call("run_game", {"elf": str(elf), "host": agent})

    assert refused.is_error
    assert "there is no" in text(refused)
    elf.with_suffix(".cia").write_bytes(b"not a title")
    broken = await call("run_game", {"elf": str(elf), "host": agent})
    assert broken.is_error
    assert not (simulator_state / "installed.cia").exists()


async def test_variables_are_read_and_set_by_name(game: str) -> None:
    await call("reload_game", {"elf": str(VARIABLES / "game.elf"), "host": game})

    named = await call(
        "read_variables", {"names": ["update::count", "leader->position.x"], "host": game}
    )
    changed = await call(
        "set_variable", {"name": "leader->position.x", "value": "-3.5", "host": game}
    )
    every = await call("read_variables", {"host": game})

    assert text(named) == "update::count = 10\nleader->position.x = 1.25"
    assert text(changed) == "leader->position.x = -3.5, was 1.25"
    assert "position = {x = -3.5, y = -2}" in text(every)


@pytest.mark.parametrize(
    ("tool", "arguments", "reason"),
    [
        ("read_variables", {"names": ["nobody"]}, "the game has no variable nobody"),
        ("set_variable", {"name": "initial", "value": "4096"}, "initial cannot hold '4096'"),
    ],
)
async def test_a_variable_that_cannot_be_is_refused(
    game: str, tool: str, arguments: dict[str, object], reason: str
) -> None:
    await call("reload_game", {"elf": str(VARIABLES / "game.elf"), "host": game})

    result = await call(tool, {**arguments, "host": game})

    assert result.is_error
    assert reason in text(result)
