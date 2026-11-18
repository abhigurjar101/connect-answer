"""Hot leads: raising one, telling the team, and reminding them when nobody answers.

Whatever made a lead hot (a reply, or a click on the booking link), Sam stops emailing that
lead and hands it to a person. The alert and the reminder go from Connect Answer's own
address, through the outbox, so they arrive even when the customer's mailbox connection is
broken. Sam never answers a hot lead by itself.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from uuid import UUID

import structlog

from connect.modules.outreach.application.ports import (
    AgentStore,
    HandoffStore,
    LeadStore,
    Notifier,
)
from connect.modules.outreach.domain.alerts import REMIND_AFTER, hot_alert, reminder
from connect.modules.outreach.domain.replies import Handoff
from connect.platform.common.ids import new_id
from connect.platform.common.time import utcnow

_log = structlog.get_logger()


class HotLeads:
    def __init__(
        self,
        *,
        agents: AgentStore,
        leads: LeadStore,
        handoffs: HandoffStore,
        notifier: Notifier | None,
        app_url: str,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._agents = agents
        self._leads = leads
        self._handoffs = handoffs
        self._notifier = notifier
        self._app_url = f"{app_url.rstrip('/')}/app/sam?tab=hot"
        self._clock = clock or utcnow

    async def raise_hot(
        self,
        tenant_id: UUID,
        lead_id: UUID,
        *,
        reason: str,
        said: str,
        reply_id: UUID | None,
    ) -> bool:
        """Hand a lead to the team and tell them. False when the lead is already an open
        hot lead, so nobody is told twice."""
        agent = await self._agents.get(tenant_id)
        lead = await self._leads.get(tenant_id, lead_id)
        if agent is None or lead is None or await self._handoffs.has_open(tenant_id, lead_id):
            return False
        now = self._clock()
        handoff = Handoff(
            id=new_id(),
            tenant_id=tenant_id,
            lead_id=lead_id,
            reply_id=reply_id,
            status="new",
            meeting_at=None,
            note="",
            created_at=now,
            updated_at=now,
            reason=reason,
        )
        await self._handoffs.add(handoff)
        # A lead who is hot is in a person's hands now: Sam stops writing to them.
        if lead.status == "active":
            await self._leads.set_status(tenant_id, lead_id, "replied", now=now)
        recipients = agent.settings.notify_emails
        if recipients and self._notifier is not None:
            subject, body = hot_alert(
                settings=agent.settings,
                name=f"{lead.first_name} {lead.last_name}".strip(),
                email=lead.email,
                company=lead.company,
                reason=reason,
                said=said,
                app_url=self._app_url,
            )
            for address in recipients:
                self._notifier.email(tenant_id=tenant_id, to=address, subject=subject, body=body)
            await self._handoffs.set_notified(tenant_id, handoff.id, now)
        _log.info("outreach.hot_lead", tenant_id=str(tenant_id), reason=reason)
        return True

    async def remind(self, tenant_id: UUID) -> int:
        """One reminder for each hot lead nobody has answered within a day."""
        agent = await self._agents.get(tenant_id)
        if agent is None or not agent.settings.notify_emails or self._notifier is None:
            return 0
        now = self._clock()
        sent = 0
        for handoff in await self._handoffs.waiting(tenant_id, created_before=now - REMIND_AFTER):
            subject, body = reminder(
                name=handoff.lead_name,
                email=handoff.lead_email,
                company=handoff.company,
                since=handoff.created_at,
                now=now,
                app_url=self._app_url,
            )
            for address in agent.settings.notify_emails:
                self._notifier.email(tenant_id=tenant_id, to=address, subject=subject, body=body)
            await self._handoffs.set_reminded(tenant_id, handoff.id, now)
            sent += 1
        return sent
