"""What the carrier adapters share: an OAuth client-credentials token kept until shortly
before it runs out, and calls with a bearer token that are tried again on 429 and 5xx and
once more with a fresh token on 401.

Nothing here logs an address or a name: only the vendor, the call, the status and counts.
Errors carry the vendor's own short message (a code and its words, cut to 200 characters)
so a person can see why a carrier refused, never the request body.
"""

from __future__ import annotations

import base64
import threading
import time
from collections.abc import Mapping, Sequence
from typing import Any, Literal, cast

import httpx
import structlog

from connect.integrations.ports import NoAnswer, NotConnected, OutsideSystemError

_log = structlog.get_logger()

TokenStyle = Literal["basic_form", "form", "json"]
"""How the token is asked for: UPS sends the client id and secret as Basic auth with a
form body; FedEx puts them in the form; USPS sends JSON."""
_TIMEOUT_SECONDS = 30.0
_TOKEN_MARGIN_SECONDS = 120.0
_ATTEMPTS = 3
_RETRY = frozenset({429, 500, 502, 503, 504})


def body_of(answer: httpx.Response) -> Mapping[str, Any]:
    try:
        found = answer.json()
    except ValueError:
        return {}
    return cast(Mapping[str, Any], found) if isinstance(found, Mapping) else {}


def as_list(value: object) -> list[Any]:
    """A vendor that sends one item as an object and several as a list."""
    if value is None:
        return []
    if isinstance(value, list):
        return cast(list[Any], value)
    return [value]


def dig(found: object, *path: str | int) -> Any:
    """`found[a][b][0]...`, or None when any step is missing."""
    here: Any = found
    for step in path:
        if isinstance(step, int):
            items = as_list(here)
            if len(items) <= step:
                return None
            here = items[step]
        elif isinstance(here, Mapping):
            here = cast(Mapping[str, Any], here).get(step)
        else:
            return None
    return here


def vendor_message(answer: httpx.Response) -> str:
    """The vendor's own words for an error, short, from the usual shapes."""
    body = body_of(answer)
    candidates: Sequence[Any] = (
        dig(body, "response", "errors", 0, "message"),
        dig(body, "errors", 0, "message"),
        dig(body, "error", "message"),
        dig(body, "error_description"),
        dig(body, "message"),
        dig(body, "error"),
    )
    for found in candidates:
        if isinstance(found, str) and found.strip():
            return found.strip()[:200]
    return ""


class OAuthClient:
    def __init__(
        self,
        *,
        vendor: str,
        base_url: str,
        token_path: str,
        client_id: str,
        client_secret: str,
        style: TokenStyle,
        transport: httpx.BaseTransport | None = None,
        sleep: Any = time.sleep,
    ) -> None:
        self.vendor = vendor
        self._base = base_url.rstrip("/")
        self._token_path = token_path
        self._client_id = client_id
        self._secret = client_secret
        self._style: TokenStyle = style
        self._http = httpx.Client(timeout=_TIMEOUT_SECONDS, transport=transport)
        self._lock = threading.Lock()
        self._token = ""
        self._expires = 0.0
        self._sleep = sleep

    @property
    def configured(self) -> bool:
        return bool(self._base and self._client_id and self._secret)

    def _fetch_token(self) -> tuple[str, float]:
        url = f"{self._base}{self._token_path}"
        try:
            if self._style == "json":
                answer = self._http.post(
                    url,
                    json={
                        "grant_type": "client_credentials",
                        "client_id": self._client_id,
                        "client_secret": self._secret,
                    },
                )
            elif self._style == "basic_form":
                pair = base64.b64encode(f"{self._client_id}:{self._secret}".encode()).decode()
                answer = self._http.post(
                    url,
                    data={"grant_type": "client_credentials"},
                    headers={"Authorization": f"Basic {pair}"},
                )
            else:
                answer = self._http.post(
                    url,
                    data={
                        "grant_type": "client_credentials",
                        "client_id": self._client_id,
                        "client_secret": self._secret,
                    },
                )
        except httpx.TimeoutException as error:
            raise NoAnswer(f"{self.vendor} did not answer the sign-in in time") from error
        except httpx.HTTPError as error:
            raise OutsideSystemError(f"{self.vendor} could not be reached") from error
        if answer.status_code != 200:
            _log.warning("carrier_token_refused", vendor=self.vendor, status=answer.status_code)
            raise NotConnected(f"{self.vendor} refused the account's sign-in")
        body = body_of(answer)
        token = str(body.get("access_token") or "")
        if not token:
            raise OutsideSystemError(f"{self.vendor} gave no token")
        try:
            lives = float(body.get("expires_in") or 3600)
        except TypeError, ValueError:
            lives = 3600.0
        return token, time.monotonic() + max(lives - _TOKEN_MARGIN_SECONDS, 30.0)

    def token(self, *, fresh: bool = False) -> str:
        if not self.configured:
            raise NotConnected(f"{self.vendor} is not set up")
        with self._lock:
            if fresh or not self._token or time.monotonic() >= self._expires:
                self._token, self._expires = self._fetch_token()
            return self._token

    def request(
        self,
        method: str,
        path: str,
        *,
        what: str,
        json: object = None,
        params: Mapping[str, str] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> httpx.Response:
        """The answer, whatever its status below 500 (the caller reads it); a 429 or 5xx is
        tried again, a 401 once with a fresh token. Timeouts are `NoAnswer`."""
        url = f"{self._base}{path}"
        fresh = False
        answer: httpx.Response | None = None
        for attempt in range(_ATTEMPTS):
            sent = {
                "Authorization": f"Bearer {self.token(fresh=fresh)}",
                "Accept": "application/json",
                **(headers or {}),
            }
            try:
                answer = self._http.request(method, url, json=json, params=params, headers=sent)
            except httpx.TimeoutException as error:
                raise NoAnswer(f"{self.vendor} did not answer {what} in time") from error
            except httpx.HTTPError as error:
                raise OutsideSystemError(f"{self.vendor} could not be reached") from error
            if answer.status_code == 401 and not fresh:
                fresh = True
                continue
            if answer.status_code in _RETRY and attempt + 1 < _ATTEMPTS:
                self._sleep(0.5 * (attempt + 1))
                continue
            break
        assert answer is not None
        _log.info("carrier_call", vendor=self.vendor, call=what, status=answer.status_code)
        if answer.status_code >= 500 or answer.status_code == 429:
            raise OutsideSystemError(f"{self.vendor} could not {what} just now")
        if answer.status_code == 401:
            raise NotConnected(f"{self.vendor} refused the account's sign-in")
        return answer

    def refused(self, answer: httpx.Response, what: str) -> OutsideSystemError:
        said = vendor_message(answer)
        return OutsideSystemError(f"{self.vendor} would not {what}" + (f": {said}" if said else ""))


def grams_to_pounds(grams: int) -> float:
    return max(round(grams / 453.592, 1), 0.1)


def mm_to_inches(mm: int) -> int:
    return max(round(mm / 25.4), 1) if mm else 0


def cents(value: object) -> int:
    try:
        return round(float(str(value)) * 100)
    except TypeError, ValueError:
        return 0


def image_to_pdf(data: bytes) -> bytes:
    """A label that came back as an image (UPS gives GIF), as a one-page PDF, so every
    label is kept the same way."""
    from io import BytesIO

    from PIL import Image

    with Image.open(BytesIO(data)) as image:
        out = BytesIO()
        image.convert("RGB").save(out, "PDF", resolution=203.0)
        return out.getvalue()
