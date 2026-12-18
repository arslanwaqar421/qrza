"""S3-compatible object storage for RustFS (SAD section 7.3).

The bucket is private: no public URLs, only presigned uploads and downloads.
``S3ObjectStorage`` is what the API and the worker use (``ObjectStorage``, so
tests put a fake in its place). Presigned URLs are signed for
``Settings.s3_presign_url``, the address clients reach; everything else talks
to ``s3_endpoint_url``. Presigned URLs and form fields carry a signature that
works for anyone holding them until it expires, so they are never logged.
"""

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from qrza.core.config import Settings

if TYPE_CHECKING:
    from mypy_boto3_s3 import S3Client

_NOT_FOUND = (404, "404", "NoSuchKey", "NotFound")


class StorageError(RuntimeError):
    """Object storage could not be reached or refused a request; trying again may help."""


@dataclass(frozen=True, slots=True)
class PresignedPost:
    url: str = field(repr=False)
    fields: dict[str, str] = field(repr=False)


@dataclass(frozen=True, slots=True)
class StoredObject:
    size: int
    content_type: str | None
    etag: str


class ObjectStorage(Protocol):
    def presign_post(
        self, key: str, content_type: str, max_bytes: int, expires_seconds: int
    ) -> PresignedPost:
        """A form upload of exactly ``key``, of ``content_type`` and 1..max_bytes bytes."""

    def presign_get(self, key: str, content_type: str, filename: str, expires_seconds: int) -> str:
        """A download of ``key`` served as ``content_type``, as an attachment."""

    def head(self, key: str) -> StoredObject | None:
        """The stored object's size and type; None if there is none."""

    def read_prefix(self, key: str, length: int, etag: str) -> bytes:
        """The first ``length`` bytes (fewer if it is shorter) of the object, if it
        is still the version ``etag`` names; b"" if there is none. A newer version
        raises ``StorageError``."""

    def copy(self, source: str, target: str, etag: str) -> None:
        """Copy ``source`` to ``target``, only if it is still the version ``etag``
        names (else ``StorageError``)."""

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


def ensure_bucket(settings: Settings) -> bool:
    """Create the configured bucket if it is missing. Returns True if it was created."""
    client = create_s3_client(settings)
    try:
        client.head_bucket(Bucket=settings.s3_bucket)
    except ClientError as exc:
        status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
        if status != 404:  # noqa: PLR2004
            raise
        client.create_bucket(Bucket=settings.s3_bucket)
        return True
    return False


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
            etag=found["ETag"],
        )

    def read_prefix(self, key: str, length: int, etag: str) -> bytes:
        try:
            got = self._internal.get_object(
                Bucket=self._bucket, Key=key, Range=f"bytes=0-{length - 1}", IfMatch=etag
            )
            return got["Body"].read(length)
        except ClientError as error:
            if _not_found(error):
                return b""
            raise StorageError(_code(error)) from None
        except BotoCoreError as error:
            raise StorageError(type(error).__name__) from None

    def copy(self, source: str, target: str, etag: str) -> None:
        try:
            self._internal.copy_object(
                Bucket=self._bucket,
                Key=target,
                CopySource={"Bucket": self._bucket, "Key": source},
                CopySourceIfMatch=etag,
                MetadataDirective="COPY",
            )
        except ClientError as error:
            raise StorageError(_code(error)) from None
        except BotoCoreError as error:
            raise StorageError(type(error).__name__) from None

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
