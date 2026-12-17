"""Argon2id password hashing (64 MiB, 3 passes, 2 lanes).

Hashing is CPU- and memory-heavy, so it runs in a worker thread, and at most
``MAX_CONCURRENT_HASHES`` run at once so a burst of sign-ins cannot exhaust
memory. Passwords and hashes are never logged.
"""

import threading
from collections.abc import Callable
from functools import cache

from anyio import to_thread
from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

PASSWORD_MIN_LENGTH = 10
PASSWORD_MAX_LENGTH = 128

MEMORY_COST_KIB = 64 * 1024
TIME_COST = 3
PARALLELISM = 2
MAX_CONCURRENT_HASHES = 4

HASHER = PasswordHasher(
    time_cost=TIME_COST,
    memory_cost=MEMORY_COST_KIB,
    parallelism=PARALLELISM,
    hash_len=32,
    salt_len=16,
    type=Type.ID,
)

_slots = threading.BoundedSemaphore(MAX_CONCURRENT_HASHES)


def _limited[T](work: Callable[[], T]) -> Callable[[], T]:
    def run() -> T:
        with _slots:
            return work()

    return run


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


async def hash_password(password: str) -> str:
    return await to_thread.run_sync(_limited(lambda: HASHER.hash(password)))


async def verify_password(password_hash: str | None, password: str) -> bool:
    """True only for a real hash that matches; with no hash, a dummy verify still runs."""
    return await to_thread.run_sync(_limited(lambda: _verify(password_hash, password)))


def needs_rehash(password_hash: str) -> bool:
    """The stored hash was made with other parameters than today's."""
    try:
        return HASHER.check_needs_rehash(password_hash)
    except InvalidHashError:
        return True
