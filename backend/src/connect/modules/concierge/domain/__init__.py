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
from connect.modules.concierge.domain.voice_call import (
    CONSENT_TEXT,
    CONSENT_VERSION,
    VoiceCallRequest,
    opening_line,
    validate_voice_call,
)

__all__ = [
    "CONSENT_TEXT",
    "CONSENT_VERSION",
    "CallDetails",
    "ChatMessage",
    "ConciergeInputError",
    "Lead",
    "LeadDeliveryError",
    "SlidingWindowLimiter",
    "Slot",
    "VoiceCallRequest",
    "find_open_slot",
    "open_slots",
    "opening_line",
    "validate_call_details",
    "validate_history",
    "validate_lead",
    "validate_voice_call",
]
