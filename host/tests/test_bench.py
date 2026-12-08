from pathlib import Path

import pytest

from rc3ds.bench import MEASURES, Result, compare, main, report


def _result(build: int, **samples: list[float]) -> Result:
    return Result("0.1.1", build, 3, dict(samples))


def test_a_result_survives_its_json() -> None:
    result = _result(333, screenshot=[190.0, 185.5], game_heap_used=[2048.0])

    assert Result.from_json(result.to_json()) == result


def test_the_report_lists_median_fastest_and_slowest_in_measure_order() -> None:
    result = _result(333, input=[130.0, 120.0, 140.0], connect=[12.0, 9.5, 30.0])

    lines = report(result).splitlines()

    assert lines[0] == "rc3ds 0.1.1, agent build 333, 3 runs"
    assert lines[4] == f"| connect | ms | 12.0 | 9.5 | 30.0 | {MEASURES['connect'].meaning} |"
    assert lines[5] == f"| input | ms | 130 | 120 | 140 | {MEASURES['input'].meaning} |"
    assert len(lines) == 6


def test_the_comparison_gives_the_change_of_the_medians() -> None:
    before = _result(333, launch=[3000.0, 3100.0, 2900.0], game_cpu=[0.0])
    after = _result(360, launch=[1500.0, 1400.0, 1600.0], game_cpu=[0.0], push=[1.0])

    lines = compare(before, after).splitlines()

    assert "agent build 333" in lines[0]
    assert "agent build 360" in lines[0]
    assert "| launch | ms | 3,000 | 1,500 | -50% |" in lines
    assert "| game_cpu | us | 0.0 | 0.0 | n/a |" in lines
    assert not any(line.startswith("| push ") for line in lines)


def test_compare_reads_two_saved_results(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    before, after = tmp_path / "before.json", tmp_path / "after.json"
    before.write_text(_result(333, request=[10.0]).to_json())
    after.write_text(_result(360, request=[5.0]).to_json())

    assert main(["--compare", str(before), str(after)]) == 0
    assert "| request | ms | 10.0 | 5.0 | -50% |" in capsys.readouterr().out


def test_without_a_game_or_results_there_is_nothing_to_measure() -> None:
    with pytest.raises(SystemExit):
        main([])
