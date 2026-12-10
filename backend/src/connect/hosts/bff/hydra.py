"""Calls from the BFF to Ory Hydra: the public token endpoint and the admin flow API.

Nothing here logs a token, a code or a password; failures name the step and the status.
"""

from __future__ import annotations

import base64
import hashlib
import secrets
from datetime import datetime, timedelta
from typing import Any, cast
from urllib.parse import urlencode

import httpx
import jwt
import structlog

from connect.hosts.bff.store import Tokens
from connect.platform.common.errors import ServiceUnavailableError, UnauthorizedError
from connect.platform.common.time import utcnow

log = structlog.get_logger()
_TIMEOUT = 10.0


def pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    )
    return verifier, challenge


class HydraClient:
    def __init__(
        self,
        *,
        public_url: str,
        admin_url: str,
        client_id: str,
        client_secret: str,
        redirect_uri: str,
        client: httpx.Client | None = None,
    ) -> None:
        self._public = public_url.rstrip("/")
        self._admin = admin_url.rstrip("/")
        self._client_id = client_id
        self._secret = client_secret
        self.redirect_uri = redirect_uri
        self._http = client or httpx.Client(timeout=_TIMEOUT)

    # Starting a sign-in

    def authorize_url(self, *, state: str, challenge: str, prompt: str = "") -> str:
        query = {
            "client_id": self._client_id,
            "response_type": "code",
            "scope": "openid offline_access",
            "redirect_uri": self.redirect_uri,
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
        if prompt:
            query["prompt"] = prompt
        return f"{self._public}/oauth2/auth?{urlencode(query)}"

    def logout_url(self, *, id_token: str, post_logout_redirect_uri: str) -> str:
        query = {"post_logout_redirect_uri": post_logout_redirect_uri}
        if id_token:
            query["id_token_hint"] = id_token
        return f"{self._public}/oauth2/sessions/logout?{urlencode(query)}"

    # Tokens

    def _token(self, data: dict[str, str]) -> Tokens:
        try:
            response = self._http.post(
                f"{self._public}/oauth2/token", data=data, auth=(self._client_id, self._secret)
            )
        except httpx.HTTPError as exc:
            raise ServiceUnavailableError("sign-in is unavailable for a moment") from exc
        if response.status_code in (400, 401):
            log.warning(
                "bff.token_refused", status=response.status_code, grant=data.get("grant_type")
            )
            raise UnauthorizedError("sign in again")
        if response.status_code >= 300:
            log.warning("bff.token_failed", status=response.status_code)
            raise ServiceUnavailableError("sign-in is unavailable for a moment")
        payload = cast(dict[str, Any], response.json())
        expires_in = int(payload.get("expires_in", 900))
        return Tokens(
            access_token=str(payload["access_token"]),
            refresh_token=str(payload.get("refresh_token", "")),
            id_token=str(payload.get("id_token", "")),
            access_expires_at=utcnow() + timedelta(seconds=expires_in),
        )

    def exchange(self, *, code: str, verifier: str) -> Tokens:
        return self._token(
            {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": self.redirect_uri,
                "code_verifier": verifier,
            }
        )

    def refresh(self, refresh_token: str) -> Tokens:
        """A new access token and a new refresh token (Hydra rotates them)."""
        return self._token({"grant_type": "refresh_token", "refresh_token": refresh_token})

    def revoke(self, token: str) -> None:
        try:
            self._http.post(
                f"{self._public}/oauth2/revoke",
                data={"token": token},
                auth=(self._client_id, self._secret),
            )
        except httpx.HTTPError:
            log.warning("bff.revoke_failed")

    @staticmethod
    def claims(token: str) -> dict[str, Any]:
        """Claims of a token just received from Hydra over TLS (the API verifies it again on
        every call); used only to know who and which tenant the session is for."""
        return jwt.decode(token, options={"verify_signature": False})

    # The login, consent and logout flows (admin API)

    def _admin_call(
        self, method: str, path: str, *, challenge_name: str, challenge: str, body: object = None
    ) -> dict[str, Any]:
        query = urlencode({challenge_name: challenge})
        url = f"{self._admin}/admin/oauth2/auth/requests/{path}?{query}"
        try:
            response = self._http.request(method, url, json=body)
        except httpx.HTTPError as exc:
            raise ServiceUnavailableError("sign-in is unavailable for a moment") from exc
        # Hydra answers 401 "request_unauthorized" when a login or consent request outlived
        # its lifespan (the page sat open too long); that is an expired sign-in, not an outage.
        if response.status_code in (401, 404, 410):
            raise UnauthorizedError("this sign-in has expired; start again")
        if response.status_code >= 300:
            log.warning("bff.hydra_admin_failed", step=path, status=response.status_code)
            raise ServiceUnavailableError("sign-in is unavailable for a moment")
        return cast(dict[str, Any], response.json())

    def login_request(self, challenge: str) -> dict[str, Any]:
        return self._admin_call(
            "GET", "login", challenge_name="login_challenge", challenge=challenge
        )

    def accept_login(
        self,
        challenge: str,
        *,
        subject: str,
        tenant_key: str,
        amr: list[str],
        remember: bool = False,
    ) -> str:
        found = self._admin_call(
            "PUT",
            "login/accept",
            challenge_name="login_challenge",
            challenge=challenge,
            body={
                "subject": subject,
                "remember": remember,
                "remember_for": 0,
                "acr": "mfa" if "otp" in amr or "hwk" in amr else "pwd",
                "amr": amr,
                "context": {"tid": tenant_key},
            },
        )
        return str(found["redirect_to"])

    def consent_request(self, challenge: str) -> dict[str, Any]:
        return self._admin_call(
            "GET", "consent", challenge_name="consent_challenge", challenge=challenge
        )

    def accept_consent(self, challenge: str, request: dict[str, Any]) -> str:
        """First-party apps are trusted: consent is granted without asking (015 §6), and the
        tenant chosen at login goes into every token."""
        context = request.get("context") or {}
        tenant_key = str(context.get("tid", "")) if isinstance(context, dict) else ""
        found = self._admin_call(
            "PUT",
            "consent/accept",
            challenge_name="consent_challenge",
            challenge=challenge,
            body={
                "grant_scope": request.get("requested_scope", []),
                "grant_access_token_audience": request.get("requested_access_token_audience", []),
                "remember": False,
                "session": {"access_token": {"tid": tenant_key}, "id_token": {"tid": tenant_key}},
            },
        )
        return str(found["redirect_to"])

    def accept_logout(self, challenge: str) -> str:
        found = self._admin_call(
            "PUT", "logout/accept", challenge_name="logout_challenge", challenge=challenge
        )
        return str(found["redirect_to"])


def expires_soon(at: datetime, *, within: timedelta = timedelta(seconds=60)) -> bool:
    return at - utcnow() <= within
