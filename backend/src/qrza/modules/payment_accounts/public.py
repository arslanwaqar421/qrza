"""Public interface of the payment_accounts module.

Other modules may import only from this file, never from payment_accounts.api,
.service, .domain or .repo. ``router`` serves /api/v1/payment-providers,
/api/v1/me/payment-accounts and the workspace routes for paying someone;
``PaymentCipher`` is built once at startup from QRZA_PAYMENT_ACCOUNT_KEYS,
QRZA_PAYMENT_ACCOUNT_KEY_ID and QRZA_PAYMENT_ACCOUNT_INDEX_KEY and kept on
``app.state.payment_cipher``.
"""

from qrza.modules.payment_accounts.api.routes import router
from qrza.modules.payment_accounts.service.crypto import PaymentCipher

__all__ = ["PaymentCipher", "router"]
