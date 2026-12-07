import re
import struct
import zlib
from pathlib import Path

import pytest

from rc3ds.golden import (
    Allowance,
    Expectation,
    GoldenError,
    GoldenMismatchError,
    Region,
    check,
    compare,
    difference_image,
    parse_allowance,
    parse_region,
    read_png,
    side_files,
)
from rc3ds.screens import Image, png

DATA = Path(__file__).parent / "data" / "golden"
WIDTH, HEIGHT = 37, 23


def flat(width: int, height: int, colour: tuple[int, int, int] = (10, 20, 30)) -> Image:
    return Image(width, height, bytes(colour) * (width * height))


def painted(image: Image, x: int, y: int, colour: tuple[int, int, int]) -> Image:
    rgb = bytearray(image.rgb)
    start = (y * image.width + x) * 3
    rgb[start : start + 3] = bytes(colour)
    return Image(image.width, image.height, bytes(rgb))


def chunk(kind: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))


def png_with(header: tuple[int, int, int, int, int], rows: bytes) -> bytes:
    width, height, depth, colour, interlace = header
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, depth, colour, 0, 0, interlace))
        + chunk(b"IDAT", zlib.compress(rows))
        + chunk(b"IEND", b"")
    )


@pytest.mark.parametrize(
    ("name", "made_by"),
    [("every-filter", "ffmpeg -pred mixed: filters 0 to 4"), ("with-alpha", "Pillow, RGBA")],
)
def test_pngs_from_other_encoders_read_back_exactly(name: str, made_by: str) -> None:
    image = read_png((DATA / f"{name}.png").read_bytes())

    assert (image.width, image.height) == (WIDTH, HEIGHT), made_by
    assert image.rgb == (DATA / f"{name}.rgb").read_bytes(), made_by


def test_the_png_rc3ds_writes_reads_back() -> None:
    image = Image(3, 2, bytes(range(18)))

    assert read_png(png(image)) == image


def test_the_image_data_may_span_several_chunks() -> None:
    data = png(Image(2, 2, bytes(range(12))))
    compressed = zlib.compress(b"\x00" + bytes(range(6)) + b"\x00" + bytes(range(6, 12)))
    split = (
        data[:33]
        + chunk(b"IDAT", compressed[:5])
        + chunk(b"tEXt", b"Comment\x00made by hand")
        + chunk(b"IDAT", compressed[5:])
        + chunk(b"IEND", b"")
    )

    assert read_png(split).rgb == bytes(range(12))


@pytest.mark.parametrize(
    ("data", "complaint"),
    [
        (b"GIF89a", "is not a PNG file"),
        (png_with((1, 1, 16, 2, 0), b"\x00" + bytes(6)), "not an 8-bit RGB or RGBA PNG"),
        (png_with((1, 1, 8, 3, 0), b"\x00\x00"), "not an 8-bit RGB or RGBA PNG"),
        (png_with((1, 1, 8, 2, 1), b"\x00" + bytes(3)), "not an 8-bit RGB or RGBA PNG"),
        (png_with((2, 1, 8, 2, 0), b"\x00" + bytes(3)), "holds 4 bytes of rows, not 7"),
        (png_with((1, 1, 8, 2, 0), b"\x05" + bytes(3)), "uses filter 5 on row 0"),
        (png(flat(2, 2))[:-12], "damaged or incomplete PNG"),
    ],
)
def test_what_is_not_a_readable_golden_image_is_refused(data: bytes, complaint: str) -> None:
    with pytest.raises(GoldenError, match=complaint):
        read_png(data, "golden.png")


def test_damaged_image_data_is_refused() -> None:
    header = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    data = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", b"junk")
    data += chunk(b"IEND", b"")

    with pytest.raises(GoldenError, match="damaged image data"):
        read_png(data)


def test_the_same_image_matches_with_nothing_different() -> None:
    result = compare(flat(4, 3), flat(4, 3))

    assert result.matches
    assert (result.compared, result.different, result.largest) == (12, 0, 0)


