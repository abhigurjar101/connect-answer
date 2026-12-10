"""A fax mailbox read by our own Entra app (client credentials), not by a person's sign-in.

The app signs in to the Microsoft 365 tenant that owns the mailbox with
`graph_tenant_id`, `graph_client_id` and `graph_client_secret`, and needs the application
permission `Mail.Read` there. An Exchange application access policy should limit it to the
fax mailbox, so a leaked secret cannot read other mail.

The mailbox may be shared with another application, so it is only ever read:

- only GET requests, and none that change a message (Graph never marks a message read
  on GET);
- only messages received within the last `lookback_days`, newest first, and paging never
  goes back past that window;
- message ids are Graph's immutable ids (`Prefer: IdType="ImmutableId"`), so a message
  keeps its id when the other application moves it, and a re-read never makes a second fax.

Errors and logs name the failure, the HTTP status and Graph's error code. They never
include a secret, a token, an address, a subject or a file.
"""

from __future__ import annotations

import base64
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from urllib.parse import quote

import httpx
import structlog

from connect.integrations.calls import outside_call
from connect.integrations.ports import FaxAttachment, FaxMail, MailboxAuthError, ReadDenied
from connect.platform.common.errors import ServiceUnavailableError
from connect.platform.common.time import utcnow

_log = structlog.get_logger()

TOKEN_URL = "https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token"
GRAPH = "https://graph.microsoft.com/v1.0"
_SCOPE = "https://graph.microsoft.com/.default"
_TIMEOUT_SECONDS = 30.0
_EXPIRY_MARGIN = timedelta(minutes=5)
_ATTEMPTS = 3
_RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})
_MAX_WAIT_SECONDS = 10.0
_PAGE = 50
_IMMUTABLE = {"Prefer": 'IdType="ImmutableId"'}


def _dig(value: object, *path: str) -> object:
    for key in path:
        if not isinstance(value, dict):
            return None
        value = cast(dict[str, Any], value).get(key)
    return value


def _text(value: object) -> str:
    return value if isinstance(value, str) else ""


def _json(response: httpx.Response) -> object:
    try:
        return response.json()
    except ValueError:
        return None


def _when(value: str) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _wait(response: httpx.Response, default: float) -> float:
    """Seconds to wait before trying again: Microsoft's `Retry-After`, capped."""
    try:
        wait = float(response.headers.get("Retry-After", default))
    except ValueError:
        wait = default
    return max(0.0, min(_MAX_WAIT_SECONDS, wait))


