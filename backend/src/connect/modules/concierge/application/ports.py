"""Ports the concierge use cases depend on."""

from typing import Literal, Protocol
from uuid import UUID

from connect.modules.concierge.domain.lead import CallDetails, Lead
from connect.modules.concierge.domain.slots import Slot

LeadSource = Literal["chat", "contact_form"]


class LeadNotifier(Protocol):
    """Tells the team. Raises `LeadDeliveryError` when it cannot."""

    def lead_received(self, *, reference: UUID, source: LeadSource, lead: Lead) -> None: ...

    def call_requested(self, *, reference: UUID, slot: Slot, details: CallDetails) -> None: ...
