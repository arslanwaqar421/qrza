"""Public interface of the membership module.

Other modules may import only from this file, never from membership.api,
.service, .domain or .repo.
"""

from qrza.modules.membership.api.routes import router

__all__ = ["router"]
