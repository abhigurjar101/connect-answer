"""Messaging kept in memory, a contact book that answers the consent gate, and a provider
that sends nothing, for tests. Synthetic data only: no real text or email ever leaves."""

from __future__ import annotations

import builtins
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from uuid import UUID

from connect.integrations.ports import DeliveryState, OutsideSystemError
from connect.modules.messaging.application.ports import SharedDocument
from connect.modules.messaging.domain.broadcasts import Broadcast
from connect.modules.messaging.domain.conversations import ConversationMark
from connect.modules.messaging.domain.links import DocumentLink
from connect.modules.messaging.domain.messages import (
    Attempt,
    Message,
    QuietHours,
    Reach,
    ReplyAnswer,
    normal_address,
)
from connect.modules.messaging.domain.templates import Template


class MemoryMessagingStore:
    def __init__(self) -> None:
        self.template_rows: dict[tuple[UUID, str, str, str], Template] = {}
        self.rows: dict[UUID, Message] = {}
        self.events: list[Attempt] = []
        self.hours: dict[UUID, QuietHours] = {}
        self.broadcast_rows: dict[UUID, Broadcast] = {}
        self.link_rows: dict[UUID, DocumentLink] = {}
        self.saved_marks: dict[tuple[UUID, UUID, UUID | None, str], ConversationMark] = {}

    async def templates(self, tenant_id: UUID, owner: str | None) -> builtins.list[Template]:
        return [
            t
            for t in self.template_rows.values()
            if t.tenant_id == tenant_id and (owner is None or t.owner == owner)
        ]

    async def template(
        self, tenant_id: UUID, owner: str, key: str, channel: str
    ) -> Template | None:
        return self.template_rows.get((tenant_id, owner, key, channel))

    async def save_template(self, template: Template) -> None:
        ident = (template.tenant_id, template.owner, template.key, template.channel)
        self.template_rows[ident] = template

    async def add_message(self, message: Message) -> None:
        assert message.id not in self.rows
        self.rows[message.id] = message

    async def save_message(self, message: Message) -> None:
        before = self.rows[message.id]
        self.rows[message.id] = replace(
            before,
            status=message.status,
            not_before=message.not_before,
            sent_at=message.sent_at,
            provider_ref=message.provider_ref,
            template_version=message.template_version,
            problem=message.problem,
            asks=message.asks,
            reply_until=message.reply_until,
            allowed_why=message.allowed_why,
            contact_id=message.contact_id or before.contact_id,
            address=message.address or before.address,
            body=message.body or before.body,
        )

    async def get_message(self, tenant_id: UUID, message_id: UUID) -> Message | None:
        found = self.rows.get(message_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def messages(
        self,
        tenant_id: UUID,
        *,
        record_type: str | None = None,
        record_id: UUID | None = None,
        contact_id: UUID | None = None,
        module: str | None = None,
        template_key: str | None = None,
        channel: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[builtins.list[Message], int]:
        found = [
            m
            for m in self.rows.values()
            if m.tenant_id == tenant_id
            and (record_type is None or m.record_type == record_type)
            and (record_id is None or m.record_id == record_id)
            and (contact_id is None or m.contact_id == contact_id)
            and (module is None or m.module == module)
            and (template_key is None or m.template_key == template_key)
            and (channel is None or m.channel == channel)
        ]
        # Newest first; of two at the same time, the one added later first.
        found = sorted(found[::-1], key=lambda m: m.created_at, reverse=True)
        return found[offset : offset + limit], len(found)

    async def due(
        self, tenant_id: UUID, now: datetime, *, module: str | None, words_kept: bool, limit: int
    ) -> builtins.list[Message]:
        found = [
            m
            for m in self.rows.values()
            if m.tenant_id == tenant_id
            and m.status == "scheduled"
            and m.not_before is not None
            and m.not_before <= now
            and bool(m.body) == words_kept
            and (module is None or m.module == module)
        ]
        return sorted(found, key=lambda m: m.not_before or now)[:limit]

    async def by_provider(self, tenant_id: UUID, provider_ref: str) -> Message | None:
        return next(
            (
                m
                for m in self.rows.values()
                if m.tenant_id == tenant_id and provider_ref and m.provider_ref == provider_ref
            ),
            None,
        )

    async def add_attempt(self, attempt: Attempt) -> None:
        assert attempt.message_id in self.rows
        self.events.append(attempt)

    async def attempts(self, tenant_id: UUID, message_id: UUID) -> builtins.list[Attempt]:
        return [a for a in self.events if a.tenant_id == tenant_id and a.message_id == message_id]

    async def inbound_at(
        self, tenant_id: UUID, channel: str, address: str, since: datetime
    ) -> builtins.list[Message]:
        wanted = normal_address(channel, address)
        return sorted(
            (
                m
                for m in self.rows.values()
                if m.tenant_id == tenant_id
                and m.direction == "in"
                and m.channel == channel
                and m.created_at >= since
                and wanted
                and normal_address(m.channel, m.address) == wanted
            ),
            key=lambda m: m.created_at,
            reverse=True,
        )[:50]

    async def marks(
        self,
        tenant_id: UUID,
        user_id: UUID,
        contact_ids: Sequence[UUID],
        numbers: Sequence[str],
    ) -> builtins.list[ConversationMark]:
        found: list[ConversationMark] = []
        for (tenant, user, contact, digits), mark in self.saved_marks.items():
            if tenant != tenant_id or user != user_id:
                continue
            if contact is not None and contact in contact_ids:
                found.append(mark)
            for number in numbers:
                if contact is None and normal_address("text", number) == digits:
                    found.append(replace(mark, number=number))
        return found

    async def save_mark(self, mark: ConversationMark) -> None:
        digits = "" if mark.contact_id else normal_address("text", mark.number)
        key = (mark.tenant_id, mark.user_id, mark.contact_id, digits)
        self.saved_marks[key] = replace(mark, number="")

    async def contacts_at(self, tenant_id: UUID, channel: str, address: str) -> builtins.list[UUID]:
        wanted = normal_address(channel, address)
        found: list[UUID] = []
        for m in sorted(self.rows.values(), key=lambda m: m.created_at, reverse=True):
            if (
                m.tenant_id == tenant_id
                and m.direction == "out"
                and m.contact_id is not None
                and wanted
                and normal_address(m.channel, m.address) == wanted
                and (m.channel in ("text", "voice")) == (channel in ("text", "voice"))
                and m.contact_id not in found
            ):
                found.append(m.contact_id)
        return found

    async def repoint(self, tenant_id: UUID, from_id: UUID, to_id: UUID) -> None:
        for ident, m in list(self.rows.items()):
            if m.tenant_id == tenant_id and m.contact_id == from_id:
                self.rows[ident] = replace(m, contact_id=to_id)

    async def quiet_hours(self, tenant_id: UUID) -> QuietHours | None:
        return self.hours.get(tenant_id)

    async def save_quiet_hours(self, tenant_id: UUID, hours: QuietHours) -> None:
        self.hours[tenant_id] = hours

    async def open_question(
        self, tenant_id: UUID, channel: str, address: str, now: datetime
    ) -> Message | None:
        wanted = normal_address(channel, address)
        found = [
            m
            for m in self.rows.values()
            if m.tenant_id == tenant_id
            and m.direction == "out"
            and m.asks
            and m.answered_by is None
            and m.reply_until is not None
            and m.reply_until > now
            and m.status in ("queued", "sent", "delivered")
            and wanted
            and normal_address(m.channel, m.address) == wanted
        ]
        found = sorted(found[::-1], key=lambda m: m.created_at, reverse=True)
        return found[0] if found else None

    async def mark_answered(self, tenant_id: UUID, question_id: UUID, reply_id: UUID) -> None:
        found = self.rows[question_id]
        if found.answered_by is None:
            self.rows[question_id] = replace(found, answered_by=reply_id)

    async def status_counts(
        self, tenant_id: UUID, record_type: str, record_id: UUID
    ) -> dict[str, int]:
        counts: dict[str, int] = {}
        for m in self.rows.values():
            if m.tenant_id == tenant_id and (m.record_type, m.record_id) == (
                record_type,
                record_id,
            ):
                counts[m.status] = counts.get(m.status, 0) + 1
        return counts

    # broadcasts
    async def add_broadcast(self, broadcast: Broadcast) -> None:
        self.broadcast_rows[broadcast.id] = broadcast

    async def save_broadcast(self, broadcast: Broadcast) -> None:
        self.broadcast_rows[broadcast.id] = broadcast

    async def get_broadcast(self, tenant_id: UUID, broadcast_id: UUID) -> Broadcast | None:
        found = self.broadcast_rows.get(broadcast_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def lock_broadcast(self, tenant_id: UUID, broadcast_id: UUID) -> Broadcast | None:
        return await self.get_broadcast(tenant_id, broadcast_id)

    async def broadcasts(
        self, tenant_id: UUID, *, status: str | None, limit: int, offset: int
    ) -> tuple[builtins.list[Broadcast], int]:
        found = [
            b
            for b in self.broadcast_rows.values()
            if b.tenant_id == tenant_id and (status is None or b.status == status)
        ]
        found.sort(key=lambda b: b.created_at, reverse=True)
        return found[offset : offset + limit], len(found)

    # document links
    async def add_link(self, link: DocumentLink) -> None:
        self.link_rows[link.id] = link

    async def get_link(self, tenant_id: UUID, link_id: UUID) -> DocumentLink | None:
        found = self.link_rows.get(link_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def save_link(self, link: DocumentLink) -> None:
        self.link_rows[link.id] = link

    async def links(
        self,
        tenant_id: UUID,
        *,
        contact_id: UUID | None,
        document_id: UUID | None,
        limit: int,
    ) -> builtins.list[DocumentLink]:
        found = [
            k
            for k in self.link_rows.values()
            if k.tenant_id == tenant_id
            and (contact_id is None or k.contact_id == contact_id)
            and (document_id is None or k.document_id == document_id)
        ]
        return sorted(found, key=lambda k: k.created_at, reverse=True)[:limit]


@dataclass
class FakeDocuments:
    """Documents that belong to contacts, with made-up bytes."""

    owned: dict[UUID, SharedDocument] = field(default_factory=dict[UUID, SharedDocument])

    async def describe(self, tenant_id: UUID, document_id: UUID) -> SharedDocument | None:
        return self.owned.get(document_id)

    async def fetch(self, tenant_id: UUID, document_id: UUID) -> tuple[bytes, str, str]:
        found = self.owned[document_id]
        return b"%PDF-1.4 made up", found.content_type, f"{found.title}.pdf"


@dataclass
class FakeRouter:
    """A module that asked a question: it takes "1" and answers with the next words."""

    seen: list[tuple[Message, Message]] = field(default_factory=list[tuple[Message, Message]])
    reply: str = "Thank you."
    asks: str = ""

    async def answer(self, question: Message, reply: Message) -> ReplyAnswer:
        self.seen.append((question, reply))
        if reply.body.strip() != "1":
            return ReplyAnswer(handled=False, reply="Please reply 1.", asks=question.asks)
        return ReplyAnswer(handled=True, reply=self.reply, asks=self.asks, note="confirmed")


class FixedReach:
    """A contact book that answers the consent gate."""

    def __init__(self, people: dict[UUID, Reach] | None = None) -> None:
        self.people: dict[UUID, Reach] = dict(people or {})

    async def reach(self, tenant_id: UUID, contact_id: UUID) -> Reach:
        return self.people.get(contact_id, Reach(found=False))

    async def set_text_consent(
        self, tenant_id: UUID, contact_id: UUID, agreed: bool, phone: str
    ) -> bool:
        before = self.people.get(contact_id)
        if before is None:
            return False
        after = replace(before, text=agreed, phone=phone if agreed else before.phone)
        self.people[contact_id] = after
        return after != before


@dataclass(frozen=True, slots=True)
class Taken:
    channel: str
    to: str
    body: str
    key: str


@dataclass
class FakeProvider:
    """Takes every message and sends none. `down` makes it fail."""

    taken: list[Taken] = field(default_factory=list[Taken])
    down: bool = False

    def send(self, *, channel: str, to: str, body: str, idempotency_key: str) -> str:
        if self.down:
            raise OutsideSystemError("the provider is down")
        self.taken.append(Taken(channel, to, body, idempotency_key))
        return f"FAKE-{len(self.taken)}"

    def delivery_state(self, message_id: str) -> DeliveryState | None:
        return "queued" if message_id.startswith("FAKE-") else None
