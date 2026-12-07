import socket
import struct
import urllib.error
import urllib.request
from collections.abc import Iterator
from urllib.parse import urlsplit

import pytest

from rc3ds.bootstrap import CiaServer, local_address, qr_code

DATA = bytes(range(256)) * 1000


@pytest.fixture
def served() -> list[str]:
    return []


@pytest.fixture
def server(served: list[str]) -> Iterator[CiaServer]:
    with CiaServer(DATA, "rc3ds agent.cia", "127.0.0.1", 0, served.append) as running:
        yield running


def test_the_file_comes_whole_with_its_length(server: CiaServer, served: list[str]) -> None:
    with urllib.request.urlopen(server.url, timeout=5) as response:
        assert response.headers["Content-Length"] == str(len(DATA))
        assert response.read() == DATA

    assert server.wait(5)
    assert served == ["127.0.0.1"]


def test_the_url_names_the_file_safely(server: CiaServer) -> None:
    assert urlsplit(server.url).path == "/rc3ds%20agent.cia"


def test_any_other_path_is_not_found(server: CiaServer) -> None:
    with pytest.raises(urllib.error.HTTPError) as refused:
        urllib.request.urlopen(server.url.rsplit("/", 1)[0] + "/secret", timeout=5)

    assert refused.value.code == 404
    assert not server.wait(0.1)


def test_a_download_cut_short_does_not_count(served: list[str]) -> None:
    larger_than_any_socket_buffer = bytes(64 * 1024 * 1024)
    with CiaServer(larger_than_any_socket_buffer, "big.cia", "127.0.0.1", 0, served.append) as big:
        parts = urlsplit(big.url)
        with socket.create_connection((parts.hostname, parts.port), timeout=5) as client:
            client.sendall(f"GET {parts.path} HTTP/1.0\r\n\r\n".encode())
            client.recv(1024)
            client.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))

        assert not big.wait(0.5)
    assert served == []


def test_the_local_address_is_an_ipv4_address() -> None:
    assert socket.inet_aton(local_address())


def test_the_qr_code_holds_a_short_url_at_a_readable_size() -> None:
    code = qr_code("http://192.168.100.200:33301/rc3ds-agent.cia")

    assert code.error in {"M", "Q", "H"}
    assert code.version in range(1, 5)
