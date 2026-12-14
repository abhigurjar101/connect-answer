"""The AI agents wired to the organization's records.

Each agent reads through the owner modules' own services on the tenant's session and
carries a proposal out through them, after a person approves:

- **insurance** reads a person's policies in `coverage` and asks the payer through
  coverage's eligibility checks (the `EligibilitySource` port: Availity, or the local
  stand-in on a developer's machine). Only when Eligibility (or Intake) is switched on.
- **appointment** reads the appointment types and free times in `scheduling` and books
  through `SchedulingService.book`, the one booking path, as the approving person.
- **communication** drafts a text or an email; it leaves through `messaging`, which asks
  the contact's consent and keeps the quiet hours.
- **summary** reads the contact, its orders (when the person may see orders), policies,
  appointments and notes, and saves the approved summary as a note in `workqueue`.

Which agents are on is read from the control plane: Connect Answer switches each on per
organization in the admin portal (a plan row, like Intake and Scribe); off until then. The
model is our own Azure OpenAI deployment (records may hold patient data), metered by the
AI usage meter; on a developer's machine and in tests, the local draft model, metered too.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from uuid import UUID

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from connect.ai.agents.api import AgentsRuntime
from connect.ai.agents.application import AgentDesk, AgentPort
from connect.ai.agents.domain import (
    SPECS,
    AgentKey,
    Gathered,
    Option,
    Outcome,
    Proposal,
)
from connect.ai.agents.infrastructure import SqlProposalStore
from connect.ai.agents.registry import registered_agents
from connect.ai.copilot.domain import Found
from connect.composition.ai.wiring import azure_model, metered
from connect.integrations.llm.local_drafts import DraftEchoModel
from connect.integrations.ports import LanguageModel, OutsideSystemError
from connect.platform.auth.permissions import granted_level
from connect.platform.common.errors import NotFoundError
from connect.platform.common.time import utcnow
from connect.platform.config.settings import Settings
from connect.platform.persistence.audit_log import SqlAuditLog
from connect.platform.persistence.databases import get_databases
from connect.platform.security.catalog import ORDERS_SEE, Level
from connect.platform.tenancy.context import apply_session_context, require_rls

log = structlog.get_logger(__name__)

ELIGIBILITY = "eligibility"
SENT = ("sent", "delivered", "queued", "scheduled")


class GrantedLevels:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def level(self, tenant_id: UUID, user_id: UUID, permission: str) -> int:
        return int(await granted_level(self._session, user_id, permission))


async def _contact_of(
    session: AsyncSession, tenant_id: UUID, record_type: str, record_id: UUID
) -> UUID:
    """The contact a record is about: the contact itself, or an order's contact."""
    if record_type == "contact":
        from connect.composition.contacts.wiring import contact_service

        person = await contact_service(session).get(tenant_id, record_id)
        if person is None or person.tenant_id != tenant_id:
            raise NotFoundError("that contact is not in your records")
        return person.id
    from connect.composition.orders.wiring import order_service

    order = await order_service(session).get(tenant_id, record_id)
    if order is None or order.tenant_id != tenant_id:
        raise NotFoundError("that order is not in your records")
    return order.contact_id


def _when(moment: datetime) -> str:
    return f"{moment:%A %B} {moment.day}, {moment:%I:%M %p} UTC".replace(" 0", " ")


