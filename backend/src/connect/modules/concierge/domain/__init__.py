"""Concierge domain types and rules."""

from connect.modules.concierge.domain.conversation import ChatMessage, validate_history
from connect.modules.concierge.domain.errors import ConciergeInputError, LeadDeliveryError
from connect.modules.concierge.domain.lead import (
    CallDetails,
    Lead,
    validate_call_details,
    validate_lead,
)
from connect.modules.concierge.domain.rate_limit import SlidingWindowLimiter
from connect.modules.concierge.domain.slots import Slot, find_open_slot, open_slots

__all__ = [
    "CallDetails",
    "ChatMessage",
    "ConciergeInputError",
    "Lead",
    "LeadDeliveryError",
    "SlidingWindowLimiter",
    "Slot",
    "find_open_slot",
    "open_slots",
    "validate_call_details",
    "validate_history",
    "validate_lead",
]
