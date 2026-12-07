import os
from pathlib import Path

import pytest

from rc3ds import target

EXAMPLES = Path(__file__).resolve().parents[3] / "examples" / "probe-demo"
DEMO_CIA = EXAMPLES / "rc3ds-probe-demo.cia"
DEMO_SCENARIOS = EXAMPLES / "scenarios"


@pytest.fixture(scope="session")
def console() -> target.Target:
    """The console these tests run on, named by RC3DS_HOST so they never pick one by chance."""
    host = os.environ.get(target.HOST_VARIABLE)
    if not host:
        pytest.skip(f"set {target.HOST_VARIABLE} to the console to run the hardware tests on")
    if not DEMO_CIA.exists():
        pytest.skip(f"build the probe demo first: make -C {EXAMPLES} cia")
    return target.parse_host(host)
