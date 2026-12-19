"""Refusals of recurring expense actions. Messages are fixed text; clients branch
on ``code``. ``status`` is the HTTP status the API answers with."""


class RecurringError(Exception):
    status = 400
    code = "recurring_error"
    message = "the recurring expense could not be changed"

    def __init__(self, message: str | None = None) -> None:
        super().__init__(message or self.message)


class RecurringNotFoundError(RecurringError):
    """No such template, or the caller cannot see its group."""

    status = 404
    code = "recurring_not_found"
    message = "recurring expense not found"


class RecurringForbiddenError(RecurringError):
    status = 403
    code = "forbidden"
    message = "only its creator, an Owner or an Admin in the group can change it"


class InvalidScheduleError(RecurringError):
    status = 422
    code = "invalid_schedule"
    message = "the schedule is not valid"


class InvalidSkipError(RecurringError):
    status = 422
    code = "invalid_skip"
    message = "skip a coming occurrence of the schedule that is not skipped yet"


class TooManySkipsError(RecurringError):
    status = 409
    code = "too_many_skips"
    message = "too many occurrences are skipped already"


class RecurringEndedError(RecurringError):
    status = 409
    code = "recurring_ended"
    message = "the recurring expense has ended"


class NotActiveError(RecurringError):
    status = 409
    code = "recurring_not_active"
    message = "the recurring expense is not active"


class NotPausedError(RecurringError):
    status = 409
    code = "recurring_not_paused"
    message = "the recurring expense is not paused"


class TemplateLimitError(RecurringError):
    status = 409
    code = "recurring_limit"
    message = "this group has the most recurring expenses it can have"


class CreatorLimitError(RecurringError):
    status = 409
    code = "recurring_creator_limit"
    message = "you have the most recurring expenses you can have in this group"


class WorkspaceLimitError(RecurringError):
    status = 409
    code = "recurring_workspace_limit"
    message = "this workspace has the most recurring expenses it can have"


class WorkspaceCreatorLimitError(RecurringError):
    status = 409
    code = "recurring_workspace_creator_limit"
    message = "you have the most recurring expenses you can have in this workspace"


class NotCreatorError(RecurringForbiddenError):
    message = "only its creator can change what it posts and when"


class GroupArchivedError(RecurringError):
    status = 409
    code = "group_archived"
    message = "the group is archived"


class VersionConflictError(RecurringError):
    status = 412
    code = "version_conflict"
    message = "the recurring expense was changed by someone else; reload it and try again"
