"""File uploads through the API and the worker's check, against the real database,
with object storage and the check queue faked."""

import asyncio
import hashlib
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from anyio import to_thread
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from structlog.testing import capture_logs

from qrza.core.antivirus import ScanUnavailableError
from qrza.core.storage import PresignedPost, StorageError, StoredObject
from qrza.modules.attachments.api import routes
from qrza.modules.attachments.public import CheckRequest, check_upload, quarantine_upload
from qrza.modules.attachments.service import uploads

from ..images import FORMATS, SECRET, image_bytes, low_quality_jpeg, opened, palette_png
from .helpers import Sessions, run
from .test_groups_api import Api, Person, Team, api, codes, team
from .test_workspaces_api import execute

pytestmark = pytest.mark.integration

__all__ = ["api", "team"]  # fixtures used by name

JPEG = image_bytes("image/jpeg")
PNG = image_bytes("image/png")
WEBP = image_bytes("image/webp")
FILES = {"image/jpeg": JPEG, "image/png": PNG, "image/webp": WEBP}


@dataclass
class Stored:
    data: bytes
    content_type: str | None

    @property
    def etag(self) -> str:
        return f'"{hashlib.md5(self.data, usedforsecurity=False).hexdigest()}"'


@dataclass
class FakeStorage:
    """In-memory ``ObjectStorage``. ``failing`` makes every call raise
    ``StorageError``; ``replace_after_copy`` swaps the copied source's bytes
    right after the copy, as a second upload in the window would;
    ``after_head`` and ``after_copy`` run (in the worker's thread) after each
    head and copy. Copies are recorded in ``copies``."""

    objects: dict[str, Stored] = field(default_factory=dict)
    posts: list[tuple[str, str, int, int]] = field(default_factory=list)
    copies: list[tuple[str, str]] = field(default_factory=list)
    failing: bool = False
    replace_after_copy: bytes | None = None
    after_head: Callable[[str], None] | None = None
    after_copy: Callable[[str, str], None] | None = None

    def put(self, key: str, data: bytes, content_type: str | None) -> None:
        self.objects[key] = Stored(data, content_type)

    def _check(self) -> None:
        if self.failing:
            raise StorageError("SlowDown")

    def presign_post(
        self, key: str, content_type: str, max_bytes: int, expires_seconds: int
    ) -> PresignedPost:
        self.posts.append((key, content_type, max_bytes, expires_seconds))
        return PresignedPost(
            url="https://files.test/qrza",
            fields={
                "key": key,
                "Content-Type": content_type,
                "policy": "p",
                "x-amz-signature": "s",
            },
        )

    def presign_get(self, key: str, content_type: str, filename: str, expires_seconds: int) -> str:
        return f"https://files.test/qrza/{key}?type={content_type}&name={filename}"

    def head(self, key: str) -> StoredObject | None:
        self._check()
        found = self.objects.get(key)
        if self.after_head is not None:
            self.after_head(key)
        if found is None:
            return None
        return StoredObject(len(found.data), found.content_type, found.etag)

    def read_prefix(self, key: str, length: int) -> bytes:
        self._check()
        found = self.objects.get(key)
        return b"" if found is None else found.data[:length]

    def copy(self, source: str, target: str, *, if_match: str | None = None) -> bool:
        self._check()
        found = self.objects.get(source)
        if found is None:
            return False
        if if_match is not None and found.etag != if_match:
            raise StorageError("PreconditionFailed")
        self.copies.append((source, target))
        self.objects[target] = Stored(found.data, found.content_type)
        if self.replace_after_copy is not None:
            found.data = self.replace_after_copy
        if self.after_copy is not None:
            self.after_copy(source, target)
        return True

    def delete(self, key: str) -> None:
        self._check()
        self.objects.pop(key, None)


@dataclass
class Queue:
    queued: list[CheckRequest] = field(default_factory=list)
    broken: bool = False

    async def enqueue(self, request: CheckRequest) -> None:
        if self.broken:
            raise ConnectionError("broker down")
        self.queued.append(request)


@dataclass
class Fakes:
    storage: FakeStorage
    queue: Queue
    attempts: "FakeAttempts"
    scanner: "FakeScanner"


@dataclass
class FakeScanner:
    """Records what it scanned; reports ``found`` and raises while ``down``."""

    scanned: list[bytes] = field(default_factory=list)
    found: str | None = None
    down: bool = False

    def scan(self, data: bytes) -> str | None:
        if self.down:
            raise ScanUnavailableError("ConnectionRefusedError")
        self.scanned.append(data)
        return self.found


