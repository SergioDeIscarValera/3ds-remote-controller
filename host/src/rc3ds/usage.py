"""Who uses a console, among the programs of this user.

Several projects may share one console, and nothing on it tells their programs apart: each
would install its game over the one that another tests. So every program leaves word of what
it does here, by the console's id, and a project may reserve the console for a while. Then the
others can still look at it, but not change what it runs.

It is an agreement among the programs of one user on one host. The console knows nothing of it.
"""

from __future__ import annotations

import contextlib
import json
import os
import sys
import tempfile
import time
from collections.abc import Iterator
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import TypeVar
from urllib.parse import quote

from rc3ds.connection import Connection
from rc3ds.protocol.codec import Message
from rc3ds.protocol.messages import (
    CrashResumeRequest,
    DirectoryCreateRequest,
    FileWriteBeginRequest,
    FrameAction,
    FrameControlRequest,
    GameRestartRequest,
    InputPlayRequest,
    InstallBeginRequest,
    MemoryPatchRequest,
    MemoryReserveRequest,
    MemoryWriteRequest,
    PathDeleteRequest,
    ProbeStopRequest,
    ProfileStartRequest,
    RecordingGoRequest,
    RecordingStartRequest,
    StopsSetRequest,
    TitleDeleteRequest,
    TitleLaunchRequest,
)
from rc3ds.sharing import make_private

NAME_VARIABLE = "RC3DS_NAME"
DEFAULT_MINUTES = 15.0
MOST_MINUTES = 24 * 60.0
RECENT_SECONDS = 600.0
"""How long ago a use is still worth telling."""
_SECONDS_BETWEEN_NOTES = 1.0
_CHANGES = {
    InstallBeginRequest.TYPE: "installed a title",
    TitleLaunchRequest.TYPE: "launched a title",
    TitleDeleteRequest.TYPE: "deleted a title",
    ProbeStopRequest.TYPE: "stopped the game",
    InputPlayRequest.TYPE: "played input",
    FrameControlRequest.TYPE: "paused, stepped or resumed the game",
    MemoryWriteRequest.TYPE: "changed the game's memory",
    MemoryReserveRequest.TYPE: "reloaded the game's code",
    MemoryPatchRequest.TYPE: "reloaded the game's code",
    CrashResumeRequest.TYPE: "resumed the game",
    GameRestartRequest.TYPE: "started the game again",
    RecordingStartRequest.TYPE: "recorded the game",
    RecordingGoRequest.TYPE: "took the game back",
    ProfileStartRequest.TYPE: "profiled the game",
    StopsSetRequest.TYPE: "debugged the game",
    FileWriteBeginRequest.TYPE: "wrote a file",
    PathDeleteRequest.TYPE: "deleted a file",
    DirectoryCreateRequest.TYPE: "created a directory",
}
"""What each request that begins to change something does. What goes on with it, or ends it, is
never refused: it would leave things half done."""


class ReservedError(PermissionError):
    """Another project has reserved the console."""


@dataclass(frozen=True, slots=True)
class Reservation:
    who: str
    until: float
    purpose: str = ""

    def __str__(self) -> str:
        left = max(1, round((self.until - time.time()) / 60))
        purpose = f", for {self.purpose}" if self.purpose else ""
        return f"reserved by {self.who} until {_clock(self.until)}, {left} min from now{purpose}"


@dataclass(frozen=True, slots=True)
class Use:
    who: str
    at: float
    did: str = ""
    """The last that it changed there."""
    did_at: float = 0
    process: int = 0
    """The one that is connected, while it is."""

    def __str__(self) -> str:
        now = time.time()
        used = "is connected" if self.process else f"used it {_ago(now - self.at)}"
        did = f"; it {self.did} {_ago(now - self.did_at)}" if self.did else ""
        return f"{self.who} {used}{did}"


