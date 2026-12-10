"""Staff mailboxes on a developer's machine and in tests: kept in memory, each mailbox
starting with the usual folders and two made-up messages. Sending puts the message in Sent
Items (and in the Inbox of another fake mailbox it is addressed to). Nothing leaves the
machine."""

from __future__ import annotations

import itertools
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from threading import Lock

from connect.integrations.ports import (
    MailAddress,
    MailDraft,
    MailFile,
    MailFileInfo,
    MailFolder,
    MailMessage,
    MailPage,
    MailSummary,
)
from connect.platform.common.errors import NotFoundError

_FOLDERS = (
    ("inbox", "Inbox"),
    ("sentitems", "Sent Items"),
    ("drafts", "Drafts"),
    ("deleteditems", "Deleted Items"),
    ("junkemail", "Junk Email"),
    ("archive", "Archive"),
)


@dataclass(slots=True)
class _Stored:
    message: MailMessage
    files: dict[str, MailFile] = field(default_factory=dict)


class FakeStaffMailbox:
    def __init__(self, *, now: datetime | None = None) -> None:
        self._lock = Lock()
        self._now = now or datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
        self._ids = itertools.count(1)
        self._boxes: dict[str, dict[str, _Stored]] = {}
        self._extra_folders: dict[str, list[MailFolder]] = {}
        self.sent: list[tuple[str, MailDraft]] = []

    @property
    def configured(self) -> bool:
        return True

    # ---- reading ------------------------------------------------------------------------

    def folders(self, mailbox: str) -> Sequence[MailFolder]:
        box = self._box(mailbox)
        with self._lock:
            listed = [
                MailFolder(id=key, name=name, unread=0, total=0, well_known=key)
                for key, name in _FOLDERS
            ] + self._extra_folders.get(self._key(mailbox), [])
            counted: list[MailFolder] = []
            for folder in listed:
                inside = [s.message for s in box.values() if s.message.folder_id == folder.id]
                counted.append(
                    replace(
                        folder,
                        total=len(inside),
                        unread=sum(1 for m in inside if not m.read),
                    )
                )
            return counted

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
        box = self._box(mailbox)
        words = search.strip().casefold()
        with self._lock:
            found = sorted(
                (
                    s.message
                    for s in box.values()
                    if s.message.folder_id == folder_id
                    and (not unread_only or not s.message.read)
                    and (
                        not words
                        or words in s.message.subject.casefold()
                        or words in s.message.body.casefold()
                        or words in s.message.sender.address
                    )
                ),
                key=lambda m: m.received_at,
                reverse=True,
            )
        start = int(page_token) if page_token.isdigit() else 0
        page = found[start : start + max(1, limit)]
        following = str(start + len(page)) if start + len(page) < len(found) else ""
        return MailPage(
            tuple(
                MailSummary(
                    id=m.id,
                    subject=m.subject,
                    sender=m.sender,
                    received_at=m.received_at,
                    preview=m.body[:120],
                    read=m.read,
                    has_attachments=bool(m.attachments),
                )
                for m in page
            ),
            following,
        )

    def message(self, mailbox: str, message_id: str) -> MailMessage:
        return self._stored(mailbox, message_id).message

    def attachment(self, mailbox: str, message_id: str, attachment_id: str) -> MailFile:
        stored = self._stored(mailbox, message_id)
        found = stored.files.get(attachment_id)
        if found is None:
            raise NotFoundError("Microsoft could not find that mailbox, folder or message.")
        return found

    # ---- writing ------------------------------------------------------------------------

    def send(self, mailbox: str, draft: MailDraft) -> None:
        self._box(mailbox)
        self.sent.append((self._key(mailbox), draft))
        sender = MailAddress(self._key(mailbox))
        self._put(mailbox, "sentitems", sender, draft, read=True)
        for address in (*draft.to, *draft.cc, *draft.bcc):
            if address.strip().lower() in self._boxes and address.strip().lower() != sender.address:
                self._put(address, "inbox", sender, draft, read=False)

    def reply(
        self,
        mailbox: str,
        message_id: str,
        *,
        body: str,
        everyone: bool,
        attachments: Sequence[MailFile] = (),
    ) -> None:
        original = self.message(mailbox, message_id)
        me = self._key(mailbox)
        to = [original.sender.address]
        cc: list[str] = []
        if everyone:
            to += [a.address for a in original.to if a.address not in (me, *to)]
            cc = [a.address for a in original.cc if a.address != me]
        self.send(
            mailbox,
            MailDraft(
                to=tuple(to),
                cc=tuple(cc),
                subject=_prefixed("RE: ", original.subject),
                body=f"{body}\n\n{_quoted(original)}",
                attachments=tuple(attachments),
            ),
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
        original = self._stored(mailbox, message_id)
        self.send(
            mailbox,
            MailDraft(
                to=tuple(to),
                subject=_prefixed("FW: ", original.message.subject),
                body=f"{body}\n\n{_quoted(original.message)}",
                attachments=(*original.files.values(), *attachments),
            ),
        )

    def move(self, mailbox: str, message_id: str, folder_id: str) -> str:
        known = {f.id for f in self.folders(mailbox)}
        if folder_id not in known:
            raise NotFoundError("Microsoft could not find that mailbox, folder or message.")
        stored = self._stored(mailbox, message_id)
        with self._lock:
            stored.message = replace(stored.message, folder_id=folder_id)
        return message_id

    def delete(self, mailbox: str, message_id: str) -> None:
        self.move(mailbox, message_id, "deleteditems")

    def mark_read(self, mailbox: str, message_id: str, *, read: bool) -> None:
        stored = self._stored(mailbox, message_id)
        with self._lock:
            stored.message = replace(stored.message, read=read)

    # ---- for tests ----------------------------------------------------------------------

    def add_folder(self, mailbox: str, name: str) -> MailFolder:
        self._box(mailbox)
        folder = MailFolder(id=f"folder-{next(self._ids)}", name=name, unread=0, total=0)
        with self._lock:
            self._extra_folders.setdefault(self._key(mailbox), []).append(folder)
        return folder

    # ---- plumbing -----------------------------------------------------------------------

    @staticmethod
    def _key(mailbox: str) -> str:
        key = mailbox.strip().lower()
        if "@" not in key:
            raise NotFoundError("that mailbox is not set up")
        return key

    def _box(self, mailbox: str) -> dict[str, _Stored]:
        key = self._key(mailbox)
        with self._lock:
            if key not in self._boxes:
                self._boxes[key] = {}
                fresh = True
            else:
                fresh = False
        if fresh:
            self._seed(key)
        return self._boxes[key]

    def _seed(self, key: str) -> None:
        first = MailDraft(
            to=(key,),
            subject="Welcome to the shared mailbox",
            body="This is a made-up message on a developer's machine.",
        )
        second = MailDraft(
            to=(key,),
            cc=("someone.else@example.test",),
            subject="Delivery schedule for next week",
            body="Hello,\n\nThe made-up delivery schedule is attached.\n\nThanks,\nAlex Sample",
            attachments=(MailFile("schedule.txt", "text/plain", b"Monday, Wednesday, Friday"),),
        )
        self._put(
            key, "inbox", MailAddress("alex.sample@example.test", "Alex Sample"), first, read=True
        )
        self._put(
            key, "inbox", MailAddress("sam.example@example.test", "Sam Example"), second, read=False
        )

    def _put(
        self, mailbox: str, folder: str, sender: MailAddress, draft: MailDraft, *, read: bool
    ) -> None:
        key = self._key(mailbox)
        box = self._boxes.setdefault(key, {})
        number = next(self._ids)
        message_id = f"msg-{number}"
        files = {f"att-{number}-{i}": f for i, f in enumerate(draft.attachments, start=1)}
        message = MailMessage(
            id=message_id,
            folder_id=folder,
            subject=draft.subject,
            sender=sender,
            to=tuple(MailAddress(a) for a in draft.to),
            cc=tuple(MailAddress(a) for a in draft.cc),
            bcc=tuple(MailAddress(a) for a in draft.bcc) if folder == "sentitems" else (),
            received_at=self._now + timedelta(minutes=number),
            body=draft.body,
            read=read,
            attachments=tuple(
                MailFileInfo(id=i, name=f.name, content_type=f.content_type, size=len(f.data))
                for i, f in files.items()
            ),
            conversation_id=f"conv-{number}",
        )
        with self._lock:
            box[message_id] = _Stored(message, files)

    def _stored(self, mailbox: str, message_id: str) -> _Stored:
        box = self._box(mailbox)
        found = box.get(message_id)
        if found is None:
            raise NotFoundError("Microsoft could not find that mailbox, folder or message.")
        return found


def _prefixed(prefix: str, subject: str) -> str:
    return subject if subject.upper().startswith(prefix) else f"{prefix}{subject}"


def _quoted(message: MailMessage) -> str:
    lines = "\n".join(f"> {line}" for line in message.body.splitlines())
    return f"From: {message.sender.address}\nSubject: {message.subject}\n\n{lines}"