@dataclass
class FakeAttempts:
    """The decode marks, in memory."""

    marked: set[uuid.UUID] = field(default_factory=set)
    begun: list[uuid.UUID] = field(default_factory=list)

    def begin(self, file_id: uuid.UUID) -> bool:
        self.begun.append(file_id)
        if file_id in self.marked:
            return False
        self.marked.add(file_id)
        return True

    def end(self, file_id: uuid.UUID) -> None:
        self.marked.discard(file_id)


@pytest.fixture
def fakes(api: Api) -> Fakes:
    found = Fakes(FakeStorage(), Queue(), FakeAttempts(), FakeScanner())
    api.app.state.file_storage = found.storage
    api.app.state.upload_checks = found.queue
    return found


def ask(content_type: str = "image/png", size: int = len(PNG), **changes: Any) -> dict[str, Any]:
    return {
        "purpose": "expense_receipt",
        "content_type": content_type,
        "size_bytes": size,
        **changes,
    }


async def request_upload(api: Api, team: Team, who: Person, body: dict[str, Any]) -> dict[str, Any]:
    response = await api.call("POST", f"{team.path}/uploads", who, body)
    assert response.status_code == 201, response.text
    assert response.headers["cache-control"] == "private, no-store"
    return dict(response.json())


async def complete(api: Api, team: Team, who: Person, file_id: str) -> Any:
    return await api.call("POST", f"{team.path}/uploads/{file_id}/complete", who)


async def uploaded(
    api: Api,
    team: Team,
    fakes: Fakes,
    who: Person,
    content_type: str = "image/png",
    *,
    data: bytes | None = None,
    stored_type: str | None = None,
) -> CheckRequest:
    """Request an upload, put the bytes where the form says and complete it."""
    data = FILES[content_type] if data is None else data
    upload = await request_upload(api, team, who, ask(content_type, len(data)))
    fakes.storage.put(upload["fields"]["key"], data, stored_type or content_type)
    response = await complete(api, team, who, upload["file_id"])
    assert response.status_code == 202, response.text
    return fakes.queue.queued[-1]


async def check(app_sessions: Sessions, fakes: Fakes, request: CheckRequest) -> str | None:
    return await check_upload(
        app_sessions, fakes.storage, request, attempts=fakes.attempts, scanner=fakes.scanner
    )


async def status(app_sessions: Sessions, request: CheckRequest) -> tuple[str, int | None]:
    [row] = await run(
        app_sessions,
        "SELECT status, actual_size_bytes FROM files WHERE id = :id",
        user=request.user_id,
        workspace=request.workspace_id,
        id=request.file_id,
    )
    return row.status, row.actual_size_bytes


def clean_size(fakes: Fakes, request: CheckRequest) -> int:
    """The size of the clean copy the check stored (what is recorded and served)."""
    return len(fakes.storage.objects[f"ws/{request.workspace_id}/{request.file_id}"].data)


