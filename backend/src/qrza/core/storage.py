"""S3-compatible object storage for RustFS (SAD section 7.3).

The bucket is private: no public URLs, only presigned uploads and downloads.
``S3ObjectStorage`` is what the API and the worker use (``ObjectStorage``, so
tests put a fake in its place). Presigned URLs are signed for
``Settings.s3_presign_url``, the address clients reach; everything else talks
to ``s3_endpoint_url``. Presigned URLs and form fields carry a signature that
works for anyone holding them until it expires, so they are never logged.
"""

from contextlib import closing
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from qrza.core.config import Environment, Settings
from qrza.core.logging import get_logger

if TYPE_CHECKING:
    from mypy_boto3_s3 import S3Client
    from mypy_boto3_s3.type_defs import CopySourceTypeDef

_NOT_FOUND = (404, "404", "NoSuchKey", "NotFound")
# Clients post under this prefix; the worker copies what it accepts out of it,
# so anything left there is expired by the bucket's lifecycle rule.
UPLOADS_PREFIX = "uploads/"
UPLOADS_EXPIRE_DAYS = 1
# Report exports are written here by the worker and served for a day.
EXPORTS_PREFIX = "exports/"
EXPORTS_EXPIRE_DAYS = 1
# Profile pictures, workspace logos and group images, by file id; the clean-up job
# deletes the ones no longer used.
PICTURES_PREFIX = "pictures/"
_UNSUPPORTED = ("NotImplemented", "NotSupported", "MethodNotAllowed")

log = get_logger(__name__)


class StorageError(RuntimeError):
    """Object storage could not be reached or refused a request; trying again may help."""


class StorageSetupError(RuntimeError):
    """The bucket cannot be set up safely in this environment."""


@dataclass(frozen=True, slots=True)
class PresignedPost:
    url: str = field(repr=False)
    fields: dict[str, str] = field(repr=False)


@dataclass(frozen=True, slots=True)
class StoredObject:
    size: int
    content_type: str | None
    # The object's ETag, to copy exactly this version of it (``copy``'s ``if_match``).
    etag: str | None = None


class ObjectStorage(Protocol):
    def presign_post(
        self, key: str, content_type: str, max_bytes: int, expires_seconds: int
    ) -> PresignedPost:
        """A form upload of exactly ``key``, of ``content_type`` and 1..max_bytes bytes."""

    def presign_get(self, key: str, content_type: str, filename: str, expires_seconds: int) -> str:
        """A download of ``key`` served as ``content_type``, as an attachment."""

    def put(self, key: str, data: bytes, content_type: str) -> None:
        """Store ``data`` at ``key`` as ``content_type``, replacing what is there."""

    def head(self, key: str) -> StoredObject | None:
        """The stored object's size and type; None if there is none."""

    def read_prefix(self, key: str, length: int) -> bytes:
        """The first ``length`` bytes (fewer if it is shorter) of the object; b"" if
        there is none."""

    def copy(self, source: str, target: str, *, if_match: str | None = None) -> bool:
        """Copy ``source`` to ``target`` as it is now. False if ``source`` is gone.
        With ``if_match``, only if ``source`` still has that ETag; if it changed,
        ``StorageError`` is raised and nothing is copied."""

    def delete(self, key: str) -> None:
        """Remove the object; nothing happens if it is gone already."""


def create_s3_client(settings: Settings, endpoint_url: str | None = None) -> "S3Client":
    return boto3.client(
        "s3",
        endpoint_url=endpoint_url or settings.s3_endpoint_url,
        aws_access_key_id=settings.s3_access_key,
        aws_secret_access_key=settings.s3_secret_key.get_secret_value(),
        region_name=settings.s3_region,
        config=Config(
            signature_version="s3v4",
            s3={"addressing_style": "path"},
            retries={"max_attempts": 3, "mode": "standard"},
            connect_timeout=5,
            read_timeout=10,
        ),
    )


def ensure_bucket(settings: Settings, client: "S3Client | None" = None) -> bool:
    """Create the configured bucket if it is missing and set its lifecycle rule.
    Returns True if the bucket was created.

    Outside local and test environments, storage that cannot expire ``uploads/``
    is refused (``StorageSetupError``): leftover uploads would fill the disk."""
    client = client or create_s3_client(settings)
    created = False
    try:
        client.head_bucket(Bucket=settings.s3_bucket)
    except ClientError as exc:
        status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
        if status != 404:  # noqa: PLR2004
            raise
        client.create_bucket(Bucket=settings.s3_bucket)
        created = True
    local = settings.environment in (Environment.LOCAL, Environment.TEST)
    if not _set_lifecycle(client, settings.s3_bucket) and not local:
        raise StorageSetupError(
            f"the bucket's lifecycle rules for {UPLOADS_PREFIX} and {EXPORTS_PREFIX} cannot"
            f" be set, so leftover files would never expire; refusing in {settings.environment}"
        )
    return created