class InsuranceAgent:
    def __init__(self, session: AsyncSession, settings: Settings, *, eligibility_on: bool) -> None:
        self._session = session
        self._settings = settings
        self._eligibility_on = eligibility_on

    async def gather(
        self, tenant_id: UUID, user_id: UUID, record_type: str, record_id: UUID, instructions: str
    ) -> Gathered:
        from connect.composition.coverage.wiring import policy_service

        contact = await _contact_of(self._session, tenant_id, record_type, record_id)
        policies = await policy_service(self._session).of_contact(tenant_id, contact)
        facts = tuple(
            Found(
                "coverage_policy",
                str(p.id),
                f"{p.payer_name or p.payer_id or 'Payer'} ({p.level})",
                f"plan {p.plan_name or 'not named'}; starts {p.starts or 'not known'}; "
                f"ends {p.ends or 'open'}; member id on file: {'yes' if p.member_id else 'no'}",
            )
            for p in policies
        )
        options = tuple(
            Option(str(p.id), f"{p.payer_name or p.payer_id} ({p.level})", p.plan_name)
            for p in policies
            if p.payer_id and p.active
        )
        if options:
            draft = (
                f"Ask {options[0].label} whether the policy covers this person today. "
                f"{len(options)} policy on file can be checked."
                if len(options) == 1
                else f"Ask {options[0].label} first, as the primary policy. "
                f"{len(options)} policies on file can be checked."
            )
        else:
            draft = (
                "No active policy with a payer from your list is on file, "
                "so no payer can be asked yet."
            )
        return Gathered("Insurance check", facts, options, draft)

    async def carry_out(self, proposal: Proposal, *, by: UUID, choice: str, body: str) -> Outcome:
        if not self._eligibility_on:
            return Outcome(
                False,
                problem=(
                    "Eligibility checks are not switched on for your organization; "
                    "the payer was not asked."
                ),
            )
        from connect.composition.coverage.eligibility import eligibility_services
        from connect.modules.coverage.application.checks import CheckAsk

        contact = await _contact_of(
            self._session, proposal.tenant_id, proposal.record_type, proposal.record_id
        )
        checks = eligibility_services(self._settings)(self._session)
        asked = await checks.request(
            proposal.tenant_id,
            by,
            CheckAsk(
                policy_id=UUID(choice),
                contact_id=contact,
                order_id=proposal.record_id if proposal.record_type == "order" else None,
            ),
            reason="asked",
        )
        return Outcome(True, "eligibility_check", str(asked.check.id))


class AppointmentAgent:
    def __init__(
        self, session: AsyncSession, settings: Settings, now: Callable[[], datetime]
    ) -> None:
        self._session = session
        self._settings = settings
        self._now = now

    async def gather(
        self, tenant_id: UUID, user_id: UUID, record_type: str, record_id: UUID, instructions: str
    ) -> Gathered:
        from connect.composition.scheduling.wiring import scheduling_service

        contact = await _contact_of(self._session, tenant_id, record_type, record_id)
        scheduling = scheduling_service(self._session)
        types = await scheduling.types(tenant_id, active_only=True)
        asked = instructions.lower()
        chosen = next((t for t in types if t.name.lower() in asked), types[0] if types else None)
        booked, _ = await scheduling.page(tenant_id, contact_id=contact, limit=10)
        facts = tuple(
            Found(
                "appointment", str(a.id), f"Appointment {_when(a.starts_at)}", f"status {a.status}"
            )
            for a in booked
        )
        if chosen is None:
            return Gathered(
                "Appointment",
                facts,
                (),
                "No appointment type is set up, so no time can be proposed.",
            )
        today = self._now().date()
        slots, _ = await scheduling.slots(
            tenant_id,
            type_id=chosen.id,
            first_day=today,
            last_day=today + timedelta(days=14),
            limit=5,
        )
        options = tuple(
            Option(
                f"{chosen.id}|{s.resource_id}|{s.starts_at.astimezone(UTC).isoformat()}",
                _when(s.starts_at.astimezone(UTC)),
                chosen.name,
            )
            for s in slots
        )
        draft = (
            f"Book a {chosen.name.lower()} at {options[0].label}. "
            f"{len(options) - 1} other free times are offered."
            if options
            else f"No free time for a {chosen.name.lower()} in the next two weeks."
        )
        return Gathered(f"{chosen.name} appointment", facts, options, draft)

    async def carry_out(self, proposal: Proposal, *, by: UUID, choice: str, body: str) -> Outcome:
        from connect.composition.messaging.wiring import messaging_services
        from connect.composition.scheduling.wiring import scheduling_with
        from connect.modules.scheduling.domain.appointments import Booker, BookingDraft

        type_id, resource_id, starts = choice.split("|", 2)
        contact = await _contact_of(
            self._session, proposal.tenant_id, proposal.record_type, proposal.record_id
        )
        messaging = messaging_services(self._settings)(self._session)
        booked = await scheduling_with(self._session, messaging).book(
            proposal.tenant_id,
            BookingDraft(
                record_type=proposal.record_type,
                record_id=proposal.record_id,
                starts_at=datetime.fromisoformat(starts),
                type_id=UUID(type_id),
                resource_id=UUID(resource_id),
                contact_id=contact,
                order_id=proposal.record_id if proposal.record_type == "order" else None,
            ),
            Booker(origin="person", user_id=by),
        )
        return Outcome(True, "appointment", str(booked.id))


