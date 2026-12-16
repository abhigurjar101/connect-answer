"""Sending the email.

Three things go out: a test, a run to leads started by an administrator, and the pass
the scheduler gives a running Sam (`run_automatic`).

What keeps a lead from getting two copies: each send is saved as `sending`, and committed,
before the provider is called. A database rule (`sales_sends_once`) allows one real email
per lead and step that is not `failed`. If the process stops between the save and the
provider's answer, the row stays `sending`. The sweeper (`sweep`) turns such a row
`unknown` after `STUCK_AFTER` and looks for the message in the mailbox's Sent folder: found
is `sent`, clearly not there is `failed` (and may be tried again), and a folder that cannot
be read leaves it `unknown` for a later look. It never sends again blindly: an `unknown` row
still holds the lead's place, and the next step waits for it.

A message the provider refuses is tried again after a growing wait, at most `MAX_TRIES`
times (`domain/retry.py`). Trouble with the mailbox itself stops the run and is not counted.

Real email needs the details the law asks for (`legal_gaps`): business name, postal
address and the name it comes from. The unsubscribe link is added to every real email and
cannot be switched off. Test emails need none of that.

Campaigns (`run_campaigns`) go out through this same path: the same send row saved first,
the same mailbox call, footer and unsubscribe link, the same retries and sweeper. Which
campaign emails are due, and how many fit, is decided by `domain/pacing.py`, which the
simulation also uses. A campaign email has its own rule in the database
(`sales_sends_campaign_once`: one per enrolment and step) besides the old one. A person's
next step is planned only from a confirmed send; a failed send never moves anyone on.
Right before each campaign email the person's replies are looked at again, and a reply
stops the campaign for them. A reply that arrives while the provider is being called can
still cross that one email: the stated limit of a pass every few minutes.

Several mailboxes (t_0066): a campaign sends from the mailbox it names, else the first
one. Each mailbox has its own daily limit, shared by every campaign on it and, for the
first mailbox, by the default sequence. An extra mailbox's From name is used, and its
signature goes under the approved words, above the legal footer; the words themselves are
never changed. A mailbox whose campaigns Sam paused for bounces or complaints sends no
campaign email until a person clears the pause. A step with an experiment sends version A
or B, fixed per person (`domain/experiments.py`).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

import structlog

from connect.integrations.ports import (
    GoogleMail,
    InboxMessage,
    MailboxAuthError,
    MailRejected,
    MicrosoftMail,
    SendAsDenied,
    SentMail,
)
from connect.modules.outreach.application.audit import SamAudit
from connect.modules.outreach.application.mailbox import (
    NOT_SWITCHED_ON,
    MailAccess,
    provider_name,
)
from connect.modules.outreach.application.orgs import MailDomains, OrgDesk, held_by_mx
from connect.modules.outreach.application.ports import (
    AgentStore,
    CampaignStore,
    FollowUpStore,
    GroupStore,
    LeadStore,
    MailboxDirectory,
    MailboxStore,
    ScaleStore,
    Secrets,
    SendStore,
    StoredMailbox,
    TemplateStore,
)
from connect.modules.outreach.application.tracking import click_url, open_url
from connect.modules.outreach.application.unsubscribe import url_for
from connect.modules.outreach.domain.agent import SalesAgent, Settings, legal_gaps
from connect.modules.outreach.domain.campaign import (
    SENDING_STATES,
    Campaign,
    DelayUnit,
    Enrolment,
    Step,
    TemplateVersion,
)
from connect.modules.outreach.domain.experiments import Variant, arm_for
from connect.modules.outreach.domain.groups import choose_template
from connect.modules.outreach.domain.lead import Lead
from connect.modules.outreach.domain.mailbox import daily_cap_for, mailbox_id_of, mailbox_key
from connect.modules.outreach.domain.pacing import Pace, closing, due_after_send, pick
from connect.modules.outreach.domain.retry import after_failure
from connect.modules.outreach.domain.schedule import PER_PASS, in_hours, in_window
from connect.modules.outreach.domain.sending import (
    NOT_IN_SENT,
    RECHECK_AFTER,
    STUCK_AFTER,
    TEST_BATCH,
    TEST_NOTE,
    TEST_SUBJECT,
    Send,
    bare_message_id,
    compose,
    footer,
    local_day,
    new_message_id,
    reply_subject,
)
from connect.modules.outreach.domain.template import EmailTemplate, render
from connect.modules.outreach.domain.tracking import html_version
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

RECENT = 15
FIRST_EMAIL = 1
# A made-up lead, for a test email when there are no leads yet.
SAMPLE = {"first_name": "Alex", "last_name": "Sample", "company": "Example Co"}

# The sweeper looks at most this many `unknown` sends in one pass.
SWEEP_LIMIT = 10
# How many Sent-folder messages it reads for one send. Microsoft gives at most 50 at a
# time. Fewer than this back means the whole window was read, so "not there" is certain.
SENT_LOOK = 50
# The Sent copy is matched from a little before the send started (clocks differ) to a
# little after (the provider was called right after the save).
SENT_BEFORE = timedelta(minutes=2)
SENT_AFTER = timedelta(minutes=10)


@dataclass(frozen=True, slots=True)
class SweepResult:
    # Sends found stuck in `sending` and made `unknown` in this pass.
    marked: int = 0
    # `unknown` sends found in the Sent folder.
    sent: int = 0
    # `unknown` sends clearly not in the Sent folder.
    failed: int = 0
    # `unknown` sends that could not be settled now: looked at again later.
    waiting: int = 0


@dataclass(frozen=True, slots=True)
class SendOverview:
    # What stops a run right now, each as a sentence the customer can act on.
    blockers: tuple[str, ...]
    test_mode: bool
    test_address: str
    # Leads with no real email yet.
    waiting: int
    # Follow-up emails that are due now.
    follow_ups_due: int
    running: bool
    mode: str
    sent_today: int
    daily_cap: int
    remaining_today: int
    # How many emails the next run would try to send.
    next_run: int
    recent: tuple[Send, ...]
    # What stops a single test email. Fewer than for a run: a test needs no business
    # details and goes to the mailbox itself when no test address is set.
    test_blockers: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class RunResult:
    sent: int
    failed: int
    # Leads left out because a blank in their details (such as a missing first name)
    # would have made the email read wrongly.
    skipped: int
    # Why the run stopped early, or empty.
    stopped: str
    test: bool
    remaining_today: int


@dataclass(frozen=True, slots=True)
class TestResult:
    to_address: str


class SendDesk:
    def __init__(
        self,
        *,
        agents: AgentStore,
        sends: SendStore,
        templates: TemplateStore,
        mailboxes: MailboxStore,
        follow_ups: FollowUpStore,
        groups: GroupStore,
        google: GoogleMail,
        secrets: Secrets | None,
        api_public_url: str,
        checkpoint: Callable[[], Awaitable[None]],
        clock: Callable[[], datetime] | None = None,
        microsoft: MicrosoftMail | None = None,
        audit: AuditLog | None = None,
        campaigns: CampaignStore | None = None,
        leads: LeadStore | None = None,
        orgs: OrgDesk | None = None,
        domains: MailDomains | None = None,
        directory: MailboxDirectory | None = None,
        scale: ScaleStore | None = None,
    ) -> None:
        """`checkpoint` commits what has been saved so far and leaves the session ready
        for more work. `campaigns` and `leads` switch on the campaign pass. `orgs` stops
        campaign emails to an organization or domain marked do not contact; `domains`
        checks, before a person's first campaign email, that their domain accepts mail.
        `directory` adds the extra mailboxes and `scale` the deliverability pause and
        experiments (t_0066)."""
        self._directory = directory
        self._scale = scale
        self._orgs = orgs
        self._domains = domains
        self._audit = SamAudit(audit)
        self._campaigns = campaigns
        self._leads = leads
        self._agents = agents
        self._sends = sends
        self._templates = templates
        self._mailboxes = mailboxes
        self._follow_ups = follow_ups
        self._groups = groups
        self._google = google
        self._secrets = secrets
        self._mail = (
            None
            if secrets is None
            else MailAccess(
                google=google,
                microsoft=microsoft,
                secrets=secrets,
                mailboxes=mailboxes,
                directory=directory,
            )
        )
        self._public = api_public_url
        self._checkpoint = checkpoint
        self._clock = clock or utcnow

    # What is in the way

    async def _agent(self, tenant_id: UUID) -> SalesAgent:
        agent = await self._agents.get(tenant_id)
        if agent is None:
            raise ConflictError("set Sam up first")
        return agent

    @staticmethod
    def _mailbox_problem(stored: StoredMailbox | None) -> str:
        if stored is None or stored.state == "app_saved":
            return "Connect your mailbox first."
        if stored.state == "needs_reconnect":
            return (
                f"{provider_name(stored)} stopped accepting the connection. "
                "Connect your mailbox again."
            )
        if stored.state == "needs_it_setup":
            return (
                f"You can't send as {stored.address} yet. Ask your IT team to give you "
                '"Send As" on it, then choose Check again on the Mailbox tab.'
            )
        return ""

    def _blockers(
        self,
        agent: SalesAgent,
        template: EmailTemplate | None,
        stored: StoredMailbox | None,
        *,
        for_test: bool,
    ) -> tuple[str, ...]:
        found: list[str] = []
        if self._secrets is None:
            found.append(NOT_SWITCHED_ON)
        if template is None:
            found.append("Write the email first.")
        problem = self._mailbox_problem(stored)
        if problem:
            found.append(problem)
        settings = agent.settings
        if not for_test and settings.test_mode and not settings.test_address:
            found.append("Enter the address test emails go to, in Settings.")
        if not for_test and not settings.test_mode:
            # The legal launch gate: no real email without the sender's identity and
            # postal address. Test mode and test emails are not held up by it.
            found.extend(legal_gaps(settings))
        return tuple(found)

    async def overview(self, tenant_id: UUID) -> SendOverview:
        agent = await self._agent(tenant_id)
        settings = agent.settings
        template = await self._templates.get(tenant_id)
        stored = await self._mailboxes.get(tenant_id)
        start, end = local_day(self._clock(), settings.time_zone)
        sent_today = await self._sends.real_from(tenant_id, start, end, None)
        cap = self._cap(settings, stored)
        remaining = max(cap - sent_today, 0)
        waiting = await self._sends.count_unsent(tenant_id)
        due = 0 if settings.test_mode else await self._follow_up_due(tenant_id, settings)
        return SendOverview(
            blockers=self._blockers(agent, template, stored, for_test=False),
            test_mode=settings.test_mode,
            test_address=settings.test_address,
            waiting=waiting,
            follow_ups_due=due,
            running=settings.running,
            mode=settings.mode,
            sent_today=sent_today,
            daily_cap=cap,
            remaining_today=remaining,
            next_run=min(waiting, TEST_BATCH)
            if settings.test_mode
            else min(waiting + due, remaining),
            recent=tuple(await self._sends.recent(tenant_id, limit=RECENT)),
            test_blockers=self._blockers(agent, template, stored, for_test=True),
        )

    # Sending

    @staticmethod
    def _cap(settings: Settings, stored: StoredMailbox | None) -> int:
        """This mailbox's daily limit: an extra mailbox's own, else the Settings one."""
        if stored is not None and stored.mailbox_id is not None and stored.daily_cap is not None:
            return daily_cap_for(stored.daily_cap, personal=stored.personal)
        return daily_cap_for(settings.daily_cap, personal=stored is not None and stored.personal)

    def _store_of(self, stored: StoredMailbox) -> MailboxStore:
        if stored.mailbox_id is None or self._directory is None:
            return self._mailboxes
        return self._directory.store(stored.mailbox_id)

    async def mailbox(self, tenant_id: UUID, mailbox_id: UUID | None) -> StoredMailbox | None:
        """The first mailbox (None), or an extra one of this organization's."""
        if mailbox_id is None:
            return await self._mailboxes.get(tenant_id)
        if self._directory is None:
            return None
        return await self._directory.store(mailbox_id).get(tenant_id)

    async def _call(self, stored: StoredMailbox, raw: bytes, *, thread_id: str = "") -> SentMail:
        assert self._mail is not None
        if thread_id:
            return await self._mail.send(stored, raw, thread_id=thread_id)
        return await self._mail.send(stored, raw)

    async def _attempt(
        self, tenant_id: UUID, stored: StoredMailbox, send: Send, raw: bytes, *, thread_id: str = ""
    ) -> str:
        """Send one saved message. Returns `sent`, `failed`, or a sentence saying why the
        whole run must stop. The result is committed either way. `thread_id`: the Gmail
        conversation a threaded follow-up or an answer goes into."""
        try:
            sent = await self._call(stored, raw, thread_id=thread_id)
        except SendAsDenied as error:
            await self._sends.finish(
                send.id, status="failed", message_id="", error=str(error), now=self._clock()
            )
            await self._store_of(stored).set_state(tenant_id, "needs_it_setup", now=self._clock())
            await self._checkpoint()
            return str(error)
        except MailboxAuthError as error:
            await self._sends.finish(
                send.id, status="failed", message_id="", error=str(error), now=self._clock()
            )
            await self._store_of(stored).mark_needs_reconnect(tenant_id, now=self._clock())
            await self._checkpoint()
            return str(error)
        except ServiceUnavailableError as error:
            await self._sends.finish(
                send.id, status="failed", message_id="", error=error.message, now=self._clock()
            )
            await self._checkpoint()
            return error.message
        except MailRejected as error:
            await self._sends.finish(
                send.id, status="failed", message_id="", error=str(error), now=self._clock()
            )
            # Only a refused message counts as a try; mailbox trouble above does not.
            await self._count_failure(send, str(error))
            await self._checkpoint()
            return "failed"
        await self._sends.finish(
            send.id,
            status="sent",
            message_id=sent.message_id,
            thread_id=sent.thread_id,
            error="",
            now=self._clock(),
        )
        await self._checkpoint()
        return "sent"

    async def _count_failure(self, send: Send, error: str) -> None:
        """One more failed try of this step for this lead. Test emails do not count."""
        if send.is_test or send.lead_id is None:
            return
        tries = after_failure(
            await self._sends.tries(send.tenant_id, send.lead_id, send.touch),
            tenant_id=send.tenant_id,
            lead_id=send.lead_id,
            touch=send.touch,
            error=error,
            now=self._clock(),
        )
        await self._sends.save_tries(tries, now=self._clock())
        if tries.stopped:
            _log.info(
                "outreach.tries_stopped",
                tenant_id=str(send.tenant_id),
                lead_id=str(send.lead_id),
                touch=send.touch,
            )

    async def stopped_reasons(self, tenant_id: UUID, lead_ids: list[UUID]) -> dict[UUID, str]:
        """Why Sam stopped trying to email these leads, for those it stopped for."""
        if not lead_ids:
            return {}
        return await self._sends.stopped_reasons(tenant_id, lead_ids)

    def _pending(
        self,
        tenant_id: UUID,
        *,
        lead_id: UUID | None,
        to: str,
        subject: str,
        is_test: bool,
        touch: int = FIRST_EMAIL,
        template_id: UUID | None = None,
        header_id: str = "",
    ) -> Send:
        return Send(
            id=new_id(),
            tenant_id=tenant_id,
            lead_id=lead_id,
            touch=touch,
            to_address=to,
            subject=subject,
            status="sending",
            is_test=is_test,
            provider_message_id="",
            error="",
            created_at=self._clock(),
            finished_at=None,
            template_id=template_id,
            header_id=header_id,
        )

    @staticmethod
    def _header_for(stored: StoredMailbox) -> str:
        """Our own `Message-ID`, saved before the provider is called, so a send that gets
        stuck can be found in the Sent folder by it. Microsoft lists Sent Items by this
        id and keeps one the message already has, so the message is the same as before.
        Google's list shows its own ids instead, so a stuck Google send is matched by
        subject and time, and its message is left as it was."""
        return new_message_id(stored.address) if stored.provider == "microsoft" else ""

    async def _firsts(
        self, tenant_id: UUID, leads: list[Lead], *, override: UUID | None = None
    ) -> list[tuple[int, EmailTemplate, Lead]]:
        """The first email each lead gets: the one asked for, else the lead's own, else its
        group's, else the default."""
        if not leads:
            return []
        saved = {item.id: item for item in await self._templates.all(tenant_id)}
        default = next((item.id for item in saved.values() if item.is_default), None)
        by_group = await self._groups.templates_for(tenant_id, [lead.id for lead in leads])
        work: list[tuple[int, EmailTemplate, Lead]] = []
        for lead in leads:
            chosen = (
                override
                if override is not None and override in saved
                else choose_template(
                    lead_template=lead.template_id,
                    group_template=by_group.get(lead.id),
                    default=default,
                    existing=set(saved),
                )
            )
            if chosen is None:
                continue
            item = saved[chosen]
            work.append(
                (1, EmailTemplate(subject=item.subject, body=item.body, template_id=item.id), lead)
            )
        return work

    async def send_test(self, tenant_id: UUID, *, template_id: UUID | None = None) -> TestResult:
        """Send the saved email to the test address, as it would look for the first lead.
        Anyone in the organization can do this."""
        agent = await self._agent(tenant_id)
        settings = agent.settings
        template = await self._templates.get(tenant_id)
        stored = await self._mailboxes.get(tenant_id)
        problems = self._blockers(agent, template, stored, for_test=True)
        if problems or template is None or stored is None:
            raise ConflictError(" ".join(problems))
        first = await self._sends.unsent_leads(tenant_id, limit=1, now=self._clock())
        lead = first[0] if first else self._sample(tenant_id)
        if template_id is not None:
            chosen = await self._templates.by_id(tenant_id, template_id)
            if chosen is None:
                raise NotFoundError("that email was not found")
            template = EmailTemplate(
                subject=chosen.subject, body=chosen.body, template_id=chosen.id
            )
        rendered = render(template, lead=lead, settings=settings)
        to = settings.test_address or stored.connected_user or stored.address
        # Tied to the first waiting lead, so its opens, clicks and replies show on the
        # Results tab with test emails included. The made-up sample lead is not stored.
        send = self._pending(
            tenant_id,
            lead_id=lead.id if first else None,
            to=to,
            subject=f"{TEST_SUBJECT}{rendered.subject}",
            is_test=True,
            template_id=template.template_id,
            header_id=self._header_for(stored),
        )
        body = f"{TEST_NOTE}{rendered.body}"
        foot = footer(
            business_name=settings.business_name,
            mailing_address=settings.mailing_address,
            unsubscribe_url="",
        )
        html = ""
        if settings.track_opens and first and self._secrets is not None:
            html = html_version(
                body=body,
                foot=foot,
                wrap=self._click_wrapper(tenant_id, send.id),
                pixel_url=open_url(
                    self._secrets, self._public, tenant_id=tenant_id, send_id=send.id
                ),
            )
        raw = compose(
            from_address=stored.address,
            from_name=settings.sender_name,
            to=to,
            subject=f"{TEST_SUBJECT}{rendered.subject}",
            body=body,
            reply_to=settings.reply_to,
            foot=foot,
            html=html,
            message_id=send.header_id,
        )
        await self._sends.begin(send)
        await self._checkpoint()
        outcome = await self._attempt(tenant_id, stored, send, raw)
        if outcome != "sent":
            raise ServiceUnavailableError(
                "The test email did not go." if outcome == "failed" else outcome
            )
        return TestResult(to_address=to)

    def _sample(self, tenant_id: UUID) -> Lead:
        now = self._clock()
        return Lead(
            id=new_id(),
            tenant_id=tenant_id,
            email="alex.sample@example.com",
            first_name=SAMPLE["first_name"],
            last_name=SAMPLE["last_name"],
            company=SAMPLE["company"],
            status="active",
            source="manual",
            created_at=now,
        )

    # What goes out next

    def _due_cutoff(self, settings: Settings) -> datetime:
        return self._clock() - timedelta(days=settings.follow_up_gap_days)

    async def _follow_up_due(self, tenant_id: UUID, settings: Settings) -> int:
        cutoff = self._due_cutoff(settings)
        total = 0
        steps = await self._follow_ups.all(tenant_id)
        for touch in range(2, settings.max_touches + 1):
            if touch not in steps:
                break
            total += await self._sends.count_due_follow_ups(
                tenant_id, touch, sent_before=cutoff, now=self._clock()
            )
        return total

    async def _work(
        self,
        tenant_id: UUID,
        settings: Settings,
        template: EmailTemplate,
        *,
        limit: int,
        test: bool,
        group_id: UUID | None = None,
        lead_ids: list[UUID] | None = None,
        override: UUID | None = None,
    ) -> list[tuple[int, EmailTemplate, Lead]]:
        """The emails to send now: follow-ups that are due first, then first emails. In
        test mode, only samples of the first email. A group or a list of leads limits the
        first emails to those leads, and leaves follow-ups out."""
        del template
        chosen = group_id is not None or lead_ids is not None
        now = self._clock()
        if test:
            return await self._firsts(
                tenant_id,
                await self._sends.unsent_leads(
                    tenant_id, limit=limit, group_id=group_id, lead_ids=lead_ids, now=now
                ),
                override=override,
            )
        work: list[tuple[int, EmailTemplate, Lead]] = []
        steps = await self._follow_ups.all(tenant_id)
        cutoff = self._due_cutoff(settings)
        for touch in range(2, settings.max_touches + 1):
            step = steps.get(touch)
            if chosen or step is None or len(work) >= limit:
                break
            due = await self._sends.due_follow_ups(
                tenant_id, touch, sent_before=cutoff, limit=limit - len(work), now=now
            )
            work.extend((touch, step, lead) for lead in due)
        if len(work) < limit:
            fresh = await self._sends.unsent_leads(
                tenant_id,
                limit=limit - len(work),
                group_id=group_id,
                lead_ids=lead_ids,
                now=now,
            )
            work.extend(await self._firsts(tenant_id, fresh, override=override))
        return work

    async def _leave_out(
        self,
        tenant_id: UUID,
        lead: Lead,
        *,
        touch: int,
        to: str,
        subject: str,
        missing: tuple[str, ...],
    ) -> None:
        """Remember that this lead was left out for this step, so it is not picked again
        on every pass."""
        left_out = replace(
            self._pending(
                tenant_id, lead_id=lead.id, to=to, subject=subject, is_test=False, touch=touch
            ),
            status="skipped",
        )
        if await self._sends.begin(left_out):
            await self._sends.finish(
                left_out.id,
                status="skipped",
                message_id="",
                error=f"Left out: no value for {', '.join(missing)}.",
                now=self._clock(),
            )
            await self._checkpoint()

    async def _deliver(
        self,
        tenant_id: UUID,
        stored: StoredMailbox,
        settings: Settings,
        work: list[tuple[int, EmailTemplate, Lead]],
        *,
        test: bool,
    ) -> tuple[int, int, int, str]:
        """Send each piece of work. Returns sent, failed, skipped, and why it stopped."""
        assert self._secrets is not None
        sent = failed = skipped = 0
        stopped = ""
        for touch, template, lead in work:
            if not test and not lead.email.strip():
                await self._leave_out(
                    tenant_id,
                    lead,
                    touch=touch,
                    to="",
                    subject=template.subject,
                    missing=("email",),
                )
                skipped += 1
                continue
            rendered = render(template, lead=lead, settings=settings)
            to = settings.test_address if test else lead.email
            subject = f"{TEST_SUBJECT}{rendered.subject}" if test else rendered.subject
            if rendered.missing:
                if not test:
                    await self._leave_out(
                        tenant_id,
                        lead,
                        touch=touch,
                        to=to,
                        subject=subject,
                        missing=rendered.missing,
                    )
                skipped += 1
                continue
            link = (
                ""
                if test
                else url_for(self._secrets, self._public, tenant_id=tenant_id, lead_id=lead.id)
            )
            send = self._pending(
                tenant_id,
                lead_id=lead.id,
                to=to,
                subject=subject,
                is_test=test,
                touch=touch,
                template_id=template.template_id,
                header_id=self._header_for(stored),
            )
            body = f"{TEST_NOTE}{rendered.body}" if test else rendered.body
            raw = self._message(tenant_id, stored, settings, send, body=body, link=link)
            if not await self._sends.begin(send):
                skipped += 1
                continue
            await self._checkpoint()
            outcome = await self._attempt(tenant_id, stored, send, raw)
            if outcome == "sent":
                sent += 1
            elif outcome == "failed":
                failed += 1
            else:
                failed += 1
                stopped = outcome
                break
        return sent, failed, skipped, stopped

    def _message(
        self,
        tenant_id: UUID,
        stored: StoredMailbox,
        settings: Settings,
        send: Send,
        *,
        body: str,
        link: str,
        in_reply_to: str = "",
    ) -> bytes:
        """The message for a saved send: its text, the legal footer with the unsubscribe
        link, tracking when switched on, and our own `Message-ID` when there is one.
        `in_reply_to`: the earlier email it follows in the same conversation."""
        assert self._secrets is not None
        foot = footer(
            business_name=settings.business_name,
            mailing_address=settings.mailing_address,
            unsubscribe_url=link,
        )
        html = ""
        # Test emails are tracked too, so opens, clicks and replies can be tried out.
        # They are marked as tests and never count in the weekly report.
        if settings.track_opens:
            html = html_version(
                body=body,
                foot=foot,
                wrap=self._click_wrapper(tenant_id, send.id),
                pixel_url=open_url(
                    self._secrets, self._public, tenant_id=tenant_id, send_id=send.id
                ),
            )
        return compose(
            from_address=stored.address,
            from_name=stored.from_name or settings.sender_name,
            to=send.to_address,
            subject=send.subject,
            body=body,
            reply_to=settings.reply_to,
            foot=foot,
            unsubscribe_url=link,
            html=html,
            message_id=send.header_id or send.rfc_id,
            in_reply_to=in_reply_to,
        )

    def _click_wrapper(self, tenant_id: UUID, send_id: UUID) -> Callable[[str], str]:
        secrets, public = self._secrets, self._public
        assert secrets is not None

        def wrap(target: str) -> str:
            return click_url(secrets, public, tenant_id=tenant_id, send_id=send_id, target=target)

        return wrap

    async def _remaining(
        self, tenant_id: UUID, settings: Settings, stored: StoredMailbox | None = None
    ) -> int:
        """Room left today in one mailbox (the first one unless `stored` is another),
        counting every email it sent, from any campaign or the default sequence."""
        start, end = local_day(self._clock(), settings.time_zone)
        if stored is None:
            stored = await self._mailboxes.get(tenant_id)
        cap = self._cap(settings, stored)
        mailbox_id = stored.mailbox_id if stored is not None else None
        return max(cap - await self._sends.real_from(tenant_id, start, end, mailbox_id), 0)

    async def run(
        self,
        tenant_id: UUID,
        *,
        administrator: bool,
        group_id: UUID | None = None,
        lead_ids: list[UUID] | None = None,
        template_id: UUID | None = None,
        by: UUID | None = None,
    ) -> RunResult:
        """Send what is due now, up to today's limit: follow-ups, then first emails. In
        test mode, send up to three samples to the test address and contact nobody. Only
        an administrator can start a run, and a real one only once the legal details are
        set."""
        if not administrator:
            raise PermissionDeniedError("only a tenant administrator can send to leads")
        agent = await self._agent(tenant_id)
        settings = agent.settings
        template = await self._templates.get(tenant_id)
        stored = await self._mailboxes.get(tenant_id)
        problems = self._blockers(agent, template, stored, for_test=False)
        if problems or template is None or stored is None or self._secrets is None:
            raise ConflictError(" ".join(problems))

        test = settings.test_mode
        remaining = await self._remaining(tenant_id, settings)
        if not test and remaining == 0:
            raise ConflictError(
                f"Today's limit of {self._cap(settings, stored)} emails is used up. Sam can send "
                "more tomorrow, or raise the limit in Settings."
            )
        if template_id is not None and await self._templates.by_id(tenant_id, template_id) is None:
            raise NotFoundError("that email was not found")
        if group_id is not None and await self._groups.by_id(tenant_id, group_id) is None:
            raise NotFoundError("that group was not found")
        work = await self._work(
            tenant_id,
            settings,
            template,
            limit=TEST_BATCH if test else remaining,
            test=test,
            group_id=group_id,
            lead_ids=lead_ids,
            override=template_id,
        )
        sent, failed, skipped, stopped = await self._deliver(
            tenant_id, stored, settings, work, test=test
        )
        _log.info("outreach.run", tenant_id=str(tenant_id), sent=sent, failed=failed, test=test)
        await self._audit(
            "send.run",
            by=by,
            tenant_id=tenant_id,
            test=test,
            sent=sent,
            failed=failed,
            skipped=skipped,
            group_id=None if group_id is None else str(group_id),
            chosen_leads=None if lead_ids is None else len(lead_ids),
            template_id=None if template_id is None else str(template_id),
        )
        return RunResult(
            sent=sent,
            failed=failed,
            skipped=skipped,
            stopped=stopped,
            test=test,
            remaining_today=remaining if test else max(remaining - sent - failed, 0),
        )

    # Start, pause, and the background pass

    async def _with(self, agent: SalesAgent, **changes: object) -> SalesAgent:
        changed = SalesAgent(
            tenant_id=agent.tenant_id,
            hired_at=agent.hired_at,
            hired_by=agent.hired_by,
            settings=replace(agent.settings, **changes),  # type: ignore[arg-type]
        )
        await self._agents.save(changed, now=self._clock())
        return changed

    async def start(
        self, tenant_id: UUID, *, administrator: bool, by: UUID | None = None
    ) -> SalesAgent:
        """Let Sam send by itself, on the sending days, inside the sending hours and under
        the daily limit. Refused, with the reason, until the legal details are set."""
        if not administrator:
            raise PermissionDeniedError("only a tenant administrator can start Sam")
        agent = await self._agent(tenant_id)
        if agent.settings.test_mode:
            raise ConflictError(
                "Test mode is on, so Sam would only send samples. Turn test mode off in "
                "Settings, then start Sam."
            )
        problems = self._blockers(
            agent,
            await self._templates.get(tenant_id),
            await self._mailboxes.get(tenant_id),
            for_test=False,
        )
        if problems:
            raise ConflictError(" ".join(problems))
        started = await self._with(agent, running=True, mode="automatic")
        await self._audit(
            "sending.start", by=by, tenant_id=tenant_id, was_running=agent.settings.running
        )
        return started

    async def pause(
        self, tenant_id: UUID, *, administrator: bool, by: UUID | None = None
    ) -> SalesAgent:
        """Stop sending by itself. Settings, leads and history are kept."""
        if not administrator:
            raise PermissionDeniedError("only a tenant administrator can pause Sam")
        agent = await self._agent(tenant_id)
        paused = await self._with(agent, running=False)
        await self._audit(
            "sending.pause", by=by, tenant_id=tenant_id, was_running=agent.settings.running
        )
        return paused

    # Sends that got stuck

    async def sweep(self, tenant_id: UUID) -> SweepResult:
        """Settle sends the process left in `sending`. After `STUCK_AFTER` such a send is
        `unknown`; the mailbox's Sent folder is then read for it. Found: `sent`, at the
        time the mailbox shows. Clearly not there (the whole window was read): `failed`,
        "not found in Sent", which counts as a failed try. The folder cannot be read, or
        holds more mail than one look covers: still `unknown`, looked at again after
        `RECHECK_AFTER`. Nothing is ever sent from here."""
        now = self._clock()
        marked = await self._sends.mark_unknown(tenant_id, started_before=now - STUCK_AFTER)
        if marked:
            _log.warning("outreach.sends_unknown", tenant_id=str(tenant_id), count=marked)
            await self._checkpoint()
        waiting = await self._sends.unknown(
            tenant_id, checked_before=now - RECHECK_AFTER, limit=SWEEP_LIMIT
        )
        if not waiting:
            return SweepResult(marked=marked)
        # Each send is looked for in the Sent folder of the mailbox it went from.
        readable: dict[UUID | None, StoredMailbox | None] = {}
        for mailbox_id in {send.mailbox_id for send in waiting}:
            stored = await self.mailbox(tenant_id, mailbox_id)
            usable = (
                self._mail is not None
                and stored is not None
                and stored.state == "connected"
                and stored.can_read
            )
            readable[mailbox_id] = stored if usable else None
        if not any(readable.values()):
            # Cannot look: nothing is decided. A mailbox that may not be read keeps its
            # unknown sends until reading is approved.
            for send in waiting:
                await self._sends.mark_checked(send.id, now=now)
            await self._checkpoint()
            return SweepResult(marked=marked, waiting=len(waiting))
        assert self._mail is not None
        found = failed = unsettled = 0
        # Sent messages already matched in this pass, so two stuck sends with the same
        # subject cannot both claim one message.
        claimed: set[str] = set()
        for send in waiting:
            stored = readable.get(send.mailbox_id)
            if stored is None:
                await self._sends.mark_checked(send.id, now=now)
                unsettled += 1
                continue
            try:
                listing = await self._mail.inbox(
                    stored, after=send.created_at - SENT_BEFORE, limit=SENT_LOOK, folder="sent"
                )
            except (MailboxAuthError, ServiceUnavailableError) as error:
                _log.warning(
                    "outreach.sent_unreadable",
                    tenant_id=str(tenant_id),
                    error=type(error).__name__,
                )
                # This mailbox cannot be read now: its other sends wait for a later look.
                readable[send.mailbox_id] = None
                await self._sends.mark_checked(send.id, now=now)
                unsettled += 1
                continue
            match = await self._find_sent(tenant_id, send, listing, claimed)
            if match is not None:
                claimed.add(match.message_id)
                settled = await self._sends.resolve(
                    send.id,
                    status="sent",
                    message_id=send.header_id or match.message_id,
                    thread_id=send.header_id or match.thread_id,
                    error="",
                    finished_at=match.received_at,
                )
                found += int(settled)
                if settled:
                    await self._advance_after(send, sent_at=match.received_at)
            elif len(listing) < SENT_LOOK:
                settled = await self._sends.resolve(
                    send.id,
                    status="failed",
                    message_id="",
                    thread_id="",
                    error=NOT_IN_SENT,
                    finished_at=now,
                )
                if settled:
                    failed += 1
                    await self._count_failure(send, NOT_IN_SENT)
            else:
                # More mail was sent since than one look shows: not sure, so not decided.
                await self._sends.mark_checked(send.id, now=now)
                unsettled += 1
            await self._checkpoint()
        await self._checkpoint()
        _log.info(
            "outreach.sweep",
            tenant_id=str(tenant_id),
            marked=marked,
            sent=found,
            failed=failed,
            waiting=unsettled,
        )
        return SweepResult(marked=marked, sent=found, failed=failed, waiting=unsettled)

    async def _find_sent(
        self, tenant_id: UUID, send: Send, listing: list[InboxMessage], claimed: set[str]
    ) -> InboxMessage | None:
        """The Sent-folder message that is this send. By our own `Message-ID` when the
        send has one; otherwise by the same subject within minutes of the send, and only
        a message no other send of Sam's already accounts for."""
        if send.header_id:
            wanted = bare_message_id(send.header_id)
            return next(
                (item for item in listing if bare_message_id(item.message_id) == wanted), None
            )
        earliest = send.created_at - SENT_BEFORE
        latest = send.created_at + SENT_AFTER
        for item in sorted(listing, key=lambda message: message.received_at):
            if (
                item.subject.strip() == send.subject.strip()[:200]
                and earliest <= item.received_at <= latest
                and item.message_id not in claimed
                and not await self._sends.has_message(tenant_id, item.message_id)
            ):
                return item
        return None

    async def run_automatic(self, tenant_id: UUID) -> RunResult | None:
        """One background pass for one organization. Sends nothing, quietly, unless Sam is
        running, test mode is off, nothing is blocking, it is inside the sending hours and
        today's limit has room. Sends at most `PER_PASS` emails."""
        agent = await self._agents.get(tenant_id)
        if agent is None:
            return None
        settings = agent.settings
        if not settings.running or settings.mode != "automatic" or settings.test_mode:
            return None
        if not in_window(self._clock(), settings):
            return None
        template = await self._templates.get(tenant_id)
        stored = await self._mailboxes.get(tenant_id)
        if (
            self._blockers(agent, template, stored, for_test=False)
            or template is None
            or stored is None
            or self._secrets is None
        ):
            return None
        remaining = await self._remaining(tenant_id, settings)
        if remaining == 0:
            return None
        work = await self._work(
            tenant_id, settings, template, limit=min(remaining, PER_PASS), test=False
        )
        if not work:
            return None
        sent, failed, skipped, stopped = await self._deliver(
            tenant_id, stored, settings, work, test=False
        )
        _log.info(
            "outreach.pass", tenant_id=str(tenant_id), sent=sent, failed=failed, skipped=skipped
        )
        return RunResult(
            sent=sent,
            failed=failed,
            skipped=skipped,
            stopped=stopped,
            test=False,
            remaining_today=max(remaining - sent - failed, 0),
        )

    # Campaigns

    async def run_campaigns(self, tenant_id: UUID) -> RunResult | None:
        """One background pass over this organization's live campaigns. Sends nothing,
        quietly, while test mode is on, outside the sending hours, when the mailbox or
        the legal details are missing, or when today's limit is used up. Each campaign
        sends only on its own sending days and under its own caps; follow-ups go before
        new contacts. Sends at most `PER_PASS` emails in all."""
        if self._campaigns is None or self._leads is None or self._secrets is None:
            return None
        agent = await self._agents.get(tenant_id)
        if agent is None:
            return None
        settings = agent.settings
        # Test mode means nothing reaches a contact. Campaigns wait until it is off.
        if settings.test_mode or not in_hours(self._clock(), settings):
            return None
        live = await self._campaigns.live(tenant_id)
        if not live or legal_gaps(settings):
            return None
        # Campaigns by the mailbox they send from, in the order they were made.
        groups: dict[UUID | None, list[Campaign]] = {}
        for campaign in live:
            groups.setdefault(mailbox_id_of(campaign.mailbox), []).append(campaign)
        health = await self._scale.health(tenant_id) if self._scale is not None else {}
        sent = failed = skipped = 0
        stopped = ""
        remaining = 0
        sendable = False
        for mailbox_id, campaigns in groups.items():
            stored = await self.mailbox(tenant_id, mailbox_id)
            if stored is None or self._mailbox_problem(stored):
                continue
            paused = health.get(mailbox_key(mailbox_id))
            if paused is not None and paused.paused:
                # Sam paused this mailbox's campaigns for bounces or complaints.
                continue
            sendable = True
            left = await self._remaining(tenant_id, settings, stored)
            room = min(left, PER_PASS)
            done_here = 0
            for campaign in campaigns:
                if room <= 0:
                    break
                done = await self._campaign_pass(tenant_id, campaign, settings, stored, room=room)
                sent += done[0]
                failed += done[1]
                skipped += done[2]
                room -= done[0] + done[1]
                done_here += done[0] + done[1]
                if done[3]:
                    # Trouble with this mailbox stops its campaigns, not the others.
                    stopped = done[3]
                    break
            remaining += max(left - done_here, 0)
        if not sendable:
            return None
        if sent or failed or skipped:
            _log.info(
                "outreach.campaign_pass",
                tenant_id=str(tenant_id),
                sent=sent,
                failed=failed,
                skipped=skipped,
            )
        return RunResult(
            sent=sent,
            failed=failed,
            skipped=skipped,
            stopped=stopped,
            test=False,
            remaining_today=remaining,
        )

    def _today(self, settings: Settings) -> date:
        return self._clock().astimezone(ZoneInfo(settings.time_zone)).date()

    async def _steps_of(
        self, tenant_id: UUID, campaign: Campaign, version: int
    ) -> tuple[list[Step], dict[int, TemplateVersion]]:
        assert self._campaigns is not None
        steps = await self._campaigns.steps(tenant_id, campaign.id, version)
        templates: dict[int, TemplateVersion] = {}
        for step in steps:
            found = await self._campaigns.template(
                tenant_id, step.template_key, step.template_version
            )
            if found is not None:
                templates[step.position] = found
        return steps, templates

    async def _campaign_pass(
        self,
        tenant_id: UUID,
        campaign: Campaign,
        settings: Settings,
        stored: StoredMailbox,
        *,
        room: int,
    ) -> tuple[int, int, int, str]:
        """One campaign's share of the pass: close those whose last wait is over, then
        send what `pick` chooses. Returns sent, failed, skipped, and why it stopped."""
        assert self._campaigns is not None
        today = self._today(settings)
        now = self._clock()
        # Replies first: nobody who answered is closed as "no reply" or emailed again.
        if await self._campaigns.settle_replies(tenant_id, campaign.id, now=now):
            await self._checkpoint()
        enrolments = await self._campaigns.enrolments(
            tenant_id, campaign.id, states=tuple(SENDING_STATES), limit=100_000
        )
        versions: dict[int, tuple[list[Step], dict[int, TemplateVersion]]] = {}
        for item in enrolments:
            if item.campaign_version not in versions:
                versions[item.campaign_version] = await self._steps_of(
                    tenant_id, campaign, item.campaign_version
                )
        by_id = {item.id: item for item in enrolments}
        paces = [
            Pace(
                id=item.id,
                state=item.state,
                current_step=item.current_step,
                next_due=item.next_due,
                position=item.position,
                steps=len(versions[item.campaign_version][0]),
            )
            for item in enrolments
        ]
        for pace in closing(today, paces):
            await self._campaigns.update_enrolment(
                tenant_id,
                pace.id,
                now=now,
                state="completed_no_reply",
                next_due=None,
                reason="Every email went and no reply came.",
            )
        await self._checkpoint()

        def usable(pace: Pace, step: int) -> bool:
            # A step whose copy is past its valid-until day is held, with a warning on
            # the campaign, rather than sent out of date.
            template = versions[by_id[pace.id].campaign_version][1].get(step)
            return template is not None and (
                template.valid_until is None or template.valid_until >= today
            )

        variants: dict[int, dict[int, tuple[Variant, TemplateVersion]]] = {}
        if self._scale is not None:
            for version in versions:
                found: dict[int, tuple[Variant, TemplateVersion]] = {}
                for position, variant in (
                    await self._scale.variants(tenant_id, campaign.id, version)
                ).items():
                    copy = await self._campaigns.template(
                        tenant_id, variant.template_key, variant.template_version
                    )
                    if copy is not None:
                        found[position] = (variant, copy)
                variants[version] = found
        start, end = local_day(now, settings.time_zone)
        first_today, total_today = await self._campaigns.sent_between(
            tenant_id, campaign.id, start, end
        )
        chosen = pick(
            today,
            [pace for pace in paces if not (pace.current_step >= pace.steps)],
            policy=campaign.policy,
            new_today=first_today,
            total_today=total_today,
            room=room,
            usable=usable,
        )
        sent = failed = skipped = 0
        for choice in chosen:
            enrolment = by_id[choice.pace.id]
            steps, templates = versions[enrolment.campaign_version]
            template, arm = templates[choice.step], ""
            experiment = variants.get(enrolment.campaign_version, {}).get(choice.step)
            if experiment is not None:
                # Fixed per person: the same version every time for this enrolment.
                arm = arm_for(enrolment.id)
                if arm == "B":
                    template = experiment[1]
            outcome = await self._campaign_send(
                tenant_id,
                campaign,
                settings,
                stored,
                enrolment,
                step=choice.step,
                template=template,
                delays=[(item.delay, item.unit) for item in steps],
                variant=arm,
            )
            if outcome == "sent":
                sent += 1
            elif outcome == "failed":
                failed += 1
            elif outcome == "skipped":
                skipped += 1
            else:
                failed += 1
                return sent, failed, skipped, outcome
        return sent, failed, skipped, ""

    async def _campaign_send(
        self,
        tenant_id: UUID,
        campaign: Campaign,
        settings: Settings,
        stored: StoredMailbox,
        enrolment: Enrolment,
        *,
        step: int,
        template: TemplateVersion,
        delays: list[tuple[int, DelayUnit]],
        variant: str = "",
    ) -> str:
        """Send one campaign email. Returns `sent`, `failed`, `skipped`, or a sentence
        saying why the whole pass must stop."""
        assert self._campaigns is not None and self._leads is not None
        assert self._secrets is not None
        now = self._clock()
        lead = await self._leads.get(tenant_id, enrolment.lead_id)
        # Looked at again right before sending: a reply or a stop since the pick wins.
        if lead is None or lead.status != "active":
            replied = lead is not None and lead.status == "replied"
            await self._campaigns.update_enrolment(
                tenant_id,
                enrolment.id,
                now=now,
                state="replied" if replied else "stopped",
                next_due=None,
                reason="Replied." if replied else "Stopped: this person may not be emailed now.",
            )
            await self._checkpoint()
            return "skipped"
        since = max(enrolment.created_at, enrolment.replies_after or enrolment.created_at)
        if await self._campaigns.replied_since(tenant_id, lead.id, since):
            await self._campaigns.update_enrolment(
                tenant_id, enrolment.id, now=now, state="replied", next_due=None, reason="Replied."
            )
            await self._checkpoint()
            return "skipped"
        blocked = await self._orgs.blocked(tenant_id, [lead]) if self._orgs else {}
        if lead.id in blocked:
            await self._campaigns.update_enrolment(
                tenant_id,
                enrolment.id,
                now=now,
                state="stopped",
                next_due=None,
                rule="not_stopped",
                reason=f"Stopped: {blocked[lead.id]}",
            )
            await self._checkpoint()
            return "skipped"
        # Skip leads without an email address cleanly.
        if not lead.email.strip():
            await self._campaigns.update_enrolment(
                tenant_id,
                enrolment.id,
                now=now,
                state="held",
                next_due=None,
                rule="email",
                reason="Lead has no email address",
            )
            await self._checkpoint()
            return "skipped"
        # Before the first email only: a dead domain bounces, which hurts the mailbox.
        if (
            step == 1
            and self._domains is not None
            and await self._domains.accepts(tenant_id, lead.email) is False
        ):
            await self._campaigns.update_enrolment(
                tenant_id,
                enrolment.id,
                now=now,
                state="held",
                next_due=None,
                rule="mx",
                reason=held_by_mx(lead.email),
            )
            await self._checkpoint()
            return "skipped"
        tries = await self._sends.tries(tenant_id, lead.id, step)
        if tries is not None and tries.stopped:
            await self._campaigns.update_enrolment(
                tenant_id,
                enrolment.id,
                now=now,
                state="stopped",
                next_due=None,
                reason=tries.reason,
                rule="tries",
            )
            await self._checkpoint()
            return "skipped"
        if tries is not None and tries.next_try_at > now:
            return "skipped"
        # Campaign emails are sent as approved: nothing is added to them but the legal
        # footer. Merge fields the person approved are filled in.
        rendered = render(
            EmailTemplate(subject=template.subject, body=template.body),
            lead=lead,
            settings=replace(settings, signature="", append_booking=False),
        )
        if rendered.missing:
            await self._campaigns.update_enrolment(
                tenant_id,
                enrolment.id,
                now=now,
                state="stopped",
                next_due=None,
                rule="missing_field",
                reason=f"Stopped: no value for {', '.join(rendered.missing)} in email {step}.",
            )
            await self._checkpoint()
            return "skipped"
        link = url_for(self._secrets, self._public, tenant_id=tenant_id, lead_id=lead.id)
        header = self._header_for(stored)
        subject, rfc, in_reply_to, thread = rendered.subject, "", "", ""
        if campaign.thread_follow_ups:
            if step == 1:
                # Our own `Message-ID` on the first email, so the follow-ups can name it.
                # A Google send keeps `header_id` empty: the sweeper matches those by
                # subject and time, as before.
                rfc = header or new_message_id(stored.address)
            else:
                first = await self._campaigns.first_send(tenant_id, enrolment.id)
                if first is not None:
                    root = first.rfc_id or first.header_id
                    in_reply_to = root
                    thread = first.thread_id
                    subject = reply_subject(first.subject)
        send = replace(
            self._pending(
                tenant_id,
                lead_id=lead.id,
                to=lead.email,
                subject=subject,
                is_test=False,
                touch=step,
                header_id=header,
            ),
            campaign_id=campaign.id,
            enrolment_id=enrolment.id,
            step=step,
            rfc_id=rfc,
            mailbox_id=stored.mailbox_id,
            variant=variant,
        )
        body = rendered.body
        if stored.signature:
            # An extra mailbox's own signature, under the approved words.
            body = f"{body.rstrip()}\n\n{stored.signature}"
        raw = self._message(
            tenant_id,
            stored,
            settings,
            send,
            body=body,
            link=link,
            in_reply_to=in_reply_to,
        )
        if not await self._sends.begin(send):
            # This step already has a send that went or may have gone (one the sweeper is
            # still settling): never a second one.
            return "skipped"
        await self._checkpoint()
        outcome = await self._attempt(tenant_id, stored, send, raw, thread_id=thread)
        if outcome == "sent":
            await self._advance(
                tenant_id,
                enrolment,
                step=step,
                sent_at=now,
                settings=settings,
                campaign=campaign,
                delays=delays,
            )
            await self._checkpoint()
        return outcome

    async def send_answer(
        self,
        tenant_id: UUID,
        lead: Lead,
        *,
        subject: str,
        body: str,
        touch: int,
        in_reply_to: str = "",
        references: str = "",
        thread_id: str = "",
        mailbox_id: UUID | None = None,
    ) -> tuple[str, Send | None]:
        """Answer a reply, in the same conversation, on the same send path as every other
        email: saved as `sending` before the provider is called, the legal footer added,
        and never twice for one `touch` (each answer has its own number). Not while test
        mode is on, the mailbox has a problem or the legal details are missing. Returns
        `sent`, `failed`, `skipped`, or a sentence saying why nothing was sent, and the
        send when one was made. `mailbox_id`: the extra mailbox the conversation is in;
        the first mailbox when it is gone."""
        agent = await self._agent(tenant_id)
        settings = agent.settings
        if settings.test_mode:
            return "Test mode is on, so Sam does not answer real people.", None
        stored = (await self.mailbox(tenant_id, mailbox_id)) if mailbox_id else None
        if stored is None:
            stored = await self._mailboxes.get(tenant_id)
        problem = self._mailbox_problem(stored)
        if stored is None or problem or self._secrets is None or self._mail is None:
            return problem or "The mailbox is not connected.", None
        gaps = legal_gaps(settings)
        if gaps:
            return gaps[0], None
        link = url_for(self._secrets, self._public, tenant_id=tenant_id, lead_id=lead.id)
        send = self._pending(
            tenant_id,
            lead_id=lead.id,
            to=lead.email,
            subject=subject[:200],
            is_test=False,
            touch=touch,
            header_id=self._header_for(stored),
        )
        send = replace(send, mailbox_id=stored.mailbox_id)
        foot = footer(
            business_name=settings.business_name,
            mailing_address=settings.mailing_address,
            unsubscribe_url=link,
        )
        raw = compose(
            from_address=stored.address,
            from_name=stored.from_name or settings.sender_name,
            to=send.to_address,
            subject=send.subject,
            body=body,
            reply_to=settings.reply_to,
            foot=foot,
            unsubscribe_url=link,
            message_id=send.header_id,
            in_reply_to=in_reply_to,
            references=references,
        )
        if not await self._sends.begin(send):
            return "skipped", None
        await self._checkpoint()
        outcome = await self._attempt(tenant_id, stored, send, raw, thread_id=thread_id)
        return outcome, send

    async def _advance(
        self,
        tenant_id: UUID,
        enrolment: Enrolment,
        *,
        step: int,
        sent_at: datetime,
        settings: Settings,
        campaign: Campaign,
        delays: list[tuple[int, DelayUnit]],
    ) -> None:
        """After a confirmed send: the step is done and the next one (or the close) is
        due a wait after the day it actually went."""
        assert self._campaigns is not None
        sent_on = sent_at.astimezone(ZoneInfo(settings.time_zone)).date()
        await self._campaigns.update_enrolment(
            tenant_id,
            enrolment.id,
            now=self._clock(),
            state="in_sequence",
            current_step=step,
            last_sent_at=sent_at,
            next_due=due_after_send(
                sent_on,
                step,
                delays=delays,
                closure_wait=campaign.closure_wait,
                closure_unit=campaign.closure_unit,
                policy=campaign.policy,
            ),
            reason="",
            rule="",
        )

    async def _advance_after(self, send: Send, *, sent_at: datetime) -> None:
        """A stuck campaign send the Sent folder showed had gone: move its person on, as
        a send confirmed at once would have."""
        if (
            self._campaigns is None
            or send.enrolment_id is None
            or send.campaign_id is None
            or send.step is None
        ):
            return
        campaign = await self._campaigns.get(send.tenant_id, send.campaign_id)
        agent = await self._agents.get(send.tenant_id)
        if campaign is None or agent is None:
            return
        found = [
            item
            for item in await self._campaigns.enrolments(
                send.tenant_id, campaign.id, states=tuple(SENDING_STATES), limit=100_000
            )
            if item.id == send.enrolment_id
        ]
        if not found or found[0].current_step >= send.step:
            return
        steps = await self._campaigns.steps(send.tenant_id, campaign.id, found[0].campaign_version)
        await self._advance(
            send.tenant_id,
            found[0],
            step=send.step,
            sent_at=sent_at,
            settings=agent.settings,
            campaign=campaign,
            delays=[(item.delay, item.unit) for item in steps],
        )
