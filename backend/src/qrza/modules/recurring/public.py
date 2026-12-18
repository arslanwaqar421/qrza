"""Public interface of the recurring module.

Other modules may import only from this file, never from recurring.api, .service,
.domain or .repo. ``router`` serves the recurring expense endpoints under
/api/v1/workspaces/{workspace_id}. The worker runs ``due_jobs`` (task
``RUN_TASK``, every ``RUN_EVERY_SECONDS`` on ``QUEUE``) and queues one
``OCCURRENCE_TASK`` per ``Job``, which runs ``post_due`` (and
``record_gave_up`` once its retries run out).
"""

from qrza.modules.recurring.api.routes import router
from qrza.modules.recurring.service.scheduler import (
    OCCURRENCE_TASK,
    QUEUE,
    RUN_EVERY_SECONDS,
    RUN_TASK,
    Job,
    due_jobs,
    post_due,
    record_gave_up,
)

__all__ = [
    "OCCURRENCE_TASK",
    "QUEUE",
    "RUN_EVERY_SECONDS",
    "RUN_TASK",
    "Job",
    "due_jobs",
    "post_due",
    "record_gave_up",
    "router",
]
