"""Replies: reading them from the mailbox, what they do to a lead, and the Hot leads list.

Sam looks at new inbox messages and keeps only those in a conversation it started. Of
those it keeps the sender, the subject and Google's short preview, never the full text.
A reply that is not clearly automatic stops the sequence for that lead at once.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID

import structlog

from connect.integrations.ports import GoogleMail, MailboxAuthError, MicrosoftMail, ReadDenied
from connect.modules.outreach.application.audit import SamAudit
from connect.modules.outreach.application.hot import HotLeads
from connect.modules.outreach.application.mailbox import MailAccess, provider_name
from connect.modules.outreach.application.ports import (
    AgentStore,
    Conversations,
    HandoffStore,
    LeadStore,
    MailboxDirectory,
    MailboxStore,
    ReplyStore,
    Secrets,
    SendStore,
    StoredMailbox,
)
from connect.modules.outreach.domain.alerts import is_hot
from connect.modules.outreach.domain.lead import Lead
from connect.modules.outreach.domain.replies import (
    REPLY_KINDS,
    Handoff,
    HandoffStatus,
    Reply,
    ReplyKind,
    classify,
    lead_status_after,
    short,
)
from connect.platform.audit import AuditLog
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    ValidationError,
)
from connect.platform.common.ids import new_id
from connect.platform.common.time import utcnow

_log = structlog.get_logger()

# Look back this far at most the first time, and overlap each check a little so a message
# that arrives while one is running is not missed. Messages are counted once either way.
LOOKBACK = timedelta(days=30)
OVERLAP = timedelta(hours=1)
INBOX_LIMIT = 100
LIST_LIMIT = 100

HandoffAction = Literal["accept", "schedule", "won", "lost", "return"]
_STATUS_FOR: dict[str, HandoffStatus] = {
    "accept": "accepted",
    "schedule": "scheduled",
    "won": "won",
    "lost": "lost",
    "return": "returned",
}


@dataclass(frozen=True, slots=True)
class CheckResult:
    # New replies saved.
    found: int
    # Leads whose emails stopped because of a reply.
    stopped: int
    # New Hot leads.
    hot: int
    # Why nothing was checked, or empty.
    reason: str = ""
    # Of `found`, replies to test emails. They change nothing about the lead.
    test: int = 0
    # False when the reason is not something to fix, such as nothing sent yet.
    problem: bool = True


class ReplyDesk:
    def __init__(
        self,
        *,
        agents: AgentStore,
        leads: LeadStore,
        sends: SendStore,
        mailboxes: MailboxStore,
        replies: ReplyStore,
        handoffs: HandoffStore,
        google: GoogleMail,
        secrets: Secrets | None,
        checkpoint: Callable[[], Awaitable[None]],
        hot: HotLeads | None = None,
        clock: Callable[[], datetime] | None = None,
        microsoft: MicrosoftMail | None = None,
        audit: AuditLog | None = None,
        conversations: Conversations | None = None,
        directory: MailboxDirectory | None = None,
    ) -> None:
        """`conversations` lets Sam read each new reply with AI as well (Level 3): in
        Shadow by default, so people work exactly as before. `directory`: the extra
        mailboxes, whose replies are read too (t_0066)."""
        self._directory = directory
        self._conversations = conversations
        self._audit = SamAudit(audit)
        self._hot = hot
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
        self._agents = agents
        self._leads = leads
        self._sends = sends
        self._mailboxes = mailboxes
        self._replies = replies
        self._handoffs = handoffs
        self._google = google
        self._secrets = secrets
        self._checkpoint = checkpoint
        self._clock = clock or utcnow

    # Reading the mailbox

    async def check(self, tenant_id: UUID) -> CheckResult:
        """Look at new inbox messages and act on replies to Sam's emails. Safe to run as
        often as wanted: a message is counted once."""
        if await self._agents.get(tenant_id) is None:
            return CheckResult(0, 0, 0, "Sam is not set up.")
        # A hot lead nobody answered is reminded about whether or not replies can be read.
        if self._hot is not None:
            await self._hot.remind(tenant_id)
        result = await self._check_one(
            tenant_id, await self._mailboxes.get(tenant_id), self._mailboxes
        )
        if self._directory is None:
            return result
        # Every other connected mailbox too (t_0066). The first mailbox's answer is the
        # one reported when it could not be read; what the others found is added.
        for mailbox_id in await self._directory.readable(tenant_id):
            store = self._directory.store(mailbox_id)
            more = await self._check_one(tenant_id, await store.get(tenant_id), store)
            result = CheckResult(
                found=result.found + more.found,
                stopped=result.stopped + more.stopped,
                hot=result.hot + more.hot,
                reason=result.reason,
                test=result.test + more.test,
                problem=result.problem,
            )
        return result

    async def _check_one(
        self, tenant_id: UUID, stored: StoredMailbox | None, store: MailboxStore
    ) -> CheckResult:
        """Look at one mailbox's new inbox messages."""
        if self._mail is None or stored is None or stored.state != "connected":
            return CheckResult(0, 0, 0, "The mailbox is not connected.")
        if not stored.can_read:
            return CheckResult(0, 0, 0, "Reading replies was not approved.")
        first = await self._sends.first_sent_at(tenant_id)
        if first is None:
            return CheckResult(
                0,
                0,
                0,
                "No emails have gone out yet, so there is nothing to reply to.",
                problem=False,
            )
        now = self._clock()
        since = (stored.replies_checked_at - OVERLAP) if stored.replies_checked_at else first
        after = max(since, now - LOOKBACK)
        try:
            inbox = await self._mail.inbox(stored, after=after, limit=INBOX_LIMIT)
        except ReadDenied:
            await store.set_can_read(tenant_id, False, now=now)
            await self._checkpoint()
            return CheckResult(0, 0, 0, "Reading replies was not approved.")
        except MailboxAuthError:
            await store.mark_needs_reconnect(tenant_id, now=now)
            await self._checkpoint()
            return CheckResult(
                0, 0, 0, f"{provider_name(stored)} stopped accepting the connection."
            )

        found = stopped = hot = test = 0
        for message in inbox:
            sent = await self._sends.by_thread(tenant_id, message.thread_id)
            if sent is None or sent.lead_id is None or message.received_at < sent.created_at:
                continue
            if message.from_address in (stored.address, stored.connected_user) and not (
                # A test email often goes to the business's own mailbox, so a reply to it
                # comes from that mailbox too. The arriving copy of the test email itself
                # has the same subject and is not a reply.
                sent.is_test
                and message.subject != sent.subject
                and not await self._sends.has_message(tenant_id, message.message_id)
            ):
                continue
            reply = Reply(
                id=new_id(),
                tenant_id=tenant_id,
                lead_id=sent.lead_id,
                thread_id=message.thread_id,
                message_id=message.message_id,
                from_address=message.from_address,
                subject=message.subject,
                snippet=short(message.snippet),
                kind=classify(
                    from_address=message.from_address,
                    subject=message.subject,
                    snippet=message.snippet,
                    automatic=message.automatic,
                ),
                received_at=message.received_at,
                created_at=now,
                is_test=sent.is_test,
                header_id=message.header_id,
                mailbox_id=stored.mailbox_id,
            )
            if not await self._replies.add(reply):
                continue
            found += 1
            if reply.is_test:
                # The lead never saw a test email, so its reply changes nothing about them.
                test += 1
                continue
            did_stop, did_hand_off = await self._apply(reply)
            stopped += did_stop
            hot += did_hand_off
            if self._conversations is not None:
                # Today's rules have already acted. Sam's own reading comes after, and a
                # failure there never stops replies from being read.
                await self._checkpoint()
                await self._conversations.handle(reply, snippet=message.snippet)
        team = await self._team_replies(tenant_id, stored, after, now)
        await store.set_replies_checked(tenant_id, now)
        await self._checkpoint()
        _log.info("outreach.team_replies", tenant_id=str(tenant_id), found=team)
        _log.info("outreach.replies", tenant_id=str(tenant_id), found=found, hot=hot)
        return CheckResult(found=found, stopped=stopped, hot=hot, test=test)

    async def _apply(self, reply: Reply) -> tuple[int, int]:
        """What a reply does to its lead. Returns (stopped, handed off) as 0 or 1 each."""
        lead = await self._leads.get(reply.tenant_id, reply.lead_id)
        if lead is None:
            return 0, 0
        stopped = 0
        new = lead_status_after(reply.kind)
        # A permanent stop is never softened, and a lead marked do not contact stays so.
        if new is not None and lead.status in ("active", "replied") and new != lead.status:
            await self._leads.set_status(reply.tenant_id, reply.lead_id, new, now=self._clock())
            stopped = 1 if lead.status == "active" else 0
        handed = 0
        agent = await self._agents.get(reply.tenant_id)
        if agent is not None and is_hot(reply.kind, agent.settings):
            if self._hot is not None:
                handed = int(
                    await self._hot.raise_hot(
                        reply.tenant_id,
                        reply.lead_id,
                        reason=reply.kind,
                        said=reply.snippet,
                        reply_id=reply.id,
                    )
                )
            elif not await self._handoffs.has_open(reply.tenant_id, reply.lead_id):
                now = self._clock()
                await self._handoffs.add(
                    Handoff(
                        id=new_id(),
                        tenant_id=reply.tenant_id,
                        lead_id=reply.lead_id,
                        reply_id=reply.id,
                        status="new",
                        meeting_at=None,
                        note="",
                        created_at=now,
                        updated_at=now,
                        reason=reply.kind,
                    )
                )
                handed = 1
        return stopped, handed

    async def _team_replies(
        self,
        tenant_id: UUID,
        stored: StoredMailbox,
        after: datetime,
        now: datetime,
    ) -> int:
        """Replies someone on the team sent by hand in a conversation Sam started. A lead
        a person is talking to gets no more emails from Sam, and its hot lead is marked as
        answered so nobody is reminded about it. When the provider cannot be reached the
        error goes to the caller, so the check is not marked done and the same window is
        read again next time. A mailbox that lets the inbox be read but not the sent
        folder is a permission the client may leave off: that is logged and the check
        goes on without team replies."""
        try:
            assert self._mail is not None
            sent = await self._mail.inbox(stored, after=after, limit=INBOX_LIMIT, folder="sent")
        except MailboxAuthError as error:
            _log.warning(
                "outreach.team_replies_unread", tenant_id=str(tenant_id), error=type(error).__name__
            )
            return 0
        found = 0
        for message in sent:
            first = await self._sends.by_thread(tenant_id, message.thread_id)
            if (
                first is None
                or first.is_test
                or first.lead_id is None
                or message.received_at < first.created_at
            ):
                continue
            if await self._sends.has_message(tenant_id, message.message_id):
                continue
            reply = Reply(
                id=new_id(),
                tenant_id=tenant_id,
                lead_id=first.lead_id,
                thread_id=message.thread_id,
                message_id=message.message_id,
                from_address=stored.address,
                subject=message.subject,
                snippet=short(message.snippet),
                kind="team",
                received_at=message.received_at,
                created_at=now,
                mailbox_id=stored.mailbox_id,
            )
            if not await self._replies.add(reply):
                continue
            found += 1
            lead = await self._leads.get(tenant_id, first.lead_id)
            if lead is not None and lead.status == "active":
                await self._leads.set_status(tenant_id, lead.id, "replied", now=now)
            handoff = await self._handoffs.open_for(tenant_id, first.lead_id)
            if handoff is not None and handoff.team_replied_at is None:
                await self._handoffs.set_team_replied(tenant_id, handoff.id, message.received_at)
                if handoff.status == "new":
                    await self._handoffs.update(
                        tenant_id,
                        handoff.id,
                        status="accepted",
                        meeting_at=handoff.meeting_at,
                        now=now,
                    )
        return found

    # Logged by hand

    async def log(self, tenant_id: UUID, lead_id: UUID, kind: str) -> Reply:
        """Record a reply that did not come through the mailbox, such as a phone call."""
        if kind not in REPLY_KINDS or kind in ("bounce", "team"):
            raise ValidationError("choose what the lead said")
        lead = await self._lead(tenant_id, lead_id)
        now = self._clock()
        reply = Reply(
            id=new_id(),
            tenant_id=tenant_id,
            lead_id=lead.id,
            thread_id="",
            message_id="",
            from_address=lead.email,
            subject="Logged by hand",
            snippet="",
            kind=_as_kind(kind),
            received_at=now,
            created_at=now,
        )
        await self._replies.add(reply)
        await self._apply(reply)
        return reply

    # Lists

    async def replies(self, tenant_id: UUID, *, kind: str | None) -> list[Reply]:
        if kind is not None and kind not in REPLY_KINDS:
            raise ValidationError("unknown reply type")
        return await self._replies.list(tenant_id, kind=kind, limit=LIST_LIMIT)

    async def handoffs(self, tenant_id: UUID, *, include_returned: bool) -> list[Handoff]:
        return await self._handoffs.list(
            tenant_id, include_returned=include_returned, limit=LIST_LIMIT
        )

    async def update_handoff(
        self,
        tenant_id: UUID,
        handoff_id: UUID,
        *,
        action: str,
        meeting_at: datetime | None,
        by: UUID | None = None,
    ) -> Handoff:
        status = _STATUS_FOR.get(action)
        if status is None:
            raise ValidationError("choose what to do with this lead")
        handoff = await self._handoffs.get(tenant_id, handoff_id)
        if handoff is None:
            raise NotFoundError("hot lead not found")
        if action == "schedule" and meeting_at is None:
            raise ValidationError("choose the meeting time")
        if handoff.status in ("won", "lost", "returned") and action != "return":
            raise ConflictError("this lead is already closed")
        now = self._clock()
        await self._handoffs.update(
            tenant_id,
            handoff_id,
            status=status,
            meeting_at=meeting_at if action == "schedule" else handoff.meeting_at,
            now=now,
        )
        if action in ("accept", "schedule", "won") and handoff.team_replied_at is None:
            # Someone on the team has it in hand: no reminder.
            await self._handoffs.set_team_replied(tenant_id, handoff_id, now)
        if action == "return":
            # Sam carries on with the lead: the follow-ups start again.
            lead = await self._leads.get(tenant_id, handoff.lead_id)
            if lead is not None and lead.status == "replied":
                await self._leads.set_status(tenant_id, lead.id, "active", now=now)
        await self._audit(
            "handoff.update",
            by=by,
            tenant_id=tenant_id,
            target_type="sales_handoff",
            target_id=str(handoff_id),
            action=action,
            status_before=handoff.status,
            status=status,
            lead_id=str(handoff.lead_id),
        )
        updated = await self._handoffs.get(tenant_id, handoff_id)
        assert updated is not None
        return updated

    async def _lead(self, tenant_id: UUID, lead_id: UUID) -> Lead:
        lead = await self._leads.get(tenant_id, lead_id)
        if lead is None:
            raise NotFoundError("lead not found")
        return lead


def _as_kind(kind: str) -> ReplyKind:
    assert kind in REPLY_KINDS
    return kind  # type: ignore[return-value]
