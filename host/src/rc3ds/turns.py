"""One program at a time changes the code of the running game, or takes it to another frame.

Programs that share a console could otherwise hook a function that another replaces, or rewind
a game while another films it.
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import sys
from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine
from contextvars import ContextVar
from pathlib import Path
from typing import IO, Any, Concatenate, ParamSpec, Protocol, TypeVar

from rc3ds import sharing
from rc3ds.connection import Connection

WAIT_SECONDS = 15.0
_POLL_SECONDS = 0.01
_held: ContextVar[frozenset[Path]] = ContextVar("the turns this task has", default=frozenset())


class OnConsole(Protocol):
    @property
    def connection(self) -> Connection: ...


SubjectT = TypeVar("SubjectT", bound=OnConsole)
WorkP = ParamSpec("WorkP")
DoneT = TypeVar("DoneT")


class TurnError(TimeoutError):
    """Another program did not come to an end in time."""


@contextlib.asynccontextmanager
async def turn(connection: Connection, wait: float = WAIT_SECONDS) -> AsyncIterator[None]:
    """Waits until no other program is at such work on the console, and keeps them waiting
    while the block runs. What the block calls may take the turn again."""
    place = sharing.place(connection.peer_address, connection.peer_port, "turn")
    if place in _held.get():
        yield
        return
    sharing.make_private(place.parent)
    with place.open("w") as lock:
        await _take(lock, wait)
        before = _held.set(_held.get() | {place})
        try:
            yield
        finally:
            _held.reset(before)


def in_turn(
    work: Callable[Concatenate[SubjectT, WorkP], Awaitable[DoneT]],
) -> Callable[Concatenate[SubjectT, WorkP], Coroutine[Any, Any, DoneT]]:
    """Has a function wait for its turn on the console of its first argument."""

    @functools.wraps(work)
    async def alone(subject: SubjectT, /, *args: WorkP.args, **kwargs: WorkP.kwargs) -> DoneT:
        async with turn(subject.connection):
            return await work(subject, *args, **kwargs)

    return alone


async def _take(lock: IO[str], wait: float) -> None:
    """Closing the file gives the lock back, and so does the end of the process."""
    if sys.platform == "win32":
        return
    import fcntl

    deadline = asyncio.get_running_loop().time() + wait
    while True:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except BlockingIOError:
            if asyncio.get_running_loop().time() > deadline:
                raise TurnError(
                    "another rc3ds program is at work on this game, such as a debugger, a film "
                    f"or a profile, and has not finished after {wait:g} s"
                ) from None
            await asyncio.sleep(_POLL_SECONDS)
