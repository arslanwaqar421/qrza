"""Refusals of upload and file actions. Clients branch on ``code``."""


class FileError(Exception):
    status = 400
    code = "file_error"
    message = "the file could not be handled"

    def __init__(self, message: str | None = None) -> None:
        super().__init__(message or self.message)


class FileTooLargeError(FileError):
    status = 413
    code = "file_too_large"
    message = "files may be at most 10 MB"


class FileTypeNotAllowedError(FileError):
    status = 415
    code = "file_type_not_allowed"
    message = "only JPEG, PNG and WEBP images are accepted"


class UploadForbiddenError(FileError):
    status = 403
    code = "forbidden"
    message = "you cannot upload files here"


class TooManyPendingUploadsError(FileError):
    status = 429
    code = "too_many_pending_uploads"
    message = "finish or wait out your other uploads first"


class StorageQuotaExceededError(FileError):
    status = 409
    code = "storage_quota_exceeded"
    message = "this workspace has used all of its file storage"


class WorkspaceArchivedError(FileError):
    status = 409
    code = "workspace_archived"
    message = "The workspace is archived and can no longer change."


class NoSuchFileError(FileError):
    """The file does not exist, or the caller cannot see it."""

    status = 404
    code = "file_not_found"
    message = "file not found"


class UploadExpiredError(FileError):
    status = 410
    code = "upload_expired"
    message = "the upload window has closed; request a new upload"


class FileNotPendingError(FileError):
    status = 409
    code = "file_already_checked"
    message = "the file has already been checked"


class FileNotReadyError(FileError):
    status = 409
    code = "file_not_ready"
    message = "the file is not ready"


class PictureNotFoundError(FileError):
    """There is no such picture, or the caller may not see it."""

    status = 404
    code = "picture_not_found"
    message = "picture not found"


class PictureForbiddenError(FileError):
    status = 403
    code = "forbidden"
    message = "you cannot change this picture"


class ExpenseNotFoundError(FileError):
    status = 404
    code = "expense_not_found"
    message = "expense not found"


class SettlementNotFoundError(FileError):
    status = 404
    code = "settlement_not_found"
    message = "settlement not found"


class AttachmentNotFoundError(FileError):
    status = 404
    code = "attachment_not_found"
    message = "attachment not found"


class AttachForbiddenError(FileError):
    status = 403
    code = "forbidden"
    message = "you cannot change attachments here"


class WrongPurposeError(FileError):
    status = 422
    code = "invalid_file_purpose"
    message = "the file was uploaded for another purpose"


class AttachmentLimitError(FileError):
    status = 409
    code = "attachment_limit_reached"
    message = "no more files can be attached here"


class AlreadyAttachedError(FileError):
    status = 409
    code = "already_attached"
    message = "the file is already attached"


class ExpenseReversedError(FileError):
    status = 409
    code = "expense_reversed"
    message = "the expense is reversed"


class SettlementClosedError(FileError):
    status = 409
    code = "settlement_closed"
    message = "the settlement was cancelled or rejected"


class GroupArchivedError(FileError):
    status = 409
    code = "group_archived"
    message = "the group is archived"
