"""Moving every payment account to the current key after a rotation (#202).

Run by hand (``qrza.cli reencrypt-payment-accounts``; docs/runbooks/key-rotation.md)
as the ``qrza.reencrypt_payment_accounts`` task. Accounts sealed with another key are
opened with it and sealed again with the current one, a batch per transaction. A run
that stops keeps its finished batches and the next one takes up the rest; two at once
are safe, as an account is only swapped while it still has the key it was read under.

An account that does not open (its key is not in the ring, or the data was changed) is
left as it is and reported as an error. Logs and alerts carry key ids and counts only.
"""

import uuid
from collections import Counter
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from qrza.core.db import TenantContext, tenant_session
from qrza.core.logging import get_logger
from qrza.core.telemetry import alert
from qrza.modules.payment_accounts.repo import reencryption as repo
from qrza.modules.payment_accounts.service.crypto import (
    IBAN,
    NUMBER,
    PaymentCipher,
    UndecryptableError,
)

REENCRYPT_TASK = "qrza.reencrypt_payment_accounts"
REENCRYPT_QUEUE = "scheduled"
# Accounts per transaction: short enough that an owner's edit never waits long.
REENCRYPT_BATCH = 200

log = get_logger(__name__)

Sessions = async_sessionmaker[AsyncSession]


@dataclass(frozen=True, slots=True)
class Reencrypted:
    """What one run did. ``unreadable`` and ``left`` count accounts per key id: those
    that did not open, and all those still sealed with an older key afterwards."""

    key_id: int
    resealed: int
    unreadable: dict[int, int]
    left: dict[int, int]


async def key_usage(sessions: Sessions) -> dict[int, int]:
    """How many accounts each key id seals."""
    async with tenant_session(sessions, TenantContext()) as session:
        return await repo.key_usage(session)


def _reseal(cipher: PaymentCipher, old: repo.SealedAccount) -> tuple[bytes, bytes | None]:
    def again(blob: bytes, field: str) -> bytes:
        value = cipher.decrypt(
            blob, owner=old.user_id, account_id=old.id, field=field, key_id=old.key_id
        )
        return cipher.encrypt(value, owner=old.user_id, account_id=old.id, field=field)

    number = again(old.account_number_ct, NUMBER)
    return number, again(old.iban_ct, IBAN) if old.iban_ct is not None else None


async def reencrypt_accounts(
    sessions: Sessions, cipher: PaymentCipher, *, batch: int = REENCRYPT_BATCH
) -> Reencrypted:
    resealed = 0
    unreadable: Counter[int] = Counter()
    after: uuid.UUID | None = None
    while True:
        moved = 0
        async with tenant_session(sessions, TenantContext()) as session:
            accounts = await repo.not_sealed_with(session, cipher.key_id, after, batch)
            for account in accounts:
                try:
                    number_ct, iban_ct = _reseal(cipher, account)
                except UndecryptableError:
                    unreadable[account.key_id] += 1
                    continue
                moved += await repo.reseal(
                    session, account, key_id=cipher.key_id, number_ct=number_ct, iban_ct=iban_ct
                )
        resealed += moved
        if not accounts:
            break
        after = accounts[-1].id
    usage = await key_usage(sessions)
    left = {key_id: n for key_id, n in usage.items() if key_id != cipher.key_id}
    return Reencrypted(cipher.key_id, resealed, dict(unreadable), left)


def report_reencryption(done: Reencrypted) -> None:
    """Log the result; alert when an older key is still needed."""
    if not done.left:
        log.info("payment_accounts_reencrypted", key_id=done.key_id, resealed=done.resealed)
        return
    log.error(
        "payment_accounts_reencryption_incomplete",
        key_id=done.key_id,
        resealed=done.resealed,
        unreadable=done.unreadable,
        left=done.left,
    )
    keys = ", ".join(str(key_id) for key_id in sorted(done.left))
    alert(
        f"payment account re-encryption: {sum(done.left.values())} account(s) still on key"
        f" {keys}, {sum(done.unreadable.values())} of them unreadable"
    )
