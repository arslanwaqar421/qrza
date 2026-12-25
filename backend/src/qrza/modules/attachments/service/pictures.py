"""Setting, removing and reading profile pictures, workspace logos and group images.

Each is a checked upload of the caller's own (``service.uploads``) for that purpose.
``None`` removes it. A person changes their own picture, an Owner or Admin the
workspace's logo, and a manager of a group its image; nothing changes in an archived
workspace or group. The database refuses the same. What a new picture replaces is
deleted by the hourly clean-up.
"""

import uuid
from collections.abc import Iterator
from contextlib import contextmanager

from anyio import to_thread
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from qrza.core.db import TenantContext, db_message, sqlstate, tenant_session
from qrza.core.storage import ObjectStorage
from qrza.modules.attachments.domain.errors import (
    AlreadyAttachedError,
    FileError,
    FileNotReadyError,
    GroupArchivedError,
    NoSuchFileError,
    PictureForbiddenError,
    PictureNotFoundError,
    WorkspaceArchivedError,
    WrongPurposeError,
)
from qrza.modules.attachments.domain.files import MAX_FILE_BYTES, picture_key
from qrza.modules.attachments.repo import pictures as repo
from qrza.modules.groups.public import visible_group, writable_group
from qrza.modules.tenancy.public import WorkspaceScope, get_workspace

Sessions = async_sessionmaker[AsyncSession]

# The guards' messages (migrations 0004 and 0058), matched exactly.
_MESSAGES: dict[str, type[FileError]] = {
    "file not found": NoSuchFileError,
    "the file is not ready": FileNotReadyError,
    "the file was uploaded for another purpose": WrongPurposeError,
    "the workspace is archived": WorkspaceArchivedError,
    "the group is archived": GroupArchivedError,
}


@contextmanager
def _translated() -> Iterator[None]:
    """The database's known refusals as ``FileError``s; anything else unchanged."""
    try:
        yield
    except DBAPIError as error:
        state = sqlstate(error)
        known: type[FileError] | None = None
        if state in ("P0002", "23514"):
            known = _MESSAGES.get(db_message(error) or "")
        elif state == "42501":
            known = PictureForbiddenError
        elif state == "23505":  # the picture of another group already
            known = AlreadyAttachedError
        if known is None:
            raise
        raise known from None


async def set_avatar(sessions: Sessions, user_id: uuid.UUID, file_id: uuid.UUID | None) -> None:
    with _translated():
        async with tenant_session(sessions, TenantContext(user_id=user_id)) as session:
            await repo.set_avatar(session, file_id)


async def set_logo(scope: WorkspaceScope, file_id: uuid.UUID | None) -> None:
    if not scope.is_manager:
        raise PictureForbiddenError
    if (await get_workspace(scope)).archived:
        raise WorkspaceArchivedError
    with _translated():
        await repo.set_logo(scope.session, file_id)


async def set_group_image(
    scope: WorkspaceScope, group_id: uuid.UUID, file_id: uuid.UUID | None
) -> None:
    """``GroupsError`` when the caller cannot see the group or it is archived."""
    if not (await visible_group(scope, group_id)).is_manager:
        raise PictureForbiddenError
    await writable_group(scope, group_id)
    with _translated():
        await repo.set_group_image(scope.session, group_id, file_id)


async def read_picture(
    sessions: Sessions, storage: ObjectStorage, user_id: uuid.UUID, file_id: uuid.UUID
) -> bytes:
    async with tenant_session(sessions, TenantContext(user_id=user_id)) as session:
        if not await repo.can_see(session, file_id):
            raise PictureNotFoundError
    key = picture_key(file_id)
    data = await to_thread.run_sync(storage.read_prefix, key, MAX_FILE_BYTES)
    if not data:
        raise PictureNotFoundError
    return data
