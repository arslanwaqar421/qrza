"""Refusals of the workspace use cases. Messages are fixed text, safe to show;
clients branch on ``code``. ``status`` is the HTTP status the API answers with."""


class TenancyError(Exception):
    status = 400
    code = "workspace_error"
    message = "The workspace could not be changed."

    def __init__(self) -> None:
        super().__init__(self.message)


class WorkspaceNotFoundError(TenancyError):
    """No such workspace, or the caller is not an active member: the same answer."""

    status = 404
    code = "not_found"
    message = "Not found."


class WorkspaceForbiddenError(TenancyError):
    status = 403
    code = "forbidden"
    message = "Your role in this workspace does not allow this."


class WorkspaceArchivedError(TenancyError):
    status = 409
    code = "workspace_archived"
    message = "The workspace is archived and can no longer change."


class CurrencyLockedError(TenancyError):
    status = 409
    code = "currency_locked"
    message = "The currency cannot change once the workspace has an expense."


class PersonalWorkspaceError(TenancyError):
    status = 409
    code = "personal_workspace"
    message = "A personal workspace cannot be archived."
