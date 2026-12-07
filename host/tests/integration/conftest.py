import os
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest

SIMULATOR_DIRECTORY = Path(__file__).resolve().parents[3] / "device" / "simulator"


@pytest.fixture(scope="session")
def simulator_binary() -> Path:
    subprocess.run(["make", "-s", "-C", str(SIMULATOR_DIRECTORY)], check=True)
    return SIMULATOR_DIRECTORY / "build" / "rc3ds-simulator"


@pytest.fixture
def simulator_state(tmp_path: Path) -> Path:
    return tmp_path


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
    simulator_binary: Path, simulator_state: Path, simulator_pairing: str
) -> Iterator[subprocess.Popen[str]]:
    yield from _spawn(simulator_binary, simulator_state, simulator_pairing)


@pytest.fixture
def simulator_port(simulator_process: subprocess.Popen[str]) -> int:
    return _listening_port(simulator_process)


@pytest.fixture
def probe_process(simulator_binary: Path, simulator_state: Path) -> Iterator[subprocess.Popen[str]]:
    """A game that links the probe; it exits once stopped."""
    yield from _spawn(simulator_binary.with_name("rc3ds-probe-simulator"), simulator_state)


@pytest.fixture
def probe_port(probe_process: subprocess.Popen[str]) -> int:
    return _listening_port(probe_process)
