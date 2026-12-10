"""Booking events (campaigns Phase 6): a confirmed meeting, not a click.

Two ways a meeting is confirmed: the client's booking tool calls the client's own signed
webhook (`receive`), or a person marks a lead's meeting booked (`mark`). Either way the
lead stops getting emails (the default sequence and any campaign), an open hot lead moves
to "meeting scheduled", and the meeting counts in the campaign's results. A booking-link
click stays a click.

The webhook secret is made here, kept only in the platform's secret store and shown once.
A booking event for an address Sam does not know changes nothing. No booking vendor is
ever called.
"""

from __future__ import annotations

import asyncio
import secrets as random
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID

import structlog

from connect.modules.outreach.application.audit import SamAudit
from connect.modules.outreach.application.ports import (
    BookingSecrets,
    CampaignStore,
    HandoffStore,
    LeadStore,
    ScaleStore,
)
from connect.modules.outreach.domain.booking import (
    MEETING_REASON,
    BookingRefused,
    Meeting,
    MeetingSource,
    parse_event,
    verify,
)
from connect.modules.outreach.domain.campaign import ACTIVE_STATES
from connect.modules.outreach.domain.lead import Lead
from connect.platform.audit import AuditLog
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    ServiceUnavailableError,
)
from connect.platform.common.ids import new_id
from connect.platform.common.time import utcnow

_log = structlog.get_logger()

WEBHOOK_PATH = "/api/v1/outreach/booking"
NO_STORE = "Booking webhooks are not switched on for this server yet."
# Enrolments a meeting stops: everyone not finished.
_STOPPED_BY_MEETING = ACTIVE_STATES | {"staged", "eligible", "held"}

Received = Literal["booked", "already", "unknown_person"]


@dataclass(frozen=True, slots=True)
class HookStatus:
    url: str
    configured: bool
    rotated_at: datetime | None
    # False when this server has no secret store for it.
    available: bool


def webhook_url(api_public_url: str, tenant_id: UUID) -> str:
    return f"{api_public_url.rstrip('/')}{WEBHOOK_PATH}/{tenant_id}"


class MeetingDesk:
    def __init__(
        self,
        *,
        leads: LeadStore,
        campaigns: CampaignStore,
        handoffs: HandoffStore,
        scale: ScaleStore,
        secrets: BookingSecrets | None,
        api_public_url: str,
        clock: Callable[[], datetime] | None = None,
        audit: AuditLog | None = None,
    ) -> None:
        self._leads = leads
        self._campaigns = campaigns
        self._handoffs = handoffs
        self._scale = scale
        self._secrets = secrets
        self._public = api_public_url
        self._clock = clock or utcnow
        self._audit = SamAudit(audit)

    # The webhook's setup

    async def status(self, tenant_id: UUID) -> HookStatus:
        hook = await self._scale.hook(tenant_id)
        return HookStatus(
            url=webhook_url(self._public, tenant_id),
            configured=hook is not None,
            rotated_at=None if hook is None else hook.rotated_at,
            available=self._secrets is not None,
        )

    async def rotate(
        self, tenant_id: UUID, *, administrator: bool, by: UUID
    ) -> tuple[HookStatus, str]:
        """Make a new secret (the old one stops working at once). Returns it, to show the
        person once; it is never shown again."""
        if not administrator:
            raise PermissionDeniedError("only an owner or administrator can set up the webhook")
        if self._secrets is None:
            raise ServiceUnavailableError(NO_STORE)
        secret = "whsec_" + random.token_urlsafe(32)
        await asyncio.to_thread(self._secrets.put, tenant_id, secret)
        await self._scale.save_hook(tenant_id, by=by, now=self._clock())
        await self._audit("booking_webhook.rotate", by=by, tenant_id=tenant_id)
        return await self.status(tenant_id), secret

    # Booking events

    async def receive(self, tenant_id: UUID, body: bytes, signature: str) -> Received:
        """A booking tool's event. Raises `BookingRefused` unless it is signed with this
        organization's secret within the last five minutes. An event seen before changes
        nothing ("already")."""
        if self._secrets is None or await self._scale.hook(tenant_id) is None:
            raise BookingRefused("Booking events are not set up for this organization.")
        secret = await asyncio.to_thread(self._secrets.get, tenant_id)
        verify(secret or "", signature, body, now=self._clock())
        event = parse_event(body)
        found = await self._leads.ids_for(tenant_id, [event.email])
        lead = await self._leads.get(tenant_id, found[0]) if found else None
        if lead is None:
            _log.info("outreach.booking_unknown_person", tenant_id=str(tenant_id))
            return "unknown_person"
        booked = await self._record(
            tenant_id,
            lead,
            source="webhook",
            event_id=event.event_id,
            starts_at=event.starts_at,
            by=None,
        )
        return "booked" if booked else "already"

    async def mark(
        self, tenant_id: UUID, lead_id: UUID, *, by: UUID, starts_at: datetime | None = None
    ) -> None:
        """A person confirms the lead booked a meeting."""
        lead = await self._leads.get(tenant_id, lead_id)
        if lead is None:
            raise NotFoundError("lead not found")
        if lead.id in await self._scale.meetings(tenant_id, [lead.id]):
            raise ConflictError("A meeting is already marked for this lead.")
        await self._record(
            tenant_id, lead, source="manual", event_id="", starts_at=starts_at, by=by
        )

    async def _record(
        self,
        tenant_id: UUID,
        lead: Lead,
        *,
        source: MeetingSource,
        event_id: str,
        starts_at: datetime | None,
        by: UUID | None,
    ) -> bool:
        now = self._clock()
        added = await self._scale.add_meeting(
            Meeting(
                id=new_id(),
                tenant_id=tenant_id,
                lead_id=lead.id,
                source=source,
                event_id=event_id,
                starts_at=starts_at,
                created_at=now,
                created_by=by,
            )
        )
        if not added:
            return False
        # The sequence stops: no more emails from the default sequence or any campaign.
        if lead.status == "active":
            await self._leads.set_status(tenant_id, lead.id, "replied", now=now)
        stopped = 0
        for enrolment in await self._campaigns.enrolments_of(tenant_id, [lead.id]):
            if enrolment.state in _STOPPED_BY_MEETING:
                await self._campaigns.update_enrolment(
                    tenant_id,
                    enrolment.id,
                    now=now,
                    state="stopped",
                    next_due=None,
                    reason=MEETING_REASON,
                    rule="meeting",
                )
                stopped += 1
        handoff = await self._handoffs.open_for(tenant_id, lead.id)
        if handoff is not None:
            await self._handoffs.update(
                tenant_id,
                handoff.id,
                status="scheduled",
                meeting_at=starts_at or handoff.meeting_at,
                now=now,
            )
        await self._audit(
            "meeting.booked",
            by=by,
            tenant_id=tenant_id,
            target_type="sales_lead",
            target_id=str(lead.id),
            source=source,
            campaigns_stopped=stopped,
        )
        return True