def test_any_difference_fails_by_default() -> None:
    result = compare(painted(flat(4, 3), 1, 2, (11, 20, 30)), flat(4, 3))

    assert not result.matches
    assert (result.different, result.largest, result.allowed) == (1, 1, 0)


def test_a_tolerance_allows_small_differences_per_channel() -> None:
    actual = painted(painted(flat(4, 3), 0, 0, (18, 20, 30)), 3, 2, (10, 29, 30))

    result = compare(actual, flat(4, 3), tolerance=8)

    assert (result.different, result.largest) == (1, 9)


def test_a_count_or_a_share_of_pixels_may_differ() -> None:
    actual = painted(painted(flat(10, 10), 0, 0, (0, 0, 0)), 9, 9, (0, 0, 0))

    assert compare(actual, flat(10, 10), allowance=Allowance(count=2)).matches
    assert not compare(actual, flat(10, 10), allowance=Allowance(count=1)).matches
    assert compare(actual, flat(10, 10), allowance=Allowance(percent=2)).matches
    assert not compare(actual, flat(10, 10), allowance=Allowance(percent=1.5)).matches


def test_regions_left_out_are_not_compared() -> None:
    actual = painted(painted(flat(10, 10), 2, 3, (0, 0, 0)), 9, 9, (0, 0, 0))

    result = compare(actual, flat(10, 10), ignore=[Region(0, 0, 5, 5), Region(2, 2, 2, 2)])

    assert result.compared == 75
    assert result.different == 1


def test_images_of_other_sizes_are_refused() -> None:
    with pytest.raises(GoldenError, match="the golden image is 4x3, the screenshot 3x4"):
        compare(flat(3, 4), flat(4, 3))


def test_the_difference_image_dims_the_screenshot_and_marks_differences_in_red() -> None:
    actual = painted(painted(flat(3, 1, (90, 60, 30)), 0, 0, (99, 60, 30)), 2, 0, (91, 60, 30))

    shown = difference_image(actual, flat(3, 1, (90, 60, 30)), tolerance=1)

    assert shown.rgb == bytes((255, 0, 0, 30, 20, 10, 30, 20, 10))


@pytest.mark.parametrize(
    ("text", "region"),
    [("0,0,400,16", Region(0, 0, 400, 16)), (" 10,20,30,40 ", Region(10, 20, 30, 40))],
)
def test_a_region_reads_as_x_y_width_height(text: str, region: Region) -> None:
    assert parse_region(text) == region
    assert str(region) == text.strip()


@pytest.mark.parametrize("text", ["1,2,3", "a,b,c,d", "1,2,3,4,5", "-1,0,4,4"])
def test_a_region_that_is_not_four_numbers_is_refused(text: str) -> None:
    with pytest.raises(GoldenError, match="is not X,Y,WIDTH,HEIGHT"):
        parse_region(text)


@pytest.mark.parametrize(
    ("text", "allowed_of_1000"),
    [("25", 25), ("0", 0), ("0.5%", 5), ("100%", 1000)],
)
def test_an_allowance_is_a_count_or_a_share(text: str, allowed_of_1000: int) -> None:
    allowance = parse_allowance(text)

    assert allowance.of(1000) == allowed_of_1000
    assert str(allowance) == text


@pytest.mark.parametrize(
    ("text", "complaint"),
    [("lots", "not a number of pixels"), ("-3", "not a number of pixels"), ("101%", "more than")],
)
def test_an_allowance_that_cannot_be_read_is_refused(text: str, complaint: str) -> None:
    with pytest.raises(GoldenError, match=complaint):
        parse_allowance(text)


def test_a_failure_leaves_its_files_beside_the_golden_image() -> None:
    assert side_files(Path("goldens/title.png")) == (
        Path("goldens/title.actual.png"),
        Path("goldens/title.diff.png"),
    )


