"""Public interface of the notifications module.

Other modules may import only from this file, never from notifications.api, .service,
.domain or .repo. ``router`` serves /api/v1/me/notifications and
/api/v1/me/notification-preferences. Notifications themselves are written by
database triggers on the tables whose changes they report (migration 0017), so
other modules call nothing here.
"""

from qrza.modules.notifications.api.routes import router

__all__ = ["router"]
