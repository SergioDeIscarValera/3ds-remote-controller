from pathlib import Path

from rc3ds.bench import TRANSFER_PATH, Result, measure_agent


async def test_a_run_against_the_agent_measures_every_step_and_cleans_up(
    simulator_port: int, simulator_state: Path
) -> None:
    (simulator_state / "sd" / "3ds" / "rc3ds").mkdir(parents=True, exist_ok=True)
    result = Result("test", 0, 1)

    await measure_agent(result, "127.0.0.1", simulator_port)

    assert sorted(result.samples) == [
        "connect",
        "device_info",
        "discover",
        "pull",
        "push",
        "request",
    ]
    assert all(len(values) == 1 and values[0] > 0 for values in result.samples.values())
    assert not (simulator_state / "sd" / TRANSFER_PATH.lstrip("/")).exists()
