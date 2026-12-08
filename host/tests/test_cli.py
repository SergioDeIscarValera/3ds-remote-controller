from importlib.metadata import version

import pytest

from rc3ds import cli


def test_version_names_the_installed_package(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as stopped:
        cli.main(["--version"])

    assert stopped.value.code == 0
    assert capsys.readouterr().out == f"rc3ds {version('rc3ds')}\n"
