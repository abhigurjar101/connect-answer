"""One organization's line in the agency overview (campaigns Phase 6).

An agency runs several clients, each its own organization with its own database. The
overview is put together by the BFF from one call per organization the person is signed
in to in that browser, each with that organization's own token: this module only ever
reads one organization, the one the route checked the person against. Nothing here
compares or mixes organizations, and no organization's data is used for another.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from connect.modules.outreach.application.ports import (
    AgentStore,
    CampaignStore,
    ScaleStore,
    SendStore,
)
from connect.modules.outreach.domain.mailbox import mailbox_id_of, mailbox_key
from connect.modules.outreach.domain.sending import local_day
from connect.platform.common.time import utcnow


@dataclass(frozen=True, slots=True)
class AgencySummary:
    hired: bool
    # Running campaigns, the default sequence included while Sam sends by itself.
    live_campaigns: int
    sends_today: int
    # Hot leads nobody has taken, and replies Sam is waiting on a person for.
    needs_person: int
    # Campaigns Sam paused because their mailbox had too many bounces or complaints.
    paused_by_deliverability: int
    test_mode: bool


class AgencyDesk:
    def __init__(
        self,
        *,
        agents: AgentStore,
        campaigns: CampaignStore,
        sends: SendStore,
        scale: ScaleStore,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._agents = agents
        self._campaigns = campaigns
        self._sends = sends
        self._scale = scale
        self._clock = clock or utcnow

    async def summary(self, tenant_id: UUID) -> AgencySummary:
        agent = await self._agents.get(tenant_id)
        if agent is None:
            return AgencySummary(
                hired=False,
                live_campaigns=0,
                sends_today=0,
                needs_person=0,
                paused_by_deliverability=0,
                test_mode=False,
            )
        settings = agent.settings
        campaigns = await self._campaigns.list(tenant_id)
        live = sum(1 for item in campaigns if item.state == "live")
        if settings.running and settings.mode == "automatic" and not settings.test_mode:
            live += 1
        health = await self._scale.health(tenant_id)
        paused = sum(
            1
            for item in campaigns
            if item.state == "paused"
            and (state := health.get(mailbox_key(mailbox_id_of(item.mailbox)))) is not None
            and state.paused
        )
        start, end = local_day(self._clock(), settings.time_zone)
        return AgencySummary(
            hired=True,
            live_campaigns=live,
            sends_today=await self._sends.real_between(tenant_id, start, end),
            needs_person=await self._scale.needs_person(tenant_id),
            paused_by_deliverability=paused,
            test_mode=settings.test_mode,
        )
