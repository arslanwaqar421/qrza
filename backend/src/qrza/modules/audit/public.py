"""Public interface of the audit module.

Other modules may import only from this file, never from audit.api, .service,
.domain or .repo.

- ``router`` serves GET /api/v1/workspaces/{workspace_id}/audit-events.
- ``group_activity`` reads (as ``AuditEvent``) a group's events for its timeline (the caller checks
  the group is visible first); ``activity_page`` turns them into the response
  body, ``ActivityListResponse``.
- ``record_oversight_read`` writes the event for one read under oversight, in
  the reading transaction; ``record_payment_account_reveal`` the event for one
  full view of someone else's payment account.

Every other event is written by database triggers (migration 0040), in the
transaction of the change it records.
"""

from qrza.modules.audit.api.routes import activity_page, router
from qrza.modules.audit.api.schemas import ActivityListResponse
from qrza.modules.audit.domain.model import AuditEvent
from qrza.modules.audit.service.events import (
    group_activity,
    record_oversight_read,
    record_payment_account_reveal,
)

__all__ = [
    "ActivityListResponse",
    "AuditEvent",
    "activity_page",
    "group_activity",
    "record_oversight_read",
    "record_payment_account_reveal",
    "router",
]
