import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from rc3ds import usage
from rc3ds.protocol import messages
from rc3ds.protocol.messages import (
    FrameAction,
    FrameControlRequest,
    InputPlayRequest,
    MetricsReadRequest,
    TitleLaunchRequest,
)
from rc3ds.usage import Doorkeeper, Ledger, ReservedError, Use

LOOKS_OR_GOES_ON = {
    "HelloRequest", "PingRequest", "DiscoverRequest", "PairBeginRequest", "PairFinishRequest",
    "SessionBeginRequest", "SessionProofRequest", "DeviceInfoRequest", "InstallChunkRequest",
    "InstallFinishRequest", "InstallAbortRequest", "FileWriteChunkRequest",
    "FileWriteFinishRequest", "FileWriteAbortRequest", "FileReadRequest", "DirectoryListRequest",
    "LogReadRequest", "ScreenshotRequest", "ScreenshotReadRequest", "InputStatusRequest",
    "CrashReportRequest", "MetricsReadRequest", "MemoryStatusRequest", "StateReadRequest",
    "LiveInfoRequest", "MemoryReadRequest", "MemoryDigestRequest", "RecordingStopRequest",
    "RecordingStatusRequest", "ProfileStopRequest", "SlowestFrameRequest", "RecordingKeepRequest",
    "StopsStatusRequest", "StopsGoOnRequest", "ScreenChangesRequest", "FramesReadRequest",
    "BurstRequest", "BurstPictureRequest",
}  # fmt: skip


@pytest.fixture(autouse=True)
def state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    return tmp_path


@pytest.fixture
def ledger() -> Ledger:
    return Ledger("c0")


def test_every_request_is_known_to_change_something_or_not() -> None:
    requests = {
        name: each.TYPE for name, each in vars(messages).items() if name.endswith("Request")
    }

    looks = {name for name, kind in requests.items() if kind not in usage._CHANGES}

    assert looks == LOOKS_OR_GOES_ON


def test_asking_how_the_game_goes_changes_nothing() -> None:
    assert usage.changes(FrameControlRequest(FrameAction.STATUS, 0)) is None
    assert usage.changes(FrameControlRequest(FrameAction.PAUSE, 0)) is not None


def test_only_who_reserved_a_console_changes_it(ledger: Ledger) -> None:
    ledger.reserve("musou", 10, "an endurance test")

    Doorkeeper(ledger, "musou").pass_through(TitleLaunchRequest(1, 0))
    other = Doorkeeper(ledger, "demo")
    other.pass_through(MetricsReadRequest(0))
    with pytest.raises(ReservedError, match=r"reserved by musou until .*an endurance test"):
        other.pass_through(TitleLaunchRequest(1, 0))


def test_a_program_at_work_goes_on_when_another_reserves(ledger: Ledger) -> None:
    working = Doorkeeper(ledger, "demo")
    working.pass_through(InputPlayRequest(()))

    ledger.reserve("musou", 10)

    working.pass_through(InputPlayRequest(()))
    with pytest.raises(ReservedError):
        Doorkeeper(ledger, "demo").pass_through(InputPlayRequest(()))


def test_a_reservation_is_over_with_its_time(
    ledger: Ledger, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledger.reserve("musou", 10)
    later = time.time() + 601
    monkeypatch.setattr(time, "time", lambda: later)

    assert ledger.reservation() is None
    assert ledger.reserve("demo", 5).who == "demo"


def test_a_reservation_is_taken_from_nobody(ledger: Ledger) -> None:
    ledger.reserve("musou", 10)

    with pytest.raises(ReservedError):
        ledger.reserve("demo", 10)
    assert ledger.release("demo") is None
    assert ledger.reserve("musou", 20).until > time.time() + 1100
    ended = ledger.release(None)
    assert ended is not None
    assert ended.who == "musou"
    assert ledger.reservation() is None


def test_the_others_hear_what_a_project_did(ledger: Ledger) -> None:
    keeper = Doorkeeper(ledger, "musou")
    assert ledger.lines("demo") == ["musou is connected"]

    keeper.pass_through(TitleLaunchRequest(1, 0))
    keeper.leave()
    Doorkeeper(ledger, "musou").leave()

    assert ledger.lines("demo") == ["musou used it 0 s ago; it launched a title 0 s ago"]
    assert ledger.lines("musou") == []


def test_a_program_that_was_killed_is_not_connected(ledger: Ledger) -> None:
    ended = subprocess.Popen([sys.executable, "-c", ""])
    ended.wait()
    ledger.note(Use("musou", time.time(), process=ended.pid))

    assert ledger.lines("demo") == ["musou used it 0 s ago"]


def test_what_was_long_ago_is_not_told(ledger: Ledger) -> None:
    ledger.note(Use("musou", time.time() - usage.RECENT_SECONDS - 1))

    assert ledger.lines("demo") == []


def test_a_file_that_is_no_use_is_passed_over(ledger: Ledger, state: Path) -> None:
    ledger.note(Use("musou", time.time()))
    (state / "rc3ds" / "c0" / "use-broken").write_text('{"half":')
    (state / "rc3ds" / "c0" / "use-other").write_text('{"another": 1}')

    assert [use.who for use in ledger.uses()] == ["musou"]


def test_a_console_is_known_by_its_address(ledger: Ledger) -> None:
    assert usage.known("10.0.0.2", 33300) == []
    ledger.answers_at("10.0.0.2", 33300)
    ledger.answers_at("10.0.0.3", 33300)
    ledger.note(Use("musou", time.time(), process=os.getpid()))

    assert usage.known("10.0.0.3", 33300) == ["musou is connected"]
    assert usage.who_has("10.0.0.2", 33300) == "; musou may have it now"
    assert usage.who_has("10.0.0.4", 33300) == ""


def test_a_project_is_its_repository_also_from_a_worktree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(usage.NAME_VARIABLE, raising=False)
    inside = tmp_path / "3ds-game" / "source"
    inside.mkdir(parents=True)
    (tmp_path / "3ds-game" / ".git").mkdir()
    worktree = tmp_path / "trees" / "fix"
    worktree.mkdir(parents=True)
    (worktree / ".git").write_text(f"gitdir: {tmp_path}/3ds-game/.git/worktrees/fix\n")
    alone = tmp_path / "alone"
    alone.mkdir()

    names = []
    for each in (inside, worktree, alone):
        monkeypatch.chdir(each)
        names.append(usage.whoami())
    monkeypatch.setenv(usage.NAME_VARIABLE, "the other one")

    assert names == ["3ds-game", "3ds-game", "alone"]
    assert usage.whoami() == "the other one"
