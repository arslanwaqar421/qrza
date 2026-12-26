"""Profile pictures, workspace logos and group images.

Revision ID: 0058
Revises: 0057
Create Date: 2026-12-25

A picture is a row of ``qrza.files`` with one of three new purposes (``avatar``,
``workspace_logo``, ``group_image``), uploaded and checked like a receipt. What it is
the picture of points at it: ``users.avatar_file_id``, ``workspaces.logo_file_id`` or
``groups.image_file_id``, each NULL for none.

Setting one is an ordinary UPDATE, so the policies and guards already on those tables
decide who may (the user themselves; an Owner or Admin; a manager of the group) and
refuse an archived workspace or group. ``guard_picture`` adds that the file is the
caller's own checked upload for that purpose, in that workspace. Setting or removing a
logo or group image is audited without the file's id.

Reading, both owned by qrza_policy and answering only a signed-in caller:
- ``app.user_avatar(uuid)``: the id of someone's picture, for the people the caller's
  workspace already names to them (the same people as ``app.user_is_deactivated``).
- ``app.can_see_picture(uuid)``: whether the caller may load a picture. An avatar: their
  own, or that of someone they share a workspace or a group with. A logo: members. A
  group image: its participants. Owners and Admins of a workspace with oversight on also
  see its groups' images and participants.

A picture nothing points at any more (replaced, removed, never used, or its owner's
account anonymised, which clears it) is deleted by the hourly clean-up:
``app.purge_unused_pictures`` answers the ids whose objects then go too. A new file gets a
day first. The foreign keys make a deletion that races with a use fail, not the use.

**The downgrade deletes the picture rows.** Their objects stay in storage.
"""

from collections.abc import Sequence

from alembic import op

from qrza.core.sql import split_statements

revision: str = "0058"
down_revision: str | Sequence[str] | None = "0057"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PURPOSES = "'expense_receipt', 'settlement_proof'"
PICTURES = "'avatar', 'workspace_logo', 'group_image'"

# (table, column): what points at a picture.
COLUMNS = (
    ("users", "avatar_file_id"),
    ("workspaces", "logo_file_id"),
    ("groups", "image_file_id"),
)

AVATAR_FN = "app.user_avatar(uuid)"
SEE_FN = "app.can_see_picture(uuid)"
PURGE_FN = "app.purge_unused_pictures(integer)"
GUARD_FN = "app.guard_picture()"
AUDIT_FN = "app.audit_picture()"
CLEAR_FN = "app.clear_anonymized_avatar()"

GUARD_SQL = """
CREATE FUNCTION app.guard_picture() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    fid uuid;
    wanted text;
    ws uuid;
    file record;
BEGIN
    IF TG_TABLE_NAME = 'users' THEN
        fid := NEW.avatar_file_id;
        wanted := 'avatar';
    ELSIF TG_TABLE_NAME = 'workspaces' THEN
        fid := NEW.logo_file_id;
        wanted := 'workspace_logo';
        ws := NEW.id;
    ELSE
        fid := NEW.image_file_id;
        wanted := 'group_image';
        ws := NEW.workspace_id;
    END IF;
    IF fid IS NULL THEN
        RETURN NEW;
    END IF;
    SELECT f.purpose, f.status INTO file FROM qrza.files f
    WHERE f.id = fid
      AND f.uploader_id = app.current_user_id()
      AND (ws IS NULL OR f.workspace_id = ws);
    IF NOT FOUND THEN
        RAISE EXCEPTION 'file not found' USING ERRCODE = 'no_data_found';
    END IF;
    IF file.purpose <> wanted THEN
        RAISE EXCEPTION 'the file was uploaded for another purpose'
            USING ERRCODE = 'check_violation';
    END IF;
    IF file.status <> 'ready' THEN
        RAISE EXCEPTION 'the file is not ready' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$
"""

