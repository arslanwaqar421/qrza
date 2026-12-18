"""Refusals of the group and category use cases. Messages are fixed text, safe
to show; clients branch on ``code``. ``status`` is the HTTP status the API
answers with."""


class GroupsError(Exception):
    status = 400
    code = "group_error"
    message = "The group could not be changed."

    def __init__(self) -> None:
        super().__init__(self.message)


class GroupNotFoundError(GroupsError):
    """No such group, or the caller cannot see it: the same answer."""

    status = 404
    code = "not_found"
    message = "Not found."


class ParticipantNotFoundError(GroupNotFoundError):
    """The person is not an active participant of the group."""


class CategoryNotFoundError(GroupNotFoundError):
    """No such active category in this workspace or the system set."""


class GroupForbiddenError(GroupsError):
    status = 403
    code = "forbidden"
    message = "Your role does not allow this."


class OversightForbiddenError(GroupsError):
    status = 403
    code = "forbidden"
    message = "Only the workspace owner and admins can read groups they are not in."


class GroupArchivedError(GroupsError):
    status = 409
    code = "group_archived"
    message = "The group is archived and can no longer change."


class WorkspaceArchivedError(GroupsError):
    status = 409
    code = "workspace_archived"
    message = "The workspace is archived and can no longer change."


class AlreadyParticipantError(GroupsError):
    status = 409
    code = "already_participant"
    message = "This person is already in the group."


class NotWorkspaceMemberError(GroupsError):
    status = 409
    code = "not_workspace_member"
    message = "Only active members of this workspace can be added to a group."


class RemoveSelfError(GroupsError):
    status = 409
    code = "remove_self"
    message = "To leave a group, use leave instead."


class OpenBalancesError(GroupsError):
    status = 409
    code = "open_balances"
    message = "Balances in this group must be settled or written off first."


class LastManagerError(GroupsError):
    status = 409
    code = "last_manager"
    message = "The group needs another manager before its last manager goes."


class CategoryExistsError(GroupsError):
    status = 409
    code = "category_exists"
    message = "A category with this name already exists."
