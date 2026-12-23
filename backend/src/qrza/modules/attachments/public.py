"""Public interface of the attachments module.

Other modules may import only from this file, never from attachments.api, .service,
.domain or .repo. ``router`` serves /api/v1/workspaces/{ws}/uploads,
/files/{id}/url and the attach and detach endpoints of expenses and
settlements. The app puts an ``ObjectStorage`` on ``app.state.file_storage``
and a ``CheckQueue`` on ``app.state.upload_checks``; the worker runs
``check_upload`` for each ``qrza.check_upload`` task.

Expense and settlement details list their files with ``expense_attachments``
and ``settlement_attachments`` (on the caller's session, so RLS decides), shown
with ``attachment_response`` as ``AttachmentResponse``.
"""

from qrza.modules.attachments.api.routes import attachment_response, router
from qrza.modules.attachments.api.schemas import AttachmentResponse
from qrza.modules.attachments.domain.attachments import Attachment
from qrza.modules.attachments.service.links import expense_attachments, settlement_attachments
from qrza.modules.attachments.service.uploads import (
    CHECK_QUEUE,
    CHECK_TASK,
    CeleryCheckQueue,
    CheckQueue,
    CheckRequest,
    check_upload,
    quarantine_upload,
)

__all__ = [
    "CHECK_QUEUE",
    "CHECK_TASK",
    "Attachment",
    "AttachmentResponse",
    "CeleryCheckQueue",
    "CheckQueue",
    "CheckRequest",
    "attachment_response",
    "check_upload",
    "expense_attachments",
    "quarantine_upload",
    "router",
    "settlement_attachments",
]
