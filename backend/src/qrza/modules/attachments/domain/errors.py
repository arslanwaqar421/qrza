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
