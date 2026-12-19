"""Refusals of comment actions. Clients branch on ``code``."""


class CommentError(Exception):
    status = 400
    code = "comment_error"
    message = "the comment could not be handled"

    def __init__(self, message: str | None = None) -> None:
        super().__init__(message or self.message)


class ExpenseNotFoundError(CommentError):
    status = 404
    code = "expense_not_found"
    message = "expense not found"


class CommentNotFoundError(CommentError):
    """The comment does not exist, or the caller cannot see it."""

    status = 404
    code = "comment_not_found"
    message = "comment not found"


class CommentForbiddenError(CommentError):
    status = 403
    code = "forbidden"
    message = "you cannot comment here"


class NotAuthorError(CommentError):
    status = 403
    code = "forbidden"
    message = "only the author can change a comment"


class InvalidParentError(CommentError):
    status = 422
    code = "invalid_parent"
    message = "reply to a top-level comment of the same expense"


class CommentDeletedError(CommentError):
    status = 409
    code = "comment_deleted"
    message = "the comment is deleted"


class ExpenseReversedError(CommentError):
    status = 409
    code = "expense_reversed"
    message = "the expense is reversed; its comments can be read but not added to or edited"


class GroupArchivedError(CommentError):
    status = 409
    code = "group_archived"
    message = "the group is archived"
