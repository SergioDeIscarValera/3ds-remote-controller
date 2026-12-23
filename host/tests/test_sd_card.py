from collections.abc import Callable, Iterable
from typing import Any, cast

import pytest

from rc3ds.connection import Connection, RemoteError
from rc3ds.protocol.codec import Message
from rc3ds.protocol.messages import ErrorCode, FileReadRequest, FileReadResponse
from rc3ds.sd_card import SdCard, TransferError


class FakeConnection:
    """Answers each request with what it is told to, and keeps what it was asked."""

    def __init__(self, answer: Callable[[Message], Message]) -> None:
        self._answer = answer
        self.asked: list[Message] = []

    async def request(self, message: Message, reply_type: Any, *, timeout: float = 0) -> Message:
        self.asked.append(message)
        return self._answer(message)

    async def pipeline(
        self,
        requests: Iterable[Message],
        reply_type: Any,
        on_reply: Callable[[Any], None],
        *,
        timeout: float = 0,
    ) -> None:
        for message in requests:
            on_reply(await self.request(message, reply_type))


def card_of(connection: FakeConnection) -> SdCard:
    return SdCard(cast(Connection, connection))


def serving(content: bytes, most: int) -> Callable[[Message], Message]:
    """A console that gives at most so many bytes at once, whatever it is asked for."""

    def answer(message: Message) -> Message:
        assert isinstance(message, FileReadRequest)
        end = message.offset + min(message.length, most)
        return FileReadResponse(len(content), content[message.offset : end])

    return answer


async def test_a_read_goes_at_the_pace_of_what_the_console_gives_at_once() -> None:
    content = bytes(range(250))
    connection = FakeConnection(serving(content, most=100))

    assert await card_of(connection).read_file("/f") == content

    asked = [(m.offset, m.length) for m in connection.asked if isinstance(m, FileReadRequest)]
    assert asked[1:] == [(100, 100), (200, 100)]


async def test_a_file_that_grows_while_it_is_read_is_not_trusted() -> None:
    sizes = iter([200, 220])

    def answer(message: Message) -> Message:
        return FileReadResponse(next(sizes), bytes(100))

    with pytest.raises(TransferError, match="changed while it was read"):
        await card_of(FakeConnection(answer)).read_file("/log")


async def test_a_console_that_gives_nothing_of_a_file_ends_the_read() -> None:
    connection = FakeConnection(lambda _: FileReadResponse(10, b""))

    with pytest.raises(TransferError, match="expected 10 bytes, received none"):
        await card_of(connection).read_file("/f")


async def test_a_game_with_a_probe_of_before_says_what_to_do() -> None:
    def answer(message: Message) -> Message:
        raise RemoteError(ErrorCode.UNKNOWN_TYPE, "unknown request")

    card = card_of(FakeConnection(answer))

    for work in (card.read_file("/f"), card.write_file("/f", b"x"), card.list_directory("/")):
        with pytest.raises(RemoteError, match="build the game again"):
            await work


@pytest.mark.parametrize(
    ("result", "said"),
    [
        (0, "operation_failed: no"),
        (0xC8804478, "operation_failed: no (nothing is there with that name, 0xC8804478)"),
        (0xC8804400, "operation_failed: no (0xC8804400)"),
    ],
)
def test_an_error_tells_what_the_result_of_the_console_means(result: int, said: str) -> None:
    assert str(RemoteError(ErrorCode.OPERATION_FAILED, "no", result)) == said