async def test_an_upload_is_requested_completed_checked_and_downloaded(
    api: Api, team: Team, fakes: Fakes, app_sessions: Sessions
) -> None:
    upload = await request_upload(api, team, team.member, ask())
    file_id = upload["file_id"]
    assert set(upload) == {"file_id", "url", "fields", "expires_at"}
    key = f"uploads/ws/{team.ws}/{file_id}"
    assert upload["fields"]["key"] == key
    assert fakes.storage.posts == [(key, "image/png", len(PNG), fakes.storage.posts[0][3])]
    assert 280 <= fakes.storage.posts[0][3] <= 300
    expires = datetime.fromisoformat(upload["expires_at"])
    assert timedelta(minutes=4) < expires - datetime.now(UTC) <= timedelta(minutes=5)

    url = f"{team.path}/files/{file_id}/url"
    assert codes(await api.call("GET", url, team.member)) == [(409, "file_not_ready")]

    fakes.storage.put(key, PNG, "image/png")
    done = await complete(api, team, team.member, file_id)
    assert done.status_code == 202, done.text
    assert done.json() == {"file_id": file_id, "status": "uploaded"}
    assert done.headers["cache-control"] == "private, no-store"
    request = CheckRequest(uuid.UUID(file_id), team.member.id, team.id)
    assert fakes.queue.queued == [request]
    assert codes(await api.call("GET", url, team.member)) == [(409, "file_not_ready")]

    assert await check(app_sessions, fakes, request) == "ready"
    assert await status(app_sessions, request) == ("ready", clean_size(fakes, request))
    # The checked version moved to the file's own key; the upload key is gone.
    assert set(fakes.storage.objects) == {
        f"ws/{team.ws}/{file_id}",
        f"thumbs/ws/{team.ws}/{file_id}",
    }

    link = await api.call("GET", url, team.member)
    assert link.status_code == 200, link.text
    assert link.headers["cache-control"] == "private, no-store"
    body = link.json()
    assert body["url"] == (
        f"https://files.test/qrza/ws/{team.ws}/{file_id}?type=image/png&name=qrza-{file_id}.png"
    )
    left = datetime.fromisoformat(body["expires_at"]) - datetime.now(UTC)
    assert timedelta(minutes=4) < left <= timedelta(minutes=5)


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        (ask("image/gif"), (415, "file_type_not_allowed")),
        (ask("text/html"), (415, "file_type_not_allowed")),
        (ask("IMAGE/PNG"), (415, "file_type_not_allowed")),
        (ask("image/png", 10 * 1024 * 1024 + 1), (413, "file_too_large")),
        (ask(purpose="passport"), (422, "validation_failed")),
        (ask(size=0), (422, "validation_failed")),
        (ask(size=-5), (422, "validation_failed")),
        (ask(size="100"), (422, "validation_failed")),
        (ask(content_type=""), (422, "validation_failed")),
        (ask(object_key="ws/other/evil"), (422, "validation_failed")),
        ({"purpose": "expense_receipt", "content_type": "image/png"}, (422, "validation_failed")),
    ],
)
async def test_bad_requests_are_refused(
    api: Api, team: Team, fakes: Fakes, body: dict[str, Any], expected: tuple[int, str]
) -> None:
    response = await api.call("POST", f"{team.path}/uploads", team.member, body)
    assert codes(response) == [expected]
    assert fakes.storage.posts == []


async def test_the_largest_allowed_file_is_accepted(api: Api, team: Team, fakes: Fakes) -> None:
    await request_upload(api, team, team.member, ask("image/webp", 10 * 1024 * 1024))
    assert fakes.storage.posts[0][2] == 10 * 1024 * 1024


async def test_owners_admins_and_members_upload_but_viewers_do_not(
    api: Api, team: Team, fakes: Fakes
) -> None:
    for who in (team.owner, team.admin, team.member):
        await request_upload(api, team, who, ask())
    viewer = await api.call("POST", f"{team.path}/uploads", team.viewer, ask())
    assert codes(viewer) == [(403, "forbidden")]
    assert len(fakes.storage.posts) == 3


async def test_outsiders_find_nothing(api: Api, team: Team, fakes: Fakes) -> None:
    request = await uploaded(api, team, fakes, team.member)
    for method, path in (
        ("POST", f"{team.path}/uploads"),
        ("POST", f"{team.path}/uploads/{request.file_id}/complete"),
        ("GET", f"{team.path}/files/{request.file_id}/url"),
    ):
        response = await api.call(method, path, team.outsider, ask())
        assert codes(response) == [(404, "not_found")], path


async def test_other_members_cannot_complete_or_download_someone_elses_file(
    api: Api, team: Team, fakes: Fakes, app_sessions: Sessions
) -> None:
    upload = await request_upload(api, team, team.member, ask())
    fakes.storage.put(upload["fields"]["key"], PNG, "image/png")
    for who in (team.other, team.owner, team.admin):
        response = await complete(api, team, who, upload["file_id"])
        assert codes(response) == [(404, "file_not_found")]
    assert fakes.queue.queued == []
    response = await complete(api, team, team.member, upload["file_id"])
    assert response.status_code == 202
    await check(app_sessions, fakes, fakes.queue.queued[0])
    for who in (team.other, team.owner, team.viewer):
        response = await api.call("GET", f"{team.path}/files/{upload['file_id']}/url", who)
        assert codes(response) == [(404, "file_not_found")]
    unknown = await api.call("GET", f"{team.path}/files/{uuid.uuid4()}/url", team.member)
    assert codes(unknown) == [(404, "file_not_found")]


