"""Public interface of the attachments module.

Other modules may import only from this file, never from attachments.api, .service,
.domain or .repo. ``router`` serves /api/v1/workspaces/{ws}/uploads,
/files/{id}/url and the attach and detach endpoints of expenses and
settlements, and the profile pictures, workspace logos and group images
(``attachments.api.pictures``). The app puts an ``ObjectStorage`` on ``app.state.file_storage``
and a ``CheckQueue`` on ``app.state.upload_checks``; the worker runs
``check_upload`` for each ``qrza.check_upload`` task.

Expense and settlement details list their files with ``expense_attachments``
and ``settlement_attachments`` (on the caller's session, so RLS decides), shown
with ``attachment_response`` as ``AttachmentResponse``.
"""

from fastapi import APIRouter

from qrza.modules.attachments.api.pictures import router as _pictures_router
from qrza.modules.attachments.api.routes import attachment_response
from qrza.modules.attachments.api.routes import router as _files_router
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

router = APIRouter()
router.include_router(_files_router)
router.include_router(_pictures_router)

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
