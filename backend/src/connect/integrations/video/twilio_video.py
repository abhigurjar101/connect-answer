"""Twilio Video, the `VideoRooms` port, written against Twilio's published REST API and
access-token format:

- `POST https://video.twilio.com/v1/Rooms` with `UniqueName`, `Type=group`,
  `MaxParticipants`; a 400 with code 53113 means the room exists, and
  `GET /v1/Rooms/{UniqueName}` reads it.
- `POST /v1/Rooms/{Sid}` with `Status=completed` ends it.
- A join pass is an access token: a JWT signed HS256 with an API key secret, header
  `cty: twilio-fpa;v=1`, `iss` the API key SID, `sub` the account SID, and the grant
  `{"identity": ..., "video": {"room": ...}}`.

Configured by settings (account SID, API key SID) and a secret (the API key secret); never
called in tests. Needs the owner's Twilio account with Video."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from collections.abc import Callable
from typing import Any, cast

import httpx

from connect.integrations.ports import OutsideSystemError, VideoRoom

VIDEO_API = "https://video.twilio.com/v1/Rooms"
ROOM_EXISTS = 53113
_TIMEOUT_SECONDS = 10.0


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def access_token(
    *,
    account_sid: str,
    key_sid: str,
    key_secret: str,
    identity: str,
    room: str,
    minutes: int,
    now: float | None = None,
) -> str:
    issued = int(now if now is not None else time.time())
    header = {"typ": "JWT", "alg": "HS256", "cty": "twilio-fpa;v=1"}
    claims = {
        "jti": f"{key_sid}-{issued}",
        "iss": key_sid,
        "sub": account_sid,
        "iat": issued,
        "nbf": issued,
        "exp": issued + max(1, minutes) * 60,
        "grants": {"identity": identity, "video": {"room": room}},
    }
    signing = ".".join(
        _b64(json.dumps(part, separators=(",", ":")).encode()) for part in (header, claims)
    )
    signature = hmac.new(key_secret.encode(), signing.encode(), hashlib.sha256).digest()
    return f"{signing}.{_b64(signature)}"


class TwilioVideoRooms:
    def __init__(
        self,
        *,
        account_sid: str,
        api_key_sid: str,
        api_key_secret: Callable[[], str],
        client: httpx.Client | None = None,
    ) -> None:
        self._sid = account_sid.strip()
        self._key_sid = api_key_sid.strip()
        self._secret = api_key_secret
        self._client = client

    def _auth(self) -> tuple[str, str]:
        secret = self._secret()
        if not (self._sid and self._key_sid and secret):
            raise OutsideSystemError("Twilio Video is not set up.")
        return (self._key_sid, secret)

    def _call(self, method: str, url: str, data: dict[str, str] | None = None) -> httpx.Response:
        auth = self._auth()
        try:
            if self._client is not None:
                return self._client.request(
                    method, url, data=data, auth=auth, timeout=_TIMEOUT_SECONDS
                )
            with httpx.Client(timeout=_TIMEOUT_SECONDS) as client:
                return client.request(method, url, data=data, auth=auth)
        except httpx.HTTPError as error:
            raise OutsideSystemError("Twilio Video did not answer.") from error

    @staticmethod
    def _body(answer: httpx.Response) -> dict[str, Any]:
        try:
            body = answer.json()
        except ValueError:
            return {}
        return cast(dict[str, Any], body) if isinstance(body, dict) else {}

    def open_room(self, *, name: str, max_people: int) -> VideoRoom:
        answer = self._call(
            "POST",
            VIDEO_API,
            {"UniqueName": name, "Type": "group", "MaxParticipants": str(max_people)},
        )
        body = self._body(answer)
        if answer.status_code == 400 and body.get("code") == ROOM_EXISTS:
            answer = self._call("GET", f"{VIDEO_API}/{name}")
            body = self._body(answer)
        if answer.status_code not in (200, 201) or not body.get("sid"):
            raise OutsideSystemError(f"Twilio Video refused the room ({answer.status_code}).")
        return VideoRoom(id=str(body["sid"]), name=str(body.get("unique_name") or name))

    def join_pass(self, *, room: str, identity: str, minutes: int) -> str:
        key_sid, secret = self._auth()
        return access_token(
            account_sid=self._sid,
            key_sid=key_sid,
            key_secret=secret,
            identity=identity,
            room=room,
            minutes=minutes,
        )

    def close_room(self, room_id: str) -> None:
        answer = self._call("POST", f"{VIDEO_API}/{room_id}", {"Status": "completed"})
        if answer.status_code not in (200, 202, 404):
            raise OutsideSystemError(f"Twilio Video did not end the room ({answer.status_code}).")
