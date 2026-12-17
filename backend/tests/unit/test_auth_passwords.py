"""Argon2id password hashing."""

from argon2 import PasswordHasher, Type

from qrza.modules.auth.service import passwords


async def test_hash_uses_the_decided_parameters() -> None:
    hashed = await passwords.hash_password("correct horse battery")
    assert hashed.startswith("$argon2id$v=19$m=65536,t=3,p=2$")
    assert "correct horse" not in hashed


async def test_verify_accepts_only_the_right_password() -> None:
    hashed = await passwords.hash_password("correct horse battery")
    assert await passwords.verify_password(hashed, "correct horse battery")
    assert not await passwords.verify_password(hashed, "correct horse batterY")
    assert not await passwords.verify_password("not-a-hash", "correct horse battery")


async def test_missing_hash_never_verifies() -> None:
    assert not await passwords.verify_password(None, "qrza-timing-equaliser")
    assert not await passwords.verify_password(None, "anything at all")


def test_hashes_with_other_parameters_need_rehash() -> None:
    weaker = PasswordHasher(time_cost=1, memory_cost=8192, parallelism=1, type=Type.ID)
    assert passwords.needs_rehash(weaker.hash("correct horse battery"))
    assert not passwords.needs_rehash(passwords.HASHER.hash("correct horse battery"))
    assert passwords.needs_rehash("garbage")
