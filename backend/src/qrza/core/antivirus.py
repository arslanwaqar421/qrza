"""Virus scanning with a self-hosted ClamAV daemon (clamd), over TCP.

``ClamdScanner.scan`` streams the bytes with clamd's INSTREAM command and
returns the name of what it found, or None when the file is clean. Anything
else (no answer, a timeout, an error reply) raises ``ScanUnavailableError``,
so a file is never let through unscanned: the file check retries later and the
file stays unserved meanwhile. The bytes are never logged.
"""

import socket
import struct
from typing import Protocol

from qrza.core.config import Settings

# clamd reads a stream in chunks; each is sent with its length first.
CHUNK_BYTES = 64 * 1024
# The most of clamd's reply that is read; a real one is a short line.
REPLY_MAX_BYTES = 4096
SIGNATURE_MAX_LENGTH = 100


class ScanUnavailableError(RuntimeError):
    """The scanner did not give a verdict; try again later."""


class Scanner(Protocol):
    def scan(self, data: bytes) -> str | None:
        """What was found in ``data`` (a signature name), or None when clean."""


def _reply(conn: socket.socket) -> bytes:
    reply = b""
    while not reply.endswith(b"\0") and len(reply) < REPLY_MAX_BYTES:
        chunk = conn.recv(REPLY_MAX_BYTES - len(reply))
        if not chunk:
            break
        reply += chunk
    return reply


def verdict(reply: bytes) -> str | None:
    """clamd's INSTREAM answer: None for 'stream: OK', the signature for
    'stream: <name> FOUND'; anything else raises ``ScanUnavailableError``."""
    line = reply.rstrip(b"\0").decode("utf-8", "replace").strip()
    if line == "stream: OK":
        return None
    if line.startswith("stream: ") and line.endswith(" FOUND"):
        name = line[len("stream: ") : -len(" FOUND")].strip()
        return (name or "unknown")[:SIGNATURE_MAX_LENGTH]
    raise ScanUnavailableError("clamd gave no verdict")


class ClamdScanner:
    def __init__(self, host: str, port: int, timeout: float) -> None:
        self._address = (host, port)
        self._timeout = timeout

    @classmethod
    def from_settings(cls, settings: Settings) -> "ClamdScanner | None":
        if settings.clamav_host is None:
            return None
        return cls(settings.clamav_host, settings.clamav_port, settings.clamav_timeout_seconds)

    def scan(self, data: bytes) -> str | None:
        try:
            with socket.create_connection(self._address, timeout=self._timeout) as conn:
                conn.sendall(b"zINSTREAM\0")
                for start in range(0, len(data), CHUNK_BYTES):
                    chunk = data[start : start + CHUNK_BYTES]
                    conn.sendall(struct.pack(">I", len(chunk)) + chunk)
                conn.sendall(struct.pack(">I", 0))
                reply = _reply(conn)
        except OSError as error:
            raise ScanUnavailableError(type(error).__name__) from None
        return verdict(reply)
