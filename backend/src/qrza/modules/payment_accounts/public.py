"""Public interface of the payment_accounts module.

Other modules may import only from this file, never from payment_accounts.api,
.service, .domain or .repo. ``router`` serves /api/v1/payment-providers,
/api/v1/me/payment-accounts and the workspace routes for paying someone;
``PaymentCipher`` is built once at startup from QRZA_PAYMENT_ACCOUNT_KEYS,
QRZA_PAYMENT_ACCOUNT_KEY_ID and QRZA_PAYMENT_ACCOUNT_INDEX_KEY and kept on
``app.state.payment_cipher``. ``reencrypt_accounts``, ``report_reencryption`` and
``key_usage`` are for the worker's ``REENCRYPT_TASK`` and the ``qrza.cli`` commands that
move accounts to a new key.
"""

from qrza.modules.payment_accounts.api.routes import router
from qrza.modules.payment_accounts.service.crypto import PaymentCipher
from qrza.modules.payment_accounts.service.reencryption import (
    REENCRYPT_QUEUE,
    REENCRYPT_TASK,
    Reencrypted,
    key_usage,
    reencrypt_accounts,
    report_reencryption,
)

__all__ = [
    "REENCRYPT_QUEUE",
    "REENCRYPT_TASK",
    "PaymentCipher",
    "Reencrypted",
    "key_usage",
    "reencrypt_accounts",
    "report_reencryption",
    "router",
]
