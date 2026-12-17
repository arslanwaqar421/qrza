"""S3-compatible object storage client for RustFS (SAD section 7.3).

The bucket is private: no public URLs, only presigned uploads and downloads,
which the attachments module adds later.
"""

from typing import TYPE_CHECKING

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from qrza.core.config import Settings

if TYPE_CHECKING:
    from mypy_boto3_s3 import S3Client


def create_s3_client(settings: Settings) -> "S3Client":
    return boto3.client(
        "s3",
        endpoint_url=settings.s3_endpoint_url,
        aws_access_key_id=settings.s3_access_key,
        aws_secret_access_key=settings.s3_secret_key.get_secret_value(),
        region_name=settings.s3_region,
        config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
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
