"""Templates, messages, their attempts and the quiet hours in the tenant's database.

Moved from Intake's store in wave 2, step 1. Intake kept no words and no address with a
message, so every row written before the move opens unchanged: its sealed columns are
empty. The address and the words sealed now are bound to "messaging_messages"; a keyed
fingerprint of the address (digits of a number, a lower-case email) finds who a reply came
from without opening every row.
"""

from __future__ import annotations

import builtins
from collections.abc import Sequence
from datetime import datetime
from typing import Any, cast
from uuid import UUID, uuid4

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.messaging.domain.broadcasts import (
    BROADCAST_STATUSES,
    Broadcast,
    BroadcastStatus,
)
from connect.modules.messaging.domain.conversations import ConversationMark
from connect.modules.messaging.domain.links import DocumentLink
from connect.modules.messaging.domain.messages import (
    CHANNELS,
    STATUSES,
    Attempt,
    Channel,
    Message,
    QuietHours,
    Source,
    Status,
    normal_address,
)
from connect.modules.messaging.domain.templates import PURPOSES, Purpose, Template
from connect.modules.messaging.infrastructure.models import (
    MessagingAttemptRow,
    MessagingBroadcastRow,
    MessagingConversationMarkRow,
    MessagingDocumentLinkRow,
    MessagingMessageRow,
    MessagingSettingsRow,
    MessagingTemplateRow,
)
from connect.platform.persistence.field_keys import field_cipher
from connect.platform.security.field_crypto import FieldCipher, place

_SEALED_AT = "messaging_messages"


def _mark(row: MessagingConversationMarkRow, number: str) -> ConversationMark:
    return ConversationMark(
        tenant_id=row.tenant_id,
        user_id=row.user_id,
        contact_id=row.contact_id,
        number=number,
        updated_at=row.updated_at,
        unread=row.unread,
        archived=row.archived,
        favourite=row.favourite,
    )


_CHANNELS: dict[str, Channel] = {channel: channel for channel in CHANNELS}
_STATUSES: dict[str, Status] = {status: status for status in STATUSES}
_PURPOSES: dict[str, Purpose] = {purpose: purpose for purpose in PURPOSES}
_SOURCES: dict[str, Source] = {
    "person": "person",
    "intake": "intake",
    "legacy": "legacy",
    "messaging": "messaging",
}


def _address_print(cipher: FieldCipher, channel: str, address: str) -> bytes | None:
    plain = normal_address(channel, address)
    if not plain:
        return None
    return cipher.lookup(plain, _purpose(channel))


def _purpose(channel: str) -> bytes:
    # A number is the same number for a text and a call.
    return b"messaging.address." + (b"phone" if channel in ("text", "voice") else b"email")


def _template(row: MessagingTemplateRow) -> Template:
    return Template(
        tenant_id=row.tenant_id,
        owner=row.owner,
        key=row.key,
        channel=row.channel,
        body=row.body,
        version=row.version,
        updated_at=row.updated_at,
        updated_by=row.updated_by,
        source="legacy"
        if row.source == "legacy"
        else "intake"
        if row.source == "intake"
        else "person",
        legacy_id=row.legacy_id,
    )


def _broadcast_values(broadcast: Broadcast) -> dict[str, Any]:
    return {
        "id": broadcast.id,
        "tenant_id": broadcast.tenant_id,
        "name": broadcast.name,
        "body": broadcast.body,
        "purpose": broadcast.purpose,
        "contact_ids": list(broadcast.contact_ids),
        "status": broadcast.status,
        "created_at": broadcast.created_at,
        "created_by": broadcast.created_by,
        "updated_at": broadcast.updated_at,
        "updated_by": broadcast.updated_by,
        "approved_at": broadcast.approved_at,
        "approved_by": broadcast.approved_by,
        "cancelled_at": broadcast.cancelled_at,
        "cancelled_by": broadcast.cancelled_by,
        "cancel_reason": broadcast.cancel_reason,
    }


def _broadcast(row: MessagingBroadcastRow) -> Broadcast:
    return Broadcast(
        id=row.id,
        tenant_id=row.tenant_id,
        name=row.name,
        body=row.body,
        purpose="marketing" if row.purpose == "marketing" else "care",
        contact_ids=tuple(row.contact_ids),
        status=_BROADCAST_STATUSES.get(row.status, "draft"),
        created_at=row.created_at,
        created_by=row.created_by,
        updated_at=row.updated_at,
        updated_by=row.updated_by,
        approved_at=row.approved_at,
        approved_by=row.approved_by,
        cancelled_at=row.cancelled_at,
        cancelled_by=row.cancelled_by,
        cancel_reason=row.cancel_reason,
    )