class GraphAppClient:
    """The platform's Entra app talking to Microsoft Graph (client credentials): one token
    kept until near its end, bounded retries on throttling, and errors that name no secret,
    address or subject. The fax mailbox and the staff mailboxes are both built on it."""

    _LABEL = "mailbox"

    def __init__(
        self,
        *,
        tenant_id: str,
        client_id: str,
        client_secret: str,
        client: httpx.Client | None = None,
        clock: Callable[[], datetime] = utcnow,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._tenant_id = tenant_id.strip()
        self._client_id = client_id.strip()
        self._secret = client_secret.strip()
        self._client = client
        self._clock = clock
        self._sleep = sleep
        self._lock = threading.Lock()
        self._token = ""
        self._token_until: datetime | None = None

    @property
    def app_configured(self) -> bool:
        return bool(self._tenant_id and self._client_id and self._secret)

    def _ready(self) -> bool:
        return self.app_configured

    def check(self) -> None:
        """Get a token. Raises the same errors a read would."""
        self._access_token()

    def _send(self, method: str, url: str, **options: Any) -> httpx.Response:
        if url.startswith("https://login."):
            operation = "token"
        else:
            operation = "mail.read" if method == "GET" else "mail.send"
        try:
            with outside_call("microsoft_graph", operation) as note:
                if self._client is not None:
                    response = self._client.request(
                        method, url, timeout=_TIMEOUT_SECONDS, **options
                    )
                else:
                    with httpx.Client() as client:
                        response = client.request(method, url, timeout=_TIMEOUT_SECONDS, **options)
                note.status_code = response.status_code
                return response
        except httpx.HTTPError as exc:
            _log.warning("graph_mailbox.unreachable", error=type(exc).__name__)
            raise ServiceUnavailableError("We could not reach Microsoft. Try again later.") from exc

    def _with_retries(self, method: str, url: str, **options: Any) -> httpx.Response:
        response: httpx.Response | None = None
        for attempt in range(_ATTEMPTS):
            try:
                response = self._send(method, url, **options)
            except ServiceUnavailableError:
                if attempt + 1 == _ATTEMPTS:
                    raise
                self._sleep(min(_MAX_WAIT_SECONDS, 2.0**attempt))
                continue
            if response.status_code not in _RETRY_STATUSES or attempt + 1 == _ATTEMPTS:
                return response
            self._sleep(_wait(response, 2.0**attempt))
        assert response is not None
        return response

    def _access_token(self, *, fresh: bool = False) -> str:
        if not self._ready():
            raise ServiceUnavailableError(f"The {self._LABEL}'s Microsoft app is not set up.")
        now = self._clock()
        with self._lock:
            if (
                not fresh
                and self._token
                and self._token_until is not None
                and now < self._token_until - _EXPIRY_MARGIN
            ):
                return self._token
            response = self._with_retries(
                "POST",
                TOKEN_URL.format(tenant=quote(self._tenant_id, safe="")),
                data={
                    "grant_type": "client_credentials",
                    "client_id": self._client_id,
                    "client_secret": self._secret,
                    "scope": _SCOPE,
                },
            )
            payload = _json(response)
            token = _text(_dig(payload, "access_token"))
            if response.status_code >= 300 or not token:
                reason = _text(_dig(payload, "error"))
                codes = _dig(payload, "error_codes")
                listed = (
                    " ".join(str(item) for item in cast(list[object], codes))
                    if isinstance(codes, list)
                    else ""
                )
                _log.warning(
                    "graph_mailbox.token_failed",
                    status=response.status_code,
                    reason=reason,
                    codes=listed,
                )
                if 400 <= response.status_code < 500:
                    raise MailboxAuthError(
                        f"Microsoft did not accept the {self._LABEL} app's credentials."
                    )
                raise ServiceUnavailableError("Microsoft could not be reached. Try again later.")
            expires = _dig(payload, "expires_in")
            seconds = (
                int(expires) if isinstance(expires, int | str) and str(expires).isdigit() else 3600
            )
            self._token = token
            self._token_until = now + timedelta(seconds=seconds)
            return token

    def _call(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, str] | None = None,
        json: object = None,
        headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        """One Graph call with the app's token; one fresh token after a 401. Returns the
        answer as it came; `_checked` turns a refusal into the error to show."""

        def attempt(fresh: bool) -> httpx.Response:
            sent = {
                "Authorization": f"Bearer {self._access_token(fresh=fresh)}",
                **_IMMUTABLE,
                **(headers or {}),
            }
            options: dict[str, Any] = {"params": params, "headers": sent}
            if json is not None:
                options["json"] = json
            return self._with_retries(method, url, **options)

        response = attempt(False)
        if response.status_code == 401:
            # The token may have been revoked early: one fresh one, then give up.
            response = attempt(True)
        return response


class GraphAppFaxMailbox(GraphAppClient):
    """`FaxInbox` over one named mailbox, read with the platform's Entra app."""

    _LABEL = "fax mailbox"

    def __init__(
        self,
        *,
        tenant_id: str,
        client_id: str,
        client_secret: str,
        mailbox: str,
        folder: str = "",
        lookback_days: int = 2,
        client: httpx.Client | None = None,
        clock: Callable[[], datetime] = utcnow,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        super().__init__(
            tenant_id=tenant_id,
            client_id=client_id,
            client_secret=client_secret,
            client=client,
            clock=clock,
            sleep=sleep,
        )
        self._mailbox = mailbox.strip()
        self._folder = folder.strip()
        self._lookback = timedelta(days=max(1, lookback_days))

    @property
    def configured(self) -> bool:
        return self.app_configured and "@" in self._mailbox

    def _ready(self) -> bool:
        return self.configured

    # ---- FaxInbox -------------------------------------------------------------------

    def fetch(self, *, after: datetime, limit: int) -> list[FaxMail]:
        """Messages with files received at or after `after`, but never before the window,
        newest first, up to `limit`. Their files are loaded by `files`."""
        return self.messages(after=after, limit=limit, with_files=True)

    def files(self, mail: FaxMail) -> list[FaxAttachment]:
        """The files attached to one message. Images inside the text are left out."""
        response = self._get(
            f"{self._root()}/messages/{quote(mail.ref or mail.message_id, safe='')}/attachments"
        )
        listed = _dig(_json(response), "value")
        found: list[FaxAttachment] = []
        for entry in cast(list[object], listed) if isinstance(listed, list) else []:
            if _text(_dig(entry, "@odata.type")) != "#microsoft.graph.fileAttachment":
                continue
            if _dig(entry, "isInline") is True:
                continue
            try:
                data = base64.b64decode(_text(_dig(entry, "contentBytes")), validate=True)
            except ValueError:
                continue
            found.append(
                FaxAttachment(
                    id=_text(_dig(entry, "id")),
                    name=_text(_dig(entry, "name"))[:300],
                    content_type=_text(_dig(entry, "contentType")),
                    data=data,
                )
            )
        return found

    # ---- reading --------------------------------------------------------------------

    def window_start(self) -> datetime:
        return self._clock() - self._lookback

    def messages(self, *, after: datetime, limit: int, with_files: bool) -> list[FaxMail]:
        """Messages received since `after` (never before the window), newest first. With
        `with_files` only those that carry files. Used by `fetch`, and to count."""
        since = max(after, self.window_start()).astimezone(UTC)
        stamp = since.strftime("%Y-%m-%dT%H:%M:%SZ")
        where = f"receivedDateTime ge {stamp}"
        if with_files:
            where += " and hasAttachments eq true"
        url: str | None = f"{self._root()}/mailFolders/{quote(self._folder_id(), safe='')}/messages"
        params: dict[str, str] | None = {
            "$select": "id,receivedDateTime,hasAttachments,subject,from,bodyPreview",
            "$filter": where,
            "$orderby": "receivedDateTime desc",
            "$top": str(max(1, min(limit, _PAGE))),
        }
        found: list[FaxMail] = []
        while url and len(found) < limit:
            page = _json(self._get(url, params=params))
            items = _dig(page, "value")
            past_window = False
            for item in cast(list[object], items) if isinstance(items, list) else []:
                graph_id = _text(_dig(item, "id"))
                received = _when(_text(_dig(item, "receivedDateTime")))
                if not graph_id or received is None:
                    continue
                if received < since:
                    # Newest first: everything after this is older than the window.
                    past_window = True
                    break
                if len(found) >= limit:
                    break
                found.append(
                    FaxMail(
                        message_id=graph_id,
                        from_address=_text(_dig(item, "from", "emailAddress", "address")).lower(),
                        subject=_text(_dig(item, "subject"))[:200],
                        received_at=received,
                        attachments=(),
                        ref=graph_id,
                        body=_text(_dig(item, "bodyPreview"))[:2000],
                    )
                )
            following = _text(_dig(page, "@odata.nextLink"))
            url = following if following.startswith(GRAPH) and not past_window else None
            # The next page's link carries the query already.
            params = None
        return found

    def folder_names(self) -> list[str]:
        """The mailbox's top folders and the folders inside Inbox, by name. Reading them
        proves the app may read this mailbox."""
        names: list[str] = []
        for parent in (
            f"{self._root()}/mailFolders",
            f"{self._root()}/mailFolders/Inbox/childFolders",
        ):
            response = self._get(parent, params={"$select": "displayName", "$top": "100"})
            listed = _dig(_json(response), "value")
            for item in cast(list[object], listed) if isinstance(listed, list) else []:
                name = _text(_dig(item, "displayName")).strip()
                if name and name not in names:
                    names.append(name[:200])
        return names

    # ---- plumbing -------------------------------------------------------------------

    def _root(self) -> str:
        return f"{GRAPH}/users/{quote(self._mailbox, safe='@')}"

    def _folder_id(self) -> str:
        if not self._folder:
            return "Inbox"
        wanted = self._folder
        quoted = wanted.replace("'", "''")
        for parent in (
            f"{self._root()}/mailFolders",
            f"{self._root()}/mailFolders/Inbox/childFolders",
        ):
            response = self._get(
                parent,
                params={"$filter": f"displayName eq '{quoted}'", "$select": "id,displayName"},
            )
            listed = _dig(_json(response), "value")
            for item in cast(list[object], listed) if isinstance(listed, list) else []:
                if _text(_dig(item, "displayName")).casefold() == wanted.casefold():
                    folder_id = _text(_dig(item, "id"))
                    if folder_id:
                        return folder_id
        raise ServiceUnavailableError(
            "The fax folder named in Intake's Settings is not in the fax mailbox."
        )

    def _get(self, url: str, *, params: dict[str, str] | None = None) -> httpx.Response:
        response = self._call("GET", url, params=params)
        if response.status_code < 300:
            return response
        code = _text(_dig(_json(response), "error", "code"))
        _log.warning("graph_mailbox.read_failed", status=response.status_code, code=code)
        if response.status_code in (401, 403):
            raise ReadDenied(
                "The fax mailbox app may not read this mailbox. It needs Mail.Read for it."
            )
        if response.status_code == 404:
            raise MailboxAuthError("Microsoft could not find the fax mailbox.")
        raise ServiceUnavailableError("Microsoft would not show the fax mailbox. Try again later.")
