"""Upload rules, presigned URLs and the worker's check task, without a database or network."""

import base64
import json
import uuid
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from botocore.exceptions import ClientError
from celery.exceptions import Retry, SoftTimeLimitExceeded
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy.exc import DBAPIError, InterfaceError, OperationalError, ProgrammingError
from structlog.testing import capture_logs

from qrza import cli, worker
from qrza.core.config import Environment, Settings
from qrza.core.storage import (
    S3ObjectStorage,
    StorageError,
    StorageSetupError,
    StoredObject,
    ensure_bucket,
)
from qrza.modules.attachments.domain.files import (
    MAX_FILE_BYTES,
    StoredFacts,
    download_name,
    fits,
    has_signature,
    upload_key,
    verdict,
)
from qrza.modules.attachments.public import CheckRequest
from qrza.worker import celery_app

JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00" + b"\x00" * 40
PNG = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + b"\x00" * 40
WEBP = b"RIFF\x24\x00\x00\x00WEBPVP8 " + b"\x00" * 40
HEADS = {"image/jpeg": JPEG, "image/png": PNG, "image/webp": WEBP}


@pytest.mark.parametrize("content_type", sorted(HEADS))
def test_each_type_needs_its_own_signature(content_type: str) -> None:
    for other, head in HEADS.items():
        assert has_signature(content_type, head) is (other == content_type)


@pytest.mark.parametrize(
    "head",
    [b"", b"\xff\xd8", b"\x89PNG\r\n\x1a", b"RIFF\x00\x00\x00\x00WEBQ", b"RIFF", b"<html>"],
)
def test_short_or_foreign_starts_are_refused(head: bytes) -> None:
    assert not any(has_signature(t, head) for t in HEADS)


def test_an_unknown_type_never_passes() -> None:
    assert not has_signature("image/gif", b"GIF89a")


def facts(size: int | None = 100, content_type: str | None = "image/png", head: bytes = PNG) -> Any:
    return StoredFacts(size=size, content_type=content_type, head=head)


def test_the_verdict_needs_size_type_and_signature() -> None:
    assert verdict("image/png", 100, facts())
    assert verdict("image/png", 100, facts(content_type="IMAGE/PNG; charset=binary"))
    assert verdict("image/png", 100, facts(size=1))
    assert not verdict("image/png", 100, facts(size=None))
    assert not verdict("image/png", 100, facts(size=0))
    assert not verdict("image/png", 100, facts(size=101))
    assert not verdict("image/png", MAX_FILE_BYTES + 5, facts(size=MAX_FILE_BYTES + 1))
    assert not verdict("image/png", 100, facts(content_type="image/jpeg"))
    assert not verdict("image/png", 100, facts(content_type=None))
    assert not verdict("image/png", 100, facts(head=JPEG))


def test_what_fits_is_read_before_any_copy() -> None:
    assert fits("image/png", 100, 100, "image/png")
    assert fits("image/png", 100, 1, "image/png; charset=binary")
    assert not fits("image/png", 100, 101, "image/png")
    assert not fits("image/png", 100, 0, "image/png")
    assert not fits("image/png", 100, None, "image/png")
    assert not fits("image/png", 100, 50, "text/html")
    assert not fits("image/png", MAX_FILE_BYTES + 5, MAX_FILE_BYTES + 1, "image/png")


def test_names_and_keys_are_server_made() -> None:
    assert download_name("abc", "image/webp") == "qrza-abc.webp"
    assert upload_key("ws/1/2") == "uploads/ws/1/2"


def storage(settings: Settings, **changes: Any) -> S3ObjectStorage:
    return S3ObjectStorage.from_settings(settings.model_copy(update=changes))


