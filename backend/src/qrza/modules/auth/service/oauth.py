"""Sign-in with Google (API spec 2.5): the apps' ID token flow and the admin
web's Authorization Code flow with PKCE.

Apps ask for a nonce (``issue_nonce``), have Google's SDK put it in the ID token
and send both; the nonce is single use and lives 10 minutes. The admin web gets
a Google URL from ``start_web_sign_in``; its state, nonce and PKCE verifier are
kept for 10 minutes and taken back once by ``finish_web_sign_in``. Redis holds
only a SHA-256 of each nonce and state in its keys.

The state and code travel in the redirect URL, where history, proxy logs or an
extension may see them, so they alone never sign anyone in: the web sign-in also
hands back a random browser binding, never in a URL, of which Redis keeps only
the SHA-256. The callback needs it; a missing or wrong one uses up the state.

The admin web also links Google to a signed-in account with the same code flow
(``start_web_link``, ``account_from_web_link``). Its states live under their own
key prefix and name the user who started, so a sign-in state never links, a link
state never signs in, and one user's started link attaches nothing to another.
"""

import base64
import hashlib
import hmac
import json
import secrets
import unicodedata
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from redis.asyncio import Redis
from redis.exceptions import RedisError

from qrza.core.signing_keys import SigningKeys
from qrza.modules.auth.domain.errors import InvalidIdTokenError, SignInProviderUnavailableError
from qrza.modules.auth.domain.model import SignedIn
from qrza.modules.auth.repo.identities import GOOGLE
from qrza.modules.auth.service import accounts
from qrza.modules.auth.service.google import GoogleAccount, GoogleSignIn
from qrza.modules.auth.service.sign_in_mail import SignInMail

NONCE_TTL = timedelta(minutes=10)
STATE_TTL = timedelta(minutes=10)
DISPLAY_NAME_MAX_LENGTH = 60
_NONCE_KEY = "qrza:oauth:nonce:"
_STATE_KEY = "qrza:oauth:state:"
_LINK_STATE_KEY = "qrza:oauth:link:"


def _key(prefix: str, value: str) -> str:
    return prefix + hashlib.sha256(value.encode()).hexdigest()


async def _take(redis: Redis, key: str) -> bytes | str | None:
    """Read and delete in one step, so a nonce or state is used once."""
    try:
        value: bytes | str | None = await redis.getdel(key)
    except RedisError:
        raise SignInProviderUnavailableError from None
    return value


async def take_nonce(redis: Redis, nonce: str) -> bytes | str | None:
    """Use up a nonce from ``issue_nonce``: None when unknown, expired or used."""
    return await _take(redis, _key(_NONCE_KEY, nonce))


async def _put(redis: Redis, key: str, value: str, ttl: timedelta) -> None:
    try:
        await redis.set(key, value, ex=ttl, nx=True)
    except RedisError:
        raise SignInProviderUnavailableError from None


def _display_name(name: str | None, email: str | None) -> str:
    """The provider's name for the person, made to fit a display name (1 to 60
    characters, no control characters), else the email's local part."""
    for candidate in (name, (email or "").partition("@")[0]):
        printable = "".join(
            ch for ch in (candidate or "") if not unicodedata.category(ch).startswith("C")
        )
        cleaned = printable.strip()[:DISPLAY_NAME_MAX_LENGTH].strip()
        if cleaned:
            return cleaned
    return "QRZA user"


def _provider_account(account: GoogleAccount) -> accounts.ProviderAccount:
    return accounts.ProviderAccount(
        provider=GOOGLE,
        subject=account.subject,
        email=account.email,
        email_verified=account.email_verified,
        display_name=_display_name(account.name, account.email),
    )


async def issue_nonce(redis: Redis) -> tuple[str, datetime]:
    """A new single-use nonce and when it expires."""
    nonce = secrets.token_urlsafe(32)
    expires_at = datetime.now(UTC) + NONCE_TTL
    await _put(redis, _key(_NONCE_KEY, nonce), "1", NONCE_TTL)
    return nonce, expires_at