class CommunicationAgent:
    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self._session = session
        self._settings = settings

    async def gather(
        self, tenant_id: UUID, user_id: UUID, record_type: str, record_id: UUID, instructions: str
    ) -> Gathered:
        from connect.composition.messaging.wiring import ContactReach
        from connect.modules.contacts.infrastructure.repository import SqlContactStore

        contact = await _contact_of(self._session, tenant_id, record_type, record_id)
        reach = await ContactReach(SqlContactStore(self._session)).reach(tenant_id, contact)
        options: list[Option] = []
        if reach.text and reach.phone:
            options.append(Option("text", "Text message", "The person agreed to texts"))
        if reach.email and reach.email_address:
            options.append(Option("email", "Email", "The person agreed to email"))
        facts = (
            Found(
                "contact",
                str(contact),
                "The person",
                f"agreed to texts: {'yes' if reach.text else 'no'}; agreed to email: "
                f"{'yes' if reach.email else 'no'}; do not contact: "
                f"{'yes' if reach.do_not_contact else 'no'}",
            ),
        )
        about = instructions or "We are writing about your recent order with us."
        draft = f"Hello. {about.rstrip('.')}. Please call us if you have any questions."
        if not options:
            draft = "The person has not agreed to texts or email, so no message can be sent."
        return Gathered("Message to the person", facts, tuple(options), draft)

    async def carry_out(self, proposal: Proposal, *, by: UUID, choice: str, body: str) -> Outcome:
        from connect.composition.messaging.wiring import ContactReach, messaging_services
        from connect.modules.contacts.infrastructure.repository import SqlContactStore
        from connect.modules.messaging.domain.messages import Channel, Outgoing

        contact = await _contact_of(
            self._session, proposal.tenant_id, proposal.record_type, proposal.record_id
        )
        reach = await ContactReach(SqlContactStore(self._session)).reach(
            proposal.tenant_id, contact
        )
        channel: Channel = "text" if choice == "text" else "email"
        words = body
        if channel == "text" and "STOP" not in words:
            words = f"{words} Reply STOP to opt out."
        try:
            kept = await messaging_services(self._settings)(self._session).send(
                Outgoing(
                    tenant_id=proposal.tenant_id,
                    channel=channel,
                    contact_id=contact,
                    address=reach.phone if channel == "text" else reach.email_address,
                    body=words,
                    purpose="care",
                    module="ai_agents",
                    idempotency_key=f"ai_agents:communication:{proposal.id}",
                    record_type=proposal.record_type,
                    record_id=proposal.record_id,
                    audience="contact",
                    employee=SPECS["communication"].employee,
                    sent_by=by,
                    key=f"communication:{proposal.id}",
                )
            )
        except OutsideSystemError as error:
            log.info("ai_agents.message_not_sent", proposal_id=str(proposal.id))
            return Outcome(False, problem=str(error) or "the provider did not take it")
        if kept.status in SENT:
            return Outcome(True, "message", str(kept.id))
        return Outcome(
            False, "message", str(kept.id), kept.problem or kept.status.replace("_", " ")
        )


