"""One signed-in connection to Availity, shared by every Availity API we call.

From Availity's public API guide:

- `POST {token_url}` with client credentials and scope `hipaa`, form encoded, gives a token
  that lives five minutes (`expires_in` 300); it is kept until shortly before then, and one
  token serves coverage checks and service reviews alike;
- limits: 5 calls a second and 500 a day on a demo plan, 100 a second and 100,000 a day on
  a standard one; every call counts, the token too. A 429 is tried again after a second, a
  bounded number of times; one that outlasts the tries is the daily limit;
- `X-Api-Mock-Scenario-ID` picks a canned answer on a demo plan. Each API names its own
  scenarios, so the scenario is given per call, not per connection.

Nothing Availity sends back is logged (it may hold patient data); only statuses and codes.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Mapping
from typing import Any, cast

import httpx
import structlog

from connect.integrations.ports import NoAnswer, NotConnected, OutsideSystemError

_log = structlog.get_logger()

DEFAULT_TOKEN_URL = "https://api.availity.com/availity/v1/token"
_TIMEOUT_SECONDS = 30.0
_TOKEN_MARGIN_SECONDS = 30.0
_ATTEMPTS = 3
_RETRY = frozenset({429, 500, 502, 503, 504})


class CallLimitReached(NoAnswer):
    """Availity answered 429 every time: the plan's limit is used. Nothing was done."""


def body_of(answer: httpx.Response) -> Mapping[str, Any]:
    """Availity's JSON answer. Something else (a proxy's error page) is an outside error
    the step retries, never a crash of the pass."""
    try:
        body = answer.json()
    except ValueError:
        raise OutsideSystemError("Availity's answer could not be read.") from None
    return cast(Mapping[str, Any], body) if isinstance(body, Mapping) else {}


def rows_of(value: object) -> list[Mapping[str, Any]]:
    if not isinstance(value, list):
        return []
    return [
        cast(Mapping[str, Any], row) for row in cast(list[Any], value) if isinstance(row, Mapping)
    ]


def errors_of(answer: httpx.Response, *keys: str) -> list[Mapping[str, Any]]:
    """The error rows of an answer, under `errors` or any other key given."""
    try:
        body = answer.json()
    except ValueError:
        return []
    if not isinstance(body, Mapping):
        return []
    found: list[Mapping[str, Any]] = []
    for key in ("errors", *keys):
        found.extend(rows_of(cast(Mapping[str, Any], body).get(key)))
    return found


def codes_of(answer: httpx.Response, *keys: str) -> str:
    """Availity's error codes, for the log and the message. Never its words: they may
    repeat what was sent."""
    found = [
        str(error.get("code"))
        for error in errors_of(answer, *keys)
        if error.get("code") is not None
    ]
    return ",".join(found[:5])


class AvailityConnection:
    """Signs in to Availity and makes calls with the token, tried again where that is safe.

    Only calls that change nothing are retried after a server error. A POST that creates
    something is sent once per `call`: a 5xx after it may mean it was created, which the
    caller has to treat as "not known"."""

    def __init__(
        self,
        *,
        token_url: str,
        client_id: str,
        client_secret: str,
        client: httpx.Client | None = None,
        wait: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._token_url = token_url.strip()
        self._client_id = client_id.strip()
        self._secret = client_secret.strip()
        self._client = client
        self.wait = wait
        self._clock = clock
        self._lock = threading.Lock()
        self._token = ""
        self._token_until = 0.0

    @property
    def configured(self) -> bool:
        return bool(self._token_url and self._client_id and self._secret)

    def _once(self, method: str, url: str, **options: Any) -> httpx.Response:
        try:
            if self._client is not None:
                return self._client.request(method, url, timeout=_TIMEOUT_SECONDS, **options)
            with httpx.Client() as client:
                return client.request(method, url, timeout=_TIMEOUT_SECONDS, **options)
        except httpx.TimeoutException as exc:
            raise NoAnswer("Availity did not answer in time.") from exc
        except httpx.HTTPError as exc:
            raise OutsideSystemError("Availity could not be reached.") from exc

    def request(
        self, method: str, url: str, *, retry_server_errors: bool = True, **options: Any
    ) -> httpx.Response:
        """One call, tried again on a 429 (and, when allowed, a server error) a bounded
        number of times. A 429 that outlasts the tries is the daily limit: the step waits
        for a later pass."""
        retry = _RETRY if retry_server_errors else frozenset({429})
        answer: httpx.Response | None = None
        for attempt in range(_ATTEMPTS):
            answer = self._once(method, url, **options)
            if answer.status_code not in retry:
                return answer
            _log.info("availity.retry", status=answer.status_code, attempt=attempt + 1)
            if attempt + 1 < _ATTEMPTS:
                self.wait(1.0 if answer.status_code == 429 else 2.0 * (attempt + 1))
        assert answer is not None
        if answer.status_code == 429:
            raise CallLimitReached("Availity's call limit is reached. It is tried again later.")
        raise OutsideSystemError(f"Availity is not working now ({answer.status_code}).")

    def access(self, *, fresh: bool) -> str:
        with self._lock:
            if self._token and not fresh and self._clock() < self._token_until:
                return self._token
            answer = self.request(
                "POST",
                self._token_url,
                data={
                    "grant_type": "client_credentials",
                    "client_id": self._client_id,
                    "client_secret": self._secret,
                    "scope": "hipaa",
                },
            )
            if answer.status_code in (400, 401, 403):
                _log.warning("availity.token_refused", status=answer.status_code)
                raise NotConnected("Availity refused our credentials")
            if answer.status_code != 200:
                raise OutsideSystemError(f"Availity sign-in failed ({answer.status_code}).")
            body = body_of(answer)
            token = str(body.get("access_token") or "")
            if not token:
                raise OutsideSystemError("Availity sign-in returned no token.")
            try:
                lives = float(body.get("expires_in") or 300)
            except TypeError, ValueError:
                lives = 300.0
            self._token = token
            self._token_until = self._clock() + max(0.0, lives - _TOKEN_MARGIN_SECONDS)
            return token

    def call(
        self,
        method: str,
        url: str,
        *,
        mock_scenario: str = "",
        retry_server_errors: bool = True,
        **options: Any,
    ) -> httpx.Response:
        """A call with the token. A 401 (the token ran out early) is tried once with a new
        token: Availity refused it before doing anything, so even a POST is safe to send
        again."""
        extra = cast(Mapping[str, str], options.pop("headers", None) or {})

        def attempt(*, fresh: bool) -> httpx.Response:
            headers = {**extra, "Authorization": f"Bearer {self.access(fresh=fresh)}"}
            if mock_scenario.strip():
                headers["X-Api-Mock-Scenario-ID"] = mock_scenario.strip()
            return self.request(
                method, url, headers=headers, retry_server_errors=retry_server_errors, **options
            )

        answer = attempt(fresh=False)
        return attempt(fresh=True) if answer.status_code == 401 else answer
