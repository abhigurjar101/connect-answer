"""What the messaging use cases need from storage and from the modules around them.

Whether a contact may be reached (on file, active, not merged, not do-not-contact, consent
per channel) is kept by `contacts`; the default branch's time zone by `tenants`. The host
wires both ports, so messaging imports no other module. The text and email provider is a
port of `connect.integrations`.
"""

from __future__ import annotations

import builtins
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

from connect.modules.messaging.domain.broadcasts import Broadcast
from connect.modules.messaging.domain.contact_times import ContactTimes
from connect.modules.messaging.domain.conversations import ConversationMark
from connect.modules.messaging.domain.links import DocumentLink
from connect.modules.messaging.domain.messages import (
    Attempt,
    GateAnswer,
    Message,
    QuietHours,
    Reach,
    ReplyAnswer,
)
from connect.modules.messaging.domain.templates import Template


class MessagingStore(Protocol):
    # ---- templates
    async def templates(self, tenant_id: UUID, owner: str | None) -> builtins.list[Template]:
        """The client's saved wording, of one owner or of all."""
        ...

    async def template(
        self, tenant_id: UUID, owner: str, key: str, channel: str
    ) -> Template | None: ...

    async def save_template(self, template: Template) -> None:
        """Add the wording or replace the one kept for its owner, key and channel."""
        ...

    # ---- messages
    async def add_message(self, message: Message) -> None:
        """Seals the address and, when given, the words."""
        ...

    async def save_message(self, message: Message) -> None:
        """Writes the status, the not-before and sent times, the provider's reference, the
        template version and the problem; the contact, the address and the words only when
        the message carries them."""
        ...

    async def get_message(self, tenant_id: UUID, message_id: UUID) -> Message | None: ...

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
        """Newest first, and how many fit in all."""
        ...

    async def due(
        self, tenant_id: UUID, now: datetime, *, module: str | None, words_kept: bool, limit: int
    ) -> builtins.list[Message]:
        """Scheduled messages whose time has come, the earliest first. `words_kept` picks
        those messaging sends itself (their words are kept) or those their module writes
        again (no words)."""
        ...

    async def by_provider(self, tenant_id: UUID, provider_ref: str) -> Message | None: ...

    async def add_attempt(self, attempt: Attempt) -> None: ...

    async def attempts(self, tenant_id: UUID, message_id: UUID) -> builtins.list[Attempt]:
        """Oldest first."""
        ...

    async def contacts_at(self, tenant_id: UUID, channel: str, address: str) -> builtins.list[UUID]:
        """The contacts messages went to at this address, the most recent first."""
        ...

    async def inbound_at(
        self, tenant_id: UUID, channel: str, address: str, since: datetime
    ) -> builtins.list[Message]:
        """What came in from this address since then, newest first (at most 50)."""
        ...

    # ---- a person's marks on texting conversations
    async def marks(
        self,
        tenant_id: UUID,
        user_id: UUID,
        contact_ids: Sequence[UUID],
        numbers: Sequence[str],
    ) -> builtins.list[ConversationMark]:
        """The person's marks on these contacts' and numbers' conversations; a number's
        mark carries the number as asked."""
        ...

    async def save_mark(self, mark: ConversationMark) -> None: ...

    async def repoint(self, tenant_id: UUID, from_id: UUID, to_id: UUID) -> None:
        """Every message of contact `from_id` now names `to_id`."""
        ...

    # ---- questions and their answers
    async def open_question(
        self, tenant_id: UUID, channel: str, address: str, now: datetime
    ) -> Message | None:
        """The newest message out to this address that asks a question, went (queued,
        sent or delivered), is not answered yet and still takes a reply at `now`."""
        ...

    async def mark_answered(self, tenant_id: UUID, question_id: UUID, reply_id: UUID) -> None:
        """The question is answered by this reply; only one reply ever answers it."""
        ...

    async def status_counts(
        self, tenant_id: UUID, record_type: str, record_id: UUID
    ) -> dict[str, int]:
        """How many of a record's messages are in each status."""
        ...

    # ---- settings
    async def quiet_hours(self, tenant_id: UUID) -> QuietHours | None: ...

    async def save_quiet_hours(self, tenant_id: UUID, hours: QuietHours) -> None: ...


class ContactConsent(Protocol):
    """What `contacts` says about reaching a person, and the text consent a reply changes."""

    async def reach(self, tenant_id: UUID, contact_id: UUID) -> Reach:
        """The record as stored: a merged one says so, it is not followed."""
        ...

    async def set_text_consent(
        self, tenant_id: UUID, contact_id: UUID, agreed: bool, phone: str
    ) -> bool:
        """Turn the contact's consent to texts on or off, for this number when on. True when
        it changed."""
        ...


