"""Omnitracs (Roadnet routing) as the route feed: a client's planned routes for a day, each
with its driver and its stops in order, brought in when a person asks.

Needs the client's own Omnitracs account. It is one secret per client,
`tenants/{tenant_id}/scheduling/omnitracs`, JSON `{"base_url": "...", "client_id": "...",
"client_secret": "...", "region": "..."}`, never kept in tenant tables, never logged. Without
it the feed is "not set up".

UNPROVEN: the shapes below are written from Omnitracs' published routing API as we know it
(OAuth client credentials, then routes of a day) and tested only against
`httpx.MockTransport`; check them against the client's account before the first real use.

- `POST {base_url}/oauth2/token` (form `grant_type=client_credentials`, `client_id`,
  `client_secret`) answers `{"access_token": "..."}`.
- `GET {base_url}/routing/v1/routes?routeDate=YYYY-MM-DD&regionId=...` with the bearer token
  answers `{"routes": [{"routeId", "driverId", "stops": [{"sequence", "orderNumber"}]}]}`.
  The reader also takes `id` for the route, `driver.id` for the driver and
  `referenceNumber` or `orderId` for the order, and skips a stop with no order number.

Only the client's own order number comes through; no health details are asked for.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Any, cast
from uuid import UUID

import httpx
import structlog

from connect.integrations.ports import (
    FeedRoute,
    FeedStop,
    NoAnswer,
    NotConnected,
    OutsideSystemError,
)
from connect.platform.secrets.store import SecretNotFound, SecretStore

NAME = "omnitracs"
TIMEOUT_SECONDS = 30.0
_log = structlog.get_logger()


@dataclass(frozen=True, slots=True)
class OmnitracsAccount:
    base_url: str
    client_id: str
    client_secret: str = field(repr=False)
    region: str = ""

    @property
    def complete(self) -> bool:
        return bool(self.base_url.startswith("https://") and self.client_id and self.client_secret)


def omnitracs_secret_name(tenant_id: UUID) -> str:
    return f"tenants/{tenant_id}/scheduling/omnitracs"


def account_of(store: SecretStore, tenant_id: UUID) -> OmnitracsAccount | None:
    """The client's account, or None when it is not set up (or not whole)."""
    try:
        raw = store.get(omnitracs_secret_name(tenant_id))
    except SecretNotFound:
        return None
    try:
        values: Any = json.loads(raw)
    except ValueError:
        _log.info("omnitracs.account_unreadable", tenant_id=str(tenant_id))
        return None
    if not isinstance(values, dict):
        return None
    found = cast(dict[str, Any], values)
    account = OmnitracsAccount(
        base_url=str(found.get("base_url") or "").rstrip("/"),
        client_id=str(found.get("client_id") or ""),
        client_secret=str(found.get("client_secret") or ""),
        region=str(found.get("region") or ""),
    )
    return account if account.complete else None


def _text(value: Any) -> str:
    return str(value).strip() if isinstance(value, str | int) else ""


def routes_of(answer: object, day: date) -> list[FeedRoute]:
    if not isinstance(answer, dict):
        raise OutsideSystemError("Omnitracs answered in a shape we do not know")
    raw: Any = cast(dict[str, Any], answer).get("routes")
    if not isinstance(raw, list):
        raise OutsideSystemError("Omnitracs answered with no routes list")
    out: list[FeedRoute] = []
    for item in cast(list[Any], raw):
        if not isinstance(item, dict):
            continue
        route = cast(dict[str, Any], item)
        driver: Any = route.get("driverId")
        if driver is None and isinstance(route.get("driver"), dict):
            driver = cast(dict[str, Any], route["driver"]).get("id")
        stops: list[FeedStop] = []
        raw_stops: Any = route.get("stops")
        for at, stop_item in enumerate(
            cast(list[Any], raw_stops) if isinstance(raw_stops, list) else []
        ):
            if not isinstance(stop_item, dict):
                continue
            stop = cast(dict[str, Any], stop_item)
            number = _text(
                stop.get("orderNumber") or stop.get("referenceNumber") or stop.get("orderId")
            )
            if not number:
                continue
            sequence: Any = stop.get("sequence")
            stops.append(
                FeedStop(
                    sequence=sequence if isinstance(sequence, int) else at + 1,
                    order_reference=number[:60],
                )
            )
        route_ref = _text(route.get("routeId") or route.get("id"))
        if not route_ref:
            continue
        out.append(
            FeedRoute(
                route_ref=route_ref[:60],
                driver_ref=_text(driver)[:60],
                day=day,
                stops=tuple(stops),
            )
        )
    return out


class OmnitracsFeed:
    def __init__(
        self, account: OmnitracsAccount, *, transport: httpx.BaseTransport | None = None
    ) -> None:
        self._account = account
        self._transport = transport

    def _send(self, client: httpx.Client, method: str, url: str, **kwargs: Any) -> object:
        try:
            response = client.request(method, url, **kwargs)
        except httpx.TimeoutException as error:
            raise NoAnswer("Omnitracs did not answer in time") from error
        except httpx.HTTPError as error:
            raise OutsideSystemError("Omnitracs could not be reached") from error
        if response.status_code in (401, 403):
            raise NotConnected("Omnitracs refused the account")
        if response.status_code >= 400:
            raise OutsideSystemError(f"Omnitracs answered {response.status_code}")
        try:
            return response.json()
        except ValueError as error:
            raise OutsideSystemError("Omnitracs answered with no JSON") from error

    def routes(self, *, day: date) -> Sequence[FeedRoute]:
        account = self._account
        with httpx.Client(transport=self._transport, timeout=TIMEOUT_SECONDS) as client:
            token_answer = self._send(
                client,
                "POST",
                f"{account.base_url}/oauth2/token",
                data={
                    "grant_type": "client_credentials",
                    "client_id": account.client_id,
                    "client_secret": account.client_secret,
                },
            )
            token = (
                cast(dict[str, Any], token_answer).get("access_token")
                if isinstance(token_answer, dict)
                else None
            )
            if not isinstance(token, str) or not token:
                raise NotConnected("Omnitracs gave no access token")
            params = {"routeDate": day.isoformat()}
            if account.region:
                params["regionId"] = account.region
            answer = self._send(
                client,
                "GET",
                f"{account.base_url}/routing/v1/routes",
                params=params,
                headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
            )
        return routes_of(answer, day)
