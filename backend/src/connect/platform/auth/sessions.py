"""Client session cookie. The identity module issues and resolves the token."""

from collections.abc import Mapping
from typing import Protocol

from connect.platform.auth.principal import Principal

_COOKIE = "connect_session"
# The `__Host-` prefix makes a browser refuse the cookie unless it is Secure, has
# Path=/, and has no Domain, so another subdomain cannot set or overwrite it.
_SECURE_COOKIE = "__Host-connect_session"

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


class SessionAuthenticator(Protocol):
    async def authenticate(self, token: str) -> Principal | None:
        """The client principal for a live session token, or None."""
        ...


def session_cookie_name(*, secure: bool) -> str:
    return _SECURE_COOKIE if secure else _COOKIE


def read_session_token(cookies: Mapping[str, str], *, secure: bool) -> str:
    return cookies.get(session_cookie_name(secure=secure), "").strip()
