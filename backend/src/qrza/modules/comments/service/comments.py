"""Comments on expenses (API spec 8.1): read, post, edit and delete.

The database decides: row-level security shows comments to whoever can see the
expense and lets only the author change one; the guard trigger checks that the
poster is on the expense and can still write in its group (never a Viewer),
that the expense is active and its group writable, and that a reply names a
live top-level comment of the same expense. This layer gives clear answers
early and turns the database's refusals into ``CommentError``s.
"""

import uuid
from collections.abc import Awaitable, Callable

from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from qrza.core.db import db_message, sqlstate
from qrza.core.paging import cursor_page, read_cursor
from qrza.modules.comments.domain.comments import Comment
from qrza.modules.comments.domain.errors import (
    CommentDeletedError,
    CommentError,
    CommentForbiddenError,
    CommentNotFoundError,
    ExpenseNotFoundError,
    ExpenseReversedError,
    GroupArchivedError,
    InvalidParentError,
    NotAuthorError,
)
from qrza.modules.comments.repo import comments as repo
from qrza.modules.groups.public import oversight_reading
from qrza.modules.tenancy.public import WorkspaceScope

# Our own trigger messages (migration 0021), matched exactly.
_MESSAGES: dict[str, type[CommentError]] = {
    "expense not found": ExpenseNotFoundError,
    "parent comment not found": InvalidParentError,
    "a reply cannot be replied to": InvalidParentError,
    "the comment is deleted": CommentDeletedError,
    "the expense is reversed": ExpenseReversedError,
    "the group is archived": GroupArchivedError,
}


def _translate(error: DBAPIError) -> CommentError | None:
    state = sqlstate(error)
    if state in ("P0002", "23514"):
        found = _MESSAGES.get(db_message(error) or "")
        return found() if found is not None else None
    if state == "42501":
        return CommentForbiddenError()
    return None


def _view(row: repo.CommentRow) -> Comment:
    return Comment(
        id=row.id,
        expense_id=row.expense_id,
        parent_id=row.parent_id,
        author_id=row.author_id,
        author_name=row.author_name,
        author_avatar_id=row.author_avatar_id,
        body=row.body,
        deleted=row.deleted,
        created_at=row.created_at,
        edited_at=row.edited_at,
    )


async def list_comments(
    scope: WorkspaceScope,
    expense_id: uuid.UUID,
    limit: int,
    cursor: str | None = None,
    *,
    oversight: bool,
) -> tuple[list[Comment], str | None]:
    """A page of the expense's comments, oldest first, deleted ones as
    placeholders, and the next page's cursor. A cursor this list did not give
    out is a 400."""
    after = read_cursor(cursor, repo.LIST_KEY)
    async with oversight_reading(scope, oversight) as read:
        group_id = await repo.expense_group(scope.session, expense_id)
        if group_id is None:
            raise ExpenseNotFoundError
        read.about(group_id, "expense", expense_id, part="comments")
        rows = await repo.list_for(scope.session, expense_id, limit, after)
    page, following = cursor_page(rows, limit, repo.list_key)
    return [_view(r) for r in page], following


async def _write[T](scope: WorkspaceScope, call: Callable[[AsyncSession], Awaitable[T]]) -> T:
    session = scope.session
    try:
        async with session.begin_nested():
            return await call(session)
    except DBAPIError as error:
        mapped = _translate(error)
        if mapped is not None:
            raise mapped from error
        raise


async def post_comment(
    scope: WorkspaceScope, expense_id: uuid.UUID, body: str, parent_id: uuid.UUID | None
) -> Comment:
    comment_id = await _write(scope, lambda s: repo.insert(s, expense_id, parent_id, body))
    row = await repo.one(scope.session, comment_id)
    if row is None:  # the caller just posted it on an expense they can see
        raise CommentNotFoundError
    return _view(row)


async def _own(scope: WorkspaceScope, comment_id: uuid.UUID) -> repo.CommentRow:
    """The caller's own live comment: 404 when unseen, 409 once deleted (a
    placeholder names no author), 403 for someone else's."""
    row = await repo.one(scope.session, comment_id)
    if row is None:
        raise CommentNotFoundError
    if row.deleted:
        raise CommentDeletedError
    if row.author_id != scope.user_id:
        raise NotAuthorError
    return row


async def edit_comment(scope: WorkspaceScope, comment_id: uuid.UUID, body: str) -> Comment:
    await _own(scope, comment_id)
    if not await _write(scope, lambda s: repo.edit(s, comment_id, body)):
        raise CommentNotFoundError
    row = await repo.one(scope.session, comment_id)
    if row is None:
        raise CommentNotFoundError
    return _view(row)


async def delete_comment(scope: WorkspaceScope, comment_id: uuid.UUID) -> None:
    await _own(scope, comment_id)
    if not await _write(scope, lambda s: repo.delete(s, comment_id)):
        raise CommentNotFoundError
