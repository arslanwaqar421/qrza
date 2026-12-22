"""Google ID tokens: verified against Google's published keys (JWKS).

A token is accepted only with an RS256 signature by one of Google's current keys,
``iss`` Google, ``aud`` one of our configured client IDs, a live ``exp``, a
``sub`` and the ``nonce`` this server issued for the sign-in. The key set is
cached (an hour) and fetched again, at most every half minute, when a token
names a key it does not hold, so Google's rotations need nothing from us.

The admin web gets its ID token from Google's token endpoint in exchange for an
authorization code and its PKCE verifier; that token is verified the same way.
Nothing here logs a token, a code or the client secret.
"""

import hmac
import http.client
import json
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Protocol
from urllib.parse import urlencode

import jwt
from anyio import to_thread
from jwt import PyJWK, PyJWKClient, PyJWKClientConnectionError, PyJWKClientError

from qrza.core.config import Settings
from qrza.core.logging import get_logger
from qrza.modules.auth.domain.errors import InvalidIdTokenError, SignInProviderUnavailableError

GOOGLE_ISSUERS = ("https://accounts.google.com", "accounts.google.com")
GOOGLE_JWKS_URL = "https://www.googleapis.com/oauth2/v3/certs"
GOOGLE_AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"  # noqa: S105 - a URL, not a secret
JWKS_CACHE_SECONDS = 3600
HTTP_TIMEOUT_SECONDS = 5.0
# Clocks drift a little; Google's tokens live an hour.
CLOCK_LEEWAY_SECONDS = 30
SUBJECT_MAX_LENGTH = 255
# The most of the token endpoint's answer that is read; it is a few kilobytes.
TOKEN_RESPONSE_MAX_BYTES = 65_536
_BAD_REQUEST = 400
_SERVER_ERROR = 500

log = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class GoogleAccount:
    """What a verified ID token says about the person signing in."""

    subject: str
    email: str | None
    email_verified: bool
    name: str | None


class KeySource(Protocol):
    async def signing_key(self, token: str) -> PyJWK:
        """The key that signed the token, by its ``kid``. Raises
        InvalidIdTokenError for a key Google does not publish, and
        SignInProviderUnavailableError when the key set cannot be fetched."""


class CodeExchange(Protocol):
    async def id_token(self, code: str, verifier: str) -> str:
        """The ID token Google gives for an authorization code and its PKCE verifier."""


class GoogleJwks:
    """Google's published key set, fetched over HTTPS and cached."""

    def __init__(self, url: str = GOOGLE_JWKS_URL) -> None:
        self._client = PyJWKClient(
            url, cache_jwk_set=True, lifespan=JWKS_CACHE_SECONDS, timeout=HTTP_TIMEOUT_SECONDS
        )

    async def signing_key(self, token: str) -> PyJWK:
        try:
            return await to_thread.run_sync(self._client.get_signing_key_from_jwt, token)
        except PyJWKClientConnectionError:
            log.warning("google_jwks_unavailable")
            raise SignInProviderUnavailableError from None
        except (PyJWKClientError, jwt.PyJWTError):
            raise InvalidIdTokenError from None


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None  # urllib then raises HTTPError for the 3xx answer


_OPENER = urllib.request.build_opener(_NoRedirects)


