"""Microsoft adapter: sign in with Microsoft, send and read through Microsoft Graph.

One multi-tenant Entra app, registered by us, that every customer approves. It asks for
delegated permission only (no app-only access to every mailbox):

- always `openid profile email offline_access User.Read`
- `Mail.Send`, or `Mail.Send.Shared` to send as a shared mailbox
- `Mail.Read` (or `Mail.Read.Shared`) only when the customer wants replies read

Sign-in is the authorization-code flow with PKCE (S256) and our client secret, at the
`/common` endpoint, so work accounts and personal Outlook.com accounts both work.

Messages are posted to `sendMail` as base64 MIME, so they land in the customer's own Sent
Items and replies come back to their inbox. We set our own `Message-ID`, which is how a
reply is matched to the email it answers (`In-Reply-To` / `References`).

Microsoft hands out a new refresh token on every refresh and the old one expires, so each
new one is given back to the caller to save. Access tokens are kept in memory only.

Errors and logs name the failure, the HTTP status and Graph's error code. They never
include a secret, a token, an address, a message, or Microsoft's response text.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from email import message_from_bytes
from email.policy import SMTP
from email.utils import make_msgid, parseaddr
from typing import Any, Literal, cast
from urllib.parse import quote, urlencode

import httpx
import structlog

from connect.integrations.ports import (
    AdminConsentNeeded,
    FaxAttachment,
    FaxMail,
    InboxMessage,
    MailboxAuthError,
    MailRejected,
    MicrosoftConnection,
    ReadDenied,
    SendAsDenied,
    SentMail,
)
from connect.platform.common.errors import ServiceUnavailableError

_log = structlog.get_logger()

LOGIN = "https://login.microsoftonline.com"
AUTHORIZE_URL = f"{LOGIN}/common/oauth2/v2.0/authorize"
TOKEN_URL = f"{LOGIN}/common/oauth2/v2.0/token"
ADMIN_CONSENT_URL = f"{LOGIN}/organizations/v2.0/adminconsent"
GRAPH = "https://graph.microsoft.com/v1.0"
_SCOPE_ROOT = "https://graph.microsoft.com/"
BASE_SCOPES = ("openid", "profile", "email", "offline_access", f"{_SCOPE_ROOT}User.Read")
# Personal Microsoft accounts all sign in to this one directory.
CONSUMER_TENANT = "9188040d-6c67-4c5b-b112-36a304b66dad"
PERSONAL_DOMAINS = frozenset({"outlook.com", "hotmail.com", "live.com", "msn.com"})

_TIMEOUT_SECONDS = 30.0
# A token is good for about an hour. Use it for less, so one is never used as it expires.
_TOKEN_USABLE_SECONDS = 3000
_FOLDERS = {"inbox": "Inbox", "sent": "SentItems"}
_IDS = re.compile(r"<[^<>\s]+>")
_RECONNECT = "Connect your Microsoft mailbox again."


def scopes(*, read: bool, shared: bool) -> tuple[str, ...]:
    """The permissions to ask for. Never `Mail.ReadWrite`: Sam needs no drafts."""
    send = "Mail.Send.Shared" if shared else "Mail.Send"
    found = [*BASE_SCOPES, f"{_SCOPE_ROOT}{send}"]
    if read:
        found.append(f"{_SCOPE_ROOT}{'Mail.Read.Shared' if shared else 'Mail.Read'}")
    return tuple(found)


def _short(scope: str) -> str:
    return scope.rsplit("/", 1)[-1].strip().lower()


def granted_names(scope_text: str) -> frozenset[str]:
    """Microsoft lists what was granted as full addresses or short names. Short, lower."""
    return frozenset(_short(item) for item in scope_text.split() if item.strip())


def is_personal(address: str) -> bool:
    return address.rsplit("@", 1)[-1].lower() in PERSONAL_DOMAINS


def root_message_id(*, in_reply_to: str, references: str) -> str:
    """The first email of a conversation, from a reply's headers. `References` lists the
    whole chain oldest first; `In-Reply-To` names only the email answered."""
    chain = _IDS.findall(references)
    if chain:
        return chain[0]
    answered = _IDS.findall(in_reply_to)
    return answered[0] if answered else ""


def with_message_id(raw: bytes, *, from_address: str) -> tuple[bytes, str]:
    """The message with a `Message-ID` of our own (kept if it already has one), and that id."""
    message = message_from_bytes(raw, policy=SMTP)
    existing = str(message.get("Message-ID", "")).strip()
    if existing:
        return raw, existing
    domain = from_address.rsplit("@", 1)[-1] or "connect.invalid"
    made = make_msgid(domain=domain)
    message["Message-ID"] = made
    return message.as_bytes(), made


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


def _claims(id_token: str) -> dict[str, Any]:
    """The claims of an ID token we got straight from Microsoft over TLS. Used only to
    tell a personal account from a work one, never to decide who someone is."""
    parts = id_token.split(".")
    if len(parts) != 3:
        return {}
    padded = parts[1] + "=" * (-len(parts[1]) % 4)
    try:
        found = json.loads(base64.urlsafe_b64decode(padded))
    except ValueError, json.JSONDecodeError:
        return {}
    return cast(dict[str, Any], found) if isinstance(found, dict) else {}


def _when(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return datetime.now(UTC)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


class MicrosoftMailClient:
    def __init__(
        self,
        *,
        client_id: str,
        client_secret: str,
        client: httpx.Client | None = None,
    ) -> None:
        self._client_id = client_id.strip()
        self._secret = client_secret.strip()
        self._client = client
        self._lock = threading.Lock()
        # refresh-token hash -> (access token, usable until, monotonic seconds)
        self._tokens: dict[str, tuple[str, float]] = {}

    @property
    def configured(self) -> bool:
        return bool(self._client_id and self._secret)

    def _request(self, method: str, url: str, **options: Any) -> httpx.Response:
        try:
            if self._client is not None:
                return self._client.request(method, url, timeout=_TIMEOUT_SECONDS, **options)
            with httpx.Client() as client:
                return client.request(method, url, timeout=_TIMEOUT_SECONDS, **options)
        except httpx.HTTPError as exc:
            _log.warning("microsoft.unreachable", error=type(exc).__name__)
            raise ServiceUnavailableError(
                "We could not reach Microsoft. Try again in a minute."
            ) from exc

    # Signing in

    def consent_url(
        self,
        *,
        redirect_uri: str,
        state: str,
        code_challenge: str,
        read: bool,
        shared: bool,
        login_hint: str = "",
        again: bool = False,
    ) -> str:
        query = {
            "client_id": self._client_id,
            "response_type": "code",
            "response_mode": "query",
            "redirect_uri": redirect_uri,
            "scope": " ".join(scopes(read=read, shared=shared)),
            "state": state,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
            # Asking again shows the approval page, so newly wanted permissions are added.
            "prompt": "consent" if again else "select_account",
        }
        if login_hint:
            query["login_hint"] = login_hint
        return f"{AUTHORIZE_URL}?{urlencode(query)}"

    def admin_consent_url(self, *, redirect_uri: str, state: str) -> str:
        wanted = [
            f"{_SCOPE_ROOT}{name}"
            for name in (
                "User.Read",
                "Mail.Send",
                "Mail.Read",
                "Mail.Send.Shared",
                "Mail.Read.Shared",
            )
        ]
        query = {
            "client_id": self._client_id,
            "scope": " ".join(wanted),
            "redirect_uri": redirect_uri,
            "state": state,
        }
        return f"{ADMIN_CONSENT_URL}?{urlencode(query)}"

    def refusal(self, error: str, description: str) -> MailboxAuthError:
        code = " ".join((error, description)).upper()
        if any(mark in code for mark in ("AADSTS65001", "AADSTS90094", "AADSTS90008")) or (
            "ADMIN" in code and "APPROV" in code
        ):
            return AdminConsentNeeded(
                "Your organization lets only an IT administrator approve new apps. Send them "
                "the approval link, then connect again."
            )
        if "AADSTS50020" in code:
            return MailboxAuthError(
                "That account can't be used here. Sign in with the mailbox's own work account."
            )
        return MailboxAuthError("Microsoft sign-in was cancelled.")

    def _grant_error(self, response: httpx.Response) -> MailboxAuthError | ServiceUnavailableError:
        payload = _json(response)
        reason = _text(_dig(payload, "error"))
        described = _text(_dig(payload, "error_description"))
        codes = _dig(payload, "error_codes")
        listed = (
            " ".join(str(item) for item in cast(list[object], codes))
            if isinstance(codes, list)
            else ""
        )
        _log.warning(
            "microsoft.grant_failed", status=response.status_code, reason=reason, codes=listed
        )
        if reason in ("invalid_client", "unauthorized_client"):
            return ServiceUnavailableError(
                "Microsoft did not accept this app's credentials. Contact Connect Answer support."
            )
        refusal = self.refusal(reason, f"{described} AADSTS{listed}")
        if isinstance(refusal, AdminConsentNeeded):
            return refusal
        # `invalid_grant`: the code was used or expired, or access was taken away.
        return MailboxAuthError(f"Microsoft did not accept the sign-in. {_RECONNECT}")

    def _token(self, data: dict[str, str]) -> dict[str, Any]:
        response = self._request(
            "POST",
            TOKEN_URL,
            data={"client_id": self._client_id, "client_secret": self._secret, **data},
        )
        if 400 <= response.status_code < 500:
            raise self._grant_error(response)
        payload = _json(response)
        if response.status_code >= 300 or not isinstance(payload, dict):
            _log.warning("microsoft.token_failed", status=response.status_code)
            raise ServiceUnavailableError("Microsoft could not be reached. Try again later.")
        return cast(dict[str, Any], payload)

    def connect(
        self, *, redirect_uri: str, code: str, code_verifier: str, shared: bool
    ) -> MicrosoftConnection:
        payload = self._token(
            {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": redirect_uri,
                "code_verifier": code_verifier,
            }
        )
        access = _text(payload.get("access_token"))
        refresh = _text(payload.get("refresh_token"))
        if not access or not refresh:
            raise MailboxAuthError(
                "Microsoft did not give lasting permission to send. Connect again and approve "
                "every permission."
            )
        granted = granted_names(_text(payload.get("scope")))
        send = "mail.send.shared" if shared else "mail.send"
        if send not in granted:
            raise MailboxAuthError(
                "Sending email was not approved. Connect again and approve every permission."
            )
        who = self._request(
            "GET",
            f"{GRAPH}/me",
            params={"$select": "displayName,mail,userPrincipalName"},
            headers={"Authorization": f"Bearer {access}"},
        )
        profile = _json(who)
        address = _text(_dig(profile, "mail")) or _text(_dig(profile, "userPrincipalName"))
        address = address.strip().lower()
        if who.status_code >= 300 or "@" not in address:
            raise MailboxAuthError(f"Microsoft did not say which mailbox this is. {_RECONNECT}")
        tenant = _text(_claims(_text(payload.get("id_token"))).get("tid"))
        read = "mail.read.shared" if shared else "mail.read"
        self._remember(refresh, access)
        return MicrosoftConnection(
            refresh_token=refresh,
            signed_in=address,
            display_name=_text(_dig(profile, "displayName"))[:120],
            can_read=read in granted,
            personal=tenant == CONSUMER_TENANT or is_personal(address),
        )

    # Access

    @staticmethod
    def _key(refresh_token: str) -> str:
        return hashlib.sha256(refresh_token.encode()).hexdigest()

    def _remember(self, refresh_token: str, access: str) -> None:
        with self._lock:
            self._tokens[self._key(refresh_token)] = (
                access,
                time.monotonic() + _TOKEN_USABLE_SECONDS,
            )

    def _access(
        self, refresh_token: str, *, fresh: bool, rotated: Callable[[str], None] | None
    ) -> str:
        key = self._key(refresh_token)
        with self._lock:
            cached = self._tokens.get(key)
            if cached is not None and not fresh and cached[1] > time.monotonic():
                return cached[0]
        try:
            payload = self._token({"grant_type": "refresh_token", "refresh_token": refresh_token})
        except MailboxAuthError:
            with self._lock:
                self._tokens.pop(key, None)
            raise
        access = _text(payload.get("access_token"))
        if not access:
            raise ServiceUnavailableError("Microsoft gave an unexpected answer. Try again later.")
        self._remember(refresh_token, access)
        newer = _text(payload.get("refresh_token"))
        if newer and newer != refresh_token:
            self._remember(newer, access)
            if rotated is not None:
                rotated(newer)
        return access

    @staticmethod
    def _root(mailbox: str) -> str:
        return f"{GRAPH}/users/{quote(mailbox, safe='@')}" if mailbox else f"{GRAPH}/me"

    def _call(
        self,
        method: str,
        url: str,
        *,
        refresh_token: str,
        rotated: Callable[[str], None] | None,
        headers: dict[str, str] | None = None,
        **options: Any,
    ) -> httpx.Response:
        def attempt(*, fresh: bool) -> httpx.Response:
            token = self._access(refresh_token, fresh=fresh, rotated=rotated)
            sent = {"Authorization": f"Bearer {token}", **(headers or {})}
            return self._request(method, url, headers=sent, **options)

        response = attempt(fresh=False)
        if response.status_code == 401:
            # The access token was not good any more. Get a new one and try once more.
            response = attempt(fresh=True)
        return response

    # Sending

    def send(
        self,
        *,
        refresh_token: str,
        raw: bytes,
        mailbox: str = "",
        rotated: Callable[[str], None] | None = None,
    ) -> SentMail:
        sender = parseaddr(str(message_from_bytes(raw, policy=SMTP).get("From", "")))[1]
        stamped, message_id = with_message_id(raw, from_address=sender)
        response = self._call(
            "POST",
            f"{self._root(mailbox)}/sendMail",
            refresh_token=refresh_token,
            rotated=rotated,
            content=base64.b64encode(stamped),
            headers={"Content-Type": "text/plain"},
        )
        if response.status_code < 300:
            # Graph answers 202 with no body. Our Message-ID is what replies point at.
            return SentMail(message_id=message_id, thread_id=message_id)
        raise self._send_error(response)

    @staticmethod
    def _graph_code(response: httpx.Response) -> str:
        return _text(_dig(_json(response), "error", "code"))

    def _send_error(self, response: httpx.Response) -> Exception:
        status = response.status_code
        code = self._graph_code(response)
        _log.warning("microsoft.send_failed", status=status, code=code)
        if status == 429 or code in ("ErrorExceededMessageLimit", "ApplicationThrottled"):
            return ServiceUnavailableError(
                "Microsoft is limiting how much this mailbox can send right now. Try again later."
            )
        if code == "ErrorSendAsDenied":
            return SendAsDenied(
                "You are not allowed to send as the shared mailbox yet. Ask your IT team to "
                'give you "Send As" on it, then try again.'
            )
        if code in ("MailboxNotEnabledForRESTAPI", "MailboxNotHostedInExchangeOnline"):
            return MailboxAuthError(
                "This Microsoft account has no Exchange Online mailbox Sam can send from."
            )
        if status in (401, 403):
            return MailboxAuthError(f"Microsoft would not let us send. {_RECONNECT}")
        if status >= 500:
            return ServiceUnavailableError("Microsoft could not send the message. Try again later.")
        if status == 404:
            return MailboxAuthError(
                "Microsoft could not find that mailbox. Check the shared mailbox address and "
                "connect again."
            )
        return MailRejected("Microsoft would not send this message.")

    # Reading replies

    def _check_read(self, response: httpx.Response) -> None:
        status = response.status_code
        if status < 300:
            return
        code = self._graph_code(response)
        _log.warning("microsoft.read_failed", status=status, code=code)
        if status == 429:
            raise ServiceUnavailableError("Microsoft is limiting reads right now. Try again later.")
        if status in (401, 403):
            raise ReadDenied(
                "Sam is not allowed to see replies. Turn on reading replies and connect again."
            )
        raise ServiceUnavailableError("Microsoft would not show the mailbox. Try again later.")

    def inbox_since(
        self,
        *,
        refresh_token: str,
        after: datetime,
        limit: int,
        folder: Literal["inbox", "sent"] = "inbox",
        mailbox: str = "",
        rotated: Callable[[str], None] | None = None,
    ) -> list[InboxMessage]:
        root = self._root(mailbox)
        since = after.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        listing = self._call(
            "GET",
            f"{root}/mailFolders/{_FOLDERS[folder]}/messages",
            refresh_token=refresh_token,
            rotated=rotated,
            params={
                "$select": (
                    "id,conversationId,internetMessageId,subject,from,receivedDateTime,"
                    "bodyPreview,internetMessageHeaders"
                ),
                "$filter": f"receivedDateTime ge {since}",
                "$orderby": "receivedDateTime desc",
                "$top": str(max(1, min(limit, 50))),
            },
        )
        self._check_read(listing)
        found = _dig(_json(listing), "value")
        if not isinstance(found, list):
            return []
        conversations: dict[str, str] = {}
        messages: list[InboxMessage] = []
        for item in cast(list[object], found)[:limit]:
            headers: dict[str, str] = {}
            listed = _dig(item, "internetMessageHeaders")
            if isinstance(listed, list):
                for header in cast(list[object], listed):
                    headers[_text(_dig(header, "name")).lower()] = _text(_dig(header, "value"))
            internet_id = _text(_dig(item, "internetMessageId"))
            thread = root_message_id(
                in_reply_to=headers.get("in-reply-to", ""), references=headers.get("references", "")
            )
            conversation = _text(_dig(item, "conversationId"))
            if not thread and conversation:
                # Mail Outlook sent from this mailbox often comes without its headers. The
                # oldest email in the conversation is the one it answers.
                if conversation not in conversations:
                    conversations[conversation] = self._first_in(
                        root, conversation, refresh_token=refresh_token, rotated=rotated
                    )
                thread = conversations[conversation]
            if thread == internet_id:
                # The first email itself, not a reply to it.
                thread = ""
            auto = headers.get("auto-submitted", "no").lower() not in ("", "no") or bool(
                headers.get("x-autoreply")
            )
            messages.append(
                InboxMessage(
                    message_id=internet_id or _text(_dig(item, "id")),
                    thread_id=thread,
                    from_address=_text(_dig(item, "from", "emailAddress", "address")).lower(),
                    subject=_text(_dig(item, "subject"))[:200],
                    snippet=_text(_dig(item, "bodyPreview"))[:300],
                    received_at=_when(_text(_dig(item, "receivedDateTime"))),
                    automatic=auto,
                    header_id=internet_id,
                )
            )
        return messages

    def attachments_since(
        self,
        *,
        refresh_token: str,
        after: datetime,
        limit: int,
        mailbox: str = "",
        folder: str = "",
        rotated: Callable[[str], None] | None = None,
    ) -> list[FaxMail]:
        """Messages that carry files, received at or after this time, oldest first, up to
        `limit`, read page by page. Their files are not downloaded here: `fax_files` loads
        them for a message not taken before. With `folder` only that folder of the mailbox
        is read, found by its name at the top of the mailbox or inside the Inbox; otherwise
        the Inbox. Raises `ReadDenied` when reading was not approved."""
        root = self._root(mailbox)
        where = (
            self._folder_id(root, folder, refresh_token=refresh_token, rotated=rotated)
            if folder.strip()
            else "Inbox"
        )
        since = after.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        url: str | None = f"{root}/mailFolders/{quote(where, safe='')}/messages"
        params: dict[str, str] | None = {
            "$select": "id,internetMessageId,subject,from,receivedDateTime,hasAttachments,"
            "bodyPreview",
            "$filter": f"receivedDateTime ge {since} and hasAttachments eq true",
            "$orderby": "receivedDateTime asc",
            "$top": str(max(1, min(limit, 50))),
        }
        mails: list[FaxMail] = []
        while url and len(mails) < limit:
            listing = self._call(
                "GET", url, refresh_token=refresh_token, rotated=rotated, params=params
            )
            self._check_read(listing)
            page = _json(listing)
            found = _dig(page, "value")
            for item in cast(list[object], found) if isinstance(found, list) else []:
                graph_id = _text(_dig(item, "id"))
                if not graph_id or len(mails) >= limit:
                    continue
                mails.append(
                    FaxMail(
                        message_id=_text(_dig(item, "internetMessageId")) or graph_id,
                        from_address=_text(_dig(item, "from", "emailAddress", "address")).lower(),
                        subject=_text(_dig(item, "subject"))[:200],
                        received_at=_when(_text(_dig(item, "receivedDateTime"))),
                        attachments=(),
                        ref=graph_id,
                        body=_text(_dig(item, "bodyPreview"))[:2000],
                    )
                )
            # The next page's link carries the query already.
            following = _text(_dig(page, "@odata.nextLink"))
            url = following if following.startswith(GRAPH) else None
            params = None
        return mails

    def fax_files(
        self,
        *,
        refresh_token: str,
        message: str,
        mailbox: str = "",
        rotated: Callable[[str], None] | None = None,
    ) -> list[FaxAttachment]:
        """The files attached to one message, by the mailbox's own id for it. Images placed
        inside the text of an email are left out."""
        root = self._root(mailbox)
        files = self._call(
            "GET",
            f"{root}/messages/{quote(message, safe='')}/attachments",
            refresh_token=refresh_token,
            rotated=rotated,
        )
        self._check_read(files)
        listed = _dig(_json(files), "value")
        attachments: list[FaxAttachment] = []
        for entry in cast(list[object], listed) if isinstance(listed, list) else []:
            if _text(_dig(entry, "@odata.type")) != "#microsoft.graph.fileAttachment":
                continue
            if _dig(entry, "isInline") is True:
                continue
            try:
                data = base64.b64decode(_text(_dig(entry, "contentBytes")), validate=True)
            except ValueError:
                continue
            attachments.append(
                FaxAttachment(
                    id=_text(_dig(entry, "id")),
                    name=_text(_dig(entry, "name"))[:300],
                    content_type=_text(_dig(entry, "contentType")),
                    data=data,
                )
            )
        return attachments

    def _folder_id(
        self,
        root: str,
        name: str,
        *,
        refresh_token: str,
        rotated: Callable[[str], None] | None,
    ) -> str:
        """The id of the mail folder with this name: at the top of the mailbox first, then
        inside the Inbox. A folder that is not there is a setting to fix, not an inbox to
        fall back to."""
        wanted = name.strip()
        quoted = wanted.replace("'", "''")
        for parent in (f"{root}/mailFolders", f"{root}/mailFolders/Inbox/childFolders"):
            response = self._call(
                "GET",
                parent,
                refresh_token=refresh_token,
                rotated=rotated,
                params={"$filter": f"displayName eq '{quoted}'", "$select": "id,displayName"},
            )
            self._check_read(response)
            found = _dig(_json(response), "value")
            for item in cast(list[object], found) if isinstance(found, list) else []:
                if _text(_dig(item, "displayName")).casefold() == wanted.casefold():
                    folder_id = _text(_dig(item, "id"))
                    if folder_id:
                        return folder_id
        raise ServiceUnavailableError(
            "The fax folder named in Intake's Settings is not in the fax mailbox."
        )

    def _first_in(
        self,
        root: str,
        conversation: str,
        *,
        refresh_token: str,
        rotated: Callable[[str], None] | None,
    ) -> str:
        response = self._call(
            "GET",
            f"{root}/messages",
            refresh_token=refresh_token,
            rotated=rotated,
            params={
                "$filter": f"conversationId eq '{conversation.replace(chr(39), chr(39) * 2)}'",
                "$select": "internetMessageId,sentDateTime",
                "$top": "50",
            },
        )
        if response.status_code >= 300:
            return ""
        found = _dig(_json(response), "value")
        if not isinstance(found, list) or not found:
            return ""
        oldest = min(
            cast(list[object], found),
            key=lambda item: _text(_dig(item, "sentDateTime")) or "9999",
        )
        return _text(_dig(oldest, "internetMessageId"))
