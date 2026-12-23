"""Has GDB run a list of commands on a stopped game, for those who cannot type them."""

from __future__ import annotations

import asyncio
import re
from collections.abc import Sequence
from pathlib import Path

from rc3ds import gdb_server, toolchain
from rc3ds.debugger import Debugger, Reason

GDB = "arm-none-eabi-gdb"
GDB_VARIABLE = "RC3DS_GDB"
MOST_OUTPUT = 64 * 1024
"""How many bytes of GDB's output are told, the last ones."""
COMMANDS = (
    *("advance", "backtrace", "break", "continue", "delete", "disable", "disassemble"),
    *("display", "down", "enable", "finish", "frame", "ignore", "info", "list", "monitor"),
    *("next", "nexti", "output", "print", "printf", "ptype", "reverse-continue"),
    *("reverse-finish", "reverse-next", "reverse-nexti", "reverse-step", "reverse-stepi"),
    *("step", "stepi", "tbreak", "undisplay", "until", "up", "watch", "whatis", "x"),
)
_ALIASES = (
    *("b", "bt", "c", "d", "f", "i", "l", "n", "ni", "p", "rc", "rn", "rni", "rs", "rsi"),
    *("s", "si", "u", "where"),
)
_NAME = re.compile(r"[a-z-]+")
_SETS_A_VARIABLE = re.compile(r"set\s+var(iable)?\s")
_RUNS_A_PROGRAM = "$_shell"
_SETTINGS = ("confirm off", "pagination off", "width 0", "auto-load off")


class GdbScriptError(Exception):
    """A command is not one that GDB is given."""


def check(commands: Sequence[str]) -> None:
    """Refuses commands that do more than look at the game and move it: GDB would also run
    any program of this host."""
    for command in commands:
        name = _NAME.match(command)
        known = name is not None and name.group() in (*COMMANDS, *_ALIASES)
        if "\n" in command or _RUNS_A_PROGRAM in command:
            raise GdbScriptError(f"{command!r} is not a command that looks at the game")
        if not known and not _SETS_A_VARIABLE.match(command):
            raise GdbScriptError(
                f"{command!r} is not among the commands to look at the game and to move it: "
                f"{', '.join(COMMANDS)} and set var"
            )


async def run(
    debugger: Debugger, reason: Reason, commands: Sequence[str], *, seconds: float
) -> str:
    """What GDB prints, each command before what it did. The game then runs on, also when the
    commands took longer than the seconds given."""
    check(commands)
    program = toolchain.find(GDB, GDB_VARIABLE)
    port = asyncio.get_running_loop().create_future()
    serving = asyncio.create_task(gdb_server.serve(debugger, reason, 0, port.set_result))
    await asyncio.wait([port, serving], return_when=asyncio.FIRST_COMPLETED)
    try:
        output = await _output(
            program, _arguments(await port, commands, debugger.program.path), seconds
        )
    finally:
        serving.cancel()
        await asyncio.wait([serving])
    if not serving.cancelled():
        serving.result()
    return output


def _arguments(port: int, commands: Sequence[str], elf: Path) -> list[str]:
    settings = [f"-iex=set {each}" for each in _SETTINGS]
    shown = [part for each in commands for part in (_echo(f"(gdb) {each}"), each)]
    script = [f"target remote 127.0.0.1:{port}", *shown, "detach"]
    return ["-nx", "-q", "-batch", *settings, *(f"-ex={each}" for each in script), str(elf)]


def _echo(text: str) -> str:
    escaped = text.replace("\\", "\\\\")
    return f"echo {escaped}\\n"


async def _output(program: str, arguments: Sequence[str], seconds: float) -> str:
    process = await asyncio.create_subprocess_exec(
        program,
        *arguments,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    assert process.stdout is not None
    told = bytearray()
    late = ""
    try:
        async with asyncio.timeout(seconds):
            while part := await process.stdout.read(4096):
                told += part
                del told[:-MOST_OUTPUT]
            await process.wait()
    except TimeoutError:
        late = f"\nnot done after {seconds:.0f} s: GDB was stopped here, and the game runs on"
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
    return told.decode(errors="replace").strip() + late