def test_a_presigned_post_pins_key_type_and_size(settings: Settings) -> None:
    signed = storage(settings, s3_public_url="https://files.qrza.example").presign_post(
        "uploads/ws/a/b", "image/png", 2048, 300
    )
    assert signed.url == "https://files.qrza.example/qrza-local"
    assert signed.fields["key"] == "uploads/ws/a/b"
    assert signed.fields["Content-Type"] == "image/png"
    policy = json.loads(base64.b64decode(signed.fields["policy"]))
    conditions = policy["conditions"]
    assert {"bucket": "qrza-local"} in conditions
    assert {"key": "uploads/ws/a/b"} in conditions
    assert {"Content-Type": "image/png"} in conditions
    assert ["content-length-range", 1, 2048] in conditions
    assert not any(isinstance(c, list) and c[0] == "starts-with" for c in conditions)


def test_a_presigned_get_serves_the_stored_type_as_an_attachment(settings: Settings) -> None:
    url = storage(settings, s3_public_url="https://files.qrza.example").presign_get(
        "ws/a/b", "image/jpeg", "qrza-b.jpg", 300
    )
    parts = urlsplit(url)
    assert (parts.scheme, parts.netloc, parts.path) == (
        "https",
        "files.qrza.example",
        "/qrza-local/ws/a/b",
    )
    query = parse_qs(parts.query)
    assert query["response-content-type"] == ["image/jpeg"]
    assert query["response-content-disposition"] == ['attachment; filename="qrza-b.jpg"']
    assert query["X-Amz-Expires"] == ["300"]


def test_without_a_public_url_links_use_the_endpoint(settings: Settings) -> None:
    signed = storage(settings).presign_post("uploads/k", "image/png", 10, 60)
    assert signed.url == "http://localhost:9000/qrza-local"


def client_error(code: str, status: int) -> ClientError:
    return ClientError(
        {"Error": {"Code": code}, "ResponseMetadata": {"HTTPStatusCode": status}}, "Op"
    )


class StubClient:
    """The few S3 client calls ``ensure_bucket`` and ``S3ObjectStorage`` make."""

    def __init__(self, *, exists: bool = True, lifecycle: ClientError | None = None) -> None:
        self.exists = exists
        self.lifecycle_error = lifecycle
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.body = Body(b"\x89PNG" + b"\x00" * 100)
        self.copy_error: ClientError | None = None

    def head_bucket(self, **kwargs: Any) -> None:
        self.calls.append(("head_bucket", kwargs))
        if not self.exists:
            raise client_error("404", 404)

    def create_bucket(self, **kwargs: Any) -> None:
        self.calls.append(("create_bucket", kwargs))

    def put_bucket_lifecycle_configuration(self, **kwargs: Any) -> None:
        self.calls.append(("lifecycle", kwargs))
        if self.lifecycle_error is not None:
            raise self.lifecycle_error

    def get_object(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("get_object", kwargs))
        return {"Body": self.body}

    def copy_object(self, **kwargs: Any) -> None:
        self.calls.append(("copy_object", kwargs))
        if self.copy_error is not None:
            raise self.copy_error

    def put_object(self, **kwargs: Any) -> None:
        self.calls.append(("put_object", kwargs))
        if self.copy_error is not None:
            raise self.copy_error

    def head_object(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("head_object", kwargs))
        return {"ContentLength": 104, "ContentType": "image/png", "ETag": '"abc"'}


class Body:
    def __init__(self, data: bytes) -> None:
        self.data = data
        self.closed = False

    def read(self, length: int) -> bytes:
        return self.data[:length]

    def close(self) -> None:
        self.closed = True


LIFECYCLE = {
    "Rules": [
        {
            "ID": "expire-uploads",
            "Filter": {"Prefix": "uploads/"},
            "Status": "Enabled",
            "Expiration": {"Days": 1},
        },
        {
            "ID": "expire-exports",
            "Filter": {"Prefix": "exports/"},
            "Status": "Enabled",
            "Expiration": {"Days": 1},
        },
    ]
}


@pytest.mark.parametrize("exists", [True, False])
def test_the_bucket_expires_leftover_uploads_and_exports_after_a_day(
    settings: Settings, exists: bool
) -> None:
    client = StubClient(exists=exists)
    assert ensure_bucket(settings, client) is not exists  # type: ignore[arg-type]
    names = [name for name, _ in client.calls]
    expected = (
        ["head_bucket", "lifecycle"] if exists else ["head_bucket", "create_bucket", "lifecycle"]
    )
    assert names == expected
    assert client.calls[-1][1] == {
        "Bucket": settings.s3_bucket,
        "LifecycleConfiguration": LIFECYCLE,
    }