class ChannelRule(Protocol):
    """The shared "allowed channels" rule, answered by `contacts` (consent and do not
    contact, per channel). The host wires it; without it messaging uses its own copy of
    the consent check."""

    async def refusal(
        self, tenant_id: UUID, contact_id: UUID, *, purpose: str, channel: str, address: str
    ) -> str:
        """Why the message may not go, or "" when it may."""
        ...


class ConsentRule(Protocol):
    """Contact permission, answered by `contacts`: the same "allowed channels" rule as
    `ChannelRule` (its refusals word for word), then the consent events per channel and
    purpose, the organization's outbound setting and, for a call, the AI-voice and
    recording agreements. It also says why a message may go, which is kept on the message.
    The host wires it; without it messaging uses `ChannelRule` or its own copy."""

    async def verdict(
        self,
        tenant_id: UUID,
        contact_id: UUID,
        *,
        purpose: str,
        channel: str,
        address: str,
        consent_purpose: str,
        ai_voice: bool,
        recorded: bool,
    ) -> GateAnswer: ...


class BranchZone(Protocol):
    async def time_zone(self, tenant_id: UUID) -> str:
        """The default branch's time zone, or "" when none is set."""
        ...


class ReplyRouter(Protocol):
    """The module that asked a question, given the reply that answers it. The host wires
    one per module (resupply's), so messaging imports none of them."""

    async def answer(self, question: Message, reply: Message) -> ReplyAnswer: ...


class ContactTimesStore(Protocol):
    """When each contact prefers to be texted or called."""

    async def contact_times(self, tenant_id: UUID, contact_id: UUID) -> ContactTimes | None: ...

    async def save_contact_times(self, tenant_id: UUID, times: ContactTimes) -> None: ...

    async def clear_contact_times(self, tenant_id: UUID, contact_id: UUID) -> None: ...


class BroadcastStore(Protocol):
    async def add_broadcast(self, broadcast: Broadcast) -> None: ...

    async def save_broadcast(self, broadcast: Broadcast) -> None: ...

    async def get_broadcast(self, tenant_id: UUID, broadcast_id: UUID) -> Broadcast | None: ...

    async def lock_broadcast(self, tenant_id: UUID, broadcast_id: UUID) -> Broadcast | None: ...

    async def broadcasts(
        self, tenant_id: UUID, *, status: str | None, limit: int, offset: int
    ) -> tuple[builtins.list[Broadcast], int]:
        """Newest first, and how many fit in all."""
        ...


class LinkStore(Protocol):
    async def add_link(self, link: DocumentLink) -> None: ...

    async def get_link(self, tenant_id: UUID, link_id: UUID) -> DocumentLink | None: ...

    async def save_link(self, link: DocumentLink) -> None:
        """Writes the message, whether it was taken back, and how often it was opened."""
        ...

    async def links(
        self,
        tenant_id: UUID,
        *,
        contact_id: UUID | None,
        document_id: UUID | None,
        limit: int,
    ) -> builtins.list[DocumentLink]:
        """Newest first."""
        ...


@dataclass(frozen=True, slots=True)
class SharedDocument:
    """What messaging reads of a document it sends a link to, kept by `documents`."""

    id: UUID
    title: str
    content_type: str
    active: bool
    contact_ids: frozenset[UUID]
    """The contacts the document belongs to or is linked to."""


class DocumentFiles(Protocol):
    async def describe(self, tenant_id: UUID, document_id: UUID) -> SharedDocument | None: ...

    async def fetch(self, tenant_id: UUID, document_id: UUID) -> tuple[bytes, str, str]:
        """The bytes of the version in force, its content type and a file name."""
        ...


class SharedLinks(Protocol):
    """The platform's shared secure-link service (in `portal`): a token kept only as a
    hash, with an end, withdrawable, counted when opened."""

    async def issue(
        self, tenant_id: UUID, *, contact_id: UUID, link_id: UUID, days: int, by: UUID
    ) -> tuple[UUID, str, datetime]:
        """A link for a document link record: its id, the token (once), and its end."""
        ...

    async def open(self, tenant_id: UUID, token: str) -> UUID:
        """The document link record a working token is for. Raises `NotFoundError`."""
        ...

    async def withdraw(self, tenant_id: UUID, by: UUID, shared_link_id: UUID) -> None: ...
