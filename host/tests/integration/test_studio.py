"""The studio at work on the simulated game: what its pages see and what they may ask."""

from __future__ import annotations

import asyncio
import contextlib
import json
import shutil
import struct
import subprocess
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextvars import Context
from pathlib import Path
from typing import Any

import pytest

from rc3ds import cli, session, sharing
from rc3ds.input import KEY_TOUCH, MAX_FRAMES
from rc3ds.probe import Probe
from rc3ds.protocol.messages import CrashReportResponse, InputStep
from rc3ds.reload import Reloader
from rc3ds.studio import desk
from rc3ds.studio.desk import Desk
from rc3ds.studio.web import File, OrderError
from rc3ds.turns import turn
from rc3ds.variables import Variables
from tests.machine import HEAP, RELOAD_GAMES

GAME = 0x000400000F3D5B00
ELF = RELOAD_GAMES / "first.elf"
KEY_SELECT = 1 << 2
SECONDS = 15
PNG = b"\x89PNG"


@pytest.fixture
def simulator_state(tmp_path_factory: pytest.TempPathFactory) -> Path:
    files = tmp_path_factory.mktemp("simulator")
    shutil.copy(ELF, files / "game.elf")
    return files


class Page:
    """What a page does with what it is sent, without drawing it."""

    def __init__(self, desk: Desk) -> None:
        self._desk = desk
        self.last: dict[str, dict[str, Any]] = {}
        self.notes: list[str] = []
        self.pictures: list[int] = []
        """How many stripes came with each."""
        self.gaps = 0
        """How often the studio lost the console."""
        self._news = asyncio.Event()

    async def follow(self) -> None:
        async for content in self._desk.watch():
            told, block = struct.unpack_from("<II", content)
            assert len(content) == 8 + told + block
            news = json.loads(content[8 : 8 + told])
            self.last[news["kind"]] = news
            self.gaps += news["kind"] == "status" and not news["connected"]
            if news["kind"] == "note":
                self.notes.append(news["text"])
            if news["kind"] == "picture":
                self.pictures.append(sum(byte.bit_count() for byte in news["stripes"]))
            self._news.set()

    async def until(self, seen: Callable[[], object]) -> None:
        async with asyncio.timeout(SECONDS):
            while not seen():
                self._news.clear()
                await self._news.wait()

    async def until_held(self, frame: int) -> None:
        await self.until(lambda: self.status["held"] and self.status["frame"] == frame)

    @property
    def status(self) -> dict[str, Any]:
        return self.last.get("status", {})

    @property
    def probe(self) -> Probe:
        return self._desk._probe

    def ask(self, what: str, **details: object) -> Awaitable[Any]:
        return self._desk.order({"do": what, **details})


async def within(work: Awaitable[Any]) -> None:
    await work


@contextlib.asynccontextmanager
async def opened(port: int, elf: Path | None) -> AsyncIterator[tuple[Desk, Page]]:
    at_work = Desk("127.0.0.1", port, elf)
    page = Page(at_work)
    work = [asyncio.create_task(at_work.run()), asyncio.create_task(page.follow())]
    try:
        await page.until(lambda: "status" in page.last and page.status["connected"])
        yield at_work, page
    finally:
        for each in work:
            each.cancel()
        await asyncio.gather(*work, return_exceptions=True)


@pytest.fixture
async def page(probe_port: int) -> AsyncIterator[Page]:
    async with opened(probe_port, ELF) as (_, opened_page):
        yield opened_page


async def record(page: Page) -> tuple[int, int]:
    """Has the page record some frames and gives the first and the last."""
    await page.ask("pause")
    await page.ask("record", on=True)
    await page.ask("step", frames=20)
    await page.until(lambda: (now := page.status["recording"]) and now["last"] >= now["first"] + 19)
    recording = page.status["recording"]
    return recording["first"], recording["last"]


async def test_a_page_sees_the_game(page: Page) -> None:
    await page.until(lambda: {"picture", "metrics", "names", "log"} <= page.last.keys())

    assert page.status["name"] == "first"
    assert page.last["picture"]["top"] == [400, "BGR8"]
    assert page.pictures[0] == (400 + 320) // 8
    assert "speed" in page.last["names"]["names"]


