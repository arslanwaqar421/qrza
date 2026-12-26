"""Comments on expenses (API spec 8.1, P2), under /api/v1/workspaces/{workspace_id}:

- ``GET /expenses/{id}/comments`` -> 200 page, oldest first, for whoever can
  see the expense (``?oversight=true`` for Owners and Admins). A deleted
  comment stays as a placeholder (``body`` and ``author`` null, ``deleted``
  true).
- ``POST /expenses/{id}/comments`` {body, parent_id?} -> 201: someone on the
  expense (creator, payer or sharing it) who can still write in the group,
  never a Viewer. A reply names a live top-level comment of the same expense.
- ``PATCH /comments/{id}`` {body} -> 200 and ``DELETE /comments/{id}`` -> 204
  (soft delete): the author only; 404 when the comment cannot be seen, 403 for
  someone else's, 409 comment_deleted once deleted.

Reversed expenses keep their comments readable but take no new comments or
edits (409 expense_reversed); the author can still delete their own comment
there. Archived groups and workspaces are read-only: posts, edits and deletes
answer 409 group_archived. Other refusals: 404 expense_not_found, 403
forbidden, 422 invalid_parent.

External participants reach all four for expenses of groups they take part in;
the database confines them as it does for the expense itself. Bodies are text
1 to 2000 characters, cleaned of control characters; they are never logged.
Answers are never cached; posts and changes are rate limited per user, posts
also per user and expense.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Query, Request, Response, status
from redis.asyncio import Redis

from qrza.core.errors import ApiError
from qrza.core.paging import CURSOR_PAGE_DEFAULT, PageCursor, PageLimit
from qrza.core.rate_limit import RateRule, enforce
from qrza.modules.comments.api.schemas import (
    AuthorResponse,
    CommentListResponse,
    CommentResponse,
    EditCommentRequest,
    PostCommentRequest,
)
from qrza.modules.comments.domain.comments import Comment
from qrza.modules.comments.domain.errors import CommentError
from qrza.modules.comments.service import comments
from qrza.modules.groups.public import GroupsError, ParticipantSession

router = APIRouter(prefix="/workspaces/{workspace_id}", tags=["comments"])

# Per user: posts per minute and per day, edits and deletes per minute; per user
# and expense: posts per minute, so one thread cannot be flooded (each post
# notifies the people on the expense).
POSTS_PER_MINUTE = 10
POSTS_PER_EXPENSE_PER_MINUTE = 5
POSTS_PER_DAY = 500
CHANGES_PER_MINUTE = 60
DAY_SECONDS = 86_400

_NO_STORE = "private, no-store"

Oversight = Annotated[bool, Query(description="Owner/Admin read of groups they are not in")]


def _api_error(error: CommentError | GroupsError) -> ApiError:
    if isinstance(error, GroupsError):
        return ApiError(error.status, error.code, error.message)
    return ApiError(error.status, error.code, str(error))


async def _limit(request: Request, rules: list[RateRule]) -> None:
    redis: Redis = request.app.state.redis
    await enforce(redis, rules)


async def _limit_changes(request: Request, user_id: uuid.UUID) -> None:
    await _limit(request, [RateRule("comment_change:user", str(user_id), CHANGES_PER_MINUTE)])


def _response(found: Comment) -> CommentResponse:
    return CommentResponse(
        id=found.id,
        expense_id=found.expense_id,
        parent_id=found.parent_id,
        author=(
            None
            if found.author_id is None
            else AuthorResponse(
                id=found.author_id,
                display_name=found.author_name,
                avatar_id=found.author_avatar_id,
            )
        ),
        body=found.body,
        deleted=found.deleted,
        created_at=found.created_at,
        edited_at=found.edited_at,
    )


@router.get("/expenses/{expense_id}/comments", response_model=CommentListResponse)
async def list_comments(
    *,
    expense_id: uuid.UUID,
    scope: ParticipantSession,
    response: Response,
    limit: PageLimit = CURSOR_PAGE_DEFAULT,
    cursor: PageCursor = None,
    oversight: Oversight = False,
) -> CommentListResponse:
    try:
        found, following = await comments.list_comments(
            scope, expense_id, limit, cursor, oversight=oversight
        )
    except (CommentError, GroupsError) as error:
        raise _api_error(error) from None
    response.headers["Cache-Control"] = _NO_STORE
    return CommentListResponse(data=[_response(c) for c in found], next_cursor=following)


@router.post(
    "/expenses/{expense_id}/comments",
    status_code=status.HTTP_201_CREATED,
    response_model=CommentResponse,
)
async def post_comment(
    expense_id: uuid.UUID,
    body: PostCommentRequest,
    scope: ParticipantSession,
    request: Request,
    response: Response,
) -> CommentResponse:
    user = str(scope.user_id)
    await _limit(
        request,
        [
            RateRule("comment_post:user", user, POSTS_PER_MINUTE),
            RateRule("comment_post:expense", f"{user}:{expense_id}", POSTS_PER_EXPENSE_PER_MINUTE),
            RateRule("comment_post:user:day", user, POSTS_PER_DAY, DAY_SECONDS),
        ],
    )
    try:
        found = await comments.post_comment(scope, expense_id, body.body, body.parent_id)
    except CommentError as error:
        raise _api_error(error) from None
    response.headers["Cache-Control"] = _NO_STORE
    return _response(found)


@router.patch("/comments/{comment_id}", response_model=CommentResponse)
async def edit_comment(
    comment_id: uuid.UUID,
    body: EditCommentRequest,
    scope: ParticipantSession,
    request: Request,
    response: Response,
) -> CommentResponse:
    await _limit_changes(request, scope.user_id)
    try:
        found = await comments.edit_comment(scope, comment_id, body.body)
    except CommentError as error:
        raise _api_error(error) from None
    response.headers["Cache-Control"] = _NO_STORE
    return _response(found)


@router.delete("/comments/{comment_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_comment(
    comment_id: uuid.UUID, scope: ParticipantSession, request: Request
) -> Response:
    await _limit_changes(request, scope.user_id)
    try:
        await comments.delete_comment(scope, comment_id)
    except CommentError as error:
        raise _api_error(error) from None
    return Response(status_code=status.HTTP_204_NO_CONTENT, headers={"Cache-Control": _NO_STORE})
