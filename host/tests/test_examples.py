from pathlib import Path

from rc3ds import golden, scenario
from rc3ds.scenario import Screenshot

DEMO_SCENARIOS = Path(__file__).resolve().parents[2] / "examples" / "probe-demo" / "scenarios"
SCREEN_SIZES = {"top": (400, 240), "bottom": (320, 240), "both": (400, 480)}


def test_the_demo_scenarios_read_and_their_golden_images_fit_their_screens() -> None:
    scenarios = scenario.load_all([DEMO_SCENARIOS])
    shots = [step for each in scenarios for step in each.steps if isinstance(step, Screenshot)]

    assert len(scenarios) == 3
    assert shots
    for shot in shots:
        image = golden.read_png(shot.expectation.golden.read_bytes(), str(shot.expectation.golden))
        assert (image.width, image.height) == SCREEN_SIZES[shot.screen]
