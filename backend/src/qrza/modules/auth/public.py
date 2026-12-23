"""Public interface of the auth module.

Other modules may import only from this file, never from auth.api, .service,
.domain or .repo. Routes that need a signed-in caller depend on ``require_user``
(or annotate a parameter with ``CurrentUser``) and get an ``AuthenticatedUser``.
The caller's own profile is read only here (``get_own_profile``), one type and
one query for sign-in, token checks and GET /me. ``signed_in_recently`` tells
whether the caller's session began with a sign-in a few minutes ago, for reads
that need re-authentication.
"""

from qrza.modules.auth.api.dependencies import CurrentUser, require_user
from qrza.modules.auth.api.routes import router
from qrza.modules.auth.domain.model import AuthenticatedUser
from qrza.modules.auth.repo.accounts import OwnProfile
from qrza.modules.auth.service.accounts import get_own_profile, signed_in_recently
from qrza.modules.auth.service.breached import NoBreachCheck, PwnedPasswordsRange
from qrza.modules.auth.service.passwords import PasswordWork

__all__ = [
    "AuthenticatedUser",
    "CurrentUser",
    "NoBreachCheck",
    "OwnProfile",
    "PasswordWork",
    "PwnedPasswordsRange",
    "get_own_profile",
    "require_user",
    "router",
    "signed_in_recently",
]
