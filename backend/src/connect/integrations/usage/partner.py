"""What the makers' partner APIs share: an OAuth 2.0 client-credentials sign-in, JSON over
HTTPS, a PDF for a report, and the account kept per client as one named secret.

Each client's account at a maker is one secret named
`tenants/{tenant_id}/compliance/usage/{maker}`, its value JSON:

    {"client_id": "...", "client_secret": "...", "base_url": "https://...",
     "token_url": "https://...", "scope": "...", "account_id": "..."}

`base_url` and `token_url` are the ones the maker gives with the account; `scope` and
`account_id` only when the maker asks for them. Without the secret the maker is "not set
up" and nothing is called. Never kept in tenant tables, never logged, never shown.

NEEDS THE OWNER'S ACCOUNT: no request here has been sent to a maker. The paths and answer
shapes come from each maker's partner API overview and are kept in each adapter's small
mapping functions, so a fix after the maker's sandbox is one place. Tests use an httpx
`MockTransport` only.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import date
from typing import Any, cast
from uuid import UUID

import httpx
import structlog

from connect.integrations.ports import NotConnected, OutsideSystemError
from connect.platform.secrets.store import SecretNotFound, SecretStore

_log = structlog.get_logger()

TIMEOUT = 30.0


@dataclass(frozen=True, slots=True)
class MakerAccount:
    client_id: str
    client_secret: str = field(repr=False)
    base_url: str = ""
    token_url: str = ""
    scope: str = ""
    account_id: str = ""

    @property
    def complete(self) -> bool:
        return bool(
            self.client_id.strip() and self.client_secret and self.base_url and self.token_url
        )


def maker_secret_name(tenant_id: UUID, maker: str) -> str:
    return f"tenants/{tenant_id}/compliance/usage/{maker}"


def read_account(store: SecretStore, tenant_id: UUID, maker: str) -> MakerAccount | None:
    """The client's account at the maker, or None when it is not set up (or unreadable)."""
    try:
        raw = store.get(maker_secret_name(tenant_id, maker))
    except SecretNotFound:
        return None
    try:
        found = json.loads(raw)
    except ValueError:
        _log.warning("usage_account.unreadable", maker=maker)
        return None
    if not isinstance(found, dict):
        _log.warning("usage_account.unreadable", maker=maker)
        return None
    values = cast(dict[str, Any], found)
    account = MakerAccount(
        client_id=str(values.get("client_id", "")),
        client_secret=str(values.get("client_secret", "")),
        base_url=str(values.get("base_url", "")),
        token_url=str(values.get("token_url", "")),
        scope=str(values.get("scope", "")),
        account_id=str(values.get("account_id", "")),
    )
    return account if account.complete else None


def day_of(value: object) -> date | None:
    if not isinstance(value, str) or len(value) < 10:
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def number_of(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float | str):
        return None
    try:
        return round(float(value), 2)
    except ValueError:
        return None


def minutes_of(value: object) -> int:
    found = number_of(value)
    return max(0, min(1440, int(found))) if found is not None else 0


class PartnerApi:
    """One client's account at one maker: a bearer token kept until a minute before it
    runs out, then JSON or a file from the maker's API."""

    maker = ""

    def __init__(
        self,
        account: MakerAccount | None,
        *,
        transport: httpx.BaseTransport | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._account = account
        self._transport = transport
        self._clock = clock
        self._lock = threading.Lock()
        self._token: tuple[str, float] | None = None

    @property
    def configured(self) -> bool:
        return self._account is not None and self._account.complete

    def _client(self) -> httpx.Client:
        return httpx.Client(timeout=TIMEOUT, transport=self._transport)

    def _need(self) -> MakerAccount:
        if self._account is None or not self._account.complete:
            raise NotConnected(f"{self.maker} is not set up for this organization")
        return self._account

    def _bearer(self) -> str:
        account = self._need()
        with self._lock:
            if self._token is not None and self._token[1] > self._clock():
                return self._token[0]
            form = {"grant_type": "client_credentials"}
            if account.scope:
                form["scope"] = account.scope
            try:
                with self._client() as client:
                    answer = client.post(
                        account.token_url,
                        data=form,
                        auth=(account.client_id, account.client_secret),
                    )
            except httpx.HTTPError as error:
                raise OutsideSystemError(f"{self.maker} could not be reached") from error
            if answer.status_code != 200:
                raise OutsideSystemError(f"{self.maker} refused the sign-in")
            body = answer.json()
            token = str(body.get("access_token", "")) if isinstance(body, dict) else ""
            if not token:
                raise OutsideSystemError(f"{self.maker} gave no token")
            ttl = number_of(cast(dict[str, Any], body).get("expires_in")) or 300
            self._token = (token, self._clock() + max(30.0, ttl - 60))
            return token

    def _headers(self, accept: str = "application/json") -> dict[str, str]:
        headers = {"Authorization": f"Bearer {self._bearer()}", "Accept": accept}
        account = self._need()
        if account.account_id:
            headers["X-Account-Id"] = account.account_id
        return headers

    def _url(self, path: str) -> str:
        return self._need().base_url.rstrip("/") + "/" + path.lstrip("/")

    def _call(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, str] | None = None,
        body: Mapping[str, object] | None = None,
        accept: str = "application/json",
    ) -> httpx.Response:
        try:
            with self._client() as client:
                answer = client.request(
                    method,
                    self._url(path),
                    params=dict(params or {}),
                    json=dict(body) if body is not None else None,
                    headers=self._headers(accept),
                )
        except httpx.HTTPError as error:
            raise OutsideSystemError(f"{self.maker} could not be reached") from error
        if answer.status_code == 401:
            with self._lock:
                self._token = None
        if answer.status_code >= 400:
            _log.info("usage_api.refused", maker=self.maker, status=answer.status_code)
            raise OutsideSystemError(f"{self.maker} answered {answer.status_code}")
        return answer

    def get_json(self, path: str, params: Mapping[str, str] | None = None) -> Any:
        answer = self._call("GET", path, params=params)
        try:
            return answer.json()
        except ValueError as error:
            raise OutsideSystemError(f"{self.maker} gave an answer that is not JSON") from error

    def post_json(self, path: str, body: Mapping[str, object]) -> Any:
        answer = self._call("POST", path, body=body)
        try:
            return answer.json()
        except ValueError as error:
            raise OutsideSystemError(f"{self.maker} gave an answer that is not JSON") from error

    def get_file(self, path: str, params: Mapping[str, str] | None = None) -> httpx.Response:
        answer = self._call("GET", path, params=params, accept="application/pdf")
        if not answer.content:
            raise OutsideSystemError(f"{self.maker} gave an empty report")
        return answer


def items(value: object, *keys: str) -> list[dict[str, Any]]:
    """The list of objects in an answer: the answer itself, or under the first of `keys`
    that holds a list."""
    found: object = value
    if isinstance(value, dict):
        named = cast(dict[str, Any], value)
        found = next((named[k] for k in keys if isinstance(named.get(k), list)), [])
    if not isinstance(found, list):
        return []
    return [cast(dict[str, Any], v) for v in cast(list[object], found) if isinstance(v, dict)]


def text_of(value: Mapping[str, Any], *keys: str) -> str:
    for key in keys:
        found = value.get(key)
        if isinstance(found, str | int) and not isinstance(found, bool) and str(found):
            return str(found)
    return ""