AUDIT_SQL = """
CREATE FUNCTION app.audit_picture() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF TG_TABLE_NAME = 'workspaces' THEN
        PERFORM app.audit_write(NEW.id, NULL, 'workspace.updated', 'workspace', NEW.id,
            format('%s %s the workspace logo', app.audit_actor(),
                   CASE WHEN NEW.logo_file_id IS NULL THEN 'removed' ELSE 'changed' END),
            NULL, NULL);
    ELSE
        PERFORM app.audit_write(NEW.workspace_id, NEW.id, 'group.updated', 'group', NEW.id,
            format('%s %s the group picture', app.audit_actor(NEW.id),
                   CASE WHEN NEW.image_file_id IS NULL THEN 'removed' ELSE 'changed' END),
            NULL, NULL);
    END IF;
    RETURN NULL;
END $$
"""

CLEAR_SQL = """
CREATE FUNCTION app.clear_anonymized_avatar() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    NEW.avatar_file_id := NULL;
    RETURN NEW;
END $$
"""

TRIGGERS_SQL = """
CREATE TRIGGER guard_picture BEFORE INSERT OR UPDATE OF avatar_file_id ON qrza.users
    FOR EACH ROW EXECUTE FUNCTION app.guard_picture();
CREATE TRIGGER guard_picture BEFORE INSERT OR UPDATE OF logo_file_id ON qrza.workspaces
    FOR EACH ROW EXECUTE FUNCTION app.guard_picture();
CREATE TRIGGER guard_picture BEFORE INSERT OR UPDATE OF image_file_id ON qrza.groups
    FOR EACH ROW EXECUTE FUNCTION app.guard_picture();
CREATE TRIGGER audit_picture AFTER UPDATE OF logo_file_id ON qrza.workspaces
    FOR EACH ROW WHEN (OLD.logo_file_id IS DISTINCT FROM NEW.logo_file_id)
    EXECUTE FUNCTION app.audit_picture();
CREATE TRIGGER audit_picture AFTER UPDATE OF image_file_id ON qrza.groups
    FOR EACH ROW WHEN (OLD.image_file_id IS DISTINCT FROM NEW.image_file_id)
    EXECUTE FUNCTION app.audit_picture();
CREATE TRIGGER clear_anonymized_avatar BEFORE UPDATE OF status ON qrza.users
    FOR EACH ROW WHEN (NEW.status = 'anonymized')
    EXECUTE FUNCTION app.clear_anonymized_avatar();
"""

AVATAR_SQL = """
CREATE FUNCTION app.user_avatar(p_user uuid) RETURNS uuid
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT u.avatar_file_id FROM qrza.users u
    WHERE u.id = p_user
      AND app.current_user_id() IS NOT NULL
      AND (
          u.id = app.current_user_id()
          OR (
              (app.member_role(app.current_workspace()) IS NOT NULL
               OR app.participates_in_workspace())
              AND (
                  EXISTS (SELECT 1 FROM qrza.workspace_members m
                          WHERE m.workspace_id = app.current_workspace() AND m.user_id = u.id)
                  OR EXISTS (SELECT 1 FROM qrza.group_participants p
                             WHERE p.workspace_id = app.current_workspace() AND p.user_id = u.id)
              )
          )
      )
$$
"""

SEE_SQL = """
CREATE FUNCTION app.can_see_picture(p_file uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    WITH mine AS (
        SELECT m.workspace_id, m.role IN ('owner', 'admin') AND w.oversight_enabled AS oversees
        FROM qrza.workspace_members m JOIN qrza.workspaces w ON w.id = m.workspace_id
        WHERE m.user_id = app.current_user_id() AND m.status = 'active'
    ), taking_part AS (
        SELECT p.group_id, p.workspace_id, p.user_id FROM qrza.group_participants p
        WHERE p.status = 'active'
          AND (p.participant_type = 'external' OR EXISTS (
              SELECT 1 FROM qrza.workspace_members m
              WHERE m.workspace_id = p.workspace_id AND m.user_id = p.user_id
                AND m.status = 'active'))
    )
    SELECT EXISTS (
        SELECT 1 FROM qrza.users u
        WHERE u.avatar_file_id = p_file AND (
            u.id = app.current_user_id()
            OR EXISTS (SELECT 1 FROM mine JOIN qrza.workspace_members m USING (workspace_id)
                       WHERE m.user_id = u.id AND m.status = 'active')
            OR EXISTS (SELECT 1 FROM taking_part them
                       WHERE them.user_id = u.id AND (
                           EXISTS (SELECT 1 FROM taking_part me
                                   WHERE me.group_id = them.group_id
                                     AND me.user_id = app.current_user_id())
                           OR EXISTS (SELECT 1 FROM mine
                                      WHERE mine.workspace_id = them.workspace_id
                                        AND mine.oversees))))
    ) OR EXISTS (
        SELECT 1 FROM qrza.workspaces w JOIN mine ON mine.workspace_id = w.id
        WHERE w.logo_file_id = p_file
    ) OR EXISTS (
        SELECT 1 FROM qrza.groups g
        WHERE g.image_file_id = p_file AND (
            EXISTS (SELECT 1 FROM taking_part me
                    WHERE me.group_id = g.id AND me.user_id = app.current_user_id())
            OR EXISTS (SELECT 1 FROM mine
                       WHERE mine.workspace_id = g.workspace_id AND mine.oversees))
    )
$$
"""

