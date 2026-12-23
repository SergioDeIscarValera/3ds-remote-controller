"""Opens the studio and keeps it open."""

from __future__ import annotations

import socket
from collections.abc import Callable
from pathlib import Path

from rc3ds.studio.desk import Desk
from rc3ds.studio.web import Web

DEFAULT_PORT = 33302
THIS_HOST = "127.0.0.1"
EVERY_ADDRESS = "0.0.0.0"


async def serve(
    console: tuple[str, int],
    elf: Path | None,
    address: str,
    port: int,
    ready: Callable[[str], None],
) -> None:
    """Follows the console until cancelled. Gives ready the link that opens the page."""
    desk = Desk(*console, elf)
    async with Web(desk.watch, desk.order) as web:
        await web.open(address, port)
        ready(web.link(_own_address(console) if address == EVERY_ADDRESS else address))
        await desk.run()


def _own_address(console: tuple[str, int]) -> str:
    """The address of this host in the console's network, which others there reach too."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as towards:
        towards.connect(console)
        address: str = towards.getsockname()[0]
    return address
