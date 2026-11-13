"""Hands leads and call requests to the team, and holds the per-caller limits.

Logs carry the event type and a reference id. They never carry what a visitor typed.
"""

from collections.abc import Callable
from datetime import datetime, timedelta
from uuid import UUID

import structlog

from connect.modules.concierge.application.ports import LeadNotifier, LeadSource
from connect.modules.concierge.domain.errors import LeadDeliveryError
from connect.modules.concierge.domain.lead import CallDetails, Lead
from connect.modules.concierge.domain.rate_limit import SlidingWindowLimiter
from connect.modules.concierge.domain.slots import Slot
from connect.platform.common.ids import new_id

_log = structlog.get_logger()

CHAT_LIMIT = 30
SUBMISSION_LIMIT = 5
LIMIT_WINDOW = timedelta(minutes=10)


class ConciergeLimits:
    """Per-caller limits. Leads and call requests share the `submissions` bucket."""

    def __init__(self, clock: Callable[[], datetime]) -> None:
        self.chat = SlidingWindowLimiter(limit=CHAT_LIMIT, window=LIMIT_WINDOW, clock=clock)
        self.submissions = SlidingWindowLimiter(
            limit=SUBMISSION_LIMIT,
            window=LIMIT_WINDOW,
            clock=clock,
        )


class LeadDesk:
    def __init__(self, notifier: LeadNotifier) -> None:
        self._notifier = notifier

    def submit_lead(self, lead: Lead, source: LeadSource) -> UUID:
        reference = new_id()
        try:
            self._notifier.lead_received(reference=reference, source=source, lead=lead)
        except LeadDeliveryError:
            _log.warning("concierge.lead_delivery_failed", reference=str(reference), source=source)
            raise
        _log.info("concierge.lead_delivered", reference=str(reference), source=source)
        return reference

    def request_call(self, slot: Slot, details: CallDetails) -> UUID:
        reference = new_id()
        try:
            self._notifier.call_requested(reference=reference, slot=slot, details=details)
        except LeadDeliveryError:
            _log.warning("concierge.call_request_delivery_failed", reference=str(reference))
            raise
        _log.info("concierge.call_request_delivered", reference=str(reference))
        return reference
