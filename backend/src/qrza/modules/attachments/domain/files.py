"""Upload rules (API spec 8.4) and the content check the worker runs.

Only JPEG, PNG and WEBP images up to 10 MB are accepted. The type a client
declares is checked twice: object storage refuses an upload whose
Content-Type differs from it, and the worker reads the stored object's first
bytes and quarantines it unless they are that format's signature. ClamAV then
scans it (``qrza.core.antivirus``), and a file it flags is quarantined; images
are only ever served back as attachments of the stored type.

Clients upload to ``upload_key`` (under ``uploads/``), never to the file's
own key. The presigned POST stays valid for its whole window, so the bytes
there could change at any time; the worker therefore first copies them to the
file's key, which only the server writes, checks that copy, and downloads are
served from there. The bucket's lifecycle rule expires whatever is left under
``uploads/`` after a day.
"""

import uuid
from dataclasses import dataclass
from typing import Literal

MAX_FILE_BYTES = 10 * 1024 * 1024
# Bytes a workspace may hold in files waiting for their bytes, uploaded or ready
# (quarantined files and expired upload windows do not count).
WORKSPACE_STORAGE_BYTES = 1024 * 1024 * 1024
UPLOAD_WINDOW_SECONDS = 300
DOWNLOAD_URL_SECONDS = 300
# The most of a file's start the check reads; every signature below fits in it.
SIGNATURE_BYTES = 64

Purpose = Literal["expense_receipt", "settlement_proof", "avatar", "workspace_logo", "group_image"]
# Purposes shown as small pictures (``clean_picture``) rather than kept in full.
PICTURES = frozenset({"avatar", "workspace_logo", "group_image"})
PICTURE_TYPE = "image/webp"

# Declared type -> file extension of the fixed download name.
EXTENSIONS = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}
CONTENT_TYPES = frozenset(EXTENSIONS)

_PNG = b"\x89PNG\r\n\x1a\n"
_JPEG = b"\xff\xd8\xff"
_WEBP_LENGTH = 12


def has_signature(content_type: str, head: bytes) -> bool:
    """Whether ``head``, a file's first bytes, starts as ``content_type`` must."""
    if content_type == "image/jpeg":
        return head.startswith(_JPEG)
    if content_type == "image/png":
        return head.startswith(_PNG)
    if content_type == "image/webp":
        return len(head) >= _WEBP_LENGTH and head[:4] == b"RIFF" and head[8:12] == b"WEBP"
    return False


@dataclass(frozen=True, slots=True)
class StoredFacts:
    """What the worker found in storage for one file (``None``: no object)."""

    size: int | None
    content_type: str | None
    head: bytes


def fits(
    declared_type: str, declared_size: int, size: int | None, content_type: str | None
) -> bool:
    """True when an object of ``size`` bytes stored as ``content_type`` may be what
    was declared: 1 byte to the declared size (never over 10 MB), of that type."""
    if size is None or not 1 <= size <= min(declared_size, MAX_FILE_BYTES):
        return False
    stored_type = (content_type or "").split(";", 1)[0].strip().lower()
    return stored_type == declared_type


def verdict(declared_type: str, declared_size: int, found: StoredFacts) -> bool:
    """True when the stored object is what was declared: present, 1 byte to the
    declared size (never over 10 MB), of the declared type, with its signature."""
    if not fits(declared_type, declared_size, found.size, found.content_type):
        return False
    return has_signature(declared_type, found.head)


def upload_key(object_key: str) -> str:
    """Where a client posts a file's bytes; the checked copy lives at ``object_key``."""
    return f"uploads/{object_key}"


def picture_key(file_id: uuid.UUID) -> str:
    """Where the one copy kept of a checked picture lives. Only the server writes it."""
    return f"pictures/{file_id}"


def download_name(file_id: str, content_type: str) -> str:
    """The fixed name a download is offered under (no client-chosen text)."""
    return f"qrza-{file_id}.{EXTENSIONS[content_type]}"