async def test_a_file_is_not_found_through_another_workspace(
    api: Api, team: Team, fakes: Fakes, app_sessions: Sessions
) -> None:
    request = await uploaded(api, team, fakes, team.member)
    await check(app_sessions, fakes, request)
    other = (await api.ok("POST", "/workspaces", team.member, {"name": "Mine"}))["id"]
    base = f"/workspaces/{other}"
    for method, path in (
        ("POST", f"{base}/uploads/{request.file_id}/complete"),
        ("GET", f"{base}/files/{request.file_id}/url"),
    ):
        assert codes(await api.call(method, path, team.member)) == [(404, "file_not_found")]


async def test_an_expired_upload_cannot_be_completed(
    api: Api, team: Team, fakes: Fakes, seed: AsyncEngine
) -> None:
    upload = await request_upload(api, team, team.member, ask())
    await execute(
        seed,
        "UPDATE qrza.files SET upload_expires_at = now() - interval '1 second' WHERE id = :id",
        id=upload["file_id"],
    )
    response = await complete(api, team, team.member, upload["file_id"])
    assert codes(response) == [(410, "upload_expired")]
    assert fakes.queue.queued == []


async def test_completing_again_requeues_until_the_check_ran(
    api: Api, team: Team, fakes: Fakes, app_sessions: Sessions
) -> None:
    request = await uploaded(api, team, fakes, team.member)
    again = await complete(api, team, team.member, str(request.file_id))
    assert again.status_code == 202
    assert fakes.queue.queued == [request, request]
    assert await check(app_sessions, fakes, request) == "ready"
    assert await check(app_sessions, fakes, request) is None
    late = await complete(api, team, team.member, str(request.file_id))
    assert codes(late) == [(409, "file_already_checked")]


async def test_a_failed_enqueue_still_answers_and_is_logged(
    api: Api, team: Team, fakes: Fakes
) -> None:
    upload = await request_upload(api, team, team.member, ask())
    fakes.queue.broken = True
    with capture_logs() as logs:
        response = await complete(api, team, team.member, upload["file_id"])
    assert response.status_code == 202
    assert [e["event"] for e in logs if e["log_level"] == "error"] == [
        "upload_check_enqueue_failed"
    ]


