"""Access tokens issued by the platform's authorization server, Ory Hydra (ADR-003).

The BFF holds a person's tokens and calls the API with `Authorization: Bearer <JWT>`. The API
checks the signature against the issuer's published keys (cached; an unknown key id causes
one refresh, at most once a minute), the issuer, the expiry and, when configured, the
audience. Every token names its tenant in `tid` (blueprint 015 §1); turning `sub` and `tid`
into a principal is the identity module's job, through `TokenPrincipalResolver`.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol
from uuid import UUID

import jwt
from jwt import PyJWKClient
from jwt.exceptions import PyJWKClientError, PyJWTError

from connect.platform.auth.principal import Principal
from connect.platform.common.errors import UnauthorizedError

_ALGORITHMS = ["RS256", "ES256"]


@dataclass(frozen=True, slots=True)
class TokenClaims:
    user_id: UUID
    tenant_key: str
    session_id: str
    acr: str
    amr: tuple[str, ...]
    auth_time: int


class TokenPrincipalResolver(Protocol):
    async def resolve(self, claims: TokenClaims) -> Principal | None:
        """The principal for a verified token, or None when the person is not (or no
        longer) a member of the tenant the token names."""
        ...


class HydraTokenVerifier:
    def __init__(
        self,
        *,
        issuer: str,
        audience: str = "",
        jwks: PyJWKClient | None = None,
        refresh_seconds: float = 60.0,
    ) -> None:
        self._issuer = issuer if issuer.endswith("/") else issuer + "/"
        self._audience = audience
        self._jwks = jwks or PyJWKClient(
            f"{self._issuer}.well-known/jwks.json", cache_keys=True, lifespan=300
        )
        self._refresh_seconds = refresh_seconds
        self._last_refresh = 0.0
        self._lock = threading.Lock()

    def issued_by_us(self, token: str) -> bool:
        """Whether this token claims our issuer (before any check of its signature)."""
        try:
            unverified = jwt.decode(token, options={"verify_signature": False})
        except PyJWTError:
            return False
        return str(unverified.get("iss", "")) in (self._issuer, self._issuer.rstrip("/"))

    def _key(self, token: str) -> Any:
        try:
            return self._jwks.get_signing_key_from_jwt(token).key
        except PyJWKClientError:
            # A key we have not seen: refresh once, but not more than once a minute.
            with self._lock:
                if time.monotonic() - self._last_refresh < self._refresh_seconds:
                    raise UnauthorizedError("unknown signing key") from None
                self._last_refresh = time.monotonic()
            try:
                return self._jwks.get_signing_key_from_jwt(token).key
            except PyJWKClientError as exc:
                raise UnauthorizedError("unknown signing key") from exc

    def verify(self, token: str) -> TokenClaims:
        try:
            claims: Mapping[str, Any] = jwt.decode(
                token,
                self._key(token),
                algorithms=_ALGORITHMS,
                issuer=[self._issuer, self._issuer.rstrip("/")],
                audience=self._audience or None,
                options={
                    "require": ["exp", "iat", "sub"],
                    "verify_aud": bool(self._audience),
                },
                leeway=30,
            )
        except PyJWTError as exc:
            raise UnauthorizedError("access token is not valid") from exc
        return claims_of(claims)

    def verify_logout(self, token: str, *, audience: str) -> tuple[str, UUID | None]:
        """An OIDC back-channel logout token: returns the Hydra session id and the user it
        ends. It must be signed by us, be for our client and carry the logout event."""
        try:
            claims: Mapping[str, Any] = jwt.decode(
                token,
                self._key(token),
                algorithms=_ALGORITHMS,
                issuer=[self._issuer, self._issuer.rstrip("/")],
                audience=audience,
                options={"require": ["iat"]},
                leeway=30,
            )
        except PyJWTError as exc:
            raise UnauthorizedError("logout token is not valid") from exc
        events = claims.get("events")
        if (
            not isinstance(events, dict)
            or "http://schemas.openid.net/event/backchannel-logout" not in events
        ):
            raise UnauthorizedError("not a logout token")
        if "nonce" in claims:
            raise UnauthorizedError("a logout token never carries a nonce")
        sid = str(claims.get("sid", ""))
        try:
            user_id = UUID(str(claims["sub"])) if "sub" in claims else None
        except ValueError:
            user_id = None
        if not sid and user_id is None:
            raise UnauthorizedError("logout token names nobody")
        return sid, user_id


def claims_of(claims: Mapping[str, Any]) -> TokenClaims:
    tenant_key = claims.get("tid")
    if not isinstance(tenant_key, str) or not tenant_key:
        # Hydra puts custom claims under `ext` unless they are allowed at the top level.
        ext = claims.get("ext")
        tenant_key = ext.get("tid") if isinstance(ext, dict) else None
    if not isinstance(tenant_key, str) or not tenant_key:
        raise UnauthorizedError("access token names no tenant")
    try:
        user_id = UUID(str(claims["sub"]))
    except (KeyError, ValueError) as exc:
        raise UnauthorizedError("access token subject is not a user") from exc
    raw_amr = claims.get("amr")
    amr = tuple(str(item) for item in raw_amr) if isinstance(raw_amr, list) else ()
    auth_time = claims.get("auth_time")
    return TokenClaims(
        user_id=user_id,
        tenant_key=tenant_key,
        session_id=str(claims.get("sid", "")),
        acr=str(claims.get("acr", "")),
        amr=amr,
        auth_time=int(auth_time) if isinstance(auth_time, int) else 0,
    )
