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
def simulator_port(simulator_binary: Path) -> Iterator[int]:
    process = subprocess.Popen(
        [str(simulator_binary), "0"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
    )
    assert process.stdout is not None
    announcement = process.stdout.readline()
    try:
        yield int(announcement.rsplit(":", 1)[1])
    finally:
        process.terminate()
        _, sanitizer_report = process.communicate(timeout=10)
    assert sanitizer_report == ""