class SummaryAgent:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def gather(
        self, tenant_id: UUID, user_id: UUID, record_type: str, record_id: UUID, instructions: str
    ) -> Gathered:
        from connect.composition.coverage.wiring import policy_service
        from connect.composition.orders.wiring import order_service
        from connect.composition.scheduling.wiring import scheduling_service
        from connect.composition.workqueue.wiring import workqueue_service

        contact = await _contact_of(self._session, tenant_id, record_type, record_id)
        facts: list[Found] = []
        if await granted_level(self._session, user_id, ORDERS_SEE) >= Level.READ:
            orders = await order_service(self._session).of_contact(tenant_id, contact)
            facts.extend(
                Found(
                    "order",
                    str(o.id),
                    f"Order {o.number}",
                    f"status {o.status}; type {o.order_type or 'not set'}; "
                    f"made {o.created_at:%Y-%m-%d}",
                )
                for o in orders[:10]
            )
        for p in (await policy_service(self._session).of_contact(tenant_id, contact))[:5]:
            facts.append(
                Found(
                    "coverage_policy",
                    str(p.id),
                    f"Policy with {p.payer_name or p.payer_id or 'a payer'}",
                    f"level {p.level}; plan {p.plan_name or 'not named'}",
                )
            )
        booked, _ = await scheduling_service(self._session).page(
            tenant_id, contact_id=contact, limit=5
        )
        facts.extend(
            Found(
                "appointment", str(a.id), f"Appointment {_when(a.starts_at)}", f"status {a.status}"
            )
            for a in booked
        )
        notes, _ = await workqueue_service(self._session).notes_of(
            tenant_id, record_type, record_id, limit=5
        )
        facts.extend(
            Found("workqueue_note", str(n.id), f"Note of {n.created_at:%Y-%m-%d}", n.text[:200])
            for n in notes
        )
        if facts:
            draft = " ".join(
                f"{fact.label}: {fact.facts}. [R{n + 1}]" for n, fact in enumerate(facts)
            )
        else:
            draft = "I could not find anything on this record to summarize."
        return Gathered("Summary", tuple(facts), (), draft)

    async def carry_out(self, proposal: Proposal, *, by: UUID, choice: str, body: str) -> Outcome:
        from connect.composition.workqueue.wiring import workqueue_service

        sources = "; ".join(c.label for c in proposal.citations)
        text = f"Summary by the summary agent, approved by a person. {body}"
        if sources:
            text = f"{text} Sources: {sources}."
        note = await workqueue_service(self._session).add_note(
            proposal.tenant_id,
            by,
            record_type=proposal.record_type,
            record_id=proposal.record_id,
            text=text[:4000],
        )
        return Outcome(True, "workqueue_note", str(note.id))


def agents_model(settings: Settings) -> tuple[LanguageModel | None, str]:
    """Our own Azure OpenAI deployment; the local draft model on a developer's machine
    and in tests; otherwise none. Each is metered."""
    model = azure_model(settings, employee="ai_agents", feature="drafting")
    if model is not None:
        return model, settings.azure_openai_deployment
    if settings.env in ("local", "test"):
        local = metered(
            DraftEchoModel(),
            settings,
            provider="local",
            employee="ai_agents",
            feature="drafting",
            model_name="local-drafts",
        )
        return local, "local-drafts"
    return None, ""


def agent_ports(
    session: AsyncSession,
    settings: Settings,
    switched_on: frozenset[str],
    *,
    now: Callable[[], datetime] = utcnow,
) -> dict[AgentKey, AgentPort]:
    return {
        "insurance": InsuranceAgent(session, settings, eligibility_on=ELIGIBILITY in switched_on),
        "appointment": AppointmentAgent(session, settings, now),
        "communication": CommunicationAgent(session, settings),
        "summary": SummaryAgent(session),
    }


def build_agents_runtime(settings: Settings) -> AgentsRuntime:
    model, name = agents_model(settings)
    databases = get_databases(settings)

    async def switched_on(tenant_id: UUID) -> frozenset[str]:
        from connect.composition.billing.payments import has_employee

        session = databases.control_plane()
        try:
            await require_rls(session)
            await apply_session_context(
                session, principal_kind="staff", tenant_id=None, tenant_ids=frozenset()
            )
            keys = (*registered_agents(), ELIGIBILITY, "intake")
            return frozenset([key for key in keys if await has_employee(session, tenant_id, key)])
        finally:
            await session.rollback()
            await session.close()

    def build(session: AsyncSession, on: frozenset[str]) -> AgentDesk:
        eligible = on | ({ELIGIBILITY} if "intake" in on else frozenset())
        return AgentDesk(
            SqlProposalStore(session),
            agents=agent_ports(session, settings, eligible),
            access=GrantedLevels(session),
            switched_on=on,
            model=model,
            model_name=name,
            audit=SqlAuditLog(session),
        )

    return AgentsRuntime(switched_on=switched_on, build=build)
