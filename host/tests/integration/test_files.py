import errno
import os
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from rc3ds import session
from rc3ds.connection import Connection, RemoteError
from rc3ds.protocol.messages import (
    EntryKind,
    ErrorCode,
    FileReadRequest,
    FileReadResponse,
    FileWriteBeginRequest,
    FileWriteBeginResponse,
    FileWriteChunkRequest,
    FileWriteChunkResponse,
)
from rc3ds.sd_card import FILE_READ_CHUNK_SIZE, FILE_WRITE_CHUNK_SIZE, SdCard


@pytest.fixture(params=["simulator_port", "probe_port"], ids=["agent", "game"])
def port(request: pytest.FixtureRequest) -> int:
    """Whoever answers serves the card: the agent, or the game that runs."""
    served: int = request.getfixturevalue(request.param)
    return served


@pytest.fixture
async def connection(port: int) -> AsyncIterator[Connection]:
    async with await session.connect("127.0.0.1", port, "rc3ds tests") as opened:
        yield opened


@pytest.fixture
def card(connection: Connection) -> SdCard:
    return SdCard(connection)


@pytest.fixture
def sd(simulator_state: Path) -> Path:
    return simulator_state / "sd"


async def test_a_written_file_lands_on_the_card_byte_for_byte(card: SdCard, sd: Path) -> None:
    data = os.urandom(3 * FILE_WRITE_CHUNK_SIZE + 17)
    progress: list[int] = []
    await card.create_directory("/games")

    await card.write_file("/games/data.bin", data, lambda done, total: progress.append(done))

    assert (sd / "games" / "data.bin").read_bytes() == data
    assert progress[-1] == len(data)
    assert not list(sd.glob("3ds/*.rc3ds-part"))


async def test_writing_replaces_an_existing_file(card: SdCard, sd: Path) -> None:
    (sd / "save.bin").write_bytes(b"old contents that are longer")

    await card.write_file("/save.bin", b"new")

    assert (sd / "save.bin").read_bytes() == b"new"


async def test_an_empty_file_can_be_written_and_read(card: SdCard, sd: Path) -> None:
    await card.write_file("/empty", b"")

    assert (sd / "empty").read_bytes() == b""
    assert await card.read_file("/empty") == b""


async def test_a_read_returns_the_whole_file(card: SdCard, sd: Path) -> None:
    data = os.urandom(2 * FILE_READ_CHUNK_SIZE + 5)
    (sd / "big.bin").write_bytes(data)
    progress: list[tuple[int, int]] = []

    read = await card.read_file("/big.bin", lambda done, total: progress.append((done, total)))

    assert read == data
    assert progress[-1] == (len(data), len(data))


async def test_a_listing_names_files_and_directories(card: SdCard, sd: Path) -> None:
    (sd / "games").mkdir()
    (sd / "boot.firm").write_bytes(b"x" * 1234)

    entries = await card.list_directory("/")

    assert sorted((e.kind, e.size, e.name) for e in entries) == [
        (EntryKind.FILE, 1234, "boot.firm"),
        (EntryKind.DIRECTORY, 0, "3ds"),
        (EntryKind.DIRECTORY, 0, "games"),
    ]


async def test_a_listing_longer_than_one_frame_comes_in_pages(card: SdCard, sd: Path) -> None:
    folder = sd / "many"
    folder.mkdir()
    names = {f"{index:04d}-{'n' * 200}" for index in range(400)}
    for name in names:
        (folder / name).touch()

    entries = await card.list_directory("/many")

    assert {entry.name for entry in entries} == names


async def test_delete_removes_files_and_empty_directories(card: SdCard, sd: Path) -> None:
    (sd / "folder").mkdir()
    (sd / "file").touch()

    await card.delete_path("/file")
    await card.delete_path("/folder")

    assert [path.name for path in sd.iterdir()] == ["3ds"]


async def test_a_missing_file_reports_the_platform_error(card: SdCard) -> None:
    with pytest.raises(RemoteError) as refused:
        await card.read_file("/nothing/here")

    assert refused.value.code is ErrorCode.OPERATION_FAILED
    assert refused.value.platform_result == errno.ENOENT


async def test_reading_a_directory_reports_it_is_one(card: SdCard, sd: Path) -> None:
    (sd / "saves").mkdir()

    with pytest.raises(RemoteError) as refused:
        await card.read_file("/saves")

    assert refused.value.platform_result == errno.EISDIR


async def test_a_read_from_past_the_end_gives_the_size_and_no_data(
    connection: Connection, sd: Path
) -> None:
    (sd / "small.bin").write_bytes(b"12345")

    reply = await connection.request(FileReadRequest("/small.bin", 9, 4), FileReadResponse)

    assert reply.file_size == 5
    assert reply.data == b""


async def test_a_path_outside_the_card_is_refused(card: SdCard, simulator_state: Path) -> None:
    (simulator_state / "secret").write_text("not on the card")

    for attempt in ("/../secret", "relative", "/a\\b", "sdmc:/x"):
        with pytest.raises(RemoteError) as refused:
            await card.read_file(attempt)
        assert refused.value.code is ErrorCode.INVALID_ARGUMENT


async def test_a_dropped_connection_leaves_no_partial_file(
    port: int, connection: Connection, sd: Path
) -> None:
    await connection.request(FileWriteBeginRequest("/half.bin", 10), FileWriteBeginResponse)
    await connection.request(FileWriteChunkRequest(b"12345"), FileWriteChunkResponse)
    await connection.close()

    async with await session.connect("127.0.0.1", port, "rc3ds tests") as fresh:
        entries = await SdCard(fresh).list_directory("/")

    assert [entry.name for entry in entries] == ["3ds"]
    assert [path.name for path in sd.iterdir()] == ["3ds"]