@pytest.mark.parametrize("environment", [Environment.STAGING, Environment.PRODUCTION])
def test_storage_without_lifecycle_support_is_refused_when_deployed(
    settings: Settings, environment: Environment
) -> None:
    deployed = settings.model_copy(update={"environment": environment})
    client = StubClient(lifecycle=client_error("NotImplemented", 501))
    with pytest.raises(StorageSetupError, match="uploads/"):
        ensure_bucket(deployed, client)  # type: ignore[arg-type]


def test_bootstrap_storage_fails_when_the_bucket_cannot_be_set_up(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def refuse(settings: Settings) -> bool:
        raise StorageSetupError("lifecycle rules are not supported")

    monkeypatch.setattr(cli, "ensure_bucket", refuse)
    assert cli.main(["bootstrap-storage"]) == 1
    assert "lifecycle rules are not supported" in capsys.readouterr().err


def test_storage_without_lifecycle_support_is_only_warned_about(settings: Settings) -> None:
    client = StubClient(lifecycle=client_error("NotImplemented", 501))
    with capture_logs() as logs:
        assert ensure_bucket(settings, client) is False  # type: ignore[arg-type]
    assert [(e["event"], e["error"]) for e in logs] == [
        ("storage_lifecycle_unsupported", "NotImplemented")
    ]


def test_other_lifecycle_errors_are_raised(settings: Settings) -> None:
    client = StubClient(lifecycle=client_error("AccessDenied", 403))
    with pytest.raises(ClientError):
        ensure_bucket(settings, client)  # type: ignore[arg-type]


def test_reading_a_prefix_closes_the_body() -> None:
    client = StubClient()
    stored = S3ObjectStorage(client, client, "b")  # type: ignore[arg-type]
    assert stored.read_prefix("ws/a/b", 4) == b"\x89PNG"
    assert client.body.closed
    assert client.calls == [("get_object", {"Bucket": "b", "Key": "ws/a/b", "Range": "bytes=0-3"})]


def test_a_put_stores_the_bytes_with_their_type() -> None:
    client = StubClient()
    stored = S3ObjectStorage(client, client, "b")  # type: ignore[arg-type]
    stored.put("exports/ws/a/b.csv", b"x,y\r\n", "text/csv; charset=utf-8")
    assert client.calls == [
        (
            "put_object",
            {
                "Bucket": "b",
                "Key": "exports/ws/a/b.csv",
                "Body": b"x,y\r\n",
                "ContentType": "text/csv; charset=utf-8",
            },
        )
    ]
    client.copy_error = client_error("AccessDenied", 403)
    with pytest.raises(StorageError):
        stored.put("exports/ws/a/b.csv", b"", "text/csv")


def test_a_head_reads_size_type_and_etag() -> None:
    client = StubClient()
    stored = S3ObjectStorage(client, client, "b")  # type: ignore[arg-type]
    assert stored.head("uploads/k") == StoredObject(104, "image/png", '"abc"')


def test_a_copy_can_be_made_conditional_on_the_source_etag() -> None:
    client = StubClient()
    stored = S3ObjectStorage(client, client, "b")  # type: ignore[arg-type]
    assert stored.copy("uploads/k", "k", if_match='"abc"') is True
    assert client.calls[-1][1] == {
        "Bucket": "b",
        "Key": "k",
        "CopySource": {"Bucket": "b", "Key": "uploads/k"},
        "MetadataDirective": "COPY",
        "CopySourceIfMatch": '"abc"',
    }
    client.copy_error = client_error("PreconditionFailed", 412)
    with pytest.raises(StorageError, match="PreconditionFailed"):
        stored.copy("uploads/k", "k", if_match='"abc"')


def test_a_copy_is_unconditional_and_reports_a_missing_source() -> None:
    client = StubClient()
    stored = S3ObjectStorage(client, client, "b")  # type: ignore[arg-type]
    assert stored.copy("uploads/k", "k") is True
    assert client.calls[-1][1] == {
        "Bucket": "b",
        "Key": "k",
        "CopySource": {"Bucket": "b", "Key": "uploads/k"},
        "MetadataDirective": "COPY",
    }
    client.copy_error = client_error("NoSuchKey", 404)
    assert stored.copy("uploads/k", "k") is False
    for code, status in (("NoSuchBucket", 404), ("AccessDenied", 403)):
        client.copy_error = client_error(code, status)
        with pytest.raises(StorageError):
            stored.copy("uploads/k", "k")


# ---------------------------------------------------------------- worker task

REQUEST = CheckRequest(uuid.uuid4(), uuid.uuid4(), uuid.uuid4())


class FakeCounters:
    """The Redis counters the check task keeps per delivery, in memory."""

    def __init__(self) -> None:
        self.counts: dict[str, int] = {}
        self.ttls: dict[str, int] = {}
        self._ops: list[tuple[str, str, int]] = []

    def pipeline(self) -> "FakeCounters":
        return self

    def incr(self, key: str) -> None:
        self._ops.append(("incr", key, 0))

    def expire(self, key: str, seconds: int) -> None:
        self._ops.append(("expire", key, seconds))

    def delete(self, key: str) -> None:
        self.counts.pop(key, None)

    def execute(self) -> list[int | bool]:
        results: list[int | bool] = []
        for op, key, seconds in self._ops:
            if op == "incr":
                self.counts[key] = self.counts.get(key, 0) + 1
                results.append(self.counts[key])
            else:
                self.ttls[key] = seconds
                results.append(True)
        self._ops = []
        return results


@pytest.fixture(autouse=True)
def counters(monkeypatch: pytest.MonkeyPatch) -> FakeCounters:
    fake = FakeCounters()
    monkeypatch.setattr(worker, "_marks", lambda: fake)
    return fake


KWARGS = {
    "file_id": str(REQUEST.file_id),
    "user_id": str(REQUEST.user_id),
    "workspace_id": str(REQUEST.workspace_id),
}


def test_the_check_task_has_its_queue_and_bounded_retries() -> None:
    task = celery_app.tasks["qrza.check_upload"]
    assert task.max_retries == worker.CHECK_MAX_RETRIES == 5
    assert celery_app.conf.task_routes["qrza.check_upload"] == {"queue": "files"}


def test_the_check_task_passes_the_ids_on(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[CheckRequest] = []

    async def fake(request: CheckRequest) -> None:
        seen.append(request)

    monkeypatch.setattr(worker, "_check", fake)
    assert celery_app.tasks["qrza.check_upload"].apply(kwargs=KWARGS).state == "SUCCESS"
    assert seen == [REQUEST]


def test_a_storage_failure_is_retried_with_hidden_arguments(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def failing(request: CheckRequest) -> None:
        raise StorageError("SlowDown")

    monkeypatch.setattr(worker, "_check", failing)
    task = celery_app.tasks["qrza.check_upload"]
    asked: list[dict[str, Any]] = []

    def retry(**options: Any) -> Retry:
        asked.append(options)
        return Retry(exc=options["exc"], when=options["countdown"])

    monkeypatch.setattr(task, "retry", retry)
    with capture_logs() as logs:
        assert task.apply(kwargs=KWARGS).state == "RETRY"
        assert task.apply(kwargs=KWARGS, retries=5).state == "SUCCESS"  # gave up
    (options,) = asked
    assert (options["argsrepr"], options["kwargsrepr"]) == ("()", "{...}")
    assert options["max_retries"] == 5
    assert [entry["event"] for entry in logs] == ["upload_check_retrying", "upload_check_gave_up"]


def database_error(kind: type[DBAPIError], *, invalidated: bool = False) -> DBAPIError:
    return kind(
        "SELECT secret FROM somewhere", {"p": 1}, Exception("x"), connection_invalidated=invalidated
    )


@pytest.mark.parametrize(
    "error",
    [
        pytest.param(database_error(OperationalError), id="operational"),
        pytest.param(database_error(InterfaceError), id="interface"),
        pytest.param(database_error(DBAPIError, invalidated=True), id="connection-lost"),
        pytest.param(ConnectionRefusedError(111, "refused"), id="os-error"),
    ],
)
def test_a_transient_database_failure_is_retried_like_storage(
    monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    async def failing(request: CheckRequest) -> None:
        raise error

    monkeypatch.setattr(worker, "_check", failing)
    task = celery_app.tasks["qrza.check_upload"]
    asked: list[dict[str, Any]] = []

    def retry(**options: Any) -> Retry:
        asked.append(options)
        return Retry(exc=options["exc"], when=options["countdown"])

    monkeypatch.setattr(task, "retry", retry)
    with capture_logs() as logs:
        assert task.apply(kwargs=KWARGS).state == "RETRY"
        assert task.apply(kwargs=KWARGS, retries=5).state == "SUCCESS"  # gave up
    (options,) = asked
    assert (options["argsrepr"], options["kwargsrepr"]) == ("()", "{...}")
    assert options["max_retries"] == 5
    # Only the error's type is logged or retried with, never its SQL.
    assert isinstance(options["exc"], worker.TransientCheckError)
    assert str(options["exc"]) == type(error).__name__
    assert [(e["event"], e["error"]) for e in logs] == [
        ("upload_check_retrying", type(error).__name__),
        ("upload_check_gave_up", type(error).__name__),
    ]


@pytest.mark.parametrize(
    "error",
    [
        pytest.param(database_error(ProgrammingError), id="bad-statement"),
        pytest.param(ValueError("bug"), id="bug"),
    ],
)
def test_other_failures_are_not_retried(monkeypatch: pytest.MonkeyPatch, error: Exception) -> None:
    async def failing(request: CheckRequest) -> None:
        raise error

    monkeypatch.setattr(worker, "_check", failing)
    task = celery_app.tasks["qrza.check_upload"]
    retried: list[dict[str, Any]] = []
    monkeypatch.setattr(task, "retry", lambda **options: retried.append(options))
    assert task.apply(kwargs=KWARGS).state == "FAILURE"
    assert retried == []


def test_the_check_task_is_time_limited() -> None:
    task = celery_app.tasks["qrza.check_upload"]
    assert (task.soft_time_limit, task.time_limit) == (60, 75)


def test_a_check_that_runs_out_of_time_quarantines_the_file_without_a_retry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def slow(request: CheckRequest) -> None:
        raise SoftTimeLimitExceeded()

    quarantined: list[CheckRequest] = []

    async def quarantine(request: CheckRequest) -> None:
        quarantined.append(request)

    monkeypatch.setattr(worker, "_check", slow)
    monkeypatch.setattr(worker, "_quarantine", quarantine)
    task = celery_app.tasks["qrza.check_upload"]
    asked: list[dict[str, Any]] = []
    monkeypatch.setattr(task, "retry", lambda **options: asked.append(options))
    with capture_logs() as logs:
        assert task.apply(kwargs=KWARGS).state == "SUCCESS"
    assert [r.file_id for r in quarantined] == [uuid.UUID(KWARGS["file_id"])]
    assert asked == []
    assert [e["event"] for e in logs] == ["upload_check_timed_out"]


def test_the_decode_mark_is_set_once_and_cleared(monkeypatch: pytest.MonkeyPatch) -> None:
    class Marks:
        def __init__(self) -> None:
            self.keys: dict[str, int] = {}

        def set(self, key: str, value: str, *, nx: bool, ex: int) -> bool:
            if nx and key in self.keys:
                return False
            self.keys[key] = ex
            return True

        def delete(self, key: str) -> None:
            self.keys.pop(key, None)

    marks = Marks()
    monkeypatch.setattr(worker, "_marks", lambda: marks)
    attempts = worker.RedisDecodeAttempts()
    file_id = uuid.uuid4()
    assert attempts.begin(file_id) is True
    assert marks.keys == {f"qrza:file-check:decoding:{file_id}": 86400}
    assert attempts.begin(file_id) is False  # a check died decoding it
    attempts.end(file_id)
    assert marks.keys == {}


def test_the_check_retries_when_the_decode_mark_cannot_be_set() -> None:
    assert worker._check_retryable(RedisConnectionError("down"))


def test_a_check_killed_at_the_hard_limit_is_requeued_not_acked() -> None:
    task = celery_app.tasks["qrza.check_upload"]
    assert task.acks_late and task.reject_on_worker_lost
    assert task.acks_on_timeout is False


def test_a_message_delivered_a_third_time_is_quarantined_without_work(
    monkeypatch: pytest.MonkeyPatch, counters: FakeCounters
) -> None:
    checked: list[CheckRequest] = []
    quarantined: list[CheckRequest] = []

    async def check(request: CheckRequest) -> None:
        checked.append(request)

    async def quarantine(request: CheckRequest) -> None:
        quarantined.append(request)

    monkeypatch.setattr(worker, "_check", check)
    monkeypatch.setattr(worker, "_quarantine", quarantine)
    task = celery_app.tasks["qrza.check_upload"]
    key = "qrza:file-check:delivery:message-1:0"
    counters.counts[key] = 2  # two deliveries of this message died mid-check
    with capture_logs() as logs:
        assert task.apply(kwargs=KWARGS, task_id="message-1").state == "SUCCESS"
    assert checked == []
    assert quarantined == [REQUEST]
    assert [e["event"] for e in logs] == ["upload_check_kept_dying"]
    assert counters.ttls[key] == 86400


def test_a_check_that_ends_in_its_process_is_not_counted(
    monkeypatch: pytest.MonkeyPatch, counters: FakeCounters
) -> None:
    async def check(request: CheckRequest) -> None:
        return None

    monkeypatch.setattr(worker, "_check", check)
    task = celery_app.tasks["qrza.check_upload"]
    for _ in range(3):
        assert task.apply(kwargs=KWARGS, task_id="message-1").state == "SUCCESS"
    assert counters.counts.get("qrza:file-check:delivery:message-1:0") is None


def test_checks_queued_separately_that_fail_are_never_quarantined(
    monkeypatch: pytest.MonkeyPatch, counters: FakeCounters
) -> None:
    attempts: list[CheckRequest] = []
    quarantined: list[CheckRequest] = []

    async def failing(request: CheckRequest) -> None:
        attempts.append(request)
        raise StorageError("SlowDown")

    async def quarantine(request: CheckRequest) -> None:
        quarantined.append(request)

    monkeypatch.setattr(worker, "_check", failing)
    monkeypatch.setattr(worker, "_quarantine", quarantine)
    task = celery_app.tasks["qrza.check_upload"]
    monkeypatch.setattr(task, "retry", lambda **options: Retry())
    for _ in range(3):  # completing again queues a new check (all at retries 0)
        task.apply(kwargs=KWARGS)
    assert len(attempts) == 3
    assert quarantined == []
    assert counters.counts == {}


def test_a_retried_check_starts_a_new_count(
    monkeypatch: pytest.MonkeyPatch, counters: FakeCounters
) -> None:
    checked: list[CheckRequest] = []

    async def check(request: CheckRequest) -> None:
        checked.append(request)

    monkeypatch.setattr(worker, "_check", check)
    counters.counts["qrza:file-check:delivery:message-1:0"] = 5
    task = celery_app.tasks["qrza.check_upload"]
    assert task.apply(kwargs=KWARGS, task_id="message-1", retries=1).state == "SUCCESS"
    assert checked == [REQUEST]


def test_the_check_retries_when_the_delivery_count_cannot_be_kept(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def down() -> None:
        raise RedisConnectionError("down")

    monkeypatch.setattr(worker, "_marks", down)
    task = celery_app.tasks["qrza.check_upload"]
    asked: list[dict[str, Any]] = []

    def retry(**options: Any) -> Exception:
        asked.append(options)
        return Retry()

    monkeypatch.setattr(task, "retry", retry)
    task.apply(kwargs=KWARGS)
    assert len(asked) == 1
