"""Ports the concierge use cases depend on."""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from connect.modules.concierge.domain.lead import CallDetails, Lead
from connect.modules.concierge.domain.slots import Slot

LeadSource = Literal["chat", "contact_form"]
VoiceCallStatus = Literal["requested", "placed", "failed"]


class LeadNotifier(Protocol):
    """Tells the team. Raises `LeadDeliveryError` when it cannot."""

    def lead_received(self, *, reference: UUID, source: LeadSource, lead: Lead) -> None: ...

    def call_requested(self, *, reference: UUID, slot: Slot, details: CallDetails) -> None: ...

    def voice_call_requested(
        self,
        *,
        reference: UUID,
        first_name: str,
        phone: str,
    ) -> None: ...


@dataclass(frozen=True, slots=True)
class VoiceCallRecord:
    """One request for the assistant to call a visitor, and the consent behind it.

    `client_hash` is a one-way hash of the visitor's address, so abuse can be traced
    to a source without keeping the address itself.
    """

    id: UUID
    phone: str
    first_name: str
    consent_version: str
    consented_at: datetime
    client_hash: str


class VoiceCallLog(Protocol):
    """Durable record of voice call requests. Failed attempts don't count against limits."""

    async def add(self, record: VoiceCallRecord) -> None: ...

    async def mark_placed(self, *, reference: UUID, provider_call_id: str) -> None: ...

    async def mark_failed(self, *, reference: UUID, reason: str) -> None: ...

    async def count_for_phone_since(self, phone: str, since: datetime) -> int: ...

    async def count_since(self, since: datetime) -> int: ...


LeadRecordSource = Literal["contact_form", "chat", "call_booking", "voice_call"]


@dataclass(frozen=True, slots=True)
class LeadRecord:
    """A lead as saved. `id` is the reference that appears in the team email."""

    id: UUID
    created_at: datetime
    source: LeadRecordSource
    name: str
    email: str
    phone: str
    company: str
    interest: str
    message: str


class LeadStore(Protocol):
    """Durable list of leads. Raises `LeadStorageError` when it cannot save or update."""

    async def add(self, record: LeadRecord) -> None: ...

    async def mark_notified(self, *, reference: UUID, at: datetime) -> None: ...
