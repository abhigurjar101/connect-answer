"""Deliverability (campaigns Phase 6): the dashboard per mailbox, the auto-pause, and the
sending-domain check in the launch gate.

Per mailbox: SPF, DKIM and DMARC on its domain with the fix in plain English; bounce,
complaint and unsubscribe rates over the last 7 and 30 days; the auto-pause banner; and a
capacity forecast of the next 30 days (the simulation of each campaign on the mailbox,
plus the default sequence on the first mailbox) against the mailbox's daily limit.

The auto-pause (`guard`, run by the scheduler before each campaign pass) pauses every
running campaign on a mailbox once more than 5 % of its emails bounced, or 0.3 % drew a
complaint, over the last 7 days with at least 40 emails sent. Each pause is audited, and
the mailbox stays paused until a person clears it. The default sequence is never paused
by it: a client who never opens Campaigns sends as before, and sees the warning instead.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

import structlog

from connect.modules.outreach.application.audit import SamAudit
from connect.modules.outreach.application.campaigns import CampaignDesk
from connect.modules.outreach.application.ports import (
    AgentStore,
    CampaignStore,
    FollowUpStore,
    MailboxDirectory,
    MailboxStore,
    ScaleStore,
    SendStore,
    StoredMailbox,
    TxtLookup,
)
from connect.modules.outreach.domain.agent import SalesAgent
from connect.modules.outreach.domain.campaign import default_steps
from connect.modules.outreach.domain.deliverability import (
    DKIM_SELECTORS,
    PAUSE_FIX,
    PAUSE_WINDOW,
    WINDOWS,
    Check,
    DomainAuth,
    Forecast,
    Health,
    Rates,
    SendingRules,
    any_found,
    clean_rules,
    dmarc_policy,
    domain_checks,
    domain_gate,
    forecast,
    has_dkim,
    has_spf,
    pause_reason,
)
from connect.modules.outreach.domain.mailbox import daily_cap_for, mailbox_id_of, mailbox_key
from connect.platform.audit import AuditLog
from connect.platform.common.errors import ConflictError, NotFoundError, PermissionDeniedError
from connect.platform.common.time import utcnow

_log = structlog.get_logger()

FORECAST_DAYS = 30
MAIN_LABEL = "the main mailbox"


@dataclass(frozen=True, slots=True)
class MailboxHealthView:
    mailbox_id: UUID | None
    label: str
    address: str
    domain: str
    connected: bool
    checks: tuple[Check, ...]
    # By window in days (7 and 30).
    rates: dict[int, Rates]
    paused: bool
    pause_reason: str
    paused_at: datetime | None
    # What to do about the pause, in plain English. Empty when not paused.
    fix: str
    # A warning when the last 7 days are over a limit but nothing was paused (the
    # default sequence, or too few emails yet).
    warning: str
    forecast: Forecast | None


def _domain(address: str) -> str:
    return address.rpartition("@")[2].strip().lower()


class DeliverabilityDesk:
    def __init__(
        self,
        *,
        agents: AgentStore,
        mailboxes: MailboxStore,
        directory: MailboxDirectory | None,
        scale: ScaleStore,
        campaigns: CampaignStore,
        desk: CampaignDesk,
        sends: SendStore,
        follow_ups: FollowUpStore,
        txt: TxtLookup | None = None,
        clock: Callable[[], datetime] | None = None,
        audit: AuditLog | None = None,
    ) -> None:
        """`txt` looks sending domains up in DNS. Without it the checks show as unknown."""
        self._agents = agents
        self._mailboxes = mailboxes
        self._directory = directory
        self._scale = scale
        self._campaigns = campaigns
        self._desk = desk
        self._sends = sends
        self._follow_ups = follow_ups
        self._txt = txt
        self._clock = clock or utcnow
        self._audit = SamAudit(audit)

    async def _agent(self, tenant_id: UUID) -> SalesAgent:
        agent = await self._agents.get(tenant_id)
        if agent is None:
            raise ConflictError("set Sam up first")
        return agent

    async def _all(self, tenant_id: UUID) -> list[tuple[UUID | None, str, StoredMailbox | None]]:
        """Every mailbox: (id, name, connection)."""
        found: list[tuple[UUID | None, str, StoredMailbox | None]] = [
            (None, "Main mailbox", await self._mailboxes.get(tenant_id))
        ]
        if self._directory is not None:
            for item in await self._directory.list(tenant_id):
                found.append(
                    (item.id, item.label, await self._directory.store(item.id).get(tenant_id))
                )
        return found

    # SPF, DKIM and DMARC

    def _lookup(self, domain: str, provider: str) -> DomainAuth:
        assert self._txt is not None
        spf = has_spf(self._txt.txt(domain))
        found, policy = dmarc_policy(self._txt.txt(f"_dmarc.{domain}"))
        selectors = DKIM_SELECTORS.get(provider, DKIM_SELECTORS["google"])
        dkim = any_found(
            [has_dkim(self._txt.txt(f"{name}._domainkey.{domain}")) for name in selectors]
        )
        return DomainAuth(spf=spf, dkim=dkim, dmarc=found, dmarc_policy=policy)

    async def domain_auth(
        self, tenant_id: UUID, domain: str, provider: str, *, today: date
    ) -> DomainAuth | None:
        """The domain's records, looked up at most once a day. An answer with an unknown
        part is not kept, so it is asked again next time."""
        if not domain:
            return None
        cached = await self._scale.domain_auth(tenant_id, domain, today)
        if cached is not None:
            return cached
        if self._txt is None:
            return DomainAuth(spf=None, dkim=None, dmarc=None)
        auth = await asyncio.to_thread(self._lookup, domain, provider)
        if None not in (auth.spf, auth.dkim, auth.dmarc):
            await self._scale.save_domain_auth(tenant_id, domain, today, auth)
        return auth

    def _today(self, agent: SalesAgent) -> date:
        return self._clock().astimezone(ZoneInfo(agent.settings.time_zone)).date()

    async def _daily_total(self, tenant_id: UUID, agent: SalesAgent) -> int:
        """What the organization may send a day from all its mailboxes."""
        total = agent.settings.daily_cap
        if self._directory is not None:
            total += sum(item.daily_cap for item in await self._directory.list(tenant_id))
        return total

    async def gate(
        self, tenant_id: UUID, mailbox_id: UUID | None
    ) -> tuple[tuple[str, ...], tuple[str, ...]]:
        """The launch check for a campaign on this mailbox: warnings, and gaps that block
        (only a missing DMARC record above Google's bulk-sender level)."""
        agent = await self._agents.get(tenant_id)
        if agent is None:
            return (), ()
        if mailbox_id is None:
            stored = await self._mailboxes.get(tenant_id)
        elif self._directory is not None:
            stored = await self._directory.store(mailbox_id).get(tenant_id)
        else:
            stored = None
        if stored is None or not stored.address:
            return (), ()
        domain = _domain(stored.address)
        auth = await self.domain_auth(tenant_id, domain, stored.provider, today=self._today(agent))
        return domain_gate(
            auth, domain=domain, daily_total=await self._daily_total(tenant_id, agent)
        )

    # The dashboard

    async def dashboard(self, tenant_id: UUID) -> list[MailboxHealthView]:
        agent = await self._agent(tenant_id)
        now = self._clock()
        today = self._today(agent)
        rules = await self._scale.rules(tenant_id)
        health = await self._scale.health(tenant_id)
        views: list[MailboxHealthView] = []
        for mailbox_id, label, stored in await self._all(tenant_id):
            address = stored.address if stored is not None else ""
            domain = _domain(address) if address else ""
            provider = stored.provider if stored is not None else "google"
            auth = await self.domain_auth(tenant_id, domain, provider, today=today)
            checks = domain_checks(auth, domain=domain, provider=provider) if auth else ()
            rates = {
                days: await self._scale.rates(
                    tenant_id, mailbox_id, since=now - timedelta(days=days)
                )
                for days in WINDOWS
            }
            state = health.get(mailbox_key(mailbox_id))
            paused = state is not None and state.paused
            over = pause_reason(rates[PAUSE_WINDOW], rules)
            warning = ""
            if over and not paused:
                warning = (
                    f"{over} Sam pauses a mailbox's campaigns at this level. Check the "
                    "addresses you send to before sending more."
                )
            views.append(
                MailboxHealthView(
                    mailbox_id=mailbox_id,
                    label=label,
                    address=address,
                    domain=domain,
                    connected=stored is not None and stored.state == "connected",
                    checks=checks,
                    rates=rates,
                    paused=paused,
                    pause_reason=state.reason if paused and state is not None else "",
                    paused_at=state.paused_at if paused and state is not None else None,
                    fix=PAUSE_FIX if paused else "",
                    warning=warning,
                    forecast=await self.forecast(
                        tenant_id, mailbox_id, stored, agent=agent, label=label
                    ),
                )
            )
        return views

    async def forecast(
        self,
        tenant_id: UUID,
        mailbox_id: UUID | None,
        stored: StoredMailbox | None,
        *,
        agent: SalesAgent,
        label: str,
    ) -> Forecast:
        """Emails this mailbox will need each day of the next 30, across its live and
        approved campaigns (from each one's simulation) and, for the first mailbox, the
        default sequence while Sam runs by itself; against its daily limit."""
        settings = agent.settings
        personal = stored is not None and stored.personal
        cap = daily_cap_for(settings.daily_cap, personal=personal)
        if mailbox_id is not None and self._directory is not None:
            found = await self._directory.get(tenant_id, mailbox_id)
            cap = daily_cap_for(found.daily_cap if found else 1, personal=personal)
        today = self._today(agent)
        needed: dict[date, int] = {
            today + timedelta(days=offset): 0 for offset in range(FORECAST_DAYS)
        }
        for campaign in await self._campaigns.list(tenant_id):
            if campaign.state not in ("live", "approved"):
                continue
            if mailbox_id_of(campaign.mailbox) != mailbox_id:
                continue
            simulation, _ = await self._desk.simulate(tenant_id, campaign.id, days=FORECAST_DAYS)
            for day in simulation.days:
                if day.day in needed:
                    needed[day.day] += day.total
        if mailbox_id is None and settings.running and not settings.test_mode:
            # The default sequence: everyone waiting gets each of its emails, at most the
            # daily limit a sending day. An estimate: it never exceeds the limit alone.
            steps = len(default_steps(settings, sorted(await self._follow_ups.all(tenant_id))))
            left = await self._sends.count_unsent(tenant_id) * steps
            for day in sorted(needed):
                if left <= 0:
                    break
                if day.weekday() in settings.send_days:
                    used = min(cap, left)
                    needed[day] += used
                    left -= used
        return forecast(
            needed,
            daily_cap=cap,
            label=label if mailbox_id is not None else MAIN_LABEL,
            days=FORECAST_DAYS,
        )

    # The auto-pause

    async def guard(self, tenant_id: UUID) -> int:
        """Pause the campaigns of every mailbox over a limit. Returns how many mailboxes
        were paused now. Only mailboxes with a running campaign are looked at."""
        if await self._agents.get(tenant_id) is None:
            return 0
        live = await self._campaigns.live(tenant_id)
        if not live:
            return 0
        rules = await self._scale.rules(tenant_id)
        health = await self._scale.health(tenant_id)
        now = self._clock()
        paused = 0
        for mailbox_id in {mailbox_id_of(item.mailbox) for item in live}:
            key = mailbox_key(mailbox_id)
            state = health.get(key, Health(paused_at=None, reason=""))
            if state.paused:
                continue
            since = now - timedelta(days=PAUSE_WINDOW)
            if state.cleared_at is not None and state.cleared_at > since:
                # A fresh start after a person cleared the pause.
                since = state.cleared_at
            reason = pause_reason(
                await self._scale.rates(tenant_id, mailbox_id, since=since), rules
            )
            if not reason:
                continue
            await self._scale.pause_mailbox(tenant_id, key, reason=reason, now=now)
            campaigns = await self._desk.auto_pause(tenant_id, mailbox_id, reason=reason)
            await self._audit(
                "mailbox.auto_pause",
                by=None,
                tenant_id=tenant_id,
                target_type="sales_mailbox",
                target_id=key,
                campaigns=campaigns,
            )
            _log.warning("outreach.mailbox_paused", tenant_id=str(tenant_id), campaigns=campaigns)
            paused += 1
        return paused

    async def clear(
        self, tenant_id: UUID, mailbox_id: UUID | None, *, administrator: bool, by: UUID
    ) -> None:
        """A person fixed the cause. Campaigns stay paused until each is resumed, and the
        rates start again from now."""
        if not administrator:
            raise PermissionDeniedError("only an owner or administrator can clear the pause")
        state = (await self._scale.health(tenant_id)).get(mailbox_key(mailbox_id))
        if state is None or not state.paused:
            raise NotFoundError("this mailbox is not paused")
        await self._scale.clear_mailbox(
            tenant_id, mailbox_key(mailbox_id), by=by, now=self._clock()
        )
        await self._audit(
            "mailbox.clear_pause",
            by=by,
            tenant_id=tenant_id,
            target_type="sales_mailbox",
            target_id=mailbox_key(mailbox_id),
        )

    # Settings

    async def rules(self, tenant_id: UUID) -> SendingRules:
        return await self._scale.rules(tenant_id)

    async def save_rules(
        self,
        tenant_id: UUID,
        *,
        administrator: bool,
        by: UUID,
        bounce_rate: float,
        min_sends: int,
        complaint_rate: float,
        experiment_min_sends: int,
    ) -> SendingRules:
        if not administrator:
            raise PermissionDeniedError("only an owner or administrator can change these limits")
        rules = clean_rules(
            bounce_rate=bounce_rate,
            min_sends=min_sends,
            complaint_rate=complaint_rate,
            experiment_min_sends=experiment_min_sends,
        )
        await self._scale.save_rules(tenant_id, rules, by=by, now=self._clock())
        await self._audit(
            "sending_rules.edit",
            by=by,
            tenant_id=tenant_id,
            bounce_rate=str(rules.bounce_rate),
            min_sends=rules.min_sends,
            complaint_rate=str(rules.complaint_rate),
            experiment_min_sends=rules.experiment_min_sends,
        )
        return rules
