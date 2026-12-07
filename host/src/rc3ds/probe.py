from __future__ import annotations

from rc3ds.connection import Connection
from rc3ds.protocol.messages import (
    HelloResponse,
    LogReadRequest,
    LogReadResponse,
    ProbeStopRequest,
    ProbeStopResponse,
)


class Probe:
    """The operations a game that links the probe offers."""

    def __init__(self, connection: Connection, *, client_name: str = "rc3ds") -> None:
        self._connection = connection
        self._client_name = client_name

    async def hello(self) -> HelloResponse:
        return await self._connection.hello(self._client_name)

    async def stop(self) -> None:
        """Makes the game leave its main loop; one the agent launched then returns to it."""
        await self._connection.request(ProbeStopRequest(), ProbeStopResponse)

    async def read_log(self, cursor: int = 0) -> LogReadResponse:
        """The game's stdout and stderr from cursor on, as much as one reply holds.

        start is later than cursor when the bytes in between were overwritten, or
        when cursor belongs to an earlier run of the game.
        """
        return await self._connection.request(LogReadRequest(cursor), LogReadResponse)