def _set_lifecycle(client: "S3Client", bucket: str) -> bool:
    """Expire what is left under ``uploads/`` after a day (uploads never
    completed, refused, or whose cleanup failed) and report exports under
    ``exports/`` after a day. Setting it again replaces it. False when the
    storage does not support lifecycle rules."""
    try:
        client.put_bucket_lifecycle_configuration(
            Bucket=bucket,
            LifecycleConfiguration={
                "Rules": [
                    {
                        "ID": "expire-uploads",
                        "Filter": {"Prefix": UPLOADS_PREFIX},
                        "Status": "Enabled",
                        "Expiration": {"Days": UPLOADS_EXPIRE_DAYS},
                    },
                    {
                        "ID": "expire-exports",
                        "Filter": {"Prefix": EXPORTS_PREFIX},
                        "Status": "Enabled",
                        "Expiration": {"Days": EXPORTS_EXPIRE_DAYS},
                    },
                ]
            },
        )
    except ClientError as error:
        if _code(error) not in _UNSUPPORTED:
            raise
        log.warning("storage_lifecycle_unsupported", error=_code(error))
        return False
    return True


def _not_found(error: ClientError) -> bool:
    code = error.response.get("Error", {}).get("Code")
    status = error.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
    return code in _NOT_FOUND or status in _NOT_FOUND


class S3ObjectStorage:
    """``ObjectStorage`` on the configured bucket. Errors other than a missing
    object become ``StorageError``, carrying only the error's type or code."""

    def __init__(self, internal: "S3Client", public: "S3Client", bucket: str) -> None:
        self._internal = internal
        self._public = public
        self._bucket = bucket

    @classmethod
    def from_settings(cls, settings: Settings) -> "S3ObjectStorage":
        internal = create_s3_client(settings)
        public = (
            internal
            if settings.s3_presign_url == settings.s3_endpoint_url
            else create_s3_client(settings, settings.s3_presign_url)
        )
        return cls(internal, public, settings.s3_bucket)

    def presign_post(
        self, key: str, content_type: str, max_bytes: int, expires_seconds: int
    ) -> PresignedPost:
        # boto3 adds the exact bucket and key conditions itself.
        signed = self._public.generate_presigned_post(
            Bucket=self._bucket,
            Key=key,
            Fields={"Content-Type": content_type},
            Conditions=[
                {"Content-Type": content_type},
                ["content-length-range", 1, max_bytes],
            ],
            ExpiresIn=expires_seconds,
        )
        return PresignedPost(url=signed["url"], fields=dict(signed["fields"]))

    def presign_get(self, key: str, content_type: str, filename: str, expires_seconds: int) -> str:
        return self._public.generate_presigned_url(
            "get_object",
            Params={
                "Bucket": self._bucket,
                "Key": key,
                "ResponseContentType": content_type,
                "ResponseContentDisposition": f'attachment; filename="{filename}"',
                "ResponseCacheControl": "private, no-store",
            },
            ExpiresIn=expires_seconds,
        )

    def put(self, key: str, data: bytes, content_type: str) -> None:
        try:
            self._internal.put_object(
                Bucket=self._bucket, Key=key, Body=data, ContentType=content_type
            )
        except ClientError as error:
            raise StorageError(_code(error)) from None
        except BotoCoreError as error:
            raise StorageError(type(error).__name__) from None

    def head(self, key: str) -> StoredObject | None:
        try:
            found = self._internal.head_object(Bucket=self._bucket, Key=key)
        except ClientError as error:
            if _not_found(error):
                return None
            raise StorageError(_code(error)) from None
        except BotoCoreError as error:
            raise StorageError(type(error).__name__) from None
        return StoredObject(
            size=found["ContentLength"],
            content_type=found.get("ContentType"),
            etag=found.get("ETag"),
        )

    def read_prefix(self, key: str, length: int) -> bytes:
        try:
            got = self._internal.get_object(
                Bucket=self._bucket, Key=key, Range=f"bytes=0-{length - 1}"
            )
            with closing(got["Body"]) as body:
                return body.read(length)
        except ClientError as error:
            if _not_found(error):
                return b""
            raise StorageError(_code(error)) from None
        except BotoCoreError as error:
            raise StorageError(type(error).__name__) from None

    def copy(self, source: str, target: str, *, if_match: str | None = None) -> bool:
        # A changed source answers 412 PreconditionFailed: a StorageError, retried.
        copy_source: CopySourceTypeDef = {"Bucket": self._bucket, "Key": source}
        try:
            if if_match:
                self._internal.copy_object(
                    Bucket=self._bucket,
                    Key=target,
                    CopySource=copy_source,
                    MetadataDirective="COPY",
                    CopySourceIfMatch=if_match,
                )
            else:
                self._internal.copy_object(
                    Bucket=self._bucket,
                    Key=target,
                    CopySource=copy_source,
                    MetadataDirective="COPY",
                )
        except ClientError as error:
            if _not_found(error) and _code(error) != "NoSuchBucket":
                return False
            raise StorageError(_code(error)) from None
        except BotoCoreError as error:
            raise StorageError(type(error).__name__) from None
        return True

    def delete(self, key: str) -> None:
        try:
            self._internal.delete_object(Bucket=self._bucket, Key=key)
        except ClientError as error:
            if _not_found(error):
                return
            raise StorageError(_code(error)) from None
        except BotoCoreError as error:
            raise StorageError(type(error).__name__) from None


def _code(error: ClientError) -> str:
    return str(error.response.get("Error", {}).get("Code") or "ClientError")