def test_a_comparison_says_how_far_the_screenshot_is_from_the_golden_image() -> None:
    actual = painted(flat(4, 3), 1, 1, (99, 20, 30))

    assert str(compare(actual, flat(4, 3))) == (
        "1 of 12 pixels differ, 0 allowed; the largest channel difference is 89"
    )
    assert str(compare(actual, flat(4, 3), tolerance=8, allowance=Allowance(count=2))) == (
        "1 of 12 pixels differ by more than 8, 2 allowed; the largest channel difference is 89"
    )


def test_a_missing_golden_image_is_refused_unless_recorded(tmp_path: Path) -> None:
    golden = tmp_path / "goldens" / "title.png"

    with pytest.raises(GoldenError, match=r"title\.png does not exist; --update records"):
        check(flat(4, 3), Expectation(golden))

    assert check(flat(4, 3), Expectation(golden), update=True) == f"recorded {golden} (4x3)"
    assert read_png(golden.read_bytes()) == flat(4, 3)


def test_a_mismatch_leaves_the_screenshot_and_its_differences_beside_the_golden(
    tmp_path: Path,
) -> None:
    golden = tmp_path / "title.png"
    golden.write_bytes(png(flat(4, 3)))
    actual = painted(flat(4, 3), 3, 0, (0, 0, 0))
    actual_file, diff_file = side_files(golden)

    with pytest.raises(
        GoldenMismatchError, match=f"1 of 12 pixels differ.*see {re.escape(str(actual_file))}"
    ):
        check(actual, Expectation(golden))

    assert read_png(actual_file.read_bytes()) == actual
    assert read_png(diff_file.read_bytes()) == difference_image(actual, flat(4, 3))
    assert read_png(golden.read_bytes()) == flat(4, 3)


def test_a_match_clears_what_an_earlier_mismatch_left(tmp_path: Path) -> None:
    golden = tmp_path / "title.png"
    golden.write_bytes(png(flat(4, 3)))
    with pytest.raises(GoldenMismatchError):
        check(painted(flat(4, 3), 0, 0, (0, 0, 0)), Expectation(golden))

    told = check(flat(4, 3), Expectation(golden))

    assert told == f"matches {golden}: 0 of 12 pixels differ, 0 allowed; " + (
        "the largest channel difference is 0"
    )
    assert not any(left.exists() for left in side_files(golden))


def test_the_expectation_carries_the_tolerance_allowance_and_regions(tmp_path: Path) -> None:
    golden = tmp_path / "title.png"
    golden.write_bytes(png(flat(10, 10)))
    actual = painted(painted(flat(10, 10), 1, 1, (14, 20, 30)), 8, 8, (0, 0, 0))
    actual = painted(actual, 9, 0, (0, 0, 0))

    loose = Expectation(golden, 4, Allowance(count=1), (Region(8, 8, 2, 2),))

    assert check(actual, loose).startswith(f"matches {golden}: 1 of 96 pixels differ by more")
    with pytest.raises(GoldenMismatchError):
        check(actual, Expectation(golden, 4, None, (Region(8, 8, 2, 2),)))


@pytest.mark.parametrize("golden_size", [(4, 3), (5, 5)])
def test_an_update_replaces_a_golden_image_that_does_not_match(
    tmp_path: Path, golden_size: tuple[int, int]
) -> None:
    golden = tmp_path / "title.png"
    golden.write_bytes(png(flat(*golden_size, (0, 0, 0))))

    told = check(flat(4, 3), Expectation(golden), update=True)

    assert told.startswith(f"updated {golden} (4x3)")
    assert read_png(golden.read_bytes()) == flat(4, 3)
    assert not any(left.exists() for left in side_files(golden))


def test_a_golden_image_of_another_size_is_refused_without_an_update(tmp_path: Path) -> None:
    golden = tmp_path / "title.png"
    golden.write_bytes(png(flat(5, 5)))

    with pytest.raises(GoldenError, match="the golden image is 5x5, the screenshot 4x3"):
        check(flat(4, 3), Expectation(golden))
