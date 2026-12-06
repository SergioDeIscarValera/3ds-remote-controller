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
def simulator_process(
    simulator_binary: Path, simulator_state: Path
) -> Iterator[subprocess.Popen[str]]:
    process = subprocess.Popen(
        [str(simulator_binary), "0", str(simulator_state)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        yield process
    finally:
        process.terminate()
        _, sanitizer_report = process.communicate(timeout=10)
    assert sanitizer_report == ""


@pytest.fixture
def simulator_port(simulator_process: subprocess.Popen[str]) -> int:
    assert simulator_process.stdout is not None
    announcement = simulator_process.stdout.readline()
    return int(announcement.rsplit(":", 1)[1])
