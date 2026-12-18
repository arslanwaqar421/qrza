"""Argon2id password hashing (64 MiB, 3 passes, 2 lanes).

Hashing is CPU- and memory-heavy, so it runs in a worker thread. A thread is only
taken once the request holds one of ``PasswordWork``'s slots, acquired on the
event loop: a burst of sign-ins then queues on the loop instead of filling the
thread pool that every other blocking call shares, and a request that waits too
long for a slot is refused (503) rather than piling up.

Passwords are NFKC-normalised before hashing and verifying, so the same password
typed on another keyboard or OS (composed or decomposed accents, full-width
digits, ligatures) still matches. Passwords and hashes are never logged.
"""

import asyncio
import unicodedata
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from functools import cache

from anyio import to_thread
from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from qrza.modules.auth.domain.errors import PasswordHashingBusyError

# Counted after NFKC normalisation.
PASSWORD_MIN_LENGTH = 10
PASSWORD_MAX_LENGTH = 128

MEMORY_COST_KIB = 64 * 1024
TIME_COST = 3
PARALLELISM = 2

HASHER = PasswordHasher(
    time_cost=TIME_COST,
    memory_cost=MEMORY_COST_KIB,
    parallelism=PARALLELISM,
    hash_len=32,
    salt_len=16,
    type=Type.ID,
)


def normalise_password(password: str) -> str:
    return unicodedata.normalize("NFKC", password)


@cache
def _dummy_hash() -> str:
    """A hash of nothing in particular, verified when there is no real one, so an
    unknown email costs as much time as a wrong password."""
    return HASHER.hash("qrza-timing-equaliser")


def _verify(password_hash: str | None, password: str) -> bool:
    try:
        return HASHER.verify(password_hash or _dummy_hash(), password) and bool(password_hash)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


class PasswordWork:
    """At most ``slots`` hashes at once in this process; waiting longer than
    ``wait_seconds`` for a slot raises ``PasswordHashingBusyError``.

    Create it inside the event loop that uses it (the app's lifespan does).
    """

    def __init__(self, slots: int, wait_seconds: float) -> None:
        if slots < 1 or wait_seconds <= 0:
            raise ValueError("slots must be at least 1 and wait_seconds positive")
        self._slots = asyncio.Semaphore(slots)
        self._wait_seconds = wait_seconds

    @asynccontextmanager
    async def slot(self) -> AsyncIterator[None]:
        try:
            async with asyncio.timeout(self._wait_seconds):
                await self._slots.acquire()
        except TimeoutError:
            raise PasswordHashingBusyError from None
        try:
            yield
        finally:
            self._slots.release()

    async def _run[T](self, work: Callable[[], T]) -> T:
        async with self.slot():
            # Not abandoned on cancellation, so the slot is held until the thread ends.
            return await to_thread.run_sync(work)

    async def hash(self, password: str) -> str:
        normalised = normalise_password(password)
        return await self._run(lambda: HASHER.hash(normalised))

    async def verify(self, password_hash: str | None, password: str) -> bool:
        """True only for a real hash that matches; with no hash, a dummy verify still runs."""
        normalised = normalise_password(password)
        return await self._run(lambda: _verify(password_hash, normalised))


def needs_rehash(password_hash: str) -> bool:
    """The stored hash was made with other parameters than today's."""
    try:
        return HASHER.check_needs_rehash(password_hash)
    except InvalidHashError:
        return True
