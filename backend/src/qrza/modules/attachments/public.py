"""Public interface of the attachments module.

Other modules may import only from this file, never from attachments.api, .service,
.domain or .repo. ``router`` serves /api/v1/workspaces/{ws}/uploads and
/files/{id}/url. The app puts an ``ObjectStorage`` on ``app.state.file_storage``
and a ``CheckQueue`` on ``app.state.upload_checks``; the worker runs
``check_upload`` for each ``qrza.check_upload`` task.
"""

from qrza.modules.attachments.api.routes import router
from qrza.modules.attachments.service.uploads import (
    CHECK_QUEUE,
    CHECK_TASK,
    CeleryCheckQueue,
    CheckQueue,
    CheckRequest,
    check_upload,
)

__all__ = [
    "CHECK_QUEUE",
    "CHECK_TASK",
    "CeleryCheckQueue",
    "CheckQueue",
    "CheckRequest",
    "check_upload",
    "router",
]
