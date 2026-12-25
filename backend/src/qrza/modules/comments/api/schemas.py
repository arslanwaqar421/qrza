"""Request and response bodies for comments on expenses (API spec 8.1)."""

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, StrictStr, field_validator

from qrza.core.text import clean_multiline
from qrza.modules.comments.domain.comments import BODY_MAX


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Line breaks kept; surrounding space stripped; control characters refused.
    body: StrictStr = Field(min_length=1, max_length=BODY_MAX)
    _clean_body = field_validator("body", mode="before")(clean_multiline)


class PostCommentRequest(_Body):
    parent_id: uuid.UUID | None = None


class EditCommentRequest(_Body):
    pass


class AuthorResponse(BaseModel):
    id: uuid.UUID
    display_name: str | None
    avatar_id: uuid.UUID | None


class CommentResponse(BaseModel):
    """A deleted comment keeps its place with ``body`` and ``author`` null and
    ``deleted`` true."""

    id: uuid.UUID
    expense_id: uuid.UUID
    parent_id: uuid.UUID | None
    author: AuthorResponse | None
    body: str | None
    deleted: bool
    created_at: datetime
    edited_at: datetime | None


class CommentListResponse(BaseModel):
    data: list[CommentResponse]
    next_cursor: str | None
