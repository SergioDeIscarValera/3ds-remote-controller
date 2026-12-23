import os
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest

from rc3ds.pairing import Pairing, PairingStore

SIMULATOR_DIRECTORY = Path(__file__).resolve().parents[3] / "device" / "simulator"
CONSOLE_ID = bytes.fromhex("5e5510ed5e5510ed5e5510ed5e5510ed")
PAIRING_ID = bytes.fromhex("1d1d1d1d1d1d1d1d1d1d1d1d1d1d1d1d")
PAIRING_KEY = bytes(range(0x40, 0x60))
HOST_NAME = b"rc3ds tests"
HOST_CAPACITY = 32


@pytest.fixture(scope="session")
def simulator_binary() -> Path:
    subprocess.run(["make", "-s", "-C", str(SIMULATOR_DIRECTORY)], check=True)
    return SIMULATOR_DIRECTORY / "build" / "rc3ds-simulator"


@pytest.fixture
def simulator_state(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The simulated console's files, apart from the test's own tmp_path."""
    return tmp_path_factory.mktemp("simulator")


@pytest.fixture(autouse=True)
def own_state(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keeps what the tests say of the simulated console from the programs of this user."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path_factory.mktemp("state")))


@pytest.fixture
def paired_host(
    simulator_state: Path, tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> Pairing | None:
    """This host and the simulated console, paired as if rc3ds pair had run, so the card
    holds /3ds/rc3ds as a paired console's does; a module that tests pairing overrides it."""
    console = simulator_state / "sd" / "3ds" / "rc3ds"
    console.mkdir(parents=True)
    (console / "console.id").write_bytes(CONSOLE_ID)
    record = (
        PAIRING_ID + PAIRING_KEY + bytes([len(HOST_NAME)]) + HOST_NAME.ljust(HOST_CAPACITY, b"\0")
    )
    (console / "pairings").write_bytes(b"RC3P" + bytes([1, 1]) + record)

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path_factory.mktemp("host")))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path_factory.mktemp("run")))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path_factory.mktemp("cache")))
    paired = Pairing(
        console_id=CONSOLE_ID.hex(),
        pairing_id=PAIRING_ID.hex(),
        key=PAIRING_KEY.hex(),
        address="127.0.0.1",
        name="simulator",
        paired_at="2026-12-07T00:00:00+00:00",
    )
    PairingStore().keep(paired)
    return paired


@pytest.fixture
def simulator_pairing() -> str:
    """What the simulated person does when asked to pair; parametrize to change it."""
    return "accept"


def _spawn(binary: Path, state: Path, pairing: str = "accept") -> Iterator[subprocess.Popen[str]]:
    process = subprocess.Popen(
        [str(binary), "0", str(state)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env={**os.environ, "RC3DS_SIMULATOR_PAIRING": pairing},
    )
    try:
        yield process
    finally:
        process.terminate()
        _, sanitizer_report = process.communicate(timeout=10)
    assert sanitizer_report == ""


def _listening_port(process: subprocess.Popen[str]) -> int:
    assert process.stdout is not None
    announcement = process.stdout.readline()
    return int(announcement.rsplit(":", 1)[1])


@pytest.fixture
def simulator_process(
    simulator_binary: Path,
    simulator_state: Path,
    simulator_pairing: str,
    paired_host: Pairing | None,
) -> Iterator[subprocess.Popen[str]]:
    yield from _spawn(simulator_binary, simulator_state, simulator_pairing)


@pytest.fixture
def simulator_port(simulator_process: subprocess.Popen[str]) -> int:
    return _listening_port(simulator_process)


@pytest.fixture
def probe_process(
    simulator_binary: Path, simulator_state: Path, paired_host: Pairing | None
) -> Iterator[subprocess.Popen[str]]:
    """A game that links the probe; it exits once stopped."""
    yield from _spawn(simulator_binary.with_name("rc3ds-probe-simulator"), simulator_state)


@pytest.fixture
def probe_port(probe_process: subprocess.Popen[str]) -> int:
    return _listening_port(probe_process)
