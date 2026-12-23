"""The studio's own web server: who may ask it for what."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncGenerator, AsyncIterator, Mapping
from typing import Any

import pytest

from rc3ds.studio.web import File, OrderError, Web

HOST = "127.0.0.1"
KEY = "the key"
WITH_KEY = {"X-Rc3ds-Key": KEY}


async def parts() -> AsyncGenerator[bytes, None]:
    yield b"one part, "
    yield b"another"


async def carry_out(order: Mapping[str, Any]) -> Any:
    match order["do"]:
        case "add":
            return order["one"] + order["other"]
        case "film":
            return File("video/mp4", b"a film")
    raise OrderError("no such order")


@pytest.fixture
async def web() -> AsyncIterator[Web]:
    async with Web(parts, carry_out, KEY) as opened:
        await opened.open(HOST, 0)
        yield opened


async def ask(
    web: Web, start: str, headers: Mapping[str, str] = {}, body: bytes = b""
) -> tuple[str, str, bytes]:
    """The status, the head and the body of the answer."""
    lines = [f"{start} HTTP/1.1", f"Content-Length: {len(body)}"]
    lines += [f"{name}: {value}" for name, value in headers.items()]
    answer = await raw(web, "\r\n".join(lines).encode("latin-1") + b"\r\n\r\n" + body)
    head, _, content = answer.partition(b"\r\n\r\n")
    return head.decode().split("\r\n")[0].removeprefix("HTTP/1.1 "), head.decode(), content


async def raw(web: Web, request: bytes) -> bytes:
    reader, writer = await asyncio.open_connection(HOST, web.port)
    writer.write(request)
    async with asyncio.timeout(5):
        answer = await reader.read()
    writer.close()
    return answer


async def order(web: Web, told: object) -> tuple[str, str, bytes]:
    return await ask(web, "POST /order", WITH_KEY, json.dumps(told).encode())


async def test_the_page_needs_no_key_since_its_link_carries_it_out_of_sight(web: Web) -> None:
    status, head, page = await ask(web, "GET /")

    assert status == "200 OK"
    assert "text/html" in head
    assert b"studio.js" in page
    assert web.link(HOST) == f"http://{HOST}:{web.port}/#{KEY}"


@pytest.mark.parametrize(
    "name", ["studio.js", "studio.css", "chart.js", "pixels.js", "values.js", "variables.js"]
)
async def test_the_page_finds_all_its_files(web: Web, name: str) -> None:
    status, head, content = await ask(web, f"GET /{name}")

    assert status == "200 OK"
    assert ("text/css" if name.endswith("css") else "text/javascript") in head
    assert content


async def test_scripts_of_other_places_do_not_run_in_the_page(web: Web) -> None:
    _, head, _ = await ask(web, "GET /")

    assert "script-src 'self'" in head
    assert "nosniff" in head


@pytest.mark.parametrize("headers", [{}, {"X-Rc3ds-Key": "a guess"}, {"X-Rc3ds-Key": "\xf1"}])
@pytest.mark.parametrize("start", ["GET /live", "POST /order", "GET /elsewhere"])
async def test_without_the_key_nothing_is_told_nor_done(
    web: Web, start: str, headers: dict[str, str]
) -> None:
    status, _, content = await ask(web, start, headers, b'{"do": "add"}')

    assert status == "403 Forbidden"
    assert b"part" not in content


async def test_an_open_page_is_sent_what_there_is_to_see(web: Web) -> None:
    status, _, content = await ask(web, "GET /live", WITH_KEY)

    assert (status, content) == ("200 OK", b"one part, another")


async def test_an_order_is_carried_out(web: Web) -> None:
    status, head, content = await order(web, {"do": "add", "one": 1, "other": 2})

    assert status == "200 OK"
    assert "application/json" in head
    assert json.loads(content) == {"done": 3}


async def test_an_order_may_give_a_file(web: Web) -> None:
    _, head, content = await order(web, {"do": "film"})

    assert "video/mp4" in head
    assert content == b"a film"


async def test_an_order_that_fails_says_why(web: Web) -> None:
    _, _, content = await order(web, {"do": "dance"})

    assert json.loads(content) == {"error": "no such order"}


@pytest.mark.parametrize("body", [b"{", b"[1]"])
async def test_an_order_that_cannot_be_read_is_refused(web: Web, body: bytes) -> None:
    status, _, _ = await ask(web, "POST /order", WITH_KEY, body)

    assert status == "400 Bad Request"


@pytest.mark.parametrize(
    ("request_", "status"),
    [
        (b"nonsense\r\n\r\n", b"400"),
        (b"GET / HTTP/1.1\r\nContent-Length: many\r\n\r\n", b"400"),
        (b"POST /order HTTP/1.1\r\nContent-Length: 999999999\r\n\r\n", b"413"),
        (b"GET / HTTP/1.1\r\nX: " + b"x" * 40000 + b"\r\n\r\n", b"431"),
    ],
)
async def test_what_is_no_proper_request_is_refused(
    web: Web, request_: bytes, status: bytes
) -> None:
    assert (await raw(web, request_)).startswith(b"HTTP/1.1 " + status)
