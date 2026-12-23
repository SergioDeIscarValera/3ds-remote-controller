"""Builds of the example game with changes made to its source."""

import shutil
import subprocess
from pathlib import Path

from rc3ds import discovery, session, target
from rc3ds.probe import Probe
from rc3ds.protocol.messages import Role
from tests.hardware.conftest import EXAMPLES

REPOSITORY = EXAMPLES.parents[1]
GAME = "examples/hot-reload"

Edit = tuple[str, str]


def build(directory: Path, *edits: Edit) -> Path:
    """The game with edits made to its world.c, built in a tree of its own."""
    game = directory / GAME
    shutil.copytree(REPOSITORY / GAME, game, ignore=shutil.ignore_patterns("build", "rc3ds-*"))
    (directory / "device").symlink_to(REPOSITORY / "device")
    (directory / "examples" / "probe-demo").symlink_to(EXAMPLES)
    world = game / "source" / "world.c"
    for old, new in edits:
        text = world.read_text()
        assert text.count(old) == 1
        world.write_text(text.replace(old, new))
    subprocess.run(["make", "-s", "-C", str(game), "cia"], check=True, stdout=subprocess.DEVNULL)
    return game / "rc3ds-hot-reload.elf"


async def title_of(probe: Probe) -> int:
    return (await probe.hello()).title_id


async def back_to_the_agent(console: target.Target) -> None:
    """Stops a game left running, so each test starts from the agent."""
    async with await session.connect(console.address, console.port, "rc3ds hardware") as connection:
        if (await connection.hello("rc3ds hardware")).role is Role.AGENT:
            return
        await Probe(connection).stop()
    assert await discovery.wait_for(console.address, Role.AGENT) is not None
