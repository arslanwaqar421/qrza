"""Google ID token checks, the key set client and the token endpoint, with no
network: keys are generated here and the HTTP layer is faked."""

import io
import json
import time
import urllib.error
import urllib.request
from typing import Any
from urllib.parse import parse_qs, urlsplit

import jwt
import pytest

from qrza.core.config import Environment, Settings
from qrza.modules.auth.domain.errors import InvalidIdTokenError, SignInProviderUnavailableError
from qrza.modules.auth.service import google
from qrza.modules.auth.service.google import (
    GoogleJwks,
    GoogleSignIn,
    GoogleTokenEndpoint,
    GoogleWebClient,
    from_settings,
)
from tests.google import CLIENT_ID, WEB_CLIENT_ID, FakeGoogleKeys

NONCE = "n" * 43
SECRET = "web-client-secret"  # noqa: S105 - a test value
REDIRECT = "https://admin.qrza.example/auth/google/callback"


@pytest.fixture(scope="module")
def keys() -> FakeGoogleKeys:
    return FakeGoogleKeys()


@pytest.fixture
def sign_in(keys: FakeGoogleKeys) -> GoogleSignIn:
    return GoogleSignIn([CLIENT_ID], keys)


async def test_a_valid_token_names_the_account(keys: FakeGoogleKeys, sign_in: GoogleSignIn) -> None:
    token = keys.id_token(nonce=NONCE, email=" Person@Gmail.Example ")
    account = await sign_in.verify(token, audiences=[CLIENT_ID], nonce=NONCE)
    assert account.subject == "1000000001"
    assert account.email == "person@gmail.example"
    assert account.email_verified is True
    assert account.name == "Ayesha Khan"


async def test_the_old_string_form_of_email_verified_counts(
    keys: FakeGoogleKeys, sign_in: GoogleSignIn
) -> None:
    for value, verified in (("true", True), ("false", False), (False, False), (None, False)):
        token = keys.id_token(nonce=NONCE, email_verified=value)
        account = await sign_in.verify(token, audiences=[CLIENT_ID], nonce=NONCE)
        assert account.email_verified is verified


@pytest.mark.parametrize(
    "claims",
    [
        {"aud": "someone-else.apps.googleusercontent.com"},
        {"iss": "https://evil.example"},
        {"exp": int(time.time()) - 120},
        {"nonce": None},
        {"nonce": "m" * 43},
        {"sub": None},
        {"sub": "x" * 256},
        {"iat": None},
    ],
)
async def test_a_token_failing_any_check_is_refused(
    keys: FakeGoogleKeys, sign_in: GoogleSignIn, claims: dict[str, Any]
) -> None:
    token = keys.id_token(**{"nonce": NONCE, **claims})
    with pytest.raises(InvalidIdTokenError):
        await sign_in.verify(token, audiences=[CLIENT_ID], nonce=NONCE)


async def test_a_token_signed_by_another_key_with_the_same_kid_is_refused(
    keys: FakeGoogleKeys, sign_in: GoogleSignIn
) -> None:
    forged = FakeGoogleKeys(kid=keys.kid).id_token(nonce=NONCE)
    with pytest.raises(InvalidIdTokenError):
        await sign_in.verify(forged, audiences=[CLIENT_ID], nonce=NONCE)


async def test_a_token_with_another_algorithm_is_refused(
    keys: FakeGoogleKeys, sign_in: GoogleSignIn
) -> None:
    unsigned = jwt.encode(
        jwt.decode(keys.id_token(nonce=NONCE), options={"verify_signature": False}),
        "a-shared-secret-that-is-long-enough-for-hs256",
        algorithm="HS256",
        headers={"kid": keys.kid},
    )
    with pytest.raises(InvalidIdTokenError):
        await sign_in.verify(unsigned, audiences=[CLIENT_ID], nonce=NONCE)


async def test_no_audience_accepts_nothing(keys: FakeGoogleKeys, sign_in: GoogleSignIn) -> None:
    with pytest.raises(InvalidIdTokenError):
        await sign_in.verify(keys.id_token(nonce=NONCE), audiences=[], nonce=NONCE)


