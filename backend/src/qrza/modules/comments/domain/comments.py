"""A comment on an expense, as the API shows it.

A deleted comment stays as a placeholder (``body`` and the author None,
``deleted`` True), so the replies under it keep their place.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime

# Characters, after the text is cleaned (the database checks it too).
BODY_MAX = 2000


@dataclass(frozen=True, slots=True)
class Comment:
    id: uuid.UUID
    expense_id: uuid.UUID
    parent_id: uuid.UUID | None
    author_id: uuid.UUID | None
    author_name: str | None
    author_avatar_id: uuid.UUID | None
    body: str | None
    deleted: bool
    created_at: datetime
    edited_at: datetime | None
