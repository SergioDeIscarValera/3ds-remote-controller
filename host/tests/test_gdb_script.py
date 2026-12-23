"""Lists of GDB commands: which are taken, and what a GDB prints for them."""

import shutil
import sys
from pathlib import Path
from typing import cast

import pytest

from rc3ds import gdb_script, toolchain
from rc3ds.debugger import Debugger
from rc3ds.gdb_script import GdbScriptError
from rc3ds.probe import Probe
from rc3ds.toolchain import ToolchainError
from tests.recorded_game import RecordedGame
from tests.test_debugger import CRASHES_IN, IMAGE, PROGRAM, Helper

SECONDS = 30.0


def has_gdb() -> bool:
    try:
        return shutil.which(toolchain.find(gdb_script.GDB, gdb_script.GDB_VARIABLE)) is not None
    except ToolchainError:
        return False


async def run(game: RecordedGame, *commands: str, seconds: float = SECONDS) -> str:
    stopped = await Debugger.stop(cast(Probe, game), PROGRAM, Helper(game))
    return await gdb_script.run(*stopped, commands, seconds=seconds)


@pytest.fixture
def stand_in(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A program that runs in GDB's place."""
    program = tmp_path / "gdb"
    program.write_text(f"#!{sys.executable}\nimport sys\nprint(*sys.argv[1:], sep='\\n')\n")
    program.chmod(0o755)
    monkeypatch.setenv(gdb_script.GDB_VARIABLE, str(program))
    return program


@pytest.mark.parametrize(
    "command",
    [
        *("bt", "backtrace full", "info locals", "p/x lives", "x/4wx $sp", "watch player.x"),
        *("break world.c:24 if bounces == 60", "reverse-continue", "rc", "monitor back 60"),
        *("set var lives = 3", "set variable lives = 3", "print a | b", "print lives = 3"),
    ],
)
def test_takes_what_looks_at_the_game_and_moves_it(command: str) -> None:
    gdb_script.check([command])


@pytest.mark.parametrize(
    "command",
    [
        *("shell ls", "!ls", "python print(1)", "pipe bt | sh", "| bt | sh", "source file"),
        *('print $_shell("ls")', "bt\nshell ls", "set logging enabled on", "define bt", "make"),
        *("", "target remote :1", "file /etc/passwd", "dump memory file 0 1", "settings"),
    ],
)
def test_refuses_what_reaches_beyond_the_game(command: str) -> None:
    with pytest.raises(GdbScriptError):
        gdb_script.check([command])


@pytest.mark.usefixtures("stand_in")
async def test_has_gdb_show_each_command_and_let_go_of_the_game() -> None:
    game = RecordedGame(IMAGE)
    lines = (await run(game, "bt", "print 'a\\n'")).splitlines()
    script = lines[lines.index("-ex=echo (gdb) bt\\n") :]
    assert script == [
        "-ex=echo (gdb) bt\\n",
        "-ex=bt",
        "-ex=echo (gdb) print 'a\\\\n'\\n",
        "-ex=print 'a\\n'",
        "-ex=detach",
        str(PROGRAM.path),
    ]
    assert await game.runs_freely()


async def test_ends_a_gdb_that_does_not_end(stand_in: Path) -> None:
    stand_in.write_text(
        f"#!{sys.executable}\nimport time\nprint('here', flush=True)\ntime.sleep(60)\n"
    )
    game = RecordedGame(IMAGE)
    told = await run(game, "continue", seconds=0.5)
    assert told.startswith("here\nnot done after")
    assert await game.runs_freely()


async def test_says_what_is_missing_without_gdb(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (gdb_script.GDB_VARIABLE, "DEVKITARM", "PATH"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(ToolchainError, match="set RC3DS_GDB to the program"):
        await run(RecordedGame(IMAGE), "bt")


@pytest.mark.skipif(not has_gdb(), reason="needs the arm-none-eabi-gdb of devkitARM")
async def test_a_real_gdb_goes_back_from_a_crash_to_its_cause() -> None:
    told = await run(
        RecordedGame(IMAGE, lost_at=CRASHES_IN),
        *("continue", "bt", "print frames", "watch total", "reverse-continue", "print frames"),
    )
    assert "Program received signal SIGSEGV" in told
    assert "add (where=where@entry=0x0, value=value@entry=1)" in told
    assert f"= {CRASHES_IN}\n" in told
    assert "Hardware watchpoint 1: total" in told
    assert "add (where=where@entry=" in told.partition("Old value")[2]
