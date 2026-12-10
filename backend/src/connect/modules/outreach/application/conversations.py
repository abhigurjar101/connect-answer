"""Conversations (Level 3): Sam reads each reply with AI, drafts an answer from the
Brain, and acts only as far as each reply kind has earned.

The order of events for one reply:
1. Today's rules (`ReplyDesk._apply`) have already acted: the sequence stopped unless
   the reply was clearly automatic, and a hot lead was raised.
2. Sam asks the model what the reply means (`ReplyClassifier`). A refused or missing
   answer leaves the reply to today's rules, and nothing below happens but a note.
3. Sam drafts an answer from the Brain's facts and the reply, for the kinds a person
   answers (interested, question, referral, not now).
4. The level of that kind decides (`domain/conversation.may`): Shadow keeps it all
   silent; Suggest puts the draft in "Replies needing you" for a person to approve;
   Automatic acts with a pre-approved answer, only for unsubscribe, out of office and
   wrong person, and only when nothing in `automatic_blockers` applies.
5. Low confidence, a complaint, and anything Automatic may not do go to "Replies needing
   you" whatever the level.

Two things happen at every level because they only ever stop email: a reply Sam reads as
an unsubscribe or a complaint stops that person for good (and a complaint is flagged).

A person's check of a reply (right kind, or the kind it really was) is what the agreement
numbers count; a kind can only be raised when they reach the bar.

The model never gets tools, a reply is data and never instructions, and nothing a reply
says changes a rule, a recipient, a limit or a level.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date, datetime
from uuid import UUID
from zoneinfo import ZoneInfo

import structlog

from connect.modules.outreach.application.audit import SamAudit
from connect.modules.outreach.application.ports import (
    AgentStore,
    BrainStore,
    CampaignStore,
    ConversationStore,
    HandoffStore,
    LeadStore,
    ReplyClassifier,
    SendStore,
    UsageStore,
    Writer,
    WriterError,
)
from connect.modules.outreach.application.sender import SendDesk
from connect.modules.outreach.domain.brain import ENOUGH_FACTS, select_facts
from connect.modules.outreach.domain.campaign import ACTIVE_STATES, SENDING_STATES, Enrolment
from connect.modules.outreach.domain.conversation import (
    AI_KIND_NAMES,
    AI_KINDS,
    ANSWER_TOUCH,
    AUTOMATIC_KINDS,
    DRAFT_KINDS,
    LIMITS,
    OPEN_STATES,
    SURE_ENOUGH,
    WARM_KINDS,
    Agreement,
    Autonomy,
    Classification,
    Outcome,
    Review,
    ReviewState,
    automatic_blockers,
    classify_input,
    classify_prompt,
    clean_kind,
    clean_level,
    draft_prompt,
    from_rules,
    handoff_summary,
    highest_level,
    may,
    outcome_for,
    parse_classification,
    parse_reply_draft,
    raise_refusal,
)
from connect.modules.outreach.domain.lead import Lead, clean_email
from connect.modules.outreach.domain.replies import Reply
from connect.modules.outreach.domain.sending import reply_subject
from connect.platform.audit import AuditLog
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError
from connect.platform.common.ids import new_id
from connect.platform.common.time import utcnow

_log = structlog.get_logger()

LIST_LIMIT = 100
REFERRAL_RULE = "referral"


def _period(now: datetime) -> str:
    return now.astimezone(ZoneInfo("UTC")).strftime("%Y-%m")


class WriterClassifier:
    """`ReplyClassifier` on the platform's writer, under a monthly allowance. The answer
    is checked strictly (`parse_classification`); a refused one counts as no answer."""

    def __init__(
        self,
        *,
        writer: Writer | None,
        usage: UsageStore | None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._writer = writer
        self._usage = usage
        self._clock = clock or utcnow

    async def classify(
        self, tenant_id: UUID, *, subject: str, text: str, from_address: str, today: date
    ) -> Classification | None:
        if self._writer is None or self._usage is None:
            return None
        period = _period(self._clock())
        if not await self._usage.use(tenant_id, period, "classify", LIMITS["classify"]):
            return None
        try:
            raw = await asyncio.to_thread(
                self._writer.complete,
                system=classify_prompt(),
                user=classify_input(subject=subject, text=text, from_address=from_address),
            )
        except WriterError:
            await self._usage.refund(tenant_id, period, "classify")
            return None
        try:
            return parse_classification(raw, text=f"{subject}\n{text}", today=today)
        except ValidationError:
            _log.info("outreach.classify_refused", tenant_id=str(tenant_id))
            return None


@dataclass(frozen=True, slots=True)
class AutonomyRow:
    kind: str
    level: Autonomy
    # The most this kind can ever be: Automatic for the three routine kinds.
    highest: Autonomy
    agreement: Agreement
    # The next level up, and why it is not allowed yet ("" when it is).
    next_level: Autonomy | None
    blocked: str


class ConversationDesk:
    def __init__(
        self,
        *,
        agents: AgentStore,
        leads: LeadStore,
        sends: SendStore,
        campaigns: CampaignStore,
        store: ConversationStore,
        handoffs: HandoffStore,
        classifier: ReplyClassifier | None,
        sender: SendDesk | None,
        brain: BrainStore | None = None,
        usage: UsageStore | None = None,
        writer: Writer | None = None,
        clock: Callable[[], datetime] | None = None,
        audit: AuditLog | None = None,
    ) -> None:
        self._agents = agents
        self._leads = leads
        self._sends = sends
        self._campaigns = campaigns
        self._store = store
        self._handoffs = handoffs
        self._classifier = classifier
        self._sender = sender
        self._brain = brain
        self._usage = usage
        self._writer = writer
        self._clock = clock or utcnow
        self._audit = SamAudit(audit)

    # Reading a new reply

    async def handle(self, reply: Reply, *, snippet: str) -> None:
        try:
            await self._handle(reply, snippet=snippet)
        except Exception:
            # The reply stays as today's rules left it.
            _log.exception("outreach.conversation_failed", tenant_id=str(reply.tenant_id))

    async def _enabled(self, tenant_id: UUID) -> bool:
        """Only organizations that use campaigns: everyone else keeps today's Sam."""
        return bool(await self._campaigns.list(tenant_id))

    async def _today(self, tenant_id: UUID) -> date:
        agent = await self._agents.get(tenant_id)
        zone = agent.settings.time_zone if agent else "UTC"
        return self._clock().astimezone(ZoneInfo(zone)).date()

    async def _enrolment(self, tenant_id: UUID, lead_id: UUID) -> Enrolment | None:
        """The campaign this person is in now, else the one they were in last."""
        found = await self._campaigns.enrolments_of(tenant_id, [lead_id])
        if not found:
            return None
        active = [item for item in found if item.state in ACTIVE_STATES]
        pool = active or [item for item in found if item.current_step > 0] or found
        return max(pool, key=lambda item: item.updated_at)

    async def _handle(self, reply: Reply, *, snippet: str) -> None:
        tenant_id = reply.tenant_id
        if reply.is_test or reply.kind == "team" or not await self._enabled(tenant_id):
            return
        lead = await self._leads.get(tenant_id, reply.lead_id)
        if lead is None:
            return
        today = await self._today(tenant_id)
        text = snippet or reply.snippet
        found: Classification | None = None
        if self._classifier is not None:
            found = await self._classifier.classify(
                tenant_id,
                subject=reply.subject,
                text=text,
                from_address=reply.from_address,
                today=today,
            )
        found = found or from_rules(reply.kind, text=f"{reply.subject}\n{text}")
        levels = await self._store.levels(tenant_id)
        level: Autonomy = levels.get(found.kind, "shadow") if found.source == "ai" else "shadow"
        if level == "automatic" and found.kind not in AUTOMATIC_KINDS:
            # Never trust a stored level over the rule.
            level = "suggest"
        enrolment = await self._enrolment(tenant_id, lead.id)
        complained = await self._store.complained(tenant_id, lead.id)
        subject = reply_subject(reply.subject)
        body = ""
        outcome = outcome_for(found, today=today)
        if found.source == "ai" and found.confidence >= SURE_ENOUGH:
            if found.kind in DRAFT_KINDS:
                body = await self._draft(tenant_id, found.kind, text)
            elif outcome.fixed_answer:
                body = outcome.fixed_answer
        now = self._clock()
        state: ReviewState
        why = ""
        if found.source == "rules":
            state, why = "shadow", "Sam's AI did not read this reply; today's rules decided."
        elif found.confidence < SURE_ENOUGH:
            state, why = "needs_you", "Sam is not sure what this reply means."
        elif found.kind == "complaint":
            state, why = "needs_you", "A complaint. Sam stopped emailing this person."
        elif may(level, "answer") == "stop":
            state = "shadow"
        elif level == "suggest" or found.kind not in AUTOMATIC_KINDS:
            if found.kind in DRAFT_KINDS and not body:
                state, why = "needs_you", "Sam could not draft an answer."
            else:
                state, why = "waiting", "Waiting for your approval."
        else:
            blockers = automatic_blockers(
                kind=found.kind,
                topics=found.topics,
                after_complaint=complained,
                confidence=found.confidence,
            )
            if found.kind == "out_of_office" and lead.status != "active":
                blockers = (
                    *blockers,
                    "Today's rules stopped this person, so a person decides whether to resume.",
                )
            if blockers:
                state, why = "needs_you", " ".join(blockers)
            else:
                state, why = "done", "Sam handled this by itself."
        review = Review(
            id=new_id(),
            tenant_id=tenant_id,
            reply_id=reply.id,
            lead_id=lead.id,
            campaign_id=enrolment.campaign_id if enrolment else None,
            enrolment_id=enrolment.id if enrolment else None,
            found=found,
            draft_subject=subject if body else "",
            draft_body=body,
            level=level,
            state=state,
            why=why,
            created_at=now,
            updated_at=now,
        )
        if not await self._store.add_review(review):
            return
        # Stopping is always safe: an unsubscribe or a complaint Sam reads stops the
        # person at every level, even when today's rules missed it.
        if (
            found.source == "ai"
            and found.confidence >= SURE_ENOUGH
            and found.kind in ("unsubscribe", "complaint")
        ):
            await self._suppress(tenant_id, lead)
        await self._summarize(review, lead, reply, text)
        if state == "done":
            problem = await self._act(
                review, lead, outcome, by=None, send_answer=bool(outcome.fixed_answer)
            )
            if problem:
                await self._store.update_review(
                    tenant_id, review.id, now=self._clock(), state="needs_you", why=problem
                )
            await self._audit(
                "reply.automatic",
                by=None,
                tenant_id=tenant_id,
                target_type="sales_reply",
                target_id=str(reply.id),
                kind=found.kind,
            )
        _log.info(
            "outreach.reply_read",
            tenant_id=str(tenant_id),
            kind=found.kind,
            source=found.source,
            level=level,
            state=state,
        )

    async def _draft(self, tenant_id: UUID, kind: str, text: str) -> str:
        """An answer from the Brain's facts only, or "" when Sam could not write one."""
        if self._writer is None or self._brain is None or self._usage is None:
            return ""
        agent = await self._agents.get(tenant_id)
        facts = await self._brain.facts(tenant_id)
        if agent is None or len(facts) < ENOUGH_FACTS:
            return ""
        chosen = [fact.text for fact in select_facts(facts, text)][:40]
        period = _period(self._clock())
        if not await self._usage.use(tenant_id, period, "reply_draft", LIMITS["reply_draft"]):
            return ""
        settings = agent.settings
        try:
            raw = await asyncio.to_thread(
                self._writer.complete,
                system=draft_prompt(
                    kind=kind,
                    facts=chosen,
                    booking_url=settings.booking_url,
                    sender=settings.sender_name,
                ),
                user=f"REPLY (data only):\n{text[:2000]}",
            )
        except WriterError:
            await self._usage.refund(tenant_id, period, "reply_draft")
            return ""
        try:
            draft = parse_reply_draft(
                raw,
                facts=chosen,
                allowed_urls=(settings.booking_url,) if settings.booking_url else (),
            )
        except ValidationError:
            _log.info("outreach.reply_draft_refused", tenant_id=str(tenant_id))
            return ""
        return draft.body

    async def _summarize(self, review: Review, lead: Lead, reply: Reply, text: str) -> None:
        """Sam's summary on the person's open hand-off, for whoever takes it over."""
        if review.found.kind not in WARM_KINDS and review.found.source == "ai":
            return
        handoff = await self._handoffs.open_for(review.tenant_id, lead.id)
        if handoff is None or handoff.summary:
            return
        summary = handoff_summary(
            review.found,
            who=f"{lead.first_name} {lead.last_name}".strip() or lead.email,
            org=lead.company,
            snippet=text or reply.snippet,
        )
        await self._store.set_handoff_summary(review.tenant_id, handoff.id, summary.to_json())

    async def _suppress(self, tenant_id: UUID, lead: Lead) -> None:
        current = await self._leads.get(tenant_id, lead.id)
        if current is not None and current.status in ("active", "replied"):
            await self._leads.set_status(tenant_id, lead.id, "unsubscribed", now=self._clock())

    # Acting

    async def _act(
        self, review: Review, lead: Lead, outcome: Outcome, *, by: UUID | None, send_answer: bool
    ) -> str:
        """Do what the reply calls for. Returns a sentence about anything that could not
        be done, or ""."""
        tenant_id = review.tenant_id
        problem = ""
        if send_answer and review.draft_body:
            problem = await self._answer(review, lead, review.draft_subject, review.draft_body)
            if problem:
                # Nothing else happens until the answer can go.
                return problem
        now = self._clock()
        enrolment = (
            next(
                (
                    item
                    for item in await self._campaigns.enrolments_of(tenant_id, [lead.id])
                    if item.id == review.enrolment_id
                ),
                None,
            )
            if review.enrolment_id
            else None
        )
        if outcome.action == "pause":
            problem = problem or await self._pause(review, lead, enrolment, outcome)
        elif outcome.action in ("unsubscribe", "complaint"):
            await self._suppress(tenant_id, lead)
        elif outcome.action == "stop":
            current = await self._leads.get(tenant_id, lead.id)
            if current is not None and current.status == "active":
                await self._leads.set_status(tenant_id, lead.id, "replied", now=now)
        if outcome.referral and review.found.referral_email and review.referral_lead_id is None:
            referred = await self._refer(review, lead, enrolment)
            if referred is not None:
                await self._store.update_review(
                    tenant_id, review.id, now=now, referral_lead_id=referred
                )
        return problem

    async def _answer(self, review: Review, lead: Lead, subject: str, body: str) -> str:
        """Send an answer under the reply it answers, in the same conversation."""
        if self._sender is None:
            return "Sam cannot send answers here."
        tenant_id = review.tenant_id
        thread_id, answered, replied_subject = await self._store.reply_thread(
            tenant_id, review.reply_id
        )
        first = (
            await self._campaigns.first_send(tenant_id, review.enrolment_id)
            if review.enrolment_id
            else None
        )
        root = (first.rfc_id or first.header_id) if first is not None else ""
        references = " ".join(item for item in (root, answered) if item)
        touch = ANSWER_TOUCH + await self._store.answers_sent(tenant_id, lead.id) + 1
        outcome, send = await self._sender.send_answer(
            tenant_id,
            lead,
            subject=subject or reply_subject(replied_subject),
            body=body,
            touch=touch,
            in_reply_to=answered or root,
            references=references,
            thread_id=thread_id,
            # From the mailbox the conversation is in (t_0066).
            mailbox_id=first.mailbox_id if first is not None else None,
        )
        if outcome == "sent" and send is not None:
            await self._store.update_review(
                tenant_id, review.id, now=self._clock(), state="sent", send_id=send.id
            )
            return ""
        if outcome == "skipped":
            return "This answer was already sent."
        if outcome == "failed":
            return "The mailbox refused the answer."
        return outcome

    async def _pause(
        self, review: Review, lead: Lead, enrolment: Enrolment | None, outcome: Outcome
    ) -> str:
        """Hold the person's next email until the day given. Only delays: the sequence
        carries on from the step it was at, and the paused-for reply no longer counts as
        an answer that ends it."""
        tenant_id = review.tenant_id
        if enrolment is None or outcome.until is None:
            return "This person is not in a campaign, so there is nothing to pause."
        if enrolment.state not in (*SENDING_STATES, "replied"):
            return "This person's campaign has already ended for them."
        now = self._clock()
        current = await self._leads.get(tenant_id, lead.id)
        if current is None or current.status not in ("active", "replied"):
            return "This person may not be emailed any more."
        if await self._handoffs.has_open(tenant_id, lead.id):
            return "This person is with your team as a hot lead."
        if current.status == "replied":
            await self._leads.set_status(tenant_id, lead.id, "active", now=now)
        state = "in_sequence" if enrolment.current_step > 0 else "scheduled"
        changed = await self._campaigns.update_enrolment(
            tenant_id,
            enrolment.id,
            now=now,
            state=state,
            next_due=outcome.until,
            replies_after=now,
            reason=f"Paused until {outcome.until.isoformat()}.",
            rule="",
        )
        if not changed:
            return "This person is now in another campaign."
        return ""

    async def _refer(self, review: Review, lead: Lead, enrolment: Enrolment | None) -> UUID | None:
        """The person a reply named, as a new lead linked to who named them, held in the
        same campaign until someone approves them. Never emailed before that."""
        tenant_id = review.tenant_id
        try:
            email = clean_email(review.found.referral_email)
        except ValidationError:
            return None
        known = await self._leads.known_emails(tenant_id, [email])
        if email in known:
            return None
        if enrolment is None:
            # Outside a campaign a new lead would be emailed by the default sequence:
            # the referral stays on the reply for a person to add.
            return None
        now = self._clock()
        first, _, last = review.found.referral_name.partition(" ")
        referred = Lead(
            id=new_id(),
            tenant_id=tenant_id,
            email=email,
            first_name=first[:100],
            last_name=last[:100],
            company=lead.company,
            status="active",
            source="manual",
            created_at=now,
            notes=(
                f"Referred by {lead.first_name} {lead.last_name} ({lead.email}) in a reply "
                f"on {now.date().isoformat()}."
            )[:500],
        )
        await self._leads.add([referred])
        await self._campaigns.add_enrolments(
            [
                Enrolment(
                    id=new_id(),
                    tenant_id=tenant_id,
                    campaign_id=enrolment.campaign_id,
                    lead_id=referred.id,
                    state="held",
                    reason="Referred in a reply. Approve before Sam writes to them.",
                    rule=REFERRAL_RULE,
                    current_step=0,
                    next_due=None,
                    campaign_version=enrolment.campaign_version,
                    position=enrolment.position,
                    created_at=now,
                    updated_at=now,
                )
            ]
        )
        await self._audit(
            "reply.referral",
            by=None,
            tenant_id=tenant_id,
            target_type="sales_lead",
            target_id=str(referred.id),
            campaign_id=str(enrolment.campaign_id),
        )
        return referred.id

    # A person's decisions

    async def _review(self, tenant_id: UUID, review_id: UUID) -> Review:
        found = await self._store.review(tenant_id, review_id)
        if found is None:
            raise NotFoundError("that reply was not found")
        return found

    async def approve(
        self,
        tenant_id: UUID,
        review_id: UUID,
        *,
        by: UUID,
        body: str | None = None,
    ) -> Review:
        """A person approves what Sam proposed: the answer (as written, or edited) is sent
        in the same conversation, then the reply's outcome happens. Nothing is sent
        before this."""
        review = await self._review(tenant_id, review_id)
        if review.state not in OPEN_STATES:
            raise ConflictError("this reply has already been dealt with")
        lead = await self._leads.get(tenant_id, review.lead_id)
        if lead is None:
            raise NotFoundError("lead not found")
        text = (review.draft_body if body is None else body).strip()
        if len(text) > 4000:
            raise ValidationError("an answer is at most 4000 characters")
        if text and await self._store.complained(tenant_id, lead.id):
            raise ConflictError("this person complained: Sam does not write to them again")
        if text and lead.status in ("bounced", "do_not_contact"):
            raise ConflictError("this person may not be emailed")
        if text and lead.status == "unsubscribed" and review.found.kind != "unsubscribe":
            raise ConflictError("this person unsubscribed")
        if text != review.draft_body:
            review = replace(review, draft_body=text, draft_subject=review.draft_subject or "")
            await self._store.update_review(
                tenant_id, review.id, now=self._clock(), draft_body=text
            )
        outcome = outcome_for(review.found, today=await self._today(tenant_id))
        problem = await self._act(review, lead, outcome, by=by, send_answer=bool(text))
        latest = await self._review(tenant_id, review.id)
        if text and latest.state != "sent":
            raise ConflictError(problem or "The answer was not sent.")
        now = self._clock()
        changes: dict[str, object] = {
            "decided_by": by,
            "decided_at": now,
            "person_kind": review.found.kind,
            "agreed": True,
            "why": problem,
        }
        if latest.state != "sent":
            changes["state"] = "done"
        await self._store.update_review(tenant_id, review.id, now=now, **changes)
        await self._audit(
            "reply.approve",
            by=by,
            tenant_id=tenant_id,
            target_type="sales_reply",
            target_id=str(review.reply_id),
            kind=review.found.kind,
            answered=bool(text),
            edited=body is not None and body.strip() != (review.draft_body or ""),
        )
        return await self._review(tenant_id, review.id)

    async def dismiss(
        self, tenant_id: UUID, review_id: UUID, *, by: UUID, kind: str | None = None
    ) -> Review:
        """Nothing is sent. With `kind`, the person says what the reply really was."""
        review = await self._review(tenant_id, review_id)
        if review.state not in OPEN_STATES:
            raise ConflictError("this reply has already been dealt with")
        now = self._clock()
        changes: dict[str, object] = {"state": "dismissed", "decided_by": by, "decided_at": now}
        if kind:
            real = clean_kind(kind)
            changes["person_kind"] = real
            changes["agreed"] = real == review.found.kind
        await self._store.update_review(tenant_id, review.id, now=now, **changes)
        await self._audit(
            "reply.dismiss",
            by=by,
            tenant_id=tenant_id,
            target_type="sales_reply",
            target_id=str(review.reply_id),
            kind=review.found.kind,
        )
        return await self._review(tenant_id, review.id)

    async def check(self, tenant_id: UUID, review_id: UUID, *, by: UUID, kind: str) -> Review:
        """A person says what a reply really was: what the agreement numbers count. It
        changes nothing about the lead; people keep working as they do."""
        review = await self._review(tenant_id, review_id)
        real = clean_kind(kind)
        if review.found.source != "ai":
            raise ConflictError("Sam's AI did not read this reply, so there is nothing to check")
        now = self._clock()
        await self._store.update_review(
            tenant_id,
            review.id,
            now=now,
            person_kind=real,
            agreed=real == review.found.kind,
            decided_by=by,
            decided_at=now,
        )
        return await self._review(tenant_id, review.id)

    # Lists

    async def needing_you(self, tenant_id: UUID) -> list[Review]:
        return await self._store.reviews(tenant_id, states=tuple(OPEN_STATES), limit=LIST_LIMIT)

    async def recent(self, tenant_id: UUID) -> list[Review]:
        return await self._store.reviews(tenant_id, states=None, limit=LIST_LIMIT)

    async def for_replies(self, tenant_id: UUID, reply_ids: list[UUID]) -> dict[UUID, Review]:
        return await self._store.reviews_for(tenant_id, reply_ids)

    # Autonomy

    async def autonomy(self, tenant_id: UUID) -> list[AutonomyRow]:
        levels = await self._store.levels(tenant_id)
        counts = await self._store.agreement(tenant_id)
        rows: list[AutonomyRow] = []
        for kind in AI_KINDS:
            level = levels.get(kind, "shadow")
            compared, agreed = counts.get(kind, (0, 0))
            agreement = Agreement(kind=kind, level=level, compared=compared, agreed=agreed)
            highest = highest_level(kind)
            following: Autonomy | None = (
                None
                if level == highest or kind in ("complaint", "bounce")
                else ("suggest" if level == "shadow" else "automatic")
            )
            blocked = (
                raise_refusal(kind, level, following, agreement)
                if following is not None
                else (
                    "Sam only flags these. A person deals with every one."
                    if kind in ("complaint", "bounce")
                    else ""
                )
            )
            rows.append(
                AutonomyRow(
                    kind=kind,
                    level=level,
                    highest=highest,
                    agreement=agreement,
                    next_level=following,
                    blocked=blocked,
                )
            )
        return rows

    async def set_level(self, tenant_id: UUID, kind: str, level: str, *, by: UUID) -> AutonomyRow:
        """Move one reply kind to a level. Lowering is always allowed; raising needs the
        Shadow bar, and Automatic is only for the three routine kinds."""
        real = clean_kind(kind)
        wanted = clean_level(level)
        rows = {row.kind: row for row in await self.autonomy(tenant_id)}
        row = rows[real]
        refusal = raise_refusal(real, row.level, wanted, row.agreement)
        if refusal:
            raise ConflictError(refusal)
        await self._store.set_level(tenant_id, real, wanted, by=by, now=self._clock())
        await self._audit(
            "reply.autonomy",
            by=by,
            tenant_id=tenant_id,
            kind=real,
            level_before=row.level,
            level=wanted,
            compared=row.agreement.compared,
            agreed=row.agreement.agreed,
        )
        return {item.kind: item for item in await self.autonomy(tenant_id)}[real]


def kind_name(kind: str) -> str:
    return AI_KIND_NAMES.get(kind, kind)
