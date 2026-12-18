"""Refusals of notification actions. Clients branch on ``code``."""


class NotificationError(Exception):
    status = 400
    code = "notification_error"
    message = "the notification could not be changed"

    def __init__(self, message: str | None = None) -> None:
        super().__init__(message or self.message)


class NotificationNotFoundError(NotificationError):
    """The notification does not exist, or is someone else's."""

    status = 404
    code = "notification_not_found"
    message = "notification not found"
