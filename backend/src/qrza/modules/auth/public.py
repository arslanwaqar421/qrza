"""Public interface of the auth module.

Other modules may import only from this file, never from auth.api, .service,
.domain or .repo. Routes that need a signed-in caller depend on ``require_user``
(or annotate a parameter with ``CurrentUser``) and get an ``AuthenticatedUser``.
"""

from qrza.modules.auth.api.dependencies import CurrentUser, require_user
from qrza.modules.auth.api.routes import router
from qrza.modules.auth.domain.model import AuthenticatedUser

__all__ = ["AuthenticatedUser", "CurrentUser", "require_user", "router"]
