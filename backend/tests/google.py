"""A stand-in for Google's key set and ID tokens: RSA keys generated at test time,
so no test ever calls Google and no key material lives in the repository."""

import json
import time
from typing import Any

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt import PyJWK
from jwt.algorithms import RSAAlgorithm

from qrza.modules.auth.domain.errors import InvalidIdTokenError

CLIENT_ID = "app-client.apps.googleusercontent.com"
WEB_CLIENT_ID = "web-client.apps.googleusercontent.com"
ISSUER = "https://accounts.google.com"


class FakeGoogleKeys:
    """Signs ID tokens and serves the matching public keys, like Google's JWKS."""

    def __init__(self, kid: str = "test-key-1") -> None:
        self.kid = kid
        self.private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    def jwks(self) -> dict[str, Any]:
        jwk = json.loads(RSAAlgorithm.to_jwk(self.private_key.public_key()))
        return {"keys": [{**jwk, "kid": self.kid, "alg": "RS256", "use": "sig"}]}

    def id_token(self, **claims: Any) -> str:
        now = int(time.time())
        payload = {
            "iss": ISSUER,
            "aud": CLIENT_ID,
            "sub": "1000000001",
            "email": "person@gmail.example",
            "email_verified": True,
            "name": "Ayesha Khan",
            "iat": now,
            "exp": now + 3600,
            **claims,
        }
        payload = {name: value for name, value in payload.items() if value is not None}
        return jwt.encode(payload, self.private_key, algorithm="RS256", headers={"kid": self.kid})

    async def signing_key(self, token: str) -> PyJWK:
        """KeySource: the key named by the token's kid, if it is ours."""
        kid = jwt.get_unverified_header(token).get("kid")
        for key in self.jwks()["keys"]:
            if key["kid"] == kid:
                return PyJWK.from_dict(key)
        raise InvalidIdTokenError