async def test_pending_uploads_are_capped(
    api: Api, team: Team, fakes: Fakes, seed: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(uploads, "MAX_PENDING_UPLOADS", 2)
    first = await request_upload(api, team, team.member, ask())
    second = await request_upload(api, team, team.member, ask())
    refused = await api.call("POST", f"{team.path}/uploads", team.member, ask())
    assert codes(refused) == [(429, "too_many_pending_uploads")]
    # Someone else's uploads do not count against them.
    await request_upload(api, team, team.other, ask())
    # A completed one and an expired one no longer wait.
    fakes.storage.put(first["fields"]["key"], PNG, "image/png")
    assert (await complete(api, team, team.member, first["file_id"])).status_code == 202
    await request_upload(api, team, team.member, ask())
    await execute(
        seed,
        "UPDATE qrza.files SET upload_expires_at = now() - interval '1 second' WHERE id = :id",
        id=second["file_id"],
    )
    await request_upload(api, team, team.member, ask())


@pytest.mark.usefixtures("one_window")
async def test_upload_requests_are_rate_limited_per_user(
    api: Api, team: Team, fakes: Fakes, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(routes, "UPLOADS_PER_MINUTE", 2)
    for _ in range(2):
        await request_upload(api, team, team.member, ask())
    limited = await api.call("POST", f"{team.path}/uploads", team.member, ask())
    assert limited.status_code == 429
    assert limited.json()["code"] == "rate_limited"
    await request_upload(api, team, team.other, ask())


# ---------------------------------------------------------------- the check


@pytest.mark.parametrize("content_type", sorted(FILES))
async def test_good_images_become_ready(
    api: Api, team: Team, fakes: Fakes, app_sessions: Sessions, content_type: str
) -> None:
    request = await uploaded(api, team, fakes, team.member, content_type)
    assert await check(app_sessions, fakes, request) == "ready"
    assert await status(app_sessions, request) == ("ready", clean_size(fakes, request))
    key = f"ws/{team.ws}/{request.file_id}"
    final = fakes.storage.objects[key]
    # What is served is a re-encoded copy: same picture, no EXIF or GPS.
    assert final.content_type == content_type
    assert SECRET.encode() not in final.data
    picture = opened(final.data)
    assert (picture.format, picture.size) == (FORMATS[content_type], (800, 600))
    assert dict(picture.getexif()) == {}
    thumb = fakes.storage.objects[f"thumbs/{key}"]
    assert thumb.content_type == content_type
    assert max(opened(thumb.data).size) == 512
    [(sha256,)] = await run(
        app_sessions,
        "SELECT sha256 FROM files WHERE id = :id",
        user=team.member.id,
        workspace=team.ws,
        id=request.file_id,
    )
    assert sha256 == hashlib.sha256(final.data).digest()


@pytest.mark.parametrize(
    "case",
    [
        pytest.param(("image/png", JPEG, None), id="wrong-signature"),
        pytest.param(
            ("image/webp", b"RIFF\x00\x00\x00\x00AVI LIST" + b"\x00" * 50, None), id="riff"
        ),
        pytest.param(("image/jpeg", b"<html><script>", None), id="html"),
        pytest.param(("image/png", b"\x89PNG\r\n\x1a\n" + b"\x02" * 200, None), id="corrupt"),
        pytest.param(("image/png", PNG, "text/html"), id="wrong-stored-type"),
    ],
)
async def test_files_that_are_not_what_they_claim_are_quarantined(
    api: Api,
    team: Team,
    fakes: Fakes,
    app_sessions: Sessions,
    case: tuple[str, bytes, str | None],
) -> None:
    content_type, data, stored_type = case
    request = await uploaded(
        api, team, fakes, team.member, content_type, data=data, stored_type=stored_type
    )
    assert await check(app_sessions, fakes, request) == "quarantined"
    assert await status(app_sessions, request) == ("quarantined", len(data))
    assert fakes.storage.objects == {}
    url = f"{team.path}/files/{request.file_id}/url"
    assert codes(await api.call("GET", url, team.member)) == [(409, "file_not_ready")]


async def test_a_larger_or_missing_object_is_quarantined(
    api: Api, team: Team, fakes: Fakes, app_sessions: Sessions
) -> None:
    larger = await uploaded(api, team, fakes, team.member)
    key = f"uploads/ws/{team.ws}/{larger.file_id}"
    fakes.storage.put(key, PNG + b"\x00", "image/png")
    assert await check(app_sessions, fakes, larger) == "quarantined"
    assert key not in fakes.storage.objects

    missing = await uploaded(api, team, fakes, team.member)
    fakes.storage.objects.clear()
    assert await check(app_sessions, fakes, missing) == "quarantined"
    assert await status(app_sessions, missing) == ("quarantined", None)


async def test_storage_errors_leave_the_file_uploaded_for_a_retry(
    api: Api, team: Team, fakes: Fakes, app_sessions: Sessions
) -> None:
    request = await uploaded(api, team, fakes, team.member)
    fakes.storage.failing = True
    with pytest.raises(StorageError):
        await check(app_sessions, fakes, request)
    assert await status(app_sessions, request) == ("uploaded", None)
    fakes.storage.failing = False
    assert await check(app_sessions, fakes, request) == "ready"


async def test_bytes_replaced_after_the_copy_are_never_checked_or_served(
    api: Api, team: Team, fakes: Fakes, app_sessions: Sessions
) -> None:
    request = await uploaded(api, team, fakes, team.member)
    fakes.storage.replace_after_copy = b"<html>not an image</html>"
    assert await check(app_sessions, fakes, request) == "ready"
    assert await status(app_sessions, request) == ("ready", clean_size(fakes, request))
    # What was checked and is served is (a clean copy of) the copy; the replaced
    # upload is gone.
    key = f"ws/{team.ws}/{request.file_id}"
    assert set(fakes.storage.objects) == {key, f"thumbs/{key}"}
    assert opened(fakes.storage.objects[key].data).format == "PNG"


async def test_a_member_made_viewer_can_neither_complete_nor_be_checked(
    api: Api, team: Team, fakes: Fakes, app_sessions: Sessions
) -> None:
    upload = await request_upload(api, team, team.member, ask())
    fakes.storage.put(upload["fields"]["key"], PNG, "image/png")
    checked = await uploaded(api, team, fakes, team.member)
    await api.ok("PATCH", f"{team.path}/members/{team.member.id}", team.owner, {"role": "viewer"})

    response = await complete(api, team, team.member, upload["file_id"])
    assert codes(response) == [(404, "file_not_found")]

    assert await check(app_sessions, fakes, checked) is None
    assert await status(app_sessions, checked) == ("uploaded", None)
    assert f"ws/{team.ws}/{checked.file_id}" not in fakes.storage.objects
    assert f"uploads/ws/{team.ws}/{checked.file_id}" not in fakes.storage.objects


async def test_a_removed_uploader_has_the_upload_left_unchecked(
    api: Api, team: Team, fakes: Fakes, app_sessions: Sessions, seed: AsyncEngine
) -> None:
    request = await uploaded(api, team, fakes, team.member)
    posted = set(fakes.storage.objects)
    removed = await api.call("DELETE", f"{team.path}/members/{team.member.id}", team.owner)
    assert removed.status_code == 204, removed.text
    # They can no longer read the file row, so nothing is copied or recorded; the
    # posted bytes are never served and expire under the bucket's lifecycle rule.
    assert await check(app_sessions, fakes, request) is None
    async with seed.connect() as conn:
        found = await conn.execute(
            text("SELECT status FROM qrza.files WHERE id = :id"), {"id": request.file_id}
        )
        assert found.scalar_one() == "uploaded"
    assert set(fakes.storage.objects) == posted
    assert all(key.startswith("uploads/") for key in posted)


async def test_a_check_for_another_user_or_workspace_does_nothing(
    api: Api, team: Team, fakes: Fakes, app_sessions: Sessions
) -> None:
    request = await uploaded(api, team, fakes, team.member)
    for forged in (
        CheckRequest(request.file_id, team.other.id, request.workspace_id),
        CheckRequest(request.file_id, request.user_id, uuid.uuid4()),
    ):
        assert await check(app_sessions, fakes, forged) is None
    assert await status(app_sessions, request) == ("uploaded", None)


# ------------------------------------------------- storage quota and archiving


async def test_uploads_are_refused_in_an_archived_workspace(
    api: Api, team: Team, fakes: Fakes
) -> None:
    archived = await api.call("POST", f"{team.path}/archive", team.owner)
    assert archived.status_code == 200, archived.text
    for who in (team.owner, team.member):
        refused = await api.call("POST", f"{team.path}/uploads", who, ask())
        assert codes(refused) == [(409, "workspace_archived")]
    assert fakes.storage.posts == []


async def test_a_workspace_holds_at_most_its_storage_quota(
    api: Api,
    team: Team,
    *,
    fakes: Fakes,
    app_sessions: Sessions,
    seed: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(uploads, "WORKSPACE_STORAGE_BYTES", 3 * len(PNG))
    # Two uploaders share the quota: one file each is counted while it is pending...
    pending = await request_upload(api, team, team.member, ask())
    checked = await uploaded(api, team, fakes, team.other)
    assert await check(app_sessions, fakes, checked) == "ready"
    # ...and the last one that fits exactly is still accepted.
    last = await request_upload(api, team, team.member, ask())
    for who in (team.member, team.other, team.owner):
        refused = await api.call("POST", f"{team.path}/uploads", who, ask())
        assert codes(refused) == [(409, "storage_quota_exceeded")]
    # A smaller file is not refused for the size of a bigger one.
    monkeypatch.setattr(uploads, "WORKSPACE_STORAGE_BYTES", 3 * len(PNG) + 10)
    await request_upload(api, team, team.member, ask(size=10))
    monkeypatch.setattr(uploads, "WORKSPACE_STORAGE_BYTES", 3 * len(PNG))
    # An upload whose window closed, and a quarantined file, free their room.
    await execute(
        seed,
        "UPDATE qrza.files SET upload_expires_at = now() - interval '1 second'"
        " WHERE id IN (:a, :b)",
        a=pending["file_id"],
        b=last["file_id"],
    )
    # (a WEBP sent as a PNG: wrong signature, and small enough to fit)
    bad = await uploaded(api, team, fakes, team.member, data=WEBP, stored_type="image/png")
    assert await check(app_sessions, fakes, bad) == "quarantined"
    await request_upload(api, team, team.member, ask())


# ---------------------------------------------- the check: read, lock, copy


@pytest.mark.parametrize(
    "posted",
    [
        pytest.param((PNG + b"\x00", "image/png"), id="larger-than-declared"),
        pytest.param((PNG, "text/html"), id="other-type"),
    ],
)
async def test_an_upload_that_does_not_fit_is_never_copied(
    api: Api,
    team: Team,
    fakes: Fakes,
    app_sessions: Sessions,
    posted: tuple[bytes, str],
) -> None:
    request = await uploaded(api, team, fakes, team.member)
    data, stored_type = posted
    fakes.storage.put(f"uploads/ws/{team.ws}/{request.file_id}", data, stored_type)
    assert await check(app_sessions, fakes, request) == "quarantined"
    assert fakes.storage.copies == []
    assert fakes.storage.objects == {}
    assert await status(app_sessions, request) == ("quarantined", len(data))


async def test_bytes_posted_between_the_read_and_the_copy_are_not_copied(
    api: Api, team: Team, fakes: Fakes, app_sessions: Sessions
) -> None:
    request = await uploaded(api, team, fakes, team.member)
    source = f"uploads/ws/{team.ws}/{request.file_id}"

    def repost(key: str) -> None:
        if key == source:
            fakes.storage.after_head = None
            fakes.storage.put(source, b"<html>not an image</html>", "image/png")

    fakes.storage.after_head = repost
    with pytest.raises(StorageError, match="PreconditionFailed"):
        await check(app_sessions, fakes, request)
    assert fakes.storage.copies == []
    assert await status(app_sessions, request) == ("uploaded", None)
    # The retry reads what is there now, and refuses it.
    assert await check(app_sessions, fakes, request) == "quarantined"
    assert fakes.storage.objects == {}


async def test_two_checks_of_one_file_run_one_after_the_other(
    api: Api, team: Team, fakes: Fakes, app_sessions: Sessions
) -> None:
    request = await uploaded(api, team, fakes, team.member)
    source = f"uploads/ws/{team.ws}/{request.file_id}"
    target = f"ws/{team.ws}/{request.file_id}"
    copied, release = threading.Event(), threading.Event()

    def hold(_: str, __: str) -> None:
        fakes.storage.after_copy = None
        copied.set()
        assert release.wait(10)

    fakes.storage.after_copy = hold
    first = asyncio.create_task(check(app_sessions, fakes, request))
    assert await to_thread.run_sync(copied.wait, 10)
    # A second check of the same file (a retry, or a re-queued one) starts now,
    # and the uploader posts other bytes while the window is still open.
    second = asyncio.create_task(check(app_sessions, fakes, request))
    await asyncio.sleep(0.5)
    assert not second.done()
    fakes.storage.put(source, b"<html>not an image</html>", "image/png")
    release.set()
    assert await first == "ready"
    # The second waited for the first, then found the file checked already.
    assert await second is None
    assert fakes.storage.copies == [(source, target)]
    assert opened(fakes.storage.objects[target].data).format == "PNG"
    assert await status(app_sessions, request) == ("ready", clean_size(fakes, request))


async def test_a_clean_copy_larger_than_declared_is_quarantined(
    api: Api, team: Team, fakes: Fakes, app_sessions: Sessions, monkeypatch: pytest.MonkeyPatch
) -> None:
    request = await uploaded(api, team, fakes, team.member)
    monkeypatch.setattr(uploads, "MAX_FILE_BYTES", 100)  # nothing re-encodes that small
    assert await check(app_sessions, fakes, request) == "quarantined"
    assert fakes.storage.objects == {}


async def test_a_failure_after_the_copy_leaves_no_copy_behind(
    api: Api, team: Team, fakes: Fakes, app_sessions: Sessions, monkeypatch: pytest.MonkeyPatch
) -> None:
    request = await uploaded(api, team, fakes, team.member)

    def failing(key: str, data: bytes, content_type: str | None) -> None:
        raise StorageError("SlowDown")

    monkeypatch.setattr(fakes.storage, "put", failing)
    with pytest.raises(StorageError):
        await check(app_sessions, fakes, request)
    # Only the upload is left, for the retry; the file is still unserved.
    assert set(fakes.storage.objects) == {f"uploads/ws/{team.ws}/{request.file_id}"}
    assert await status(app_sessions, request) == ("uploaded", None)


async def test_a_check_given_up_quarantines_the_file(
    api: Api, team: Team, fakes: Fakes, app_sessions: Sessions
) -> None:
    request = await uploaded(api, team, fakes, team.member)
    assert await quarantine_upload(app_sessions, fakes.storage, request) is True
    assert await status(app_sessions, request) == ("quarantined", None)
    assert fakes.storage.objects == {}
    assert await quarantine_upload(app_sessions, fakes.storage, request) is False


async def test_a_check_redelivered_after_dying_mid_decode_quarantines_without_decoding(
    api: Api, team: Team, fakes: Fakes, app_sessions: Sessions, monkeypatch: pytest.MonkeyPatch
) -> None:
    request = await uploaded(api, team, fakes, team.member)
    fakes.attempts.marked.add(request.file_id)  # the last check was killed decoding

    def never(*_: object) -> None:
        raise AssertionError("decoded again")

    monkeypatch.setattr(uploads, "clean_image", never)
    with capture_logs() as logs:
        outcome = await check(app_sessions, fakes, request)
    assert outcome == "quarantined"
    assert fakes.storage.objects == {}
    assert "upload_check_died_decoding" in [e["event"] for e in logs]


async def test_a_finished_decode_clears_its_mark(
    api: Api, team: Team, fakes: Fakes, app_sessions: Sessions
) -> None:
    request = await uploaded(api, team, fakes, team.member)
    assert await check(app_sessions, fakes, request) == "ready"
    assert fakes.attempts.begun == [request.file_id]
    assert fakes.attempts.marked == set()


@pytest.mark.parametrize(
    ("content_type", "data"),
    [("image/png", palette_png()), ("image/jpeg", low_quality_jpeg())],
)
async def test_ordinary_images_become_ready_at_their_exact_declared_size(
    api: Api,
    team: Team,
    fakes: Fakes,
    app_sessions: Sessions,
    *,
    content_type: str,
    data: bytes,
) -> None:
    request = await uploaded(api, team, fakes, team.member, content_type, data=data)
    assert await check(app_sessions, fakes, request) == "ready"
    # What is recorded (and counted) is the clean copy, larger or not.
    assert await status(app_sessions, request) == ("ready", clean_size(fakes, request))


async def test_a_clean_copy_that_puts_the_workspace_over_quota_is_quarantined(
    api: Api, team: Team, fakes: Fakes, app_sessions: Sessions, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = low_quality_jpeg()  # its clean copy is larger
    monkeypatch.setattr(uploads, "WORKSPACE_STORAGE_BYTES", len(data))
    request = await uploaded(api, team, fakes, team.member, "image/jpeg", data=data)
    with capture_logs() as logs:
        assert await check(app_sessions, fakes, request) == "quarantined"
    assert fakes.storage.objects == {}
    assert "file_over_quota" in [e["event"] for e in logs]


async def test_the_scanner_sees_the_checked_bytes_and_a_clean_file_passes(
    api: Api, team: Team, fakes: Fakes, app_sessions: Sessions
) -> None:
    request = await uploaded(api, team, fakes, team.member)
    assert await check(app_sessions, fakes, request) == "ready"
    assert fakes.scanner.scanned == [PNG]


async def test_a_file_the_scanner_flags_is_quarantined_and_never_decoded_or_served(
    api: Api, team: Team, fakes: Fakes, app_sessions: Sessions
) -> None:
    request = await uploaded(api, team, fakes, team.member)
    fakes.scanner.found = "Eicar-Signature"
    with capture_logs() as logs:
        assert await check(app_sessions, fakes, request) == "quarantined"
    assert fakes.storage.objects == {}
    assert fakes.attempts.begun == []
    [flagged] = [e for e in logs if e["event"] == "file_infected"]
    assert flagged["signature"] == "Eicar-Signature"
    url = f"{team.path}/files/{request.file_id}/url"
    assert codes(await api.call("GET", url, team.member)) == [(409, "file_not_ready")]


async def test_a_scanner_that_is_down_leaves_the_file_uploaded_for_a_retry(
    api: Api, team: Team, fakes: Fakes, app_sessions: Sessions
) -> None:
    request = await uploaded(api, team, fakes, team.member)
    fakes.scanner.down = True
    with pytest.raises(ScanUnavailableError):
        await check(app_sessions, fakes, request)
    assert await status(app_sessions, request) == ("uploaded", None)
    assert set(fakes.storage.objects) == {f"uploads/ws/{team.ws}/{request.file_id}"}
    fakes.scanner.down = False
    assert await check(app_sessions, fakes, request) == "ready"


async def test_without_a_scanner_the_check_warns_and_goes_on(
    api: Api, team: Team, fakes: Fakes, app_sessions: Sessions
) -> None:
    request = await uploaded(api, team, fakes, team.member)
    with capture_logs() as logs:
        outcome = await check_upload(
            app_sessions, fakes.storage, request, attempts=fakes.attempts, scanner=None
        )
    assert outcome == "ready"
    assert "file_not_scanned" in [e["event"] for e in logs]
