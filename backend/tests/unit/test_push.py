"""The Expo push client, with no network: the opener it posts through is faked."""

import io
import json
import urllib.error
import urllib.request
from typing import Any

import pytest
from structlog.testing import capture_logs

from qrza.core import push
from qrza.core.push import (
    EXPO_BATCH_SIZE,
    ExpoPushClient,
    PushError,
    PushMessage,
    PushTicket,
    PushTransientError,
)

TOKEN = "ExponentPushToken[secret-device-token]"  # noqa: S105 - a test value
BODY = "Ayesha added a secret dinner"
URL = "https://exp.host/--/api/v2/push/send"


class FakeOpener:
    """Answers each post with the next of ``answers``: a dict (JSON), bytes or an error."""

    def __init__(self, *answers: Any) -> None:
        self.answers = list(answers)
        self.requests: list[tuple[urllib.request.Request, float]] = []

    def open(self, request: urllib.request.Request, timeout: float) -> io.BytesIO:
        self.requests.append((request, timeout))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        if callable(answer):
            answer = answer(request)
        return io.BytesIO(answer if isinstance(answer, bytes) else json.dumps(answer).encode())


def ok_for_each(request: urllib.request.Request) -> dict[str, Any]:
    assert isinstance(request.data, bytes)
    return {"data": [{"status": "ok", "id": "x"} for _ in json.loads(request.data)]}


def message(i: int = 0) -> PushMessage:
    return PushMessage(to=f"ExponentPushToken[t{i}]", title="New expense", body=BODY)


def install(monkeypatch: pytest.MonkeyPatch, opener: FakeOpener) -> FakeOpener:
    monkeypatch.setattr(push, "_OPENER", opener)
    return opener


def http_error(status: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError(URL, status, "nope", {}, io.BytesIO(b'{"errors": []}'))  # type: ignore[arg-type]


async def test_messages_go_in_batches_of_100_and_tickets_keep_their_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    opener = install(monkeypatch, FakeOpener(ok_for_each, ok_for_each, ok_for_each))
    tickets = await ExpoPushClient(URL).send([message(i) for i in range(250)])
    assert [len(json.loads(r.data)) for r, _ in opener.requests] == [100, 100, 50]  # type: ignore[arg-type]
    assert EXPO_BATCH_SIZE == 100
    assert tickets == [PushTicket()] * 250
    request, timeout = opener.requests[0]
    assert (request.full_url, request.get_method(), timeout) == (URL, "POST", 10.0)
    assert request.get_header("Content-type") == "application/json"
    assert request.get_header("Authorization") is None
    first = json.loads(request.data)[0]  # type: ignore[arg-type]
    assert first == {
        "to": "ExponentPushToken[t0]",
        "title": "New expense",
        "body": BODY,
        "data": {},
        "sound": "default",
    }


async def test_the_access_token_is_sent_as_a_bearer_token(monkeypatch: pytest.MonkeyPatch) -> None:
    opener = install(monkeypatch, FakeOpener(ok_for_each))
    client = ExpoPushClient(URL, access_token="expo-secret")  # noqa: S106 - a test value
    await client.send([message()])
    assert opener.requests[0][0].get_header("Authorization") == "Bearer expo-secret"
    assert "expo-secret" not in repr(client)


async def test_ticket_errors_are_reported_per_message(monkeypatch: pytest.MonkeyPatch) -> None:
    answer = {
        "data": [
            {"status": "ok", "id": "a"},
            {
                "status": "error",
                "message": f"{TOKEN} is not a registered push notification recipient",
                "details": {"error": "DeviceNotRegistered"},
            },
            {"status": "error", "message": "?", "details": {"error": "<script>"}},
        ]
    }
    install(monkeypatch, FakeOpener(answer))
    tickets = await ExpoPushClient(URL).send([message(i) for i in range(3)])
    assert tickets == [PushTicket(), PushTicket("DeviceNotRegistered"), PushTicket("unknown")]


@pytest.mark.parametrize(
    "failure",
    [
        http_error(429),
        http_error(500),
        http_error(503),
        urllib.error.URLError("connection refused"),
        TimeoutError(),
        b"not json",
    ],
)
async def test_failures_that_may_pass_are_transient(
    monkeypatch: pytest.MonkeyPatch, failure: Any
) -> None:
    install(monkeypatch, FakeOpener(failure))
    with pytest.raises(PushTransientError):
        await ExpoPushClient(URL).send([message()])


@pytest.mark.parametrize(
    "failure",
    [http_error(400), http_error(401), http_error(302), {"data": []}, {"errors": [{}]}],
)
async def test_refusals_are_not_retried(monkeypatch: pytest.MonkeyPatch, failure: Any) -> None:
    install(monkeypatch, FakeOpener(failure))
    with pytest.raises(PushError) as caught:
        await ExpoPushClient(URL).send([message()])
    assert not isinstance(caught.value, PushTransientError)


async def test_tokens_and_bodies_never_reach_the_logs_or_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    install(monkeypatch, FakeOpener(http_error(500), urllib.error.URLError(TOKEN)))
    client = ExpoPushClient(URL)
    sent = PushMessage(to=TOKEN, title="New expense", body=BODY, data={"x": TOKEN})
    with capture_logs() as logs:
        for _ in range(2):
            with pytest.raises(PushTransientError) as caught:
                await client.send([sent])
            for secret in (TOKEN, BODY):
                assert secret not in str(caught.value)
    assert logs == [
        {"event": "push_send_failed", "status": 500, "log_level": "warning"},
        {"event": "push_send_failed", "error": "URLError", "log_level": "warning"},
    ]
    assert TOKEN not in repr(sent)
    assert BODY not in repr(sent)


async def test_only_http_urls_are_opened(monkeypatch: pytest.MonkeyPatch) -> None:
    install(monkeypatch, FakeOpener())
    with pytest.raises(PushError):
        await ExpoPushClient("file:///etc/passwd").send([message()])


def test_redirects_are_not_followed() -> None:
    request = urllib.request.Request(URL, data=b"[]", method="POST")
    handler = push._NoRedirects()
    assert handler.redirect_request(request, None, 302, "Found", {}, "https://evil.example") is None


async def test_an_oversized_answer_is_refused_unread(monkeypatch: pytest.MonkeyPatch) -> None:
    reads: list[int | None] = []

    class Answer(io.BytesIO):
        def read(self, size: int | None = -1) -> bytes:
            reads.append(size)
            return super().read(size)

    too_big = b" " * push.EXPO_MAX_RESPONSE_BYTES + b"{}"
    install(monkeypatch, FakeOpener(lambda _: too_big))
    monkeypatch.setattr(FakeOpener, "open", lambda self, request, timeout: Answer(too_big))
    with capture_logs() as logs, pytest.raises(PushError) as caught:
        await ExpoPushClient(URL).send([message()])
    assert not isinstance(caught.value, PushTransientError)  # Expo may have sent them
    assert reads == [1_048_577]
    assert logs == [
        {"event": "push_send_failed", "error": "response_too_large", "log_level": "warning"}
    ]


async def test_an_answer_of_exactly_the_limit_is_read(monkeypatch: pytest.MonkeyPatch) -> None:
    answer = json.dumps({"data": [{"status": "ok", "id": "x"}]}).encode()
    padded = answer + b" " * (push.EXPO_MAX_RESPONSE_BYTES - len(answer))
    install(monkeypatch, FakeOpener(padded))
    assert await ExpoPushClient(URL).send([message()]) == [PushTicket()]
