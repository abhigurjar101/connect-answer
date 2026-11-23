"""Microsoft Entra ID token verification for staff."""

from collections.abc import Mapping
from typing import Protocol
from uuid import UUID

import jwt
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey
from jwt import PyJWKClient
from jwt.exceptions import PyJWTError

from connect.platform.auth.principal import Principal
from connect.platform.common.errors import UnauthorizedError


class SigningKeySource(Protocol):
    def get_signing_key_from_jwt(self, token: str) -> jwt.PyJWK: ...


def principal_from_entra_claims(claims: Mapping[str, object]) -> Principal:
    names: list[str] = []
    raw_roles = claims.get("roles")
    if isinstance(raw_roles, list):
        for role in raw_roles:
            if isinstance(role, str):
                names.append(role)
    if "Staff" not in names:
        raise UnauthorizedError("Entra token is missing the Staff role")
    oid = claims.get("oid")
    email = claims.get("preferred_username") or claims.get("email")
    if not isinstance(oid, str) or not isinstance(email, str) or not email:
        raise UnauthorizedError("Entra token is missing an object id or email")
    try:
        user_id = UUID(oid)
    except ValueError as exc:
        raise UnauthorizedError("Entra object id is not a UUID") from exc
    return Principal(
        user_id=user_id,
        email=email,
        kind="staff",
        tenant_ids=frozenset(),
        roles=frozenset(names),
    )


def decode_entra_token(
    token: str,
    *,
    key: RSAPublicKey,
    audience: str,
    issuer: str,
) -> Principal:
    try:
        decoded = jwt.decode(
            token,
            key,
            algorithms=["RS256"],
            audience=audience,
            issuer=issuer,
        )
    except PyJWTError as exc:
        raise UnauthorizedError("Entra token was rejected") from exc
    return principal_from_entra_claims(decoded)


class EntraTokenVerifier:
    """Verifies staff access tokens against the Entra tenant JWKS."""

    def __init__(self, *, tenant_id: str, audience: str, issuer: str) -> None:
        self._audience = audience
        self._issuer = issuer
        jwks_url = f"https://login.microsoftonline.com/{tenant_id}/discovery/v2.0/keys"
        self._keys: SigningKeySource = PyJWKClient(jwks_url)

    def verify(self, token: str) -> Principal:
        signing_key = self._keys.get_signing_key_from_jwt(token)
        public_key = signing_key.key
        if not isinstance(public_key, RSAPublicKey):
            raise UnauthorizedError("Entra signing key is not an RSA public key")
        return decode_entra_token(
            token,
            key=public_key,
            audience=self._audience,
            issuer=self._issuer,
        )