def whoami() -> str:
    """$RC3DS_NAME, or the project that the current directory is in."""
    return os.environ.get(NAME_VARIABLE) or _project(Path.cwd())


def _project(directory: Path) -> str:
    for each in (directory, *directory.parents):
        marker = each / ".git"
        if marker.is_dir():
            return each.name
        with contextlib.suppress(OSError):
            main, found, _ = marker.read_text().removeprefix("gitdir:").partition("/.git/")
            if found:
                return Path(main.strip()).name
    return directory.name or str(directory)


def changes(message: Message) -> str | None:
    """What the request changes on the console, if it begins to change something."""
    if isinstance(message, FrameControlRequest) and message.action is FrameAction.STATUS:
        return None
    return _CHANGES.get(message.TYPE)


class Ledger:
    """What this user's programs have said about one console."""

    def __init__(self, console_id: str) -> None:
        self._directory = _home() / console_id

    @classmethod
    def at(cls, address: str, port: int) -> Ledger | None:
        """That of the console that answered last at an address."""
        found = _read(_at(address, port))
        console_id = found.get("console_id") if found is not None else None
        return cls(console_id) if isinstance(console_id, str) else None

    @classmethod
    def all(cls) -> list[Ledger]:
        home = _home()
        return [cls(each.name) for each in home.iterdir() if each.is_dir()] if home.is_dir() else []

    def answers_at(self, address: str, port: int) -> None:
        place = _at(address, port)
        if _read(place) != {"console_id": self._directory.name}:
            _write(place, {"console_id": self._directory.name})

    def reservation(self) -> Reservation | None:
        kept = _parse(Reservation, _read(self._directory / "reservation"))
        return kept if kept is not None and kept.until > time.time() else None

    def reserve(self, who: str, minutes: float, purpose: str = "") -> Reservation:
        """Keeps the console for who from now on; one of its own is replaced."""
        with self._alone():
            self.require(who)
            made = Reservation(who, time.time() + minutes * 60, " ".join(purpose.split()))
            _write(self._directory / "reservation", asdict(made))
        return made

    def release(self, who: str | None) -> Reservation | None:
        """Ends the reservation of who, or anybody's, and gives the one that it ended."""
        with self._alone():
            kept = self.reservation()
            if kept is None or who not in (None, kept.who):
                return None
            (self._directory / "reservation").unlink(missing_ok=True)
            return kept

    def require(self, who: str) -> None:
        """Raises unless who may change what the console runs."""
        kept = self.reservation()
        if kept is not None and kept.who != who:
            raise ReservedError(
                f"the console is {kept}: wait until then, or ask them; "
                "rc3ds release --force takes it from them"
            )

    def note(self, use: Use) -> None:
        _write(self._place(use), asdict(use))

    def leave(self, use: Use) -> None:
        self._place(use).unlink(missing_ok=True)
        self.note(replace(use, process=0))

    def last(self, who: str) -> Use | None:
        return next((use for use in self.uses() if use.who == who), None)

    def uses(self, but: str | None = None) -> list[Use]:
        """The last use of each project, first those that are connected."""
        found: dict[str, Use] = {}
        for place in self._directory.glob("use-*"):
            use = _parse(Use, _read(place))
            if use is None or use.who == but:
                continue
            if use.process and not _runs(use.process):
                place.unlink(missing_ok=True)
                use = replace(use, process=0)
                self.note(use)
            if use.process or use.at > time.time() - RECENT_SECONDS:
                found[use.who] = max(found.get(use.who, use), use, key=_presence)
        return sorted(found.values(), key=_presence, reverse=True)

    def _place(self, use: Use) -> Path:
        process = f"@{use.process}" if use.process else ""
        return self._directory / f"use-{_name(use.who)}{process}"

    def lines(self, me: str) -> list[str]:
        """What someone who is about to use the console should know."""
        kept = self.reservation()
        return [*([str(kept)] if kept else []), *(str(use) for use in self.uses(but=me))]

    @contextlib.contextmanager
    def _alone(self) -> Iterator[None]:
        make_private(self._directory)
        with (self._directory / "lock").open("w") as lock:
            if sys.platform != "win32":
                import fcntl

                fcntl.flock(lock, fcntl.LOCK_EX)
            yield


