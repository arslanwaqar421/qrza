"""Public interface of the users module.

Other modules may import only from this file, never from users.api, .service,
.domain or .repo.
"""

from qrza.modules.users.api.routes import router

__all__ = ["router"]
