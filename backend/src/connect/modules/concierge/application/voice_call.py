"""The "have our AI call you" use case.

Logs carry the event type and a reference id. They never carry a phone number or a name.
"""

import asyncio
import hashlib
from collections.abc import Callable
from datetime import datetime, timedelta
from uuid import UUID

import structlog

from connect.integrations.ports import VoiceAgent
from connect.modules.concierge.application.commands import RequestVoiceCallCommand
from connect.modules.concierge.application.desk import ConciergeLimits
from connect.modules.concierge.application.ports import (
    LeadNotifier,
    LeadRecord,
    LeadStore,
    VoiceCallLog,
    VoiceCallRecord,
)
from connect.modules.concierge.domain.contact import (
    VOICE_BUSY,
    VOICE_NUMBER_RECENT,
    VOICE_RATE_LIMITED,
    VOICE_UNAVAILABLE,
)
from connect.modules.concierge.domain.errors import LeadDeliveryError, LeadStorageError
from connect.modules.concierge.domain.voice_call import opening_line, validate_voice_call
from connect.platform.common.errors import ConnectError, RateLimitedError, ServiceUnavailableError
from connect.platform.common.ids import new_id

_log = structlog.get_logger()

DAY = timedelta(days=1)


class RequestVoiceCall:
    """Checks consent and limits, places the call, and records it.

    A filled honeypot is accepted and dropped. A failed call is recorded as failed,
    so it does not use up the number's allowance.
    """

    def __init__(
        self,
        *,
        agent: VoiceAgent,
        log: VoiceCallLog,
        notifier: LeadNotifier,
        limits: ConciergeLimits,
        clock: Callable[[], datetime],
        daily_cap: int,
        number_cooldown: timedelta,
        lead_store: LeadStore | None = None,
    ) -> None:
        self._agent = agent
        self._log = log
        self._notifier = notifier
        self._limits = limits
        self._clock = clock
        self._daily_cap = daily_cap
        self._cooldown = number_cooldown
        self._lead_store = lead_store

    async def execute(self, command: RequestVoiceCallCommand) -> None:
        if command.website.strip():
            _log.info("concierge.voice_call_discarded")
            return
        request = validate_voice_call(
            name=command.name,
            phone=command.phone,
            consent=command.consent,
            consent_version=command.consent_version,
        )
        # Validation costs nothing, so a typo does not use up the visitor allowance.
        if not self._limits.voice_calls.allow(command.client_key):
            raise RateLimitedError(VOICE_RATE_LIMITED)
        now = self._clock()
        if await self._log.count_for_phone_since(request.phone, now - self._cooldown) > 0:
            raise RateLimitedError(VOICE_NUMBER_RECENT)
        if await self._log.count_since(now - DAY) >= self._daily_cap:
            _log.warning("concierge.voice_call_daily_cap_reached")
            raise ServiceUnavailableError(VOICE_BUSY)

        reference = new_id()
        await self._log.add(
            VoiceCallRecord(
                id=reference,
                phone=request.phone,
                first_name=request.first_name,
                consent_version=command.consent_version,
                consented_at=now,
                client_hash=hashlib.sha256(command.client_key.encode()).hexdigest(),
            )
        )
        try:
            provider_call_id = await asyncio.to_thread(
                self._agent.place_call,
                to=request.phone,
                first_message=opening_line(request.first_name),
                reference=str(reference),
            )
        except ConnectError as exc:
            await self._log.mark_failed(reference=reference, reason=exc.code)
            _log.warning("concierge.voice_call_failed", reference=str(reference), reason=exc.code)
            raise ServiceUnavailableError(VOICE_UNAVAILABLE) from exc
        await self._log.mark_placed(reference=reference, provider_call_id=provider_call_id)
        _log.info("concierge.voice_call_placed", reference=str(reference))

        saved = await self._save_lead(reference, request.first_name, request.phone, now)
        try:
            await asyncio.to_thread(
                self._notifier.voice_call_requested,
                reference=reference,
                first_name=request.first_name,
                phone=request.phone,
            )
        except LeadDeliveryError:
            # The call is already placed and recorded. Telling the team is best effort.
            _log.warning("concierge.voice_call_notice_failed", reference=str(reference))
            return
        if saved and self._lead_store is not None:
            try:
                await self._lead_store.mark_notified(reference=reference, at=self._clock())
            except LeadStorageError:
                _log.warning("concierge.lead_notice_not_recorded", reference=str(reference))

    async def _save_lead(self, reference: UUID, first_name: str, phone: str, now: datetime) -> bool:
        """Each placed call is also a lead, filed under the same id as the call."""
        if self._lead_store is None:
            return False
        try:
            await self._lead_store.add(
                LeadRecord(
                    id=reference,
                    created_at=now,
                    source="voice_call",
                    name=first_name,
                    email="",
                    phone=phone,
                    company="",
                    interest="Asked the AI assistant to call them",
                    message="",
                )
            )
        except LeadStorageError:
            _log.warning("concierge.lead_not_saved", reference=str(reference), source="voice_call")
            return False
        return True