# A picture (alias f) the clean-up may delete.
UNUSED = f"""f.purpose IN ({PICTURES}) AND f.status <> 'pending'
          AND f.created_at < now() - interval '1 day'
          AND NOT EXISTS (SELECT 1 FROM qrza.users u WHERE u.avatar_file_id = f.id)
          AND NOT EXISTS (SELECT 1 FROM qrza.workspaces w WHERE w.logo_file_id = f.id)
          AND NOT EXISTS (SELECT 1 FROM qrza.groups g WHERE g.image_file_id = f.id)"""  # noqa: S608 - fixed text

PURGE_SQL = f"""
CREATE FUNCTION app.purge_unused_pictures(p_limit integer) RETURNS SETOF uuid
LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    DELETE FROM qrza.files WHERE id IN (
        SELECT f.id FROM qrza.files f
        WHERE f.workspace_id = app.current_workspace()
          AND {UNUSED}
        LIMIT least(greatest(p_limit, 0), 1000))
    RETURNING id
$$
"""  # noqa: S608 - fixed text

# As in 0046, with (or, for the downgrade, without) the unused pictures.
WORKSPACES_TEMPLATE = """
CREATE OR REPLACE FUNCTION app.cleanup_workspaces(p_limit integer) RETURNS SETOF uuid
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT ws FROM (
        SELECT n.workspace_id FROM qrza.notifications n
        WHERE n.read_at IS NOT NULL AND n.created_at < now() - interval '30 days'
        UNION
        SELECT f.workspace_id FROM qrza.files f
        WHERE f.status = 'pending' AND f.upload_expires_at <= now()
        UNION
        {pictures}SELECT x.workspace_id FROM qrza.report_exports x
        WHERE x.status = 'ready' AND x.expires_at <= now()
        UNION
        SELECT e.workspace_id FROM qrza.outbox_events e
        WHERE e.published_at < now() - interval '3 days'
        UNION
        SELECT i.workspace_id FROM qrza.workspace_invitations i
        WHERE i.status = 'pending' AND i.expires_at <= now()
        UNION
        SELECT g.workspace_id FROM qrza.group_invitations g
        WHERE g.status = 'pending' AND g.expires_at <= now()
    ) due (ws)
    WHERE ws IS NOT NULL
    ORDER BY ws
    LIMIT least(greatest(p_limit, 0), 1000)
$$
"""
UNUSED_WORKSPACES = f"""SELECT f.workspace_id FROM qrza.files f
        WHERE {UNUSED}
        UNION
        """  # noqa: S608 - fixed text

JANITOR_READS = {
    "files": "purpose, created_at",
    "users": "avatar_file_id",
    "workspaces": "logo_file_id",
    "groups": "image_file_id",
}


def _purposes(allowed: str) -> None:
    op.execute("ALTER TABLE qrza.files DROP CONSTRAINT files_purpose_check")
    op.execute(
        f"ALTER TABLE qrza.files ADD CONSTRAINT files_purpose_check CHECK (purpose IN ({allowed}))"
    )


