"""Refusals of the membership use cases. Messages are fixed text, safe to show;
clients branch on ``code``. ``status`` is the HTTP status the API answers with."""


class MembershipError(Exception):
    status = 400
    code = "membership_error"
    message = "The membership could not be changed."

    def __init__(self) -> None:
        super().__init__(self.message)


class NotFoundError(MembershipError):
    status = 404
    code = "not_found"
    message = "Not found."


class ForbiddenError(MembershipError):
    status = 403
    code = "forbidden"
    message = "Your role in this workspace does not allow this."


class WorkspaceArchivedError(MembershipError):
    status = 409
    code = "workspace_archived"
    message = "The workspace is archived and can no longer change."


class PersonalWorkspaceError(MembershipError):
    status = 409
    code = "personal_workspace"
    message = "A personal workspace cannot have other members."


class OwnerCannotLeaveError(MembershipError):
    status = 409
    code = "owner_cannot_leave"
    message = "The owner cannot leave or be removed."


class OpenBalancesError(MembershipError):
    status = 409
    code = "open_balances"
    message = "Settle or write off the open balances in this workspace's groups first."


class InvitationNotPendingError(MembershipError):
    status = 409
    code = "invitation_not_pending"
    message = "Only a pending invitation can be revoked."


class InvalidInvitationError(MembershipError):
    """Unknown, expired, revoked, used up, for another email, or for a workspace
    that no longer takes members: one answer for all of them."""

    status = 404
    code = "invitation_invalid"
    message = "This invitation is not valid. Ask for a new one."


class EmailUnverifiedError(MembershipError):
    """The caller's own email is not verified; says nothing about the invitation."""

    status = 403
    code = "email_unverified"
    message = (
        "This invitation could not be accepted. An email invitation needs a verified"
        " email address: verify yours, or ask for a new invitation."
    )


class TransferNotFoundError(MembershipError):
    """No such transfer in this workspace, or one the caller may not see."""

    status = 404
    code = "transfer_not_found"
    message = "Not found."


class TransferAlreadyPendingError(MembershipError):
    status = 409
    code = "transfer_already_pending"
    message = "An ownership transfer is already pending in this workspace."


class TransferNotPendingError(MembershipError):
    status = 409
    code = "transfer_not_pending"
    message = "This ownership transfer is no longer pending."


class TransferPersonalWorkspaceError(MembershipError):
    status = 409
    code = "personal_workspace_restricted"
    message = "A personal workspace cannot be handed over."


class InvalidTransferTargetError(MembershipError):
    status = 422
    code = "invalid_transfer_target"
    message = "Ownership can only be offered to another active member of the workspace."
