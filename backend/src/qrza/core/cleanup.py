"""Clean-up jobs (SAD 4.6 and 7.1; migration 0046).

``clean_up`` runs in the worker, hourly by Beat on the ``scheduled`` queue. It
asks which workspaces have something to clean (ids only), then for each one, with
that workspace in context and no user (the system), in one transaction, and
last once with no workspace, for the notifications that belong to none:

- deletes read notifications created over 30 days ago;
- deletes files still pending once their upload window has passed;
- deletes profile pictures, logos and group images nothing uses any more, a day
  after they were uploaded at the earliest;
- deletes ready exports past their download expiry;
- deletes outbox events published over 3 days ago;
- marks pending invitations past their expiry 'expired' (workspace and group).

Rows are deleted only by the database's ``app.purge_*`` functions, each bounded
to ``CLEANUP_BATCH`` rows and to rows that are already dead, so a second run, or
two at once, removes nothing more; what one pass leaves is taken by the next.
Once a workspace's transaction has committed, the objects of the files and
exports it deleted are removed from storage; one that cannot be is expired by
the bucket's lifecycle rule within a day. A workspace that fails is logged and
left for the next pass. Object keys are never logged.
"""

import uuid
from collections.abc import Iterable
from dataclasses import dataclass

from anyio import to_thread
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from qrza.core.db import TenantContext, sqlstate, tenant_session
from qrza.core.logging import get_logger
from qrza.core.storage import PICTURES_PREFIX, UPLOADS_PREFIX, ObjectStorage, StorageError

CLEANUP_TASK = "qrza.clean_up"
CLEANUP_QUEUE = "scheduled"
CLEANUP_EVERY_SECONDS = 3600
# Per pass: this many workspaces, and this many rows of each kind in each.
CLEANUP_WORKSPACES = 1000
CLEANUP_BATCH = 1000

log = get_logger(__name__)

Sessions = async_sessionmaker[AsyncSession]


@dataclass(frozen=True, slots=True)
class Swept:
    """What one pass removed (or, for invitations, marked expired)."""

    notifications: int = 0
    uploads: int = 0
    pictures: int = 0
    exports: int = 0
    outbox_events: int = 0
    invitations: int = 0

    def __add__(self, other: "Swept") -> "Swept":
        return Swept(
            self.notifications + other.notifications,
            self.uploads + other.uploads,
            self.pictures + other.pictures,
            self.exports + other.exports,
            self.outbox_events + other.outbox_events,
            self.invitations + other.invitations,
        )


async def _workspaces(sessions: Sessions) -> list[uuid.UUID]:
    async with tenant_session(sessions, TenantContext()) as session:
        rows = await session.scalars(
            text("SELECT app.cleanup_workspaces(:n)"), {"n": CLEANUP_WORKSPACES}
        )
        return list(rows)


async def _sweep(sessions: Sessions, workspace_id: uuid.UUID | None) -> tuple[Swept, list[str]]:
    """Clean one workspace as the system; the object keys to delete once committed."""
    params = {"n": CLEANUP_BATCH}
    async with tenant_session(sessions, TenantContext(workspace_id=workspace_id)) as session:
        notifications = await session.scalar(
            text("SELECT app.purge_read_notifications(:n)"), params
        )
        uploads = list(
            await session.scalars(text("SELECT app.purge_abandoned_uploads(:n)"), params)
        )
        pictures = list(await session.scalars(text("SELECT app.purge_unused_pictures(:n)"), params))
        exports = list(await session.scalars(text("SELECT app.purge_expired_exports(:n)"), params))
        outbox_events = await session.scalar(text("SELECT app.purge_delivered_outbox(:n)"), params)
        invitations = await session.scalar(text("SELECT app.expire_invitations()"))
    swept = Swept(
        notifications=notifications or 0,
        uploads=len(uploads),
        pictures=len(pictures),
        exports=len(exports),
        outbox_events=outbox_events or 0,
        invitations=invitations or 0,
    )
    # Pending uploads only ever reached their upload key; exports live at theirs.
    dead = [UPLOADS_PREFIX + key for key in uploads]
    dead += [f"{PICTURES_PREFIX}{file_id}" for file_id in pictures]
    return swept, dead + exports


async def _delete_objects(storage: ObjectStorage, keys: Iterable[str]) -> None:
    for key in keys:
        try:
            await to_thread.run_sync(storage.delete, key)
        except StorageError as error:
            log.warning("cleanup_object_not_deleted", error=type(error).__name__)


async def clean_up(sessions: Sessions, storage: ObjectStorage) -> Swept:
    total = Swept()
    # A last pass with no workspace: security notices (and their outbox events)
    # belong to no workspace.
    for workspace_id in [*await _workspaces(sessions), None]:
        try:
            swept, keys = await _sweep(sessions, workspace_id)
        except DBAPIError as error:
            log.warning(
                "cleanup_workspace_failed",
                workspace_id=str(workspace_id) if workspace_id else None,
                state=sqlstate(error),
            )
            continue
        await _delete_objects(storage, keys)
        total += swept
    return total
