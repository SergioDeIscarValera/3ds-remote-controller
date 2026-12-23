"""Follows the running game for the pages that are open, and does what they ask of it."""

from __future__ import annotations

import asyncio
import contextlib
import json
import shutil
import struct
import tempfile
import time
from collections.abc import AsyncGenerator, Awaitable, Callable, Mapping
from pathlib import Path
from typing import Any

from rc3ds import (
    blame,
    crash,
    film,
    metrics,
    profile_report,
    profiler,
    recording,
    reload,
    running_code,
    session,
)
from rc3ds.blame import BlameError
from rc3ds.connection import Connection, ConnectionLostError, RemoteError
from rc3ds.dwarf import DwarfError
from rc3ds.image import ImageError
from rc3ds.input import KEY_TOUCH, MAX_FRAMES
from rc3ds.movie import MovieError
from rc3ds.pairing import PairingError
from rc3ds.probe import FrameStalledError, Probe
from rc3ds.profiler import ProfileError
from rc3ds.protocol.errors import ProtocolError
from rc3ds.protocol.messages import (
    CrashReportResponse,
    ErrorCode,
    HelloResponse,
    InputStep,
    PingRequest,
    PingResponse,
    RecorderMode,
    RecordingStatusResponse,
    Role,
    ScreenChangesResponse,
)
from rc3ds.recording import RecordingError
from rc3ds.relink import RelinkError
from rc3ds.reload import Reloader, ReloadError
from rc3ds.screenshot import read_changes
from rc3ds.sharing import Sharing
from rc3ds.studio.web import File, OrderError
from rc3ds.symbols import SymbolsError
from rc3ds.toolchain import ToolchainError
from rc3ds.turns import TurnError, turn
from rc3ds.variables import VariableError, Variables

CLIENT_NAME = "rc3ds studio"
PICTURES_A_SECOND = 30
_STATUS_SECONDS = 0.1
_SLOW_SECONDS = 0.4
_RETRY_SECONDS = 0.5
_SIGN_OF_LIFE_SECONDS = 2.0
_MOST_PARTS_WAITING = 60
_MOST_PARTS_KEPT = 2000
_KEPT_LOG = 32 * 1024
_SECONDS_BETWEEN_PINGS = 0.5
_NO_PICTURE = 0
_BEYOND_THE_LAST = 0xFFFFFFFF

_TOO_OLD = (
    "What runs on the console is older than the studio and does not tell what changes on its "
    "screens. Update the agent, or build the game with the probe of this version."
)

_MENDABLE = "\nMend the code and build it: the game goes on from the start of this frame."

_REFUSED = (
    BlameError,
    DwarfError,
    FrameStalledError,
    ImageError,
    MovieError,
    PairingError,
    ProfileError,
    RecordingError,
    RelinkError,
    ReloadError,
    RemoteError,
    SymbolsError,
    ToolchainError,
    TurnError,
    VariableError,
)
_LOST = (ConnectionLostError, ProtocolError, TimeoutError, OSError)


def part(told: Mapping[str, Any], block: bytes = b"") -> bytes:
    """What a page takes at once: the lengths of the two, some JSON and maybe a block."""
    text = json.dumps(told, separators=(",", ":")).encode()
    return struct.pack("<II", len(text), len(block)) + text + block


class _Viewer:
    """An open page, and what it has yet to be sent."""

    def __init__(self) -> None:
        self._parts: asyncio.Queue[bytes] = asyncio.Queue()
        self._lacks_a_picture = True
        self._left_behind = False

    @property
    def wants_everything(self) -> bool:
        """Whether it needs a whole picture: it has none, or missed what changed."""
        return self._lacks_a_picture and self._parts.empty()

    def tell(self, content: bytes) -> None:
        """One that takes nothing for long is let go of. It may come back and start anew."""
        if self._parts.qsize() >= _MOST_PARTS_KEPT:
            self._left_behind = True
            self._parts = asyncio.Queue()
        if not self._left_behind:
            self._parts.put_nowait(content)

    def show(self, content: bytes, *, whole: bool) -> None:
        if self._parts.qsize() > _MOST_PARTS_WAITING:
            self._lacks_a_picture = True
        elif whole or not self._lacks_a_picture:
            self._lacks_a_picture = False
            self.tell(content)

    async def parts(self) -> AsyncGenerator[bytes, None]:
        while not self._left_behind:
            try:
                async with asyncio.timeout(_SIGN_OF_LIFE_SECONDS):
                    content = await self._parts.get()
            except TimeoutError:
                content = part({"kind": "alive"})
            yield content