async def test_the_jwks_client_finds_the_key_by_kid(
    keys: FakeGoogleKeys, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = GoogleJwks()
    monkeypatch.setattr(source._client, "fetch_data", keys.jwks)
    token = keys.id_token(nonce=NONCE)
    found = await source.signing_key(token)
    assert found.key_id == keys.kid
    assert (
        await GoogleSignIn([CLIENT_ID], source).verify(token, audiences=[CLIENT_ID], nonce=NONCE)
    ).subject

    stranger = FakeGoogleKeys(kid="unknown-kid").id_token(nonce=NONCE)
    with pytest.raises(InvalidIdTokenError):
        await source.signing_key(stranger)
    with pytest.raises(InvalidIdTokenError):
        await source.signing_key("not a token")


async def test_an_unreachable_key_set_is_a_retry_later(
    keys: FakeGoogleKeys, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = GoogleJwks()

    def unreachable() -> None:
        raise jwt.PyJWKClientConnectionError("down")

    monkeypatch.setattr(source._client, "fetch_data", unreachable)
    with pytest.raises(SignInProviderUnavailableError):
        await source.signing_key(keys.id_token(nonce=NONCE))


class FakeOpener:
    def __init__(self, answer: Any) -> None:
        self.answer = answer
        self.requests: list[urllib.request.Request] = []

    def open(self, request: urllib.request.Request, timeout: float) -> io.BytesIO:
        self.requests.append(request)
        if isinstance(self.answer, Exception):
            raise self.answer
        return io.BytesIO(self.answer)


def _endpoint() -> GoogleTokenEndpoint:
    return GoogleTokenEndpoint(client_id=WEB_CLIENT_ID, client_secret=SECRET, redirect_uri=REDIRECT)


def _http_error(status: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError(google.GOOGLE_TOKEN_URL, status, "no", {}, io.BytesIO(b"{}"))  # type: ignore[arg-type]


async def test_the_code_is_exchanged_with_its_verifier(monkeypatch: pytest.MonkeyPatch) -> None:
    opener = FakeOpener(json.dumps({"id_token": "the.id.token", "access_token": "x"}).encode())
    monkeypatch.setattr(google, "_OPENER", opener)
    assert await _endpoint().id_token("the-code", "the-verifier") == "the.id.token"
    (request,) = opener.requests
    assert request.full_url == google.GOOGLE_TOKEN_URL
    assert request.get_method() == "POST"
    assert isinstance(request.data, bytes)
    sent = parse_qs(request.data.decode())
    assert sent == {
        "grant_type": ["authorization_code"],
        "code": ["the-code"],
        "code_verifier": ["the-verifier"],
        "client_id": [WEB_CLIENT_ID],
        "client_secret": [SECRET],
        "redirect_uri": [REDIRECT],
    }
    assert SECRET not in repr(_endpoint())


@pytest.mark.parametrize(
    ("answer", "error"),
    [
        (_http_error(400), InvalidIdTokenError),
        (_http_error(401), InvalidIdTokenError),
        (_http_error(503), SignInProviderUnavailableError),
        (urllib.error.URLError("down"), SignInProviderUnavailableError),
        (TimeoutError(), SignInProviderUnavailableError),
        (b"not json", SignInProviderUnavailableError),
        (b'{"access_token": "x"}', SignInProviderUnavailableError),
        (b'{"id_token": 7}', SignInProviderUnavailableError),
        (
            b'{"id_token": "' + b"x" * google.TOKEN_RESPONSE_MAX_BYTES + b'"}',
            SignInProviderUnavailableError,
        ),
    ],
)
async def test_a_failed_exchange(
    monkeypatch: pytest.MonkeyPatch, answer: Any, error: type[Exception]
) -> None:
    monkeypatch.setattr(google, "_OPENER", FakeOpener(answer))
    with pytest.raises(error):
        await _endpoint().id_token("the-code", "the-verifier")


class FakeExchange:
    def __init__(self, token: str) -> None:
        self.token = token
        self.calls: list[tuple[str, str]] = []

    async def id_token(self, code: str, verifier: str) -> str:
        self.calls.append((code, verifier))
        return self.token


async def test_the_web_flow_builds_the_url_and_checks_the_web_audience(
    keys: FakeGoogleKeys,
) -> None:
    exchange = FakeExchange(keys.id_token(aud=WEB_CLIENT_ID, nonce=NONCE))
    web = GoogleWebClient(client_id=WEB_CLIENT_ID, redirect_uri=REDIRECT, exchange=exchange)
    sign_in = GoogleSignIn([CLIENT_ID], keys, web)
    url = urlsplit(sign_in.authorize_url(state="s" * 43, nonce=NONCE, code_challenge="c" * 43))
    assert f"{url.scheme}://{url.netloc}{url.path}" == google.GOOGLE_AUTHORIZE_URL
    assert parse_qs(url.query) == {
        "client_id": [WEB_CLIENT_ID],
        "redirect_uri": [REDIRECT],
        "response_type": ["code"],
        "scope": ["openid email profile"],
        "state": ["s" * 43],
        "nonce": [NONCE],
        "code_challenge": ["c" * 43],
        "code_challenge_method": ["S256"],
    }
    account = await sign_in.account_from_code("code", verifier="v" * 86, nonce=NONCE)
    assert account.subject == "1000000001"
    assert exchange.calls == [("code", "v" * 86)]

    # An app's token is not accepted where the web client's is expected.
    exchange.token = keys.id_token(nonce=NONCE)
    with pytest.raises(InvalidIdTokenError):
        await sign_in.account_from_code("code", verifier="v" * 86, nonce=NONCE)


def test_google_sign_in_is_built_only_when_configured() -> None:
    def settings(**values: Any) -> Settings:
        return Settings(environment=Environment.TEST, _env_file=None, **values)  # type: ignore[call-arg]

    assert from_settings(settings()) is None
    apps_only = from_settings(settings(google_client_ids="a.apps,b.apps"))
    assert apps_only is not None
    assert apps_only.client_ids == ["a.apps", "b.apps"]
    assert apps_only.web is None
    web = from_settings(
        settings(
            google_web_client_id=WEB_CLIENT_ID,
            google_web_client_secret=SECRET,
            google_web_redirect_uri=REDIRECT,
        )
    )
    assert web is not None
    assert web.client_ids == []
    assert web.web is not None
    assert web.web.client_id == WEB_CLIENT_ID
    assert web.web.redirect_uri == REDIRECT
