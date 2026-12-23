"""Clean copies of uploaded images: their SHA-256 (SAD 7.3).

Revision ID: 0047
Revises: 0046
Create Date: 2026-12-23

The file check now re-encodes every image before it marks it ready (no EXIF,
GPS or other metadata) and writes a 512 px thumbnail beside it. ``files.sha256``
records the SHA-256 of the clean bytes, the ones served. It is server-owned:
``guard_file_write`` clears it on insert, on completion and on quarantine, and
only the check's own move (``app.file_check`` on) may set it.
``ck_files_ready_sha256`` makes it required for every file marked ready from
now on; it is NOT VALID, because files checked before this change have none.
``ck_files_ready_size`` now holds ``actual_size_bytes`` (the clean copy's size,
which re-encoding can make larger than declared) to the 10 MB file limit
rather than to the declared size; the check enforces the quota with it.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0047"
down_revision: str | Sequence[str] | None = "0046"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# As in 0019, for the downgrade.
PREVIOUS_GUARD_SQL = """
CREATE OR REPLACE FUNCTION app.guard_file_write() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        NEW.uploader_id := app.current_user_id();
        NEW.object_key := 'ws/' || NEW.workspace_id::text || '/' || NEW.id::text;
        NEW.status := 'pending';
        NEW.actual_size_bytes := NULL;
        NEW.created_at := now();
        NEW.upload_expires_at := now() + interval '5 minutes';
        NEW.completed_at := NULL;
        NEW.checked_at := NULL;
        RETURN NEW;
    END IF;

    IF (NEW.id, NEW.workspace_id, NEW.uploader_id, NEW.purpose, NEW.content_type,
        NEW.size_bytes, NEW.object_key, NEW.created_at, NEW.upload_expires_at)
       IS DISTINCT FROM
       (OLD.id, OLD.workspace_id, OLD.uploader_id, OLD.purpose, OLD.content_type,
        OLD.size_bytes, OLD.object_key, OLD.created_at, OLD.upload_expires_at) THEN
        RAISE EXCEPTION 'a file cannot be rewritten' USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF OLD.status = 'pending' AND NEW.status = 'uploaded' THEN
        IF OLD.upload_expires_at <= now() THEN
            RAISE EXCEPTION 'the upload has expired' USING ERRCODE = 'check_violation';
        END IF;
        NEW.completed_at := now();
        NEW.actual_size_bytes := NULL;
        NEW.checked_at := NULL;
        RETURN NEW;
    END IF;
    IF OLD.status = 'uploaded' AND NEW.status IN ('ready', 'quarantined')
       AND coalesce(current_setting('app.file_check', true), '') = 'on' THEN
        NEW.completed_at := OLD.completed_at;
        NEW.checked_at := now();
        RETURN NEW;
    END IF;
    RAISE EXCEPTION 'not allowed to move this file' USING ERRCODE = 'insufficient_privilege';
END $$
"""

GUARD_SQL = PREVIOUS_GUARD_SQL.replace(
    "        NEW.checked_at := NULL;\n        RETURN NEW;",
    "        NEW.checked_at := NULL;\n        NEW.sha256 := NULL;\n        RETURN NEW;",
).replace(
    "        NEW.checked_at := now();\n        RETURN NEW;",
    "        NEW.checked_at := now();\n"
    "        IF NEW.status = 'quarantined' THEN\n"
    "            NEW.sha256 := NULL;\n"
    "        END IF;\n"
    "        RETURN NEW;",
)


def upgrade() -> None:
    op.execute(
        "ALTER TABLE qrza.files ADD COLUMN sha256 bytea"
        " CONSTRAINT ck_files_sha256 CHECK (octet_length(sha256) = 32)"
    )
    op.execute(
        "ALTER TABLE qrza.files ADD CONSTRAINT ck_files_ready_sha256"
        " CHECK (status <> 'ready' OR sha256 IS NOT NULL) NOT VALID"
    )
    op.execute(GUARD_SQL)
    op.execute("GRANT UPDATE (sha256) ON qrza.files TO qrza_app")
    # actual_size_bytes is the clean copy's, which re-encoding can make larger
    # than declared; it is still held to the 10 MB file limit (and the quota).
    op.execute("ALTER TABLE qrza.files DROP CONSTRAINT ck_files_ready_size")
    op.execute(
        "ALTER TABLE qrza.files ADD CONSTRAINT ck_files_ready_size"
        " CHECK (status <> 'ready' OR actual_size_bytes BETWEEN 1 AND 10485760)"
    )


def downgrade() -> None:
    # NOT VALID: clean copies recorded since may be larger than declared.
    op.execute("ALTER TABLE qrza.files DROP CONSTRAINT ck_files_ready_size")
    op.execute(
        "ALTER TABLE qrza.files ADD CONSTRAINT ck_files_ready_size"
        " CHECK (status <> 'ready' OR actual_size_bytes BETWEEN 1 AND size_bytes) NOT VALID"
    )
    op.execute(PREVIOUS_GUARD_SQL)
    op.execute("ALTER TABLE qrza.files DROP COLUMN sha256")
