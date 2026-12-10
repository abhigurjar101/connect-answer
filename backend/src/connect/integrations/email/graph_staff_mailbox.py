"""An organization's shared or personal Microsoft 365 mailboxes, used by its people in the
app (`StaffMailbox`), with the platform's Entra app: the same app, token and retry code as
the fax mailbox (`GraphAppClient`).

The app needs the application permissions Mail.ReadWrite and Mail.Send in the Microsoft 365
tenant that owns the mailboxes, and an Exchange application access policy limiting it to the
mailboxes the organization uses in the app. Which mailbox an organization may use is also
checked by the platform (`staff_mailbox_app_mailboxes`), so naming a mailbox is not enough.

Bodies are asked for as plain text (`Prefer: outlook.body-content-type="text"`), so a
message's HTML never reaches a page. A deleted message goes to Deleted Items, never a hard
delete. Logs name the failure, the status and Graph's error code; never an address, a
subject, a body or a file.
"""

from __future__ import annotations

import base64
import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import cast
from urllib.parse import quote

import httpx
import structlog

from connect.integrations.email.graph_mailbox import (
    GRAPH,
    GraphAppClient,
    _dig,  # pyright: ignore[reportPrivateUsage]
    _json,  # pyright: ignore[reportPrivateUsage]
    _text,  # pyright: ignore[reportPrivateUsage]
    _when,  # pyright: ignore[reportPrivateUsage]
)
from connect.integrations.ports import (
    MailAddress,
    MailboxAuthError,
    MailDraft,
    MailFile,
    MailFileInfo,
    MailFolder,
    MailMessage,
    MailPage,
    MailSummary,
)
from connect.platform.common.errors import NotFoundError, ServiceUnavailableError
from connect.platform.common.time import utcnow

_log = structlog.get_logger()

WELL_KNOWN = ("inbox", "sentitems", "drafts", "deleteditems", "junkemail", "archive")
_TEXT_BODY = {"Prefer": 'IdType="ImmutableId", outlook.body-content-type="text"'}
_SUMMARY = "id,subject,from,receivedDateTime,bodyPreview,isRead,hasAttachments,flag"
_FULL = (
    "id,subject,from,toRecipients,ccRecipients,bccRecipients,receivedDateTime,body,isRead,"
    "parentFolderId,conversationId,hasAttachments"
)


def _address(value: object) -> MailAddress:
    return MailAddress(
        address=_text(_dig(value, "emailAddress", "address")).lower(),
        name=_text(_dig(value, "emailAddress", "name"))[:200],
    )


def _addresses(value: object) -> tuple[MailAddress, ...]:
    listed = cast(list[object], value) if isinstance(value, list) else []
    return tuple(_address(item) for item in listed)


def _recipients(addresses: Sequence[str]) -> list[dict[str, object]]:
    return [{"emailAddress": {"address": address}} for address in addresses]


def _files(files: Sequence[MailFile]) -> list[dict[str, object]]:
    return [
        {
            "@odata.type": "#microsoft.graph.fileAttachment",
            "name": item.name,
            "contentType": item.content_type,
            "contentBytes": base64.b64encode(item.data).decode("ascii"),
        }
        for item in files
    ]


def _when_or_epoch(value: object) -> datetime:
    return _when(_text(value)) or datetime(1970, 1, 1, tzinfo=UTC)