async def sign_in_with_id_token(
    sessions: accounts.Sessions,
    keys: SigningKeys,
    redis: Redis,
    google: GoogleSignIn,
    *,
    id_token: str,
    nonce: str,
    client: accounts.ClientInfo,
    mail: SignInMail,
) -> tuple[SignedIn, bool]:
    """Use up the nonce, verify the app's ID token against it, then sign in."""
    if await take_nonce(redis, nonce) is None:
        raise InvalidIdTokenError
    account = await google.verify(id_token, audiences=google.client_ids, nonce=nonce)
    return await accounts.sign_in_with_provider(
        sessions, keys, _provider_account(account), client, mail
    )


def _binding_hash(binding: str) -> str:
    return hashlib.sha256(binding.encode()).hexdigest()


async def _start_web_flow(
    redis: Redis, google: GoogleSignIn, prefix: str, extra: dict[str, str]
) -> tuple[str, str]:
    """Keep a new state, nonce, PKCE verifier, the hash of a new browser binding
    and ``extra``; the Google URL to send the browser to, and the binding (for the
    caller to keep outside any URL)."""
    state = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)
    binding = secrets.token_urlsafe(32)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    )
    saved = json.dumps(
        {"nonce": nonce, "verifier": verifier, "binding": _binding_hash(binding), **extra}
    )
    await _put(redis, _key(prefix, state), saved, STATE_TTL)
    return google.authorize_url(state=state, nonce=nonce, code_challenge=challenge), binding


async def _take_web_flow(
    redis: Redis, prefix: str, state: str, binding: str | None
) -> dict[str, Any]:
    """Use up the state and check the browser binding against it; what was kept."""
    saved = await _take(redis, _key(prefix, state))
    if saved is None:
        raise InvalidIdTokenError
    values: dict[str, Any] = json.loads(saved)
    if binding is None or not hmac.compare_digest(
        _binding_hash(binding).encode(), str(values["binding"]).encode()
    ):
        raise InvalidIdTokenError
    return values


async def start_web_sign_in(redis: Redis, google: GoogleSignIn) -> tuple[str, str]:
    """The Google URL and browser binding that start the admin web's sign-in."""
    return await _start_web_flow(redis, google, _STATE_KEY, {})


async def finish_web_sign_in(
    sessions: accounts.Sessions,
    keys: SigningKeys,
    redis: Redis,
    google: GoogleSignIn,
    *,
    code: str,
    state: str,
    binding: str | None,
    client: accounts.ClientInfo,
    mail: SignInMail,
) -> tuple[SignedIn, bool]:
    """Use up the state, check the browser binding against it, exchange the code
    with its verifier, check the ID token's nonce, then sign in."""
    values = await _take_web_flow(redis, _STATE_KEY, state, binding)
    account = await google.account_from_code(
        code, verifier=values["verifier"], nonce=values["nonce"]
    )
    return await accounts.sign_in_with_provider(
        sessions, keys, _provider_account(account), client, mail
    )


async def start_web_link(redis: Redis, google: GoogleSignIn, user_id: uuid.UUID) -> tuple[str, str]:
    """The Google URL and browser binding that start this user's web link."""
    return await _start_web_flow(redis, google, _LINK_STATE_KEY, {"user": str(user_id)})


async def account_from_web_link(
    redis: Redis,
    google: GoogleSignIn,
    user_id: uuid.UUID,
    *,
    code: str,
    state: str,
    binding: str | None,
) -> GoogleAccount:
    """Use up a link state, check its binding and that this user started it, and
    give the Google account the code stands for."""
    values = await _take_web_flow(redis, _LINK_STATE_KEY, state, binding)
    if values["user"] != str(user_id):
        raise InvalidIdTokenError
    return await google.account_from_code(code, verifier=values["verifier"], nonce=values["nonce"])
