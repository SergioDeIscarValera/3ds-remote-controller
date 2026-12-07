"""Serves a CIA over HTTP for FBI's QR code install, the one install that needs no agent.

FBI (Remote Install, Scan QR Code) reads one URL per line, downloads each with a
plain GET that relies on Content-Length, and recognises a CIA by its contents.
It replaces an installed title with the same id without asking.
"""

from __future__ import annotations

import socket
import threading
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import TracebackType
from urllib.parse import quote

import segno

DEFAULT_PORT = 33301
_ROUTE_PROBE = ("192.0.2.1", 9)
_CHUNK_SIZE = 64 * 1024

Served = Callable[[str], None]


def local_address() -> str:
    """The address of the interface that leads to the rest of the network; sends nothing."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.connect(_ROUTE_PROBE)
        address: str = probe.getsockname()[0]
    return address


def qr_code(url: str) -> segno.QRCode:
    return segno.make(url, error="m")


class CiaServer:
    """Serves one file at one path until closed; other paths get 404."""

    def __init__(
        self,
        data: bytes,
        file_name: str,
        address: str,
        port: int = DEFAULT_PORT,
        on_served: Served | None = None,
    ) -> None:
        self._path = "/" + quote(file_name)
        self._served = threading.Event()
        self._http = ThreadingHTTPServer((address, port), self._handler(data, on_served))
        self._thread = threading.Thread(target=self._http.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        address, port = self._http.server_address[:2]
        return f"http://{address!s}:{port}{self._path}"

    def __enter__(self) -> CiaServer:
        self._thread.start()
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        self._http.shutdown()
        self._http.server_close()
        self._thread.join()

    def wait(self, timeout: float | None = None) -> bool:
        """True once a client has received the whole file."""
        return self._served.wait(timeout)

    def _handler(self, data: bytes, on_served: Served | None) -> type[BaseHTTPRequestHandler]:
        path, served = self._path, self._served

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                if self.path != path:
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                try:
                    for start in range(0, len(data), _CHUNK_SIZE):
                        self.wfile.write(data[start : start + _CHUNK_SIZE])
                    self.wfile.flush()
                except OSError:
                    return
                served.set()
                if on_served is not None:
                    on_served(self.client_address[0])

            def log_message(self, format: str, *args: object) -> None:
                """Requests are reported through on_served, not on stderr."""

        return Handler
