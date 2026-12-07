from __future__ import annotations

from rc3ds.connection import Connection
from rc3ds.protocol.messages import HelloResponse, ProbeStopRequest, ProbeStopResponse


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
