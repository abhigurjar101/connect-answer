"""`Captcha` over Cloudflare Turnstile (free tier), written against its published
server-side validation API ("siteverify"). Needs the owner's Cloudflare account: a site
key (public, shown with the widget) and a secret (kept in the secret store, never in code
or a log). Never called in tests: they pass an `httpx` mock transport.

The page shows Turnstile's widget, which gives a token; the server posts the token, the
secret and the caller's address to siteverify and reads `success`.
"""

from __future__ import annotations

from collections.abc import Callable

import httpx

from connect.integrations.ports import OutsideSystemError

NAME = "turnstile"
SITEVERIFY = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
TIMEOUT_SECONDS = 8.0
MAX_TOKEN = 2048
"""Turnstile's tokens are at most 2048 characters."""


class TurnstileCaptcha:
    def __init__(
        self,
        site_key: str,
        secret: Callable[[], str],
        *,
        url: str = SITEVERIFY,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        """`secret` is read when a token is checked, so a rotated secret takes effect
        without a restart."""
        self._site_key = site_key.strip()
        self._secret = secret
        self._url = url
        self._transport = transport

    @property
    def name(self) -> str:
        return NAME

    @property
    def site_key(self) -> str:
        return self._site_key

    def verify(self, *, token: str, caller: str) -> bool:
        cleaned = token.strip()
        if not cleaned or len(cleaned) > MAX_TOKEN:
            return False
        secret = self._secret()
        if not secret:
            raise OutsideSystemError("The CAPTCHA secret is not set up.")
        form = {"secret": secret, "response": cleaned}
        if caller:
            form["remoteip"] = caller
        try:
            with httpx.Client(timeout=TIMEOUT_SECONDS, transport=self._transport) as client:
                response = client.post(self._url, data=form)
        except httpx.HTTPError as error:
            raise OutsideSystemError("The CAPTCHA service did not answer.") from error
        if response.status_code != 200:
            raise OutsideSystemError(f"The CAPTCHA service answered {response.status_code}.")
        try:
            body: object = response.json()
        except ValueError as error:
            raise OutsideSystemError("The CAPTCHA service answered in a way we cannot read.") from (
                error
            )
        return isinstance(body, dict) and body.get("success") is True