@dataclass(frozen=True, slots=True)
class GoogleTokenEndpoint:
    """Google's token endpoint, for the admin web's confidential client. Redirects
    are refused, so the client secret goes to Google's URL and nowhere else."""

    client_id: str
    client_secret: str = field(repr=False)
    redirect_uri: str
    url: str = GOOGLE_TOKEN_URL

    def _post(self, code: str, verifier: str) -> str:
        body = urlencode(
            {
                "grant_type": "authorization_code",
                "code": code,
                "code_verifier": verifier,
                "client_id": self.client_id,
                "client_secret": self.client_secret,
                "redirect_uri": self.redirect_uri,
            }
        ).encode()
        request = urllib.request.Request(  # noqa: S310 - a fixed https URL
            self.url,
            data=body,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        try:
            with _OPENER.open(request, timeout=HTTP_TIMEOUT_SECONDS) as response:
                raw = response.read(TOKEN_RESPONSE_MAX_BYTES + 1)
        except urllib.error.HTTPError as error:
            error.close()
            if _BAD_REQUEST <= error.code < _SERVER_ERROR:
                # An unknown, used or expired code, or a verifier that does not match.
                log.info("google_code_refused", status=error.code)
                raise InvalidIdTokenError from None
            log.warning("google_token_endpoint_failed", status=error.code)
            raise SignInProviderUnavailableError from None
        except (urllib.error.URLError, TimeoutError, http.client.HTTPException):
            log.warning("google_token_endpoint_unreachable")
            raise SignInProviderUnavailableError from None
        try:
            if len(raw) > TOKEN_RESPONSE_MAX_BYTES:
                raise ValueError
            token = json.loads(raw)["id_token"]
            if not isinstance(token, str) or not token:
                raise ValueError
        except (ValueError, KeyError, TypeError):
            log.warning("google_token_response_malformed")
            raise SignInProviderUnavailableError from None
        return token

    async def id_token(self, code: str, verifier: str) -> str:
        return await to_thread.run_sync(self._post, code, verifier)


@dataclass(frozen=True, slots=True)
class GoogleWebClient:
    """The admin web's OAuth client: where Google sends the browser back to."""

    client_id: str
    redirect_uri: str
    exchange: CodeExchange


class GoogleSignIn:
    """Verifies Google ID tokens for the apps (``client_ids``) and runs the admin
    web's code flow (``web``, when configured)."""

    def __init__(
        self, client_ids: list[str], keys: KeySource, web: GoogleWebClient | None = None
    ) -> None:
        self.client_ids = list(client_ids)
        self.web = web
        self._keys = keys

    async def verify(self, token: str, *, audiences: list[str], nonce: str) -> GoogleAccount:
        """The account a valid ID token for one of ``audiences`` and this nonce names."""
        if not audiences:
            raise InvalidIdTokenError
        key = await self._keys.signing_key(token)
        try:
            claims: dict[str, Any] = jwt.decode(
                token,
                key.key,
                algorithms=["RS256"],
                audience=audiences,
                issuer=GOOGLE_ISSUERS,
                leeway=CLOCK_LEEWAY_SECONDS,
                options={"require": ["iss", "aud", "exp", "iat", "sub", "nonce"]},
            )
        except jwt.PyJWTError:
            raise InvalidIdTokenError from None
        claimed_nonce = claims["nonce"]
        if not isinstance(claimed_nonce, str) or not hmac.compare_digest(
            claimed_nonce.encode(), nonce.encode()
        ):
            raise InvalidIdTokenError
        subject = claims["sub"]
        if not isinstance(subject, str) or not 1 <= len(subject) <= SUBJECT_MAX_LENGTH:
            raise InvalidIdTokenError
        email = claims.get("email")
        name = claims.get("name")
        return GoogleAccount(
            subject=subject,
            email=email.strip().lower() if isinstance(email, str) and email.strip() else None,
            # A boolean in Google's tokens; older ones sent the string "true".
            email_verified=claims.get("email_verified") in (True, "true"),
            name=name if isinstance(name, str) else None,
        )

    def authorize_url(self, *, state: str, nonce: str, code_challenge: str) -> str:
        """Where the admin web sends the browser to sign in with Google."""
        if self.web is None:
            raise RuntimeError("the Google web client is not configured")
        query = urlencode(
            {
                "client_id": self.web.client_id,
                "redirect_uri": self.web.redirect_uri,
                "response_type": "code",
                "scope": "openid email profile",
                "state": state,
                "nonce": nonce,
                "code_challenge": code_challenge,
                "code_challenge_method": "S256",
            }
        )
        return f"{GOOGLE_AUTHORIZE_URL}?{query}"

    async def account_from_code(self, code: str, *, verifier: str, nonce: str) -> GoogleAccount:
        """Exchange the admin web's authorization code and verify its ID token."""
        if self.web is None:
            raise RuntimeError("the Google web client is not configured")
        token = await self.web.exchange.id_token(code, verifier)
        return await self.verify(token, audiences=[self.web.client_id], nonce=nonce)


def from_settings(settings: Settings) -> GoogleSignIn | None:
    """Google sign-in as configured, or None when it is off (no client IDs at all)."""
    secret = settings.google_web_client_secret
    web = None
    if settings.google_web_client_id and settings.google_web_redirect_uri and secret:
        web = GoogleWebClient(
            client_id=settings.google_web_client_id,
            redirect_uri=settings.google_web_redirect_uri,
            exchange=GoogleTokenEndpoint(
                client_id=settings.google_web_client_id,
                client_secret=secret.get_secret_value(),
                redirect_uri=settings.google_web_redirect_uri,
            ),
        )
    if not settings.google_client_ids and web is None:
        return None
    return GoogleSignIn(settings.google_client_ids, GoogleJwks(), web)
