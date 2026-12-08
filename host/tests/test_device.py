import pytest

from rc3ds.device import luma_version, model_name


@pytest.mark.parametrize(
    ("model", "name"), [(0, "3DS"), (1, "3DS XL"), (5, "New 2DS XL"), (9, "model 9")]
)
def test_names_the_model(model: int, name: str) -> None:
    assert model_name(model) == name


def test_unpacks_the_luma_version() -> None:
    assert luma_version(0x0D040000) == "13.4.0"
    assert luma_version(0x0D050100) == "13.5.1"


def test_a_missing_luma_version_says_so() -> None:
    assert luma_version(0) == "not detected"
