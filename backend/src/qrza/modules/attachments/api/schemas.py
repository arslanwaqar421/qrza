"""Request and response bodies for uploads and file downloads (API spec 8.4)."""

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, StrictInt

from qrza.modules.attachments.domain.files import Purpose


class UploadRequest(BaseModel):
    """``content_type`` is any short string here, so an unsupported type gets
    415 file_type_not_allowed and an oversized one 413 file_too_large, as the
    spec says, rather than a generic 422."""

    model_config = ConfigDict(extra="forbid")

    purpose: Purpose
    content_type: str = Field(min_length=1, max_length=100)
    size_bytes: StrictInt = Field(ge=1)


class UploadResponse(BaseModel):
    """Post ``fields`` and then the file (as the form's last part, named
    ``file``) to ``url`` before ``expires_at``; then call complete."""

    file_id: uuid.UUID
    url: str
    fields: dict[str, str]
    expires_at: datetime


class CompleteResponse(BaseModel):
    file_id: uuid.UUID
    status: str


class DownloadResponse(BaseModel):
    url: str
    expires_at: datetime


class AttachRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    file_id: uuid.UUID


class AttachmentResponse(BaseModel):
    """A file attached to an expense or a settlement; get it with GET /files/{file_id}/url."""

    file_id: uuid.UUID
    content_type: str
    size_bytes: int
    attached_by: uuid.UUID
    attached_at: datetime
