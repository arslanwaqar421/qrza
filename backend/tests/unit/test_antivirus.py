"""The clamd client, against a fake clamd on a local socket."""

import socket
import struct
import threading
from collections.abc import Iterator

import pytest

from qrza import worker
from qrza.core.antivirus import CHUNK_BYTES, ClamdScanner, ScanUnavailableError, verdict
from qrza.core.config import Environment, Settings


class FakeClamd:
    """Accepts one connection, reads an INSTREAM and answers ``reply``."""

    def __init__(self, reply: bytes) -> None:
        self.reply = reply
        self.command = b""
        self.received = b""
        self.chunks: list[int] = []
        self._server = socket.create_server(("127.0.0.1", 0))
        self.port = self._server.getsockname()[1]
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _read(self, conn: socket.socket, n: int) -> bytes:
        data = b""
        while len(data) < n:
            data += conn.recv(n - len(data))
        return data

    def _serve(self) -> None:
        conn, _ = self._server.accept()
        with conn:
            self.command = self._read(conn, len(b"zINSTREAM\0"))
            while True:
                (size,) = struct.unpack(">I", self._read(conn, 4))
                if size == 0:
                    break
                self.chunks.append(size)
                self.received += self._read(conn, size)
            conn.sendall(self.reply)

    def close(self) -> None:
        self._thread.join(5)
        self._server.close()


@pytest.fixture
def clamd(request: pytest.FixtureRequest) -> Iterator[FakeClamd]:
    fake = FakeClamd(request.param)
    yield fake
    fake.close()


@pytest.mark.parametrize("clamd", [b"stream: OK\0"], indirect=True)
def test_a_clean_file_is_streamed_in_chunks(clamd: FakeClamd) -> None:
    data = bytes(range(256)) * (CHUNK_BYTES // 128)  # two full chunks
    assert ClamdScanner("127.0.0.1", clamd.port, 5).scan(data) is None
    clamd.close()
    assert clamd.command == b"zINSTREAM\0"
    assert clamd.received == data
    assert clamd.chunks == [CHUNK_BYTES, CHUNK_BYTES]


@pytest.mark.parametrize("clamd", [b"stream: Eicar-Signature FOUND\0"], indirect=True)
def test_what_clamd_finds_is_named(clamd: FakeClamd) -> None:
    assert ClamdScanner("127.0.0.1", clamd.port, 5).scan(b"X5O!P%@AP") == "Eicar-Signature"


@pytest.mark.parametrize("clamd", [b"INSTREAM size limit exceeded. ERROR\0", b""], indirect=True)
def test_no_verdict_is_an_error_never_a_pass(clamd: FakeClamd) -> None:
    with pytest.raises(ScanUnavailableError):
        ClamdScanner("127.0.0.1", clamd.port, 5).scan(b"data")


def test_a_scanner_that_cannot_be_reached_is_an_error() -> None:
    with socket.create_server(("127.0.0.1", 0)) as taken:
        port = taken.getsockname()[1]
    with pytest.raises(ScanUnavailableError, match="ConnectionRefusedError"):
        ClamdScanner("127.0.0.1", port, 1).scan(b"data")


@pytest.mark.parametrize(
    ("reply", "found"),
    [
        (b"stream: OK\0", None),
        (b"stream: Win.Test.EICAR_HDB-1 FOUND\0", "Win.Test.EICAR_HDB-1"),
        (b"stream:  FOUND\0", "unknown"),
        (b"stream: " + b"A" * 300 + b" FOUND\0", "A" * 100),
    ],
)
def test_replies_are_read_strictly(reply: bytes, found: str | None) -> None:
    assert verdict(reply) == found


def test_a_scanner_is_made_only_with_a_host() -> None:
    local = Settings(environment=Environment.LOCAL, _env_file=None)  # type: ignore[call-arg]
    assert ClamdScanner.from_settings(local) is None
    configured = local.model_copy(update={"clamav_host": "clamav"})
    assert isinstance(ClamdScanner.from_settings(configured), ClamdScanner)


def test_the_check_retries_while_the_scanner_is_down() -> None:
    assert worker._check_retryable(ScanUnavailableError("TimeoutError"))
