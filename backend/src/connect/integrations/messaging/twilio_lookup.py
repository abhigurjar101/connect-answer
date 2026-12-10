"""Twilio Lookup v2 (`GET https://lookups.twilio.com/v2/PhoneNumbers/{number}`), the
`PhoneLookup` port. The line type comes from the paid `line_type_intelligence` package, asked
for with `Fields=line_type_intelligence`. Signed in like the Messages API: an API key and
its secret, or the account SID and auth token. Configured by settings and secrets; never
called in tests. Needs the owner's Twilio account with Lookup line type intelligence."""

from __future__ import annotations

from typing import Any, cast

import httpx

from connect.integrations.messaging.twilio import e164
from connect.integrations.ports import OutsideSystemError, PhoneLine, PhoneLineType

LOOKUP_API = "https://lookups.twilio.com/v2/PhoneNumbers"
_TIMEOUT_SECONDS = 10.0
# Twilio's line types, in the port's words. Anything else is "unknown".
_TYPES: dict[str, PhoneLineType] = {
    "mobile": "mobile",
    "landline": "landline",
    "fixedVoip": "voip",
    "nonFixedVoip": "voip",
}


class TwilioLookup:
    def __init__(
        self,
        *,
        account_sid: str,
        auth_token: str = "",
        api_key_sid: str = "",
        api_key_secret: str = "",
        client: httpx.Client | None = None,
    ) -> None:
        self._sid = account_sid.strip()
        self._token = auth_token.strip()
        self._key_sid = api_key_sid.strip()
        self._key_secret = api_key_secret.strip()
        self._client = client

    @property
    def configured(self) -> bool:
        return bool(self._sid and self._auth is not None)

    @property
    def _auth(self) -> tuple[str, str] | None:
        if self._key_sid and self._key_secret:
            return (self._key_sid, self._key_secret)
        if self._token:
            return (self._sid, self._token)
        return None

    def lookup(self, number: str) -> PhoneLine:
        auth = self._auth
        if not self._sid or auth is None:
            raise OutsideSystemError("Twilio Lookup is not set up.")
        wanted = e164(number)
        url = f"{LOOKUP_API}/{wanted}"
        params = {"Fields": "line_type_intelligence"}
        try:
            if self._client is not None:
                answer = self._client.get(url, params=params, auth=auth, timeout=_TIMEOUT_SECONDS)
            else:
                with httpx.Client(timeout=_TIMEOUT_SECONDS) as client:
                    answer = client.get(url, params=params, auth=auth)
        except httpx.HTTPError as error:
            raise OutsideSystemError("Twilio Lookup did not answer.") from error
        if answer.status_code == 404:
            return PhoneLine(number=wanted, valid=False)
        if answer.status_code != 200:
            raise OutsideSystemError(f"Twilio Lookup refused the request ({answer.status_code}).")
        try:
            body = answer.json()
        except ValueError as error:
            raise OutsideSystemError("Twilio Lookup sent an answer that cannot be read.") from error
        if not isinstance(body, dict):
            raise OutsideSystemError("Twilio Lookup sent an answer that cannot be read.")
        data = cast(dict[str, Any], body)
        line = data.get("line_type_intelligence")
        line_info = cast(dict[str, Any], line) if isinstance(line, dict) else {}
        return PhoneLine(
            number=str(data.get("phone_number") or wanted),
            valid=bool(data.get("valid")),
            line_type=_TYPES.get(str(line_info.get("type") or ""), "unknown"),
            carrier=str(line_info.get("carrier_name") or "")[:120],
        )