class GraphAppStaffMailbox(GraphAppClient):
    """`StaffMailbox` over Microsoft Graph with the platform's Entra app."""

    _LABEL = "staff mailbox"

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
        super().__init__(
            tenant_id=tenant_id,
            client_id=client_id,
            client_secret=client_secret,
            client=client,
            clock=clock,
            sleep=sleep,
        )
        self._well_known: dict[str, dict[str, str]] = {}

    @property
    def configured(self) -> bool:
        return self.app_configured

    # ---- reading ------------------------------------------------------------------------

    def folders(self, mailbox: str) -> list[MailFolder]:
        named = self._well_known_ids(mailbox)
        by_id = {folder_id: name for name, folder_id in named.items()}
        found: list[MailFolder] = []
        url: str | None = f"{self._root(mailbox)}/mailFolders"
        params: dict[str, str] | None = {
            "$top": "100",
            "$select": "id,displayName,unreadItemCount,totalItemCount,parentFolderId",
        }
        while url and len(found) < 300:
            page = _json(self._checked("GET", url, params=params))
            for item in self._items(page):
                folder_id = _text(_dig(item, "id"))
                unread, total = _dig(item, "unreadItemCount"), _dig(item, "totalItemCount")
                found.append(
                    MailFolder(
                        id=folder_id,
                        name=_text(_dig(item, "displayName"))[:200],
                        unread=unread if isinstance(unread, int) else 0,
                        total=total if isinstance(total, int) else 0,
                        parent_id=_text(_dig(item, "parentFolderId")),
                        well_known=by_id.get(folder_id, ""),
                    )
                )
            following = _text(_dig(page, "@odata.nextLink"))
            url = following if following.startswith(GRAPH) else None
            params = None
        order = {name: place for place, name in enumerate(WELL_KNOWN)}
        return sorted(found, key=lambda f: (order.get(f.well_known, len(order)), f.name.casefold()))

    def messages(
        self,
        mailbox: str,
        folder_id: str,
        *,
        limit: int,
        page_token: str = "",
        search: str = "",
        unread_only: bool = False,
    ) -> MailPage:
        if page_token:
            if not page_token.startswith(GRAPH):
                raise NotFoundError("that page of messages is not available")
            url, params = page_token, None
        else:
            url = f"{self._root(mailbox)}/mailFolders/{quote(folder_id, safe='')}/messages"
            params = {"$select": _SUMMARY, "$top": str(max(1, min(limit, 50)))}
            words = " ".join(search.split()).replace('"', "")[:100]
            if words:
                # Graph does not sort a search: it answers by relevance.
                params["$search"] = f'"{words}"'
            else:
                params["$orderby"] = "receivedDateTime desc"
            if unread_only:
                params["$filter"] = "isRead eq false"
        page = _json(self._checked("GET", url, params=params))
        found = tuple(
            MailSummary(
                id=_text(_dig(item, "id")),
                subject=_text(_dig(item, "subject"))[:300],
                sender=_address(_dig(item, "from")),
                received_at=_when_or_epoch(_dig(item, "receivedDateTime")),
                preview=_text(_dig(item, "bodyPreview"))[:300],
                read=_dig(item, "isRead") is True,
                has_attachments=_dig(item, "hasAttachments") is True,
                flagged=_text(_dig(item, "flag", "flagStatus")) == "flagged",
            )
            for item in self._items(page)
        )
        following = _text(_dig(page, "@odata.nextLink"))
        return MailPage(found, following if following.startswith(GRAPH) else "")

    def message(self, mailbox: str, message_id: str) -> MailMessage:
        base = f"{self._root(mailbox)}/messages/{quote(message_id, safe='')}"
        item = _json(self._checked("GET", base, params={"$select": _FULL}, headers=_TEXT_BODY))
        files: list[MailFileInfo] = []
        if _dig(item, "hasAttachments") is True:
            listed = _json(
                self._checked(
                    "GET",
                    f"{base}/attachments",
                    params={"$select": "id,name,contentType,size,isInline"},
                )
            )
            for entry in self._items(listed):
                if _dig(entry, "isInline") is True:
                    continue
                size = _dig(entry, "size")
                files.append(
                    MailFileInfo(
                        id=_text(_dig(entry, "id")),
                        name=_text(_dig(entry, "name"))[:300],
                        content_type=_text(_dig(entry, "contentType")),
                        size=size if isinstance(size, int) else 0,
                    )
                )
        return MailMessage(
            id=_text(_dig(item, "id")),
            folder_id=_text(_dig(item, "parentFolderId")),
            subject=_text(_dig(item, "subject"))[:300],
            sender=_address(_dig(item, "from")),
            to=_addresses(_dig(item, "toRecipients")),
            cc=_addresses(_dig(item, "ccRecipients")),
            bcc=_addresses(_dig(item, "bccRecipients")),
            received_at=_when_or_epoch(_dig(item, "receivedDateTime")),
            body=_text(_dig(item, "body", "content"))[:200_000],
            read=_dig(item, "isRead") is True,
            attachments=tuple(files),
            conversation_id=_text(_dig(item, "conversationId")),
        )

    def attachment(self, mailbox: str, message_id: str, attachment_id: str) -> MailFile:
        url = (
            f"{self._root(mailbox)}/messages/{quote(message_id, safe='')}"
            f"/attachments/{quote(attachment_id, safe='')}"
        )
        item = _json(self._checked("GET", url))
        if _text(_dig(item, "@odata.type")) != "#microsoft.graph.fileAttachment":
            raise NotFoundError("that attachment is not a file")
        try:
            data = base64.b64decode(_text(_dig(item, "contentBytes")), validate=True)
        except ValueError as exc:
            raise ServiceUnavailableError("Microsoft sent the file damaged. Try again.") from exc
        return MailFile(
            name=_text(_dig(item, "name"))[:300] or "attachment",
            content_type=_text(_dig(item, "contentType")) or "application/octet-stream",
            data=data,
        )

    # ---- writing ------------------------------------------------------------------------

    def send(self, mailbox: str, draft: MailDraft) -> None:
        message: dict[str, object] = {
            "subject": draft.subject,
            "body": {"contentType": "Text", "content": draft.body},
            "toRecipients": _recipients(draft.to),
            "ccRecipients": _recipients(draft.cc),
            "bccRecipients": _recipients(draft.bcc),
        }
        if draft.attachments:
            message["attachments"] = _files(draft.attachments)
        self._checked(
            "POST",
            f"{self._root(mailbox)}/sendMail",
            json={"message": message, "saveToSentItems": True},
        )

    def reply(
        self,
        mailbox: str,
        message_id: str,
        *,
        body: str,
        everyone: bool,
        attachments: Sequence[MailFile] = (),
    ) -> None:
        payload: dict[str, object] = {"comment": body}
        if attachments:
            payload["message"] = {"attachments": _files(attachments)}
        action = "replyAll" if everyone else "reply"
        self._checked(
            "POST",
            f"{self._root(mailbox)}/messages/{quote(message_id, safe='')}/{action}",
            json=payload,
        )

    def forward(
        self,
        mailbox: str,
        message_id: str,
        *,
        to: Sequence[str],
        body: str,
        attachments: Sequence[MailFile] = (),
    ) -> None:
        payload: dict[str, object] = {"comment": body, "toRecipients": _recipients(to)}
        if attachments:
            payload["message"] = {"attachments": _files(attachments)}
        self._checked(
            "POST",
            f"{self._root(mailbox)}/messages/{quote(message_id, safe='')}/forward",
            json=payload,
        )

    def move(self, mailbox: str, message_id: str, folder_id: str) -> str:
        moved = _json(
            self._checked(
                "POST",
                f"{self._root(mailbox)}/messages/{quote(message_id, safe='')}/move",
                json={"destinationId": folder_id},
            )
        )
        return _text(_dig(moved, "id")) or message_id

    def delete(self, mailbox: str, message_id: str) -> None:
        self.move(mailbox, message_id, "deleteditems")

    def mark_read(self, mailbox: str, message_id: str, *, read: bool) -> None:
        self._checked(
            "PATCH",
            f"{self._root(mailbox)}/messages/{quote(message_id, safe='')}",
            json={"isRead": read},
        )

    # ---- plumbing -----------------------------------------------------------------------

    @staticmethod
    def _root(mailbox: str) -> str:
        if "@" not in mailbox:
            raise NotFoundError("that mailbox is not set up")
        return f"{GRAPH}/users/{quote(mailbox.strip().lower(), safe='@')}"

    @staticmethod
    def _items(page: object) -> list[object]:
        listed = _dig(page, "value")
        return cast(list[object], listed) if isinstance(listed, list) else []

    def _well_known_ids(self, mailbox: str) -> dict[str, str]:
        key = mailbox.strip().lower()
        if key not in self._well_known:
            found: dict[str, str] = {}
            for name in WELL_KNOWN:
                response = self._call(
                    "GET", f"{self._root(mailbox)}/mailFolders/{name}", params={"$select": "id"}
                )
                if response.status_code < 300:
                    found[name] = _text(_dig(_json(response), "id"))
                elif response.status_code in (401, 403):
                    self._refused(response)
            self._well_known[key] = found
        return self._well_known[key]

    def _checked(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, str] | None = None,
        json: object = None,
        headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        response = self._call(method, url, params=params, json=json, headers=headers)
        if response.status_code < 300:
            return response
        self._refused(response)
        raise AssertionError("unreachable")

    @staticmethod
    def _refused(response: httpx.Response) -> None:
        code = _text(_dig(_json(response), "error", "code"))
        _log.warning("staff_mailbox.refused", status=response.status_code, code=code)
        if response.status_code in (401, 403):
            raise MailboxAuthError(
                "The app may not use this mailbox. It needs Mail.ReadWrite and Mail.Send for it."
            )
        if response.status_code == 404:
            raise NotFoundError("Microsoft could not find that mailbox, folder or message.")
        if response.status_code in (400, 413, 422):
            raise ServiceUnavailableError(
                "Microsoft would not take that message. Check the addresses and the files."
            )
        raise ServiceUnavailableError("Microsoft would not answer. Try again later.")


__all__ = ["WELL_KNOWN", "GraphAppStaffMailbox"]
