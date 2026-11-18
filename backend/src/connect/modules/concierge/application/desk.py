"""Hands leads and call requests to the team, and holds the per-caller limits.

Logs carry the event type and a reference id. They never carry what a visitor typed.
"""

import asyncio
from collections.abc import Callable
from datetime import datetime, timedelta
from uuid import UUID

import structlog

from connect.modules.concierge.application.ports import (
    LeadNotifier,
    LeadRecord,
    LeadRecordSource,
    LeadSource,
    LeadStore,
)
from connect.modules.concierge.domain.errors import LeadDeliveryError, LeadStorageError
from connect.modules.concierge.domain.lead import CallDetails, Lead
from connect.modules.concierge.domain.rate_limit import SlidingWindowLimiter
from connect.modules.concierge.domain.slots import Slot
from connect.platform.common.ids import new_id
from connect.platform.common.time import utcnow

_log = structlog.get_logger()

CHAT_LIMIT = 30
SUBMISSION_LIMIT = 5
VOICE_CALL_LIMIT = 2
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
        self.voice_calls = SlidingWindowLimiter(
            limit=VOICE_CALL_LIMIT,
            window=LIMIT_WINDOW,
            clock=clock,
        )


class LeadDesk:
    """Saves every lead, then tells the team.

    The saved lead is the record that matters. If the email fails but the lead was
    saved, the visitor is still told it went through, and the lead waits in the list
    with no `notified_at`. Only when neither worked does the visitor see an error.
    """

    def __init__(
        self,
        notifier: LeadNotifier,
        store: LeadStore | None = None,
        clock: Callable[[], datetime] = utcnow,
    ) -> None:
        self._notifier = notifier
        self._store = store
        self._clock = clock

    async def submit_lead(self, lead: Lead, source: LeadSource) -> UUID:
        reference = new_id()
        saved = await self._save(reference, source, lead)
        try:
            await asyncio.to_thread(
                self._notifier.lead_received, reference=reference, source=source, lead=lead
            )
        except LeadDeliveryError:
            _log.warning("concierge.lead_delivery_failed", reference=str(reference), source=source)
            if not saved:
                raise
            return reference
        await self._mark_notified(reference, saved)
        _log.info("concierge.lead_delivered", reference=str(reference), source=source)
        return reference

    async def request_call(self, slot: Slot, details: CallDetails) -> UUID:
        reference = new_id()
        saved = await self._save(
            reference,
            "call_booking",
            Lead(
                name=details.name,
                email=details.email,
                phone=details.phone,
                company=details.company,
                interest=f"Call requested: {slot.label}",
                message=details.topic,
            ),
        )
        try:
            await asyncio.to_thread(
                self._notifier.call_requested, reference=reference, slot=slot, details=details
            )
        except LeadDeliveryError:
            _log.warning("concierge.call_request_delivery_failed", reference=str(reference))
            if not saved:
                raise
            return reference
        await self._mark_notified(reference, saved)
        _log.info("concierge.call_request_delivered", reference=str(reference))
        return reference

    async def _save(self, reference: UUID, source: LeadRecordSource, lead: Lead) -> bool:
        if self._store is None:
            return False
        try:
            await self._store.add(
                LeadRecord(
                    id=reference,
                    created_at=self._clock(),
                    source=source,
                    name=lead.name,
                    email=lead.email,
                    phone=lead.phone,
                    company=lead.company,
                    interest=lead.interest,
                    message=lead.message,
                )
            )
        except LeadStorageError:
            _log.warning("concierge.lead_not_saved", reference=str(reference), source=source)
            return False
        return True

    async def _mark_notified(self, reference: UUID, saved: bool) -> None:
        if self._store is None or not saved:
            return
        try:
            await self._store.mark_notified(reference=reference, at=self._clock())
        except LeadStorageError:
            _log.warning("concierge.lead_notice_not_recorded", reference=str(reference))