_BROADCAST_STATUSES: dict[str, BroadcastStatus] = {s: s for s in BROADCAST_STATUSES}


def _link_values(link: DocumentLink) -> dict[str, Any]:
    return {
        "id": link.id,
        "tenant_id": link.tenant_id,
        "document_id": link.document_id,
        "contact_id": link.contact_id,
        "message_id": link.message_id,
        "created_at": link.created_at,
        "created_by": link.created_by,
        "expires_at": link.expires_at,
        "revoked_at": link.revoked_at,
        "revoked_by": link.revoked_by,
        "opened": link.opened,
        "last_opened_at": link.last_opened_at,
        "shared_link_id": link.shared_link_id,
    }


def _link(row: MessagingDocumentLinkRow) -> DocumentLink:
    return DocumentLink(
        id=row.id,
        tenant_id=row.tenant_id,
        document_id=row.document_id,
        contact_id=row.contact_id,
        message_id=row.message_id,
        created_at=row.created_at,
        created_by=row.created_by,
        expires_at=row.expires_at,
        revoked_at=row.revoked_at,
        revoked_by=row.revoked_by,
        opened=row.opened,
        last_opened_at=row.last_opened_at,
        shared_link_id=row.shared_link_id,
    )


class SqlMessagingStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def _cipher(self) -> FieldCipher:
        return await field_cipher(self._session)

    # ---- templates ----------------------------------------------------------------------

    async def templates(self, tenant_id: UUID, owner: str | None) -> builtins.list[Template]:
        statement = select(MessagingTemplateRow).where(MessagingTemplateRow.tenant_id == tenant_id)
        if owner is not None:
            statement = statement.where(MessagingTemplateRow.owner == owner)
        rows = await self._session.scalars(statement.execution_options(populate_existing=True))
        return [_template(row) for row in rows]

    async def template(
        self, tenant_id: UUID, owner: str, key: str, channel: str
    ) -> Template | None:
        row = await self._session.scalar(
            select(MessagingTemplateRow)
            .where(
                MessagingTemplateRow.tenant_id == tenant_id,
                MessagingTemplateRow.owner == owner,
                MessagingTemplateRow.key == key,
                MessagingTemplateRow.channel == channel,
            )
            .execution_options(populate_existing=True)
        )
        return _template(row) if row is not None else None

    async def save_template(self, template: Template) -> None:
        values = {
            "body": template.body,
            "version": template.version,
            "updated_at": template.updated_at,
            "updated_by": template.updated_by,
            "source": template.source,
        }
        await self._session.execute(
            insert(MessagingTemplateRow)
            .values(
                tenant_id=template.tenant_id,
                owner=template.owner,
                key=template.key,
                channel=template.channel,
                legacy_id=template.legacy_id,
                **values,
            )
            .on_conflict_do_update(
                index_elements=["tenant_id", "owner", "key", "channel"], set_=values
            )
        )

    # ---- messages -----------------------------------------------------------------------

    async def _message(self, row: MessagingMessageRow) -> Message:
        address = body = ""
        if row.address_sealed is not None or row.body_sealed is not None:
            cipher = await self._cipher()
            if row.address_sealed is not None:
                address = cipher.open(
                    bytes(row.address_sealed), place(_SEALED_AT, "address", row.id)
                )
            if row.body_sealed is not None:
                body = cipher.open(bytes(row.body_sealed), place(_SEALED_AT, "body", row.id))
        return Message(
            id=row.id,
            tenant_id=row.tenant_id,
            channel=_CHANNELS.get(row.channel, "text"),
            status=_STATUSES.get(row.status, "failed"),
            created_at=row.created_at,
            direction="in" if row.direction == "in" else "out",
            record_type=row.record_type,
            record_id=row.record_id,
            contact_id=row.contact_id,
            address=address,
            audience=row.audience,
            purpose=_PURPOSES.get(row.purpose, "care"),
            module=row.module,
            employee=row.employee,
            template_key=row.template_key,
            template_version=row.template_version,
            not_before=row.not_before,
            sent_at=row.sent_at,
            provider_ref=row.provider_ref,
            attempt=row.attempt,
            final=row.final,
            key=row.key,
            sent_by=row.sent_by,
            problem=row.problem,
            body=body,
            source=_SOURCES.get(row.source, "intake"),
            legacy_id=row.legacy_id,
            asks=row.asks,
            reply_until=row.reply_until,
            answered_by=row.answered_by,
            answer_of=row.answer_of,
            routed_to=row.routed_to,
            allowed_why=row.allowed_why,
            consent_purpose=row.consent_purpose,
            ai_voice=row.ai_voice,
            recorded=row.recorded,
        )

    async def _sealed(self, message: Message) -> dict[str, Any]:
        """The sealed address, its fingerprint and the sealed words, for those the message
        carries."""
        values: dict[str, Any] = {}
        if not message.address and not message.body:
            return values
        cipher = await self._cipher()
        if message.address:
            values["address_sealed"] = cipher.seal(
                message.address, place(_SEALED_AT, "address", message.id)
            )
            values["address_hash"] = _address_print(cipher, message.channel, message.address)
        if message.body:
            values["body_sealed"] = cipher.seal(message.body, place(_SEALED_AT, "body", message.id))
        return values

    def _moving(self, message: Message) -> dict[str, Any]:
        return {
            "status": message.status,
            "not_before": message.not_before,
            "sent_at": message.sent_at,
            "provider_ref": message.provider_ref,
            "template_version": message.template_version,
            "problem": message.problem[:500],
            "asks": message.asks,
            "reply_until": message.reply_until,
            "allowed_why": message.allowed_why[:500],
        }

    async def add_message(self, message: Message) -> None:
        self._session.add(
            MessagingMessageRow(
                id=message.id,
                tenant_id=message.tenant_id,
                direction=message.direction,
                record_type=message.record_type,
                record_id=message.record_id,
                contact_id=message.contact_id,
                audience=message.audience,
                channel=message.channel,
                purpose=message.purpose,
                module=message.module,
                employee=message.employee,
                template_key=message.template_key,
                created_at=message.created_at,
                attempt=message.attempt,
                final=message.final,
                key=message.key,
                sent_by=message.sent_by,
                source=message.source,
                legacy_id=message.legacy_id,
                answered_by=message.answered_by,
                answer_of=message.answer_of,
                routed_to=message.routed_to,
                consent_purpose=message.consent_purpose,
                ai_voice=message.ai_voice,
                recorded=message.recorded,
                **self._moving(message),
                **await self._sealed(message),
            )
        )
        await self._session.flush()

    async def save_message(self, message: Message) -> None:
        values = self._moving(message) | await self._sealed(message)
        if message.contact_id is not None:
            values["contact_id"] = message.contact_id
        await self._session.execute(
            update(MessagingMessageRow)
            .where(
                MessagingMessageRow.id == message.id,
                MessagingMessageRow.tenant_id == message.tenant_id,
            )
            .values(**values)
        )

    async def get_message(self, tenant_id: UUID, message_id: UUID) -> Message | None:
        row = await self._session.scalar(
            select(MessagingMessageRow)
            .where(MessagingMessageRow.id == message_id, MessagingMessageRow.tenant_id == tenant_id)
            .execution_options(populate_existing=True)
        )
        return await self._message(row) if row is not None else None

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
        where: list[Any] = [MessagingMessageRow.tenant_id == tenant_id]
        if record_type is not None:
            where.append(MessagingMessageRow.record_type == record_type)
        if record_id is not None:
            where.append(MessagingMessageRow.record_id == record_id)
        if contact_id is not None:
            where.append(MessagingMessageRow.contact_id == contact_id)
        if module is not None:
            where.append(MessagingMessageRow.module == module)
        if template_key is not None:
            where.append(MessagingMessageRow.template_key == template_key)
        if channel is not None:
            where.append(MessagingMessageRow.channel == channel)
        total = await self._session.scalar(
            select(func.count()).select_from(MessagingMessageRow).where(*where)
        )
        rows = await self._session.scalars(
            select(MessagingMessageRow)
            .where(*where)
            .order_by(MessagingMessageRow.created_at.desc(), MessagingMessageRow.id)
            .limit(limit)
            .offset(offset)
            .execution_options(populate_existing=True)
        )
        return [await self._message(row) for row in rows], int(total or 0)

    async def due(
        self, tenant_id: UUID, now: datetime, *, module: str | None, words_kept: bool, limit: int
    ) -> builtins.list[Message]:
        statement = select(MessagingMessageRow).where(
            MessagingMessageRow.tenant_id == tenant_id,
            MessagingMessageRow.status == "scheduled",
            MessagingMessageRow.not_before <= now,
            MessagingMessageRow.body_sealed.is_not(None)
            if words_kept
            else MessagingMessageRow.body_sealed.is_(None),
        )
        if module is not None:
            statement = statement.where(MessagingMessageRow.module == module)
        rows = await self._session.scalars(
            statement.order_by(MessagingMessageRow.not_before)
            .limit(limit)
            .execution_options(populate_existing=True)
        )
        return [await self._message(row) for row in rows]

    async def by_provider(self, tenant_id: UUID, provider_ref: str) -> Message | None:
        row = await self._session.scalar(
            select(MessagingMessageRow)
            .where(
                MessagingMessageRow.tenant_id == tenant_id,
                MessagingMessageRow.provider_ref == provider_ref,
            )
            .limit(1)
            .execution_options(populate_existing=True)
        )
        return await self._message(row) if row is not None else None

    async def add_attempt(self, attempt: Attempt) -> None:
        self._session.add(
            MessagingAttemptRow(
                id=attempt.id,
                tenant_id=attempt.tenant_id,
                message_id=attempt.message_id,
                at=attempt.at,
                status=attempt.status,
                provider_ref=attempt.provider_ref,
                problem=attempt.problem[:500],
                by_user=attempt.by,
            )
        )
        await self._session.flush()

    async def attempts(self, tenant_id: UUID, message_id: UUID) -> builtins.list[Attempt]:
        rows = await self._session.scalars(
            select(MessagingAttemptRow)
            .where(
                MessagingAttemptRow.tenant_id == tenant_id,
                MessagingAttemptRow.message_id == message_id,
            )
            .order_by(MessagingAttemptRow.at, MessagingAttemptRow.id)
        )
        return [
            Attempt(
                id=row.id,
                tenant_id=row.tenant_id,
                message_id=row.message_id,
                at=row.at,
                status=_STATUSES.get(row.status, "failed"),
                provider_ref=row.provider_ref,
                problem=row.problem,
                by=row.by_user,
            )
            for row in rows
        ]

    async def contacts_at(self, tenant_id: UUID, channel: str, address: str) -> builtins.list[UUID]:
        plain = normal_address(channel, address)
        if not plain:
            return []
        cipher = await self._cipher()
        rows = await self._session.execute(
            select(MessagingMessageRow.contact_id, func.max(MessagingMessageRow.created_at))
            .where(
                MessagingMessageRow.tenant_id == tenant_id,
                MessagingMessageRow.direction == "out",
                MessagingMessageRow.contact_id.is_not(None),
                MessagingMessageRow.address_hash.in_(cipher.lookups(plain, _purpose(channel))),
            )
            .group_by(MessagingMessageRow.contact_id)
            .order_by(func.max(MessagingMessageRow.created_at).desc())
            .limit(25)
        )
        return [cast(UUID, contact_id) for contact_id, _at in rows]

    async def repoint(self, tenant_id: UUID, from_id: UUID, to_id: UUID) -> None:
        await self._session.execute(
            update(MessagingMessageRow)
            .where(
                MessagingMessageRow.tenant_id == tenant_id,
                MessagingMessageRow.contact_id == from_id,
            )
            .values(contact_id=to_id)
        )

    # ---- questions and their answers ----------------------------------------------------

    async def open_question(
        self, tenant_id: UUID, channel: str, address: str, now: datetime
    ) -> Message | None:
        plain = normal_address(channel, address)
        if not plain:
            return None
        cipher = await self._cipher()
        row = await self._session.scalar(
            select(MessagingMessageRow)
            .where(
                MessagingMessageRow.tenant_id == tenant_id,
                MessagingMessageRow.direction == "out",
                MessagingMessageRow.asks != "",
                MessagingMessageRow.answered_by.is_(None),
                MessagingMessageRow.reply_until > now,
                MessagingMessageRow.status.in_(("queued", "sent", "delivered")),
                MessagingMessageRow.address_hash.in_(cipher.lookups(plain, _purpose(channel))),
            )
            .order_by(MessagingMessageRow.created_at.desc(), MessagingMessageRow.id)
            .limit(1)
            .execution_options(populate_existing=True)
        )
        return await self._message(row) if row is not None else None

    async def inbound_at(
        self, tenant_id: UUID, channel: str, address: str, since: datetime
    ) -> builtins.list[Message]:
        plain = normal_address(channel, address)
        if not plain:
            return []
        cipher = await self._cipher()
        rows = await self._session.scalars(
            select(MessagingMessageRow)
            .where(
                MessagingMessageRow.tenant_id == tenant_id,
                MessagingMessageRow.direction == "in",
                MessagingMessageRow.channel == channel,
                MessagingMessageRow.created_at >= since,
                MessagingMessageRow.address_hash.in_(cipher.lookups(plain, _purpose(channel))),
            )
            .order_by(MessagingMessageRow.created_at.desc(), MessagingMessageRow.id)
            .limit(50)
            .execution_options(populate_existing=True)
        )
        return [await self._message(row) for row in rows]

    async def marks(
        self,
        tenant_id: UUID,
        user_id: UUID,
        contact_ids: Sequence[UUID],
        numbers: Sequence[str],
    ) -> builtins.list[ConversationMark]:
        found: list[ConversationMark] = []
        base = (
            MessagingConversationMarkRow.tenant_id == tenant_id,
            MessagingConversationMarkRow.user_id == user_id,
        )
        if contact_ids:
            rows = await self._session.scalars(
                select(MessagingConversationMarkRow).where(
                    *base, MessagingConversationMarkRow.contact_id.in_(list(contact_ids))
                )
            )
            found.extend(_mark(row, "") for row in rows)
        if numbers:
            cipher = await self._cipher()
            by_print: dict[bytes, str] = {}
            for number in numbers:
                plain = normal_address("text", number)
                for fingerprint in cipher.lookups(plain, _purpose("text")):
                    by_print[fingerprint] = number
            rows = await self._session.scalars(
                select(MessagingConversationMarkRow).where(
                    *base, MessagingConversationMarkRow.address_hash.in_(list(by_print))
                )
            )
            found.extend(_mark(row, by_print[bytes(row.address_hash or b"")]) for row in rows)
        return found

    async def save_mark(self, mark: ConversationMark) -> None:
        where: list[Any] = [
            MessagingConversationMarkRow.tenant_id == mark.tenant_id,
            MessagingConversationMarkRow.user_id == mark.user_id,
        ]
        fingerprint: bytes | None = None
        if mark.contact_id is not None:
            where.append(MessagingConversationMarkRow.contact_id == mark.contact_id)
        else:
            cipher = await self._cipher()
            plain = normal_address("text", mark.number)
            fingerprint = cipher.lookup(plain, _purpose("text"))
            where.append(
                MessagingConversationMarkRow.address_hash.in_(
                    cipher.lookups(plain, _purpose("text"))
                )
            )
        row = await self._session.scalar(select(MessagingConversationMarkRow).where(*where))
        if row is None:
            row = MessagingConversationMarkRow(
                id=uuid4(),
                tenant_id=mark.tenant_id,
                user_id=mark.user_id,
                contact_id=mark.contact_id,
                address_hash=fingerprint,
            )
            self._session.add(row)
        row.unread = mark.unread
        row.archived = mark.archived
        row.favourite = mark.favourite
        row.updated_at = mark.updated_at
        await self._session.flush()

    async def mark_answered(self, tenant_id: UUID, question_id: UUID, reply_id: UUID) -> None:
        await self._session.execute(
            update(MessagingMessageRow)
            .where(
                MessagingMessageRow.tenant_id == tenant_id,
                MessagingMessageRow.id == question_id,
                MessagingMessageRow.answered_by.is_(None),
            )
            .values(answered_by=reply_id)
        )

    async def status_counts(
        self, tenant_id: UUID, record_type: str, record_id: UUID
    ) -> dict[str, int]:
        rows = await self._session.execute(
            select(MessagingMessageRow.status, func.count())
            .where(
                MessagingMessageRow.tenant_id == tenant_id,
                MessagingMessageRow.record_type == record_type,
                MessagingMessageRow.record_id == record_id,
            )
            .group_by(MessagingMessageRow.status)
        )
        return {str(status): int(count) for status, count in rows}

    # ---- broadcasts ---------------------------------------------------------------------

    async def add_broadcast(self, broadcast: Broadcast) -> None:
        self._session.add(MessagingBroadcastRow(**_broadcast_values(broadcast)))
        await self._session.flush()

    async def save_broadcast(self, broadcast: Broadcast) -> None:
        values = _broadcast_values(broadcast)
        values.pop("id")
        values.pop("tenant_id")
        await self._session.execute(
            update(MessagingBroadcastRow)
            .where(
                MessagingBroadcastRow.id == broadcast.id,
                MessagingBroadcastRow.tenant_id == broadcast.tenant_id,
            )
            .values(**values)
        )

    async def get_broadcast(self, tenant_id: UUID, broadcast_id: UUID) -> Broadcast | None:
        row = await self._session.scalar(
            select(MessagingBroadcastRow)
            .where(
                MessagingBroadcastRow.tenant_id == tenant_id,
                MessagingBroadcastRow.id == broadcast_id,
            )
            .execution_options(populate_existing=True)
        )
        return _broadcast(row) if row is not None else None

    async def lock_broadcast(self, tenant_id: UUID, broadcast_id: UUID) -> Broadcast | None:
        row = await self._session.scalar(
            select(MessagingBroadcastRow)
            .where(
                MessagingBroadcastRow.tenant_id == tenant_id,
                MessagingBroadcastRow.id == broadcast_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return _broadcast(row) if row is not None else None

    async def broadcasts(
        self, tenant_id: UUID, *, status: str | None, limit: int, offset: int
    ) -> tuple[builtins.list[Broadcast], int]:
        where: list[Any] = [MessagingBroadcastRow.tenant_id == tenant_id]
        if status is not None:
            where.append(MessagingBroadcastRow.status == status)
        total = await self._session.scalar(
            select(func.count()).select_from(MessagingBroadcastRow).where(*where)
        )
        rows = await self._session.scalars(
            select(MessagingBroadcastRow)
            .where(*where)
            .order_by(MessagingBroadcastRow.created_at.desc(), MessagingBroadcastRow.id)
            .limit(limit)
            .offset(offset)
            .execution_options(populate_existing=True)
        )
        return [_broadcast(row) for row in rows], int(total or 0)

    # ---- document links -----------------------------------------------------------------

    async def add_link(self, link: DocumentLink) -> None:
        self._session.add(MessagingDocumentLinkRow(**_link_values(link)))
        await self._session.flush()

    async def get_link(self, tenant_id: UUID, link_id: UUID) -> DocumentLink | None:
        row = await self._session.scalar(
            select(MessagingDocumentLinkRow)
            .where(
                MessagingDocumentLinkRow.tenant_id == tenant_id,
                MessagingDocumentLinkRow.id == link_id,
            )
            .execution_options(populate_existing=True)
        )
        return _link(row) if row is not None else None

    async def save_link(self, link: DocumentLink) -> None:
        await self._session.execute(
            update(MessagingDocumentLinkRow)
            .where(
                MessagingDocumentLinkRow.tenant_id == link.tenant_id,
                MessagingDocumentLinkRow.id == link.id,
            )
            .values(
                message_id=link.message_id,
                revoked_at=link.revoked_at,
                revoked_by=link.revoked_by,
                opened=link.opened,
                last_opened_at=link.last_opened_at,
            )
        )

    async def links(
        self,
        tenant_id: UUID,
        *,
        contact_id: UUID | None,
        document_id: UUID | None,
        limit: int,
    ) -> builtins.list[DocumentLink]:
        statement = select(MessagingDocumentLinkRow).where(
            MessagingDocumentLinkRow.tenant_id == tenant_id
        )
        if contact_id is not None:
            statement = statement.where(MessagingDocumentLinkRow.contact_id == contact_id)
        if document_id is not None:
            statement = statement.where(MessagingDocumentLinkRow.document_id == document_id)
        rows = await self._session.scalars(
            statement.order_by(MessagingDocumentLinkRow.created_at.desc())
            .limit(limit)
            .execution_options(populate_existing=True)
        )
        return [_link(row) for row in rows]

    # ---- settings -----------------------------------------------------------------------

    async def quiet_hours(self, tenant_id: UUID) -> QuietHours | None:
        row = await self._session.scalar(
            select(MessagingSettingsRow)
            .where(MessagingSettingsRow.tenant_id == tenant_id)
            .execution_options(populate_existing=True)
        )
        if row is None:
            return None
        return QuietHours(
            start=row.quiet_start,
            end=row.quiet_end,
            keyword_replies=row.keyword_replies,
            updated_at=row.updated_at,
            updated_by=row.updated_by,
        )

    async def save_quiet_hours(self, tenant_id: UUID, hours: QuietHours) -> None:
        values = {
            "quiet_start": hours.start,
            "quiet_end": hours.end,
            "keyword_replies": hours.keyword_replies,
            "updated_at": hours.updated_at,
            "updated_by": hours.updated_by,
        }
        await self._session.execute(
            insert(MessagingSettingsRow)
            .values(tenant_id=tenant_id, **values)
            .on_conflict_do_update(index_elements=["tenant_id"], set_=values)
        )
