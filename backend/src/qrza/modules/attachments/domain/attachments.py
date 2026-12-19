"""A file attached to an expense or a settlement, as the API shows it."""

import uuid
from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True, slots=True)
class Attachment:
    file_id: uuid.UUID
    content_type: str
    size_bytes: int
    attached_by: uuid.UUID
    attached_at: datetime
