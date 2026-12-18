"""Public interface of the notifications module.

Other modules may import only from this file, never from notifications.api, .service,
.domain or .repo. ``router`` serves /api/v1/me/notifications,
/api/v1/me/notification-preferences and /api/v1/me/push-devices. Notifications
themselves are written by database triggers on the tables whose changes they
report (migration 0017), so other modules call nothing here: the app installs
``DeliveryHook`` on its session factory, which queues push and email delivery
of every notification a transaction caused once it commits, and the worker runs
``deliver`` for each.
"""

from qrza.modules.notifications.api.routes import router
from qrza.modules.notifications.service.delivery import (
    DELIVER_TASK,
    DELIVERY_QUEUE,
    CeleryDeliveryQueue,
    DeliveryHook,
    DeliveryQueue,
    deliver,
)

__all__ = [
    "DELIVERY_QUEUE",
    "DELIVER_TASK",
    "CeleryDeliveryQueue",
    "DeliveryHook",
    "DeliveryQueue",
    "deliver",
    "router",
]