class Desk:
    def __init__(self, host: str, port: int, elf: Path | None = None) -> None:
        self._host = host
        self._port = port
        self._elf = elf
        self._viewers: set[_Viewer] = set()
        self._watched = asyncio.Event()
        self._last_told: dict[str, bytes] = {}
        self._log = ""
        self._connection: Connection | None = None
        self._hello: HelloResponse | None = None
        self._variables: Variables | None = None
        self._shown_variables: tuple[str, ...] = ()
        self._moving = asyncio.Lock()
        """Held by whoever takes the game to another frame."""
        self._last_inputs: dict[str, int] = {}
        """The number of the last input of each page."""
        self._crash: CrashReportResponse | None = None
        self._orders: dict[str, Callable[[Mapping[str, Any]], Awaitable[Any]]] = {
            "pause": self._pause,
            "resume": self._resume,
            "step": self._step,
            "go": self._go,
            "replay": self._replay,
            "loop": self._loop,
            "film": self._film,
            "record": self._record,
            "input": self._input,
            "show": self._show,
            "set": self._set,
            "blame": self._blame,
            "profile": self._profile,
        }

    async def run(self) -> None:
        """Stays with the console, whatever it runs, until cancelled."""
        while True:
            try:
                async with await session.connect(self._host, self._port, CLIENT_NAME) as opened:
                    self._connection, self._hello = opened, opened.greeting
                    async with contextlib.nullcontext() if opened.borrowed else Sharing(opened):
                        await self._follow(opened)
            except* _LOST:
                pass
            except* _REFUSED as refused:
                self._note(str(refused.exceptions[0]), "error")
            self._connection = self._hello = self._variables = self._crash = None
            self._tell("status", {"kind": "status", "connected": False})
            await asyncio.sleep(_RETRY_SECONDS)

    async def watch(self) -> AsyncGenerator[bytes, None]:
        viewer = _Viewer()
        if self._log:
            viewer.tell(part({"kind": "log", "text": self._log}))
        for content in self._last_told.values():
            viewer.tell(content)
        self._viewers.add(viewer)
        self._watched.set()
        try:
            async with contextlib.aclosing(viewer.parts()) as parts:
                async for content in parts:
                    yield content
        finally:
            self._viewers.discard(viewer)
            if not self._viewers:
                self._watched.clear()
                self._last_inputs.clear()

    async def order(self, order: Mapping[str, Any]) -> Any:
        carry_out = self._orders.get(str(order.get("do")))
        if carry_out is None:
            raise OrderError(f"no such order: {order.get('do')}")
        try:
            return await carry_out(order)
        except _REFUSED as error:
            raise OrderError(str(error)) from error
        except _LOST as error:
            raise OrderError(f"the console went away: {error}") from error
        except (KeyError, TypeError, ValueError) as error:
            raise OrderError(f"an order that makes no sense: {error!r}") from error

    def _tell(self, what: str, told: Mapping[str, Any]) -> None:
        """Tells every page, and those opened later, unless it told the same last."""
        content = part(told)
        if self._last_told.get(what) == content:
            return
        self._last_told[what] = content
        for viewer in self._viewers:
            viewer.tell(content)

    def _say(self, told: Mapping[str, Any]) -> None:
        """Tells the pages that are open now."""
        content = part(told)
        for viewer in self._viewers:
            viewer.tell(content)

    def _add_to_the_log(self, text: str) -> None:
        self._say({"kind": "log", "text": text})
        self._log = (self._log + text)[-_KEPT_LOG:]

    def _note(self, text: str, tone: str = "good") -> None:
        self._say({"kind": "note", "text": text, "tone": tone})

    # What the pages see

    async def _follow(self, connection: Connection) -> None:
        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(_notice_the_end(connection))
            tasks.create_task(self._follow_screens(connection))
            if self._hello is not None and self._hello.role is Role.PROBE:
                probe = Probe(connection)
                tasks.create_task(self._follow_status(probe))
                tasks.create_task(self._follow_the_rest(probe))
                if self._elf is not None:
                    tasks.create_task(self._reload_builds(probe, self._elf))
            else:
                self._tell("status", {"kind": "status", "connected": True, "game": None})

    async def _follow_screens(self, connection: Connection) -> None:
        picture = _NO_PICTURE
        while True:
            await self._watched.wait()
            began = time.monotonic()
            whole = any(viewer.wants_everything for viewer in self._viewers)
            since = _NO_PICTURE if whole else picture
            try:
                changes, block = await read_changes(connection, since, at_leisure=True)
            except RemoteError as error:
                if error.code is not ErrorCode.UNKNOWN_TYPE:
                    raise
                self._note(_TOO_OLD, "error")
                return
            if changes.picture != since:
                content = part(_picture(changes), block)
                everything = _is_whole(changes)
                for viewer in self._viewers:
                    viewer.show(content, whole=everything)
            picture = changes.picture
            await asyncio.sleep(max(0.0, 1 / PICTURES_A_SECOND - (time.monotonic() - began)))

    async def _follow_status(self, probe: Probe) -> None:
        while True:
            await self._watched.wait()
            paced, recorded = await asyncio.gather(probe.frame_control(), probe.recording_status())
            self._tell(
                "status",
                {
                    "kind": "status",
                    "connected": True,
                    "game": f"{self._title:016X}",
                    "name": f"{self._title:016X}" if self._elf is None else self._elf.stem,
                    "frame": paced.frame,
                    "held": bool(paced.held),
                    "recording": _recording(recorded),
                },
            )
            await asyncio.sleep(_STATUS_SECONDS)

    async def _follow_the_rest(self, probe: Probe) -> None:
        self._log = ""
        self._say({"kind": "log", "text": None})
        await self._list_the_variables()
        timed = (await probe.read_metrics(cursor=_BEYOND_THE_LAST)).next
        read = 0
        while True:
            await self._watched.wait()
            taken, log = await asyncio.gather(probe.read_metrics(timed), probe.read_log(read))
            if taken.frames:
                self._say(
                    {
                        "kind": "metrics",
                        "frames": [
                            [
                                each.frame_us,
                                each.cpu_us,
                                each.gpu_us,
                                each.held,
                                int(each.frame_us > metrics.LATE_US),
                            ]
                            for each in taken.frames
                        ],
                    }
                )
            if log.text:
                self._add_to_the_log(log.text.decode(errors="replace"))
            timed, read = taken.next, log.next
            await self._look_at_the_crash(probe)
            try:
                await self._look_at_variables()
            except _REFUSED:
                self._shown_variables = ()
            await asyncio.sleep(_SLOW_SECONDS)

    async def _look_at_the_crash(self, probe: Probe) -> None:
        known, self._crash = self._crash, await probe.crash_report()
        report = self._crash
        if report is None:
            self._tell("crash", {"kind": "crash", "text": None})
        if report is None or report == known:
            return
        try:
            code = await running_code.of(probe, self._title)
            symbols = await asyncio.to_thread(crash.symbolicate, report, code) if code else None
        except SymbolsError:
            symbols = None
        text = crash.describe(report, symbols, stack=False)
        if self._elf is not None:
            text += _MENDABLE
        self._tell("crash", {"kind": "crash", "text": text})

    async def _list_the_variables(self) -> None:
        try:
            names = (await self._all_variables()).names()
        except _REFUSED as error:
            self._note(str(error), "error")
            names = []
        self._tell("names", {"kind": "names", "game": f"{self._title:016X}", "names": names})

    async def _look_at_variables(self) -> None:
        if not self._shown_variables or self._moving.locked():
            return
        variables = await self._all_variables()
        names = self._shown_variables
        values = await asyncio.gather(*map(variables.show, names), return_exceptions=True)
        told = {
            name: value for name, value in zip(names, values, strict=True) if isinstance(value, str)
        }
        self._tell("values", {"kind": "values", "values": told})

    async def _reload_builds(self, probe: Probe, elf: Path) -> None:
        try:
            reloader = await Reloader.attach(probe, self._title, build=elf)
        except (RelinkError, ReloadError, ImageError) as error:
            self._note(str(error), "error")
            return
        async for build in reload.builds_of(elf):
            try:
                async with self._moving:
                    done = await reloader.load(build)
            except (RelinkError, ReloadError, ImageError, TurnError) as error:
                self._note(str(error), "error")
                continue
            self._variables = None
            self._note(reload.describe(done))
            await self._list_the_variables()

    # What the pages ask

    @property
    def _probe(self) -> Probe:
        if self._connection is None or self._hello is None or self._hello.role is not Role.PROBE:
            raise OrderError("no game built with the probe runs")
        return Probe(self._connection)

    @property
    def _title(self) -> int:
        assert self._hello is not None
        return self._hello.title_id

    async def _all_variables(self) -> Variables:
        if self._variables is None or self._variables.outdated:
            self._variables = await Variables.of(self._probe, self._title, known=self._elf)
        return self._variables

    async def _pause(self, _: Mapping[str, Any]) -> None:
        await self._probe.pause()

    async def _resume(self, _: Mapping[str, Any]) -> None:
        await self._probe.resume()

    async def _step(self, order: Mapping[str, Any]) -> None:
        async with self._moving:
            await self._probe.step(int(order["frames"]))

    async def _go(self, order: Mapping[str, Any]) -> None:
        async with self._moving:
            await recording.rewind(self._probe, to=int(order["frame"]))

    async def _replay(self, _: Mapping[str, Any]) -> None:
        """Lets the rest of the recording play, without waiting for its end."""
        await recording.let_play(self._probe)

    async def _loop(self, order: Mapping[str, Any]) -> None:
        async with self._moving:
            await recording.loop(self._probe, int(order["frames"]))

    async def _film(self, order: Mapping[str, Any]) -> File:
        kind = "mp4" if shutil.which("ffmpeg") else "png"
        with tempfile.TemporaryDirectory(prefix="rc3ds-") as directory:
            path = Path(directory) / f"film.{kind}"
            async with self._moving:
                await film.film(self._probe, path, frames=int(order["frames"]))
            return File("video/mp4" if kind == "mp4" else "image/png", path.read_bytes())

    async def _record(self, order: Mapping[str, Any]) -> None:
        if order["on"]:
            await recording.start(self._probe, self._title, known=self._elf)
        else:
            await self._probe.stop_recording()

    async def _input(self, order: Mapping[str, Any]) -> None:
        """Holds the keys that the page says are down. Its orders may overtake each other."""
        page, number = str(order["page"]), int(order["number"])
        if number <= self._last_inputs.get(page, 0):
            return
        self._last_inputs[page] = number
        keys, touch, circle = int(order["keys"]), order.get("touch"), order.get("circle")
        if touch is not None:
            keys |= KEY_TOUCH
        x, y = map(int, touch or (0, 0))
        across, up = map(int, circle or (0, 0))
        step = InputStep(keys, x, y, across, up, MAX_FRAMES)
        await self._probe.play_input([step] if keys or across or up else [])

    async def _show(self, order: Mapping[str, Any]) -> None:
        self._shown_variables = tuple(map(str, order["names"]))
        await self._look_at_variables()

    async def _set(self, order: Mapping[str, Any]) -> None:
        async with turn(self._probe.connection):
            await (await self._all_variables()).set(str(order["name"]), str(order["value"]))
        await self._look_at_variables()

    async def _blame(self, order: Mapping[str, Any]) -> dict[str, Any]:
        async with self._moving:
            found = await blame.blame(self._probe, self._title, str(order["name"]), known=self._elf)
        return {"frame": found.frame, "text": await asyncio.to_thread(blame.describe, found)}

    async def _profile(self, order: Mapping[str, Any]) -> str:
        async with self._moving:
            probe = self._probe
            at = order.get("frame")
            if order.get("slowest"):
                at = await profiler.slowest_frame(probe)
            done = await profiler.profile(probe, self._title, at=at, known=self._elf)
        return await asyncio.to_thread(profile_report.describe, done, profile_report.DEFAULT_ROWS)


async def _notice_the_end(connection: Connection) -> None:
    """Raises once the console is gone, which nothing else would notice while no page is open."""
    while True:
        await connection.request(PingRequest(0), PingResponse)
        await asyncio.sleep(_SECONDS_BETWEEN_PINGS)


def _is_whole(changes: ScreenChangesResponse) -> bool:
    stripes = -(-changes.top_width // 8) + -(-changes.bottom_width // 8)
    return sum(byte.bit_count() for byte in changes.stripes) == stripes


def _picture(changes: ScreenChangesResponse) -> dict[str, Any]:
    return {
        "kind": "picture",
        "height": changes.height,
        "top": [changes.top_width, changes.top_format.name],
        "bottom": [changes.bottom_width, changes.bottom_format.name],
        "stripes": list(changes.stripes),
    }


def _recording(status: RecordingStatusResponse) -> dict[str, Any] | None:
    if status.mode is RecorderMode.OFF:
        return None
    return {
        "first": status.first,
        "last": status.last,
        "replays": status.mode is not RecorderMode.RECORDS,
        "loops": status.loops,
    }