async def test_a_page_opened_later_sees_it_whole_too(probe_port: int) -> None:
    async with opened(probe_port, ELF) as (desk, first):
        await first.until(lambda: first.pictures)
        second = Page(desk)
        following = asyncio.create_task(second.follow())
        await second.until(lambda: second.pictures and {"names", "status"} <= second.last.keys())
        following.cancel()

    assert second.pictures[0] == (400 + 320) // 8


async def test_a_page_goes_back_and_forth_in_the_recording(page: Page) -> None:
    first, last = await record(page)

    await page.ask("go", frame=first + 5)
    await page.until_held(first + 5)
    assert page.status["recording"]["replays"]
    await page.ask("step", frames=1)
    await page.until_held(first + 6)
    await page.ask("replay")
    await page.until_held(last + 1)
    await page.ask("loop", frames=10)
    await page.until(lambda: page.status["recording"]["loops"] > 0)
    await page.ask("resume")
    await page.until(lambda: not page.status["held"] and page.status["frame"] > last + 1)


async def test_a_page_films_the_recording(page: Page, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(shutil, "which", lambda _: None)
    await record(page)

    filmed = await page.ask("film", frames=5)

    assert isinstance(filmed, File)
    assert filmed.kind == "image/png"
    assert filmed.content.startswith(PNG)


async def test_a_page_reads_and_changes_variables(page: Page) -> None:
    await page.ask("pause")
    await page.ask("show", names=["speed", "lives", "no_such_thing"])
    await page.until(lambda: "values" in page.last)
    assert page.last["values"]["values"].keys() == {"speed", "lives"}

    await page.ask("set", name="speed", value="75")

    await page.until(lambda: page.last["values"]["values"]["speed"] == "75")


async def test_a_page_follows_a_variable_that_another_program_moved(
    page: Page, probe_port: int
) -> None:
    await page.ask("show", names=["score"])
    async with await session.connect("127.0.0.1", probe_port, "another") as connection:
        probe = Probe(connection)
        reloader = await Reloader.attach(probe, GAME, known=ELF)
        await reloader.start_over(RELOAD_GAMES / "wider.elf", paused=True)

        await page.ask("set", name="score", value="500")

        assert await (await Variables.of(probe, GAME)).show("score") == "500"
        await page.until(lambda: page.last["values"]["values"]["score"] == "500")


async def test_a_page_waits_for_who_has_the_game(page: Page, probe_port: int) -> None:
    await page.ask("pause")
    async with await session.connect("127.0.0.1", probe_port, "another") as connection:
        probe = Probe(connection)
        async with turn(connection):
            held = await probe.frame_control()
            steps = asyncio.create_task(within(page.ask("step", frames=2)), context=Context())
            await asyncio.sleep(0.05)
            assert (await probe.frame_control()).frame == held.frame

        await steps
        assert (await probe.frame_control()).frame == held.frame + 2


async def test_a_page_asks_what_changed_a_variable_and_where_time_goes(page: Page) -> None:
    await page.ask("pause")
    await page.ask("set", name="title", value=hex(HEAP))
    first, last = await record(page)

    blamed = await page.ask("blame", name="*title")
    profile = await page.ask("profile", frame=first + 2)

    assert first <= blamed["frame"] <= last
    assert f"frame {blamed['frame']} changes *title" in blamed["text"]
    assert f"frame {first + 2}" in profile


async def test_keys_are_held_until_the_page_lets_go(
    page: Page, monkeypatch: pytest.MonkeyPatch
) -> None:
    played: list[list[InputStep]] = []

    async def play(_: Probe, steps: Sequence[InputStep]) -> None:
        played.append(list(steps))

    monkeypatch.setattr(Probe, "play_input", play)

    await page.ask("input", page="laptop", number=2, keys=1, touch=[10, 20], circle=[-156, 0])
    await page.ask("input", page="laptop", number=1, keys=2, touch=None, circle=[0, 0])
    await page.ask("input", page="laptop", number=3, keys=0, touch=None, circle=[0, 0])

    await page.ask("input", page="phone", number=1, keys=8)

    assert played == [
        [InputStep(KEY_TOUCH | 1, 10, 20, -156, 0, MAX_FRAMES)],
        [],
        [InputStep(8, 0, 0, 0, 0, MAX_FRAMES)],
    ]


@pytest.mark.parametrize(
    ("order", "why"),
    [
        ({"do": "dance"}, "no such order"),
        ({"do": "go", "frame": 3}, "not being recorded"),
        ({"do": "go"}, "makes no sense"),
        ({"do": "set", "name": "no_such_thing", "value": "1"}, "no_such_thing"),
    ],
)
async def test_an_order_that_cannot_be_carried_out_says_why(
    page: Page, order: dict[str, Any], why: str
) -> None:
    with pytest.raises(OrderError, match=why):
        await page.ask(order.pop("do"), **order)


async def test_a_build_that_is_not_the_one_running_is_told(probe_port: int, tmp_path: Path) -> None:
    other = tmp_path / "other.elf"
    shutil.copy(RELOAD_GAMES / "second.elf", other)

    async with opened(probe_port, other) as (_, page):
        await page.until(lambda: any("none of the builds" in note for note in page.notes))
        with pytest.raises(OrderError, match="none of the builds"):
            await page.ask("show", names=["speed"])
        page.last.clear()
        await page.ask("step", frames=60)
        await asyncio.sleep(1)
        assert page.gaps == 0
        await page.ask("pause")
        await page.until(lambda: page.status["held"])


async def test_a_page_sees_the_crash_that_follows_another(
    page: Page, monkeypatch: pytest.MonkeyPatch
) -> None:
    await page.until(lambda: any("nothing changed" in note for note in page.notes))
    await page.ask("input", page="one", number=1, keys=KEY_SELECT)
    await page.until(lambda: page.last.get("crash", {}).get("text"))
    report = await Probe.crash_report(page.probe)
    assert report is not None
    fields = {field.name: getattr(report, field.name) for field in report.FIELDS}

    async def another(_: Probe) -> CrashReportResponse:
        return CrashReportResponse(**{**fields, "fault_address": 0x1234})

    monkeypatch.setattr(Probe, "crash_report", another)

    print("SEEN", page.gaps, page.notes, page.last["crash"], page.last["status"])
    await page.until(lambda: "0x00001234" in page.last["crash"]["text"])


async def test_a_page_that_takes_nothing_is_let_go_of(
    probe_port: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(desk, "_MOST_PARTS_KEPT", 5)
    async with (
        opened(probe_port, ELF) as (at_work, _),
        contextlib.aclosing(at_work.watch()) as parts,
        asyncio.timeout(SECONDS),
    ):
        await anext(parts)
        await asyncio.sleep(1)
        assert not [each async for each in parts]


async def test_the_studio_outlives_the_game(
    probe_process: subprocess.Popen[str], page: Page
) -> None:
    probe_process.terminate()

    await page.until(lambda: not page.status["connected"])
    with pytest.raises(OrderError, match="no game built with the probe runs"):
        await page.ask("pause")


async def test_the_studio_notices_that_the_game_ended_with_no_page_open(
    probe_process: subprocess.Popen[str], probe_port: int
) -> None:
    async def shares() -> bool:
        guest = await sharing.join("127.0.0.1", probe_port)
        if guest is not None:
            await guest.close()
        return guest is not None

    working = asyncio.create_task(Desk("127.0.0.1", probe_port, None).run())
    async with asyncio.timeout(SECONDS):
        while not await shares():
            await asyncio.sleep(0.02)
        probe_process.terminate()
        while await shares():
            await asyncio.sleep(0.02)
    working.cancel()


async def test_of_the_agent_only_the_screens_show(simulator_port: int) -> None:
    async with opened(simulator_port, None) as (_, page):
        await page.until(lambda: page.pictures)
        assert page.status["game"] is None
        with pytest.raises(OrderError, match="no game built with the probe runs"):
            await page.ask("step", frames=1)


@pytest.mark.parametrize("address", ["127.0.0.1", "0.0.0.0"])
def test_the_command_prints_a_link_that_opens_the_page(
    probe_port: int,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    address: str,
) -> None:
    async def no_time(_: Desk) -> None:
        return None

    monkeypatch.setattr(Desk, "run", no_time)

    arguments = ["studio", "--port", "0", "--address", address]

    assert cli.main(["--host", f"127.0.0.1:{probe_port}", *arguments]) == 0

    assert "http://127.0.0.1:" in capsys.readouterr().out
