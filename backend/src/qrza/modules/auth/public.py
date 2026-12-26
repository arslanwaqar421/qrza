"""Public interface of the auth module.

Other modules may import only from this file, never from auth.api, .service,
.domain or .repo. Routes that need a signed-in caller depend on ``require_user``
(or annotate a parameter with ``CurrentUser``) and get an ``AuthenticatedUser``.
The caller's own profile is read only here (``get_own_profile``), one type and
one query for sign-in, token checks and GET /me. ``signed_in_recently`` tells
whether the caller's session began with a sign-in a few minutes ago, for reads
that need re-authentication. ``deactivate`` deactivates the caller's own account
(OpenBalancesError or AccountNotActiveError when it cannot) and ``request_deletion``
asks for it to be deleted in 30 days (also ReauthenticationRequiredError or
OwnsActiveWorkspaceError). ``google_sign_in`` builds
Google sign-in from the settings (None when it is off) for ``app.state.google``.
"""

from qrza.modules.auth.api.dependencies import CurrentUser, mailer, require_user
from qrza.modules.auth.api.routes import router
from qrza.modules.auth.domain.errors import (
    AccountNotActiveError,
    OpenBalancesError,
    OwnsActiveWorkspaceError,
    ReauthenticationRequiredError,
)
from qrza.modules.auth.domain.model import AuthenticatedUser
from qrza.modules.auth.repo.accounts import OwnProfile
from qrza.modules.auth.service.accounts import (
    deactivate,
    get_own_profile,
    request_deletion,
    signed_in_recently,
)
from qrza.modules.auth.service.google import from_settings as google_sign_in
from qrza.modules.auth.service.passwords import PasswordWork

__all__ = [
    "AccountNotActiveError",
    "AuthenticatedUser",
    "CurrentUser",
    "OpenBalancesError",
    "OwnProfile",
    "OwnsActiveWorkspaceError",
    "PasswordWork",
    "ReauthenticationRequiredError",
    "deactivate",
    "get_own_profile",
    "google_sign_in",
    "mailer",
    "request_deletion",
    "require_user",
    "router",
    "signed_in_recently",
]
