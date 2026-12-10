"""Expo's push service: one HTTPS `POST` of up to 100 notices to
`https://exp.host/--/api/v2/push/send`, as Expo publishes it.

Needs the owner's Expo account: the access token (secret `platform/expo/push-access-token`)
is sent as `Authorization: Bearer ...` when the account has "enhanced push security" on.
The host switches push on only when that secret is set; without it nothing is sent and
the notice is skipped ("not set up").

The request is a JSON array of `{"to", "title", "body", "data", "sound", "priority"}`; the
answer is `{"data": [ticket, ...]}` in the same order, each ticket `{"status": "ok", "id"}`
or `{"status": "error", "message", "details": {"error": "DeviceNotRegistered" | ...}}`. A
`DeviceNotRegistered` ticket means the app is gone from that phone: its token is
forgotten. Tested only against `httpx.MockTransport`; never called in tests.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any, cast

import httpx

from connect.integrations.ports import (
    NoAnswer,
    NotConnected,
    OutsideSystemError,
    PushMessage,
    PushOutcome,
    PushTicket,
)

NAME = "expo"
PUSH_URL = "https://exp.host/--/api/v2/push/send"
BATCH = 100
"""Expo takes at most 100 notices a request."""
TIMEOUT_SECONDS = 15.0


def request_body(messages: Sequence[PushMessage]) -> list[dict[str, Any]]:
    return [
        {
            "to": m.token,
            "title": m.title,
            "body": m.body,
            "data": dict(m.data),
            "sound": "default",
            "priority": "high",
        }
        for m in messages
    ]


def tickets_of(messages: Sequence[PushMessage], answer: object) -> list[PushTicket]:
    """One ticket per message from Expo's answer; a missing or odd ticket is `failed`."""
    data = cast(dict[str, Any], answer).get("data") if isinstance(answer, dict) else None
    found: list[Any] = cast(list[Any], data) if isinstance(data, list) else []
    tickets: list[PushTicket] = []
    for at, message in enumerate(messages):
        raw: Any = found[at] if at < len(found) else None
        outcome: PushOutcome = "failed"
        reference = ""
        if isinstance(raw, dict):
            ticket = cast(dict[str, Any], raw)
            if ticket.get("status") == "ok":
                outcome, reference = "sent", str(ticket.get("id") or "")
            else:
                details = ticket.get("details")
                error = (
                    cast(dict[str, Any], details).get("error")
                    if isinstance(details, dict)
                    else None
                )
                outcome = "gone" if error == "DeviceNotRegistered" else "failed"
        tickets.append(PushTicket(message.token, outcome, reference))
    return tickets


class ExpoPush:
    def __init__(
        self,
        *,
        access_token: Callable[[], str],
        url: str = PUSH_URL,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        """`access_token` reads the secret when a notice is sent; "" (or raising
        `NotConnected`) means push is not set up."""
        self._token = access_token
        self._url = url
        self._transport = transport

    async def send(self, messages: Sequence[PushMessage]) -> Sequence[PushTicket]:
        if not messages:
            return []
        token = self._token()
        if not token:
            raise NotConnected("push notices are not set up (no Expo access token)")
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "Authorization": f"Bearer {token}",
        }
        tickets: list[PushTicket] = []
        async with httpx.AsyncClient(transport=self._transport, timeout=TIMEOUT_SECONDS) as client:
            for start in range(0, len(messages), BATCH):
                chunk = messages[start : start + BATCH]
                try:
                    response = await client.post(
                        self._url, json=request_body(chunk), headers=headers
                    )
                except httpx.TimeoutException as error:
                    raise NoAnswer("Expo's push service did not answer in time") from error
                except httpx.HTTPError as error:
                    raise OutsideSystemError("Expo's push service could not be reached") from error
                if response.status_code in (401, 403):
                    raise NotConnected("Expo refused the push access token")
                if response.status_code >= 400:
                    raise OutsideSystemError(f"Expo's push service answered {response.status_code}")
                try:
                    answer = response.json()
                except ValueError as error:
                    raise OutsideSystemError("Expo's push service answered with no JSON") from error
                tickets += tickets_of(chunk, answer)
        return tickets