class Doorkeeper:
    """Leaves word of a connection, and lets it change nothing that another has reserved."""

    def __init__(self, ledger: Ledger, who: str) -> None:
        self._ledger = ledger
        before = ledger.last(who)
        self._use = Use(
            who,
            time.time(),
            did=before.did if before else "",
            did_at=before.did_at if before else 0,
            process=os.getpid(),
        )
        self._let_in = False
        self._note()

    def pass_through(self, message: Message) -> None:
        """Raises ReservedError when the message may not go. A program that was at work already
        when another reserved the console goes on until it leaves."""
        did = changes(message)
        if did is None:
            return
        if not self._let_in:
            self._ledger.require(self._use.who)
            self._let_in = True
        now = time.time()
        if did != self._use.did or now - self._use.at > _SECONDS_BETWEEN_NOTES:
            self._use = replace(self._use, at=now, did=did, did_at=now)
            self._note()

    def leave(self) -> None:
        with contextlib.suppress(OSError):
            self._ledger.leave(replace(self._use, at=time.time()))

    def _note(self) -> None:
        with contextlib.suppress(OSError):
            self._ledger.note(self._use)


def watch(connection: Connection, address: str) -> None:
    """Has a connection leave word and mind the reservations, once it has said hello."""
    greeting = connection.greeting
    if greeting is None or not greeting.console_id:
        return
    ledger = Ledger(greeting.console_id.hex())
    with contextlib.suppress(OSError):
        for each in {address, connection.peer_address}:
            ledger.answers_at(each, connection.peer_port)
    connection.mind(Doorkeeper(ledger, whoami()))


def who_has(address: str, port: int) -> str:
    """The programs that are connected to the console at an address, to go on with a sentence
    about it, which may be why it does not answer."""
    ledger = Ledger.at(address, port)
    others = [use.who for use in ledger.uses() if use.process] if ledger is not None else []
    return f"; {' and '.join(others)} may have it now" if others else ""


def known(address: str, port: int) -> list[str]:
    """What others do with the console that answers at an address, as Ledger.lines tells it."""
    ledger = Ledger.at(address, port)
    return ledger.lines(whoami()) if ledger is not None else []


def _at(address: str, port: int) -> Path:
    return _home() / f"at-{_name(address)}-{port}"


def _home() -> Path:
    base = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(base) / "rc3ds"


def _name(text: str) -> str:
    return quote(text, safe="")[:200]


def _presence(use: Use) -> tuple[bool, float]:
    return use.process != 0, use.at


RecordT = TypeVar("RecordT", Reservation, Use)


def _parse(kind: type[RecordT], record: dict[str, object] | None) -> RecordT | None:
    try:
        return None if record is None else kind(**record)  # type: ignore[arg-type]
    except TypeError:
        return None


def _read(place: Path) -> dict[str, object] | None:
    try:
        found = json.loads(place.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return found if isinstance(found, dict) else None


def _write(place: Path, record: dict[str, object]) -> None:
    """At once, so that nobody reads half of it."""
    make_private(place.parent)
    descriptor, temporary = tempfile.mkstemp(dir=place.parent, prefix=".new-")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as file:
            json.dump(record, file)
        os.replace(temporary, place)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def _runs(process: int) -> bool:
    if sys.platform == "win32":
        return False
    try:
        os.kill(process, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True


def _clock(moment: float) -> str:
    return time.strftime("%H:%M", time.localtime(moment))


def _ago(seconds: float) -> str:
    return f"{seconds:.0f} s ago" if seconds < 90 else f"{seconds / 60:.0f} min ago"
