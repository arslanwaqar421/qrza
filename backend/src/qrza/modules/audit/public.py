"""Public interface of the audit module.

Other modules may import only from this file, never from audit.api, .service,
.domain or .repo.

- ``router`` serves GET /api/v1/workspaces/{workspace_id}/audit-events.
- ``group_activity`` reads (as ``AuditEvent``) a group's events for its timeline (the caller checks
  the group is visible first); ``activity_page`` turns them into the response
  body, ``ActivityListResponse``. ``recent_group_activity`` reads the newest events
  of every group the caller can open, for the home dashboard, and ``activity_across``
  pages them over several workspaces; ``activity_item`` turns one into an
  ``ActivityResponse``.
- ``record_oversight_read`` writes the event for one read under oversight, in
  the reading transaction; ``record_payment_account_reveal`` the event for one
  full view of someone else's payment account.
- ``AccessDeniedMiddleware`` writes ``security.access_denied`` for a refused
  member or guest, after the response, in a transaction of its own.

Every other event is written by database triggers (migration 0040), in the
transaction of the change it records.
"""

from qrza.modules.audit.api.denials import AccessDeniedMiddleware
from qrza.modules.audit.api.routes import activity_item, activity_page, router
from qrza.modules.audit.api.schemas import ActivityListResponse, ActivityResponse
from qrza.modules.audit.domain.model import AuditEvent
from qrza.modules.audit.service.events import (
    activity_across,
    group_activity,
    recent_group_activity,
    record_oversight_read,
    record_payment_account_reveal,
)

__all__ = [
    "AccessDeniedMiddleware",
    "ActivityListResponse",
    "ActivityResponse",
    "AuditEvent",
    "activity_across",
    "activity_item",
    "activity_page",
    "group_activity",
    "recent_group_activity",
    "record_oversight_read",
    "record_payment_account_reveal",
    "router",
]
