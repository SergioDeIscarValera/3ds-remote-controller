"""rc3ds gdb with the simulated game, which runs no code of its own."""

import shutil
from pathlib import Path

import pytest

from rc3ds import cli
from tests.machine import RELOAD_GAMES


@pytest.fixture
def simulator_state(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The simulated console's files, with the game in its memory."""
    files = tmp_path_factory.mktemp("simulator")
    shutil.copy(RELOAD_GAMES / "first.elf", files / "game.elf")
    return files


def test_a_game_without_code_to_stop_at_is_refused(
    probe_port: int, capsys: pytest.CaptureFixture[str]
) -> None:
    elf = RELOAD_GAMES / "first.elf"
    arguments = ["--host", f"127.0.0.1:{probe_port}", "gdb", "--elf", str(elf)]
    assert cli.main(arguments) == 1
    assert "not where a debugger can stop it" in capsys.readouterr().err
