"""Sending the email.

Two things go out: a test, and a run to leads. A run is started by an administrator
pressing a button. Nothing here sends by itself on a schedule.

What keeps a lead from getting two copies: each send is saved as `sending`, and committed,
before Google is called. A database rule allows one real first email per lead. If the
process stops between the save and Google's answer, the row stays `sending`, and that lead
is never sent to again by this code, because the email may have gone.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from uuid import UUID

import structlog

from connect.integrations.ports import (
    GoogleMail,
    MailboxAuthError,
    MailRejected,
    MicrosoftMail,
    SendAsDenied,
    SentMail,
)
from connect.modules.outreach.application.mailbox import (
    NOT_SWITCHED_ON,
    MailAccess,
    provider_name,
)
from connect.modules.outreach.application.ports import (
    AgentStore,
    FollowUpStore,
    GroupStore,
    MailboxStore,
    Secrets,
    SendStore,
    StoredMailbox,
    TemplateStore,
)
from connect.modules.outreach.application.tracking import click_url, open_url
from connect.modules.outreach.application.unsubscribe import url_for
from connect.modules.outreach.domain.agent import SalesAgent, Settings
from connect.modules.outreach.domain.groups import choose_template
from connect.modules.outreach.domain.lead import Lead
from connect.modules.outreach.domain.mailbox import daily_cap_for
from connect.modules.outreach.domain.schedule import PER_PASS, in_window
from connect.modules.outreach.domain.sending import (
    TEST_BATCH,
    TEST_NOTE,
    TEST_SUBJECT,
    Send,
    compose,
    footer,
    local_day,
)
from connect.modules.outreach.domain.template import EmailTemplate, render
from connect.modules.outreach.domain.tracking import html_version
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
    ) -> None:
        """`checkpoint` commits what has been saved so far and leaves the session ready
        for more work."""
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
                google=google, microsoft=microsoft, secrets=secrets, mailboxes=mailboxes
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
            if not settings.business_name:
                found.append("Add your business name in Settings. Every email shows it.")
            if not settings.mailing_address:
                found.append("Add your mailing address in Settings. Every email must show it.")
        return tuple(found)

    async def overview(self, tenant_id: UUID) -> SendOverview:
        agent = await self._agent(tenant_id)
        settings = agent.settings
        template = await self._templates.get(tenant_id)
        stored = await self._mailboxes.get(tenant_id)
        start, end = local_day(self._clock(), settings.time_zone)
        sent_today = await self._sends.real_between(tenant_id, start, end)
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
        return daily_cap_for(settings.daily_cap, personal=stored is not None and stored.personal)

    async def _call(self, stored: StoredMailbox, raw: bytes) -> SentMail:
        assert self._mail is not None
        return await self._mail.send(stored, raw)

    async def _attempt(self, tenant_id: UUID, stored: StoredMailbox, send: Send, raw: bytes) -> str:
        """Send one saved message. Returns `sent`, `failed`, or a sentence saying why the
        whole run must stop. The result is committed either way."""
        try:
            sent = await self._call(stored, raw)
        except SendAsDenied as error:
            await self._sends.finish(
                send.id, status="failed", message_id="", error=str(error), now=self._clock()
            )
            await self._mailboxes.set_state(tenant_id, "needs_it_setup", now=self._clock())
            await self._checkpoint()
            return str(error)
        except MailboxAuthError as error:
            await self._sends.finish(
                send.id, status="failed", message_id="", error=str(error), now=self._clock()
            )
            await self._mailboxes.mark_needs_reconnect(tenant_id, now=self._clock())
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
        )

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
        first = await self._sends.unsent_leads(tenant_id, limit=1)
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
            total += await self._sends.count_due_follow_ups(tenant_id, touch, sent_before=cutoff)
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
        if test:
            return await self._firsts(
                tenant_id,
                await self._sends.unsent_leads(
                    tenant_id, limit=limit, group_id=group_id, lead_ids=lead_ids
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
                tenant_id, touch, sent_before=cutoff, limit=limit - len(work)
            )
            work.extend((touch, step, lead) for lead in due)
        if len(work) < limit:
            fresh = await self._sends.unsent_leads(
                tenant_id, limit=limit - len(work), group_id=group_id, lead_ids=lead_ids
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
            )
            body = f"{TEST_NOTE}{rendered.body}" if test else rendered.body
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
            raw = compose(
                from_address=stored.address,
                from_name=settings.sender_name,
                to=to,
                subject=subject,
                body=body,
                reply_to=settings.reply_to,
                foot=foot,
                unsubscribe_url=link,
                html=html,
            )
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

    def _click_wrapper(self, tenant_id: UUID, send_id: UUID) -> Callable[[str], str]:
        secrets, public = self._secrets, self._public
        assert secrets is not None

        def wrap(target: str) -> str:
            return click_url(secrets, public, tenant_id=tenant_id, send_id=send_id, target=target)

        return wrap

    async def _remaining(self, tenant_id: UUID, settings: Settings) -> int:
        start, end = local_day(self._clock(), settings.time_zone)
        cap = self._cap(settings, await self._mailboxes.get(tenant_id))
        return max(cap - await self._sends.real_between(tenant_id, start, end), 0)

    async def run(
        self,
        tenant_id: UUID,
        *,
        administrator: bool,
        group_id: UUID | None = None,
        lead_ids: list[UUID] | None = None,
        template_id: UUID | None = None,
    ) -> RunResult:
        """Send what is due now, up to today's limit: follow-ups, then first emails. In
        test mode, send up to three samples to the test address and contact nobody. Only
        an administrator can start a run."""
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

    async def start(self, tenant_id: UUID, *, administrator: bool) -> SalesAgent:
        """Let Sam send by itself, inside the sending hours and under the daily limit."""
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
        return await self._with(agent, running=True, mode="automatic")

    async def pause(self, tenant_id: UUID, *, administrator: bool) -> SalesAgent:
        """Stop sending by itself. Settings, leads and history are kept."""
        if not administrator:
            raise PermissionDeniedError("only a tenant administrator can pause Sam")
        return await self._with(await self._agent(tenant_id), running=False)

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
