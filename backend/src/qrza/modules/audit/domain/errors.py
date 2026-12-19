"""Refusals of the audit use cases. Clients branch on ``code``."""


class AuditError(Exception):
    status = 400
    code = "audit_error"
    message = "The audit log could not be read."

    def __init__(self) -> None:
        super().__init__(self.message)


class AuditForbiddenError(AuditError):
    status = 403
    code = "forbidden"
    message = "Only the workspace owner and admins can read the audit log."