def _replace_cleanup_workspaces(pictures: str) -> None:
    # Owned by qrza_policy since 0046: only its owner may replace it.
    op.execute("GRANT CREATE ON SCHEMA app TO qrza_policy")
    op.execute("SET LOCAL ROLE qrza_policy")
    op.execute(WORKSPACES_TEMPLATE.replace("{pictures}", pictures))
    op.execute("SET LOCAL ROLE qrza_owner")
    op.execute("REVOKE CREATE ON SCHEMA app FROM qrza_policy")


def upgrade() -> None:
    _purposes(f"{PURPOSES}, {PICTURES}")
    op.execute(
        "CREATE INDEX ix_files_pictures ON qrza.files (workspace_id, created_at)"
        f" WHERE purpose IN ({PICTURES})"
    )
    for table, column in COLUMNS:
        op.execute(f"ALTER TABLE qrza.{table} ADD COLUMN {column} uuid REFERENCES qrza.files (id)")
        op.execute(
            f"CREATE UNIQUE INDEX uq_{table}_{column} ON qrza.{table} ({column})"
            f" WHERE {column} IS NOT NULL"
        )
    # qrza_app writes its own avatar but reads it only through app.user_avatar.
    op.execute("GRANT UPDATE (avatar_file_id) ON qrza.users TO qrza_app")

    for sql in (GUARD_SQL, AUDIT_SQL, CLEAR_SQL):
        op.execute(sql)
    for statement in split_statements(TRIGGERS_SQL):
        op.execute(statement)
    for fn in (GUARD_FN, AUDIT_FN, CLEAR_FN):
        op.execute(f"REVOKE ALL ON FUNCTION {fn} FROM PUBLIC")

    for table, columns in JANITOR_READS.items():
        op.execute(f"GRANT SELECT ({columns}) ON qrza.{table} TO qrza_janitor")
    # Same pattern as 0046: CREATE on the schema only to take ownership.
    for signature, body, owner in (
        (AVATAR_FN, AVATAR_SQL, "qrza_policy"),
        (SEE_FN, SEE_SQL, "qrza_policy"),
        (PURGE_FN, PURGE_SQL, "qrza_janitor"),
    ):
        op.execute(f"GRANT CREATE ON SCHEMA app TO {owner}")
        op.execute(body)
        op.execute(f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {signature} TO qrza_app")
        op.execute(f"ALTER FUNCTION {signature} OWNER TO {owner}")
        op.execute(f"REVOKE CREATE ON SCHEMA app FROM {owner}")
    op.execute("GRANT CREATE ON SCHEMA app TO qrza_policy")
    op.execute(f"ALTER FUNCTION {GUARD_FN} OWNER TO qrza_policy")
    op.execute("REVOKE CREATE ON SCHEMA app FROM qrza_policy")
    _replace_cleanup_workspaces(UNUSED_WORKSPACES)


def downgrade() -> None:
    _replace_cleanup_workspaces("")
    for fn in (PURGE_FN, SEE_FN, AVATAR_FN):
        op.execute(f"DROP FUNCTION {fn}")
    for table, columns in JANITOR_READS.items():
        op.execute(f"REVOKE SELECT ({columns}) ON qrza.{table} FROM qrza_janitor")  # noqa: S608
    op.execute("DROP TRIGGER clear_anonymized_avatar ON qrza.users")
    for table in ("groups", "workspaces"):
        op.execute(f"DROP TRIGGER audit_picture ON qrza.{table}")
    for table, column in COLUMNS:
        op.execute(f"DROP TRIGGER guard_picture ON qrza.{table}")
        op.execute(f"ALTER TABLE qrza.{table} DROP COLUMN {column}")
    for fn in (GUARD_FN, AUDIT_FN, CLEAR_FN):
        op.execute(f"DROP FUNCTION {fn}")
    op.execute("DROP INDEX qrza.ix_files_pictures")
    # The table's own row-level security would hide these rows from its owner.
    op.execute("ALTER TABLE qrza.files NO FORCE ROW LEVEL SECURITY")
    op.execute(f"DELETE FROM qrza.files WHERE purpose IN ({PICTURES})")  # noqa: S608
    op.execute("ALTER TABLE qrza.files FORCE ROW LEVEL SECURITY")
    _purposes(PURPOSES)
