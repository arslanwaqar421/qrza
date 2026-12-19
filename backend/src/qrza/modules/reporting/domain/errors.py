"""Refusals of the report use cases. Messages are fixed text, safe to show;
clients branch on ``code``. ``status`` is the HTTP status the API answers with."""


class ReportError(Exception):
    status = 400
    code = "report_error"
    message = "The report could not be made."

    def __init__(self, message: str | None = None) -> None:
        super().__init__(message or self.message)


class InvalidPeriodError(ReportError):
    status = 422
    code = "invalid_period"
    message = "The report period is not valid."


class ReportForbiddenError(ReportError):
    status = 403
    code = "forbidden"
    message = "Only the workspace owner and admins can read the workspace report."


class ReportTimeoutError(ReportError):
    status = 503
    code = "report_timeout"
    message = "The report took too long. Try a shorter period."
