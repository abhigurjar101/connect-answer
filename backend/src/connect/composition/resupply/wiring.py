"""Resupply, and the wiring from its ports to the modules around it.

`resupply` imports no other module. Here, on the tenant's session: whether a contact may
be asked is read from `contacts` (on file, active, not merged, not do-not-contact); the
original order, the last delivery of each item and the draft order a confirmed cycle
makes are `orders`' (the order is recorded by orders' own service with `source`
"resupply", so its checks, paperwork, pricing and stock follow as for any order); the
policy in force and its payer are `coverage`'s; a payer's replacement schedule is a rule
set of `rules`; a returned device is `inventory`'s and an ended rental `billing`'s; the
branch's time zone is `tenants`'; the ask leaves through `messaging`, which asks the
contact's consent and keeps the quiet hours; and a "Needs you" item is raised in
`workqueue`. A contact's text reply to the ask or to a question is passed back here by
messaging (`ResupplyReplies`, wired in `composition/messaging/replies.py`), and the answer
texted back is in the client's words. The ask carries a secure link (`portal`'s shared
link service, purpose `resupply.confirm`) to the contact's own page. A broadcast to an
audience is a draft in `messaging`; contacts to enrol from a filter come from `orders`.
No other module imports resupply. When contacts merges
two people, their enrolments and cycles follow (see `composition/contacts/wiring.py`).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from datetime import date
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from connect.composition.billing.payments import has_employee
from connect.composition.inventory.wiring import inventory_service
from connect.composition.messaging.wiring import ContactReach, messaging_services
from connect.composition.orders.wiring import order_lists, order_service
from connect.composition.resupply.eligibility import resupply_eligibility
from connect.composition.resupply.employee import ControlPlaneSwitch, FixedSwitch, employee_with
from connect.composition.resupply.templates import (
    ASK,
    REPLIES,
    REPLY_CONFIRMED,
    REPLY_DECLINED,
    REPLY_HELD,
    REPLY_NOT_NOW,
    REPLY_NOT_UNDERSTOOD,
    ask_template,
)
from connect.composition.rules.wiring import rule_service
from connect.composition.scheduling.wiring import TenantBranches
from connect.composition.workqueue.wiring import workqueue_service
from connect.integrations.ports import OutsideSystemError
from connect.modules.billing.infrastructure.claims_repository import SqlClaimStore
from connect.modules.contacts.infrastructure.repository import SqlContactStore
from connect.modules.coverage.domain.policies import coverage_on
from connect.modules.coverage.infrastructure.records import SqlPolicyStore
from connect.modules.messaging.application.service import MessagingService
from connect.modules.messaging.domain.messages import (
    Channel,
    Message,
    Outgoing,
    Reach,
    ReplyAnswer,
)
from connect.modules.messaging.domain.templates import render
from connect.modules.orders.application.ports import OrderFilter
from connect.modules.orders.domain.orders import Order, check_items, clean_item
from connect.modules.orders.infrastructure.delivery import SqlDeliveryStore
from connect.modules.portal.application.links import SecureLinkService
from connect.modules.portal.domain.links import NOT_VALID, refusal
from connect.modules.portal.infrastructure.repository import SqlLinkStore
from connect.modules.reference.domain.lists import allows
from connect.modules.resupply.api.dependencies import ResupplyRuntime
from connect.modules.resupply.api.employee_dependencies import ResupplyEmployeeRuntime
from connect.modules.resupply.application.employee import ResupplyEmployee
from connect.modules.resupply.application.ports import (
    Candidate,
    CandidateFilter,
    ContactState,
    CoverageCheck,
    DraftOrder,
    OpenedLink,
    OriginalOrder,
    PolicyState,
)
from connect.modules.resupply.application.service import (
    ASK as ASKS,
)
from connect.modules.resupply.application.service import (
    LINK_PURPOSE,
    NO_ANSWER,
    ResupplyService,
    TextKind,
    question_asks,
)
from connect.modules.resupply.domain.cycles import Cycle
from connect.modules.resupply.domain.programs import (
    OWNER,
    SCHEDULE_RULES,
    PayerSchedule,
    Program,
    payer_schedule,
)
from connect.modules.resupply.domain.questions import prompt
from connect.modules.resupply.infrastructure.question_repository import SqlQuestionStore
from connect.modules.resupply.infrastructure.release_repository import SqlReleaseStore
from connect.modules.resupply.infrastructure.repository import SqlResupplyStore
from connect.modules.workqueue.domain.work import Item as WorkItem
from connect.platform.common.errors import NotFoundError, ValidationError
from connect.platform.common.time import utcnow
from connect.platform.config.settings import Settings

log = structlog.get_logger(__name__)

CYCLE_RECORD = "resupply_cycle"
"""How a cycle is named as the record of a message or a "Needs you" item."""


def order_id_for(cycle_id: UUID) -> UUID:
    """The id of the order a cycle makes: the same for the same cycle, so a second try
    can never make a second order."""
    return uuid5(NAMESPACE_URL, f"connect:resupply-cycle:{cycle_id}")


class ResupplyContacts:
    def __init__(self, session: AsyncSession) -> None:
        self._reach = ContactReach(SqlContactStore(session))

    async def state(self, tenant_id: UUID, contact_id: UUID) -> ContactState:
        reach = await self._reach.reach(tenant_id, contact_id)
        return ContactState(
            found=reach.found,
            active=reach.active,
            merged=reach.merged,
            do_not_contact=reach.do_not_contact,
        )


class ResupplyOrders:
    """The contact's orders and their deliveries, asked of `orders`; the draft order made
    through orders' own service."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._orders = order_service(session)
        self._deliveries = SqlDeliveryStore(session)

    async def _delivered_on(self, tenant_id: UUID, order_id: UUID) -> date | None:
        delivery = await self._deliveries.get(tenant_id, order_id)
        if delivery is None or delivery.status != "delivered" or delivery.delivered_at is None:
            return None
        return delivery.delivered_at.date()

    async def original(self, tenant_id: UUID, order_id: UUID) -> OriginalOrder | None:
        order = await self._orders.get(tenant_id, order_id)
        if order is None or order.tenant_id != tenant_id:
            return None
        return OriginalOrder(
            id=order.id,
            contact_id=order.contact_id,
            codes=order.codes,
            branch_id=order.branch_id,
            order_type=order.order_type,
            self_pay=order.self_pay,
            prescriber_name=order.prescriber_name,
            prescriber_npi=order.prescriber_npi,
            delivered_on=await self._delivered_on(tenant_id, order.id),
        )

    async def last_delivered(
        self, tenant_id: UUID, contact_id: UUID, codes: Sequence[str]
    ) -> dict[str, date]:
        wanted = set(codes)
        found: dict[str, date] = {}
        for order in await self._orders.of_contact(tenant_id, contact_id):
            if order.status == "cancelled" or not (order.codes & wanted):
                continue
            day = await self._delivered_on(tenant_id, order.id)
            if day is None:
                continue
            for code in order.codes & wanted:
                if code not in found or found[code] < day:
                    found[code] = day
        return found

    async def create(self, tenant_id: UUID, draft: DraftOrder) -> UUID:
        order_id = order_id_for(draft.cycle_id)
        existing = await self._orders.get(tenant_id, order_id)
        if existing is not None:
            return existing.id
        if draft.order_type and not allows(
            await order_lists(self._session).current(tenant_id), "order_type", draft.order_type
        ):
            raise ValidationError(
                "the program's order type is not on the order type list; change the program"
            )
        now = utcnow()
        charges = dict(draft.charges)
        await self._orders.record(
            Order(
                id=order_id,
                tenant_id=tenant_id,
                contact_id=draft.contact_id,
                number=await self._orders.next_number(tenant_id),
                status="open",
                created_at=now,
                updated_at=now,
                items=check_items(
                    [
                        clean_item(uuid4(), code=code, quantity=qty, charge_cents=charges.get(code))
                        for code, qty in draft.items
                    ]
                ),
                order_type=draft.order_type,
                branch_id=draft.branch_id,
                order_date=now.date().isoformat(),
                needed_date=draft.needed_on.isoformat(),
                self_pay=draft.self_pay,
                prescriber_name=draft.prescriber_name,
                prescriber_npi=draft.prescriber_npi,
                created_by=draft.by_user,
                updated_by=draft.by_user,
                source="resupply",
                owner_id=draft.owner_id,
                assignee_id=draft.assignee_id,
            ),
            by_module=OWNER,
        )
        return order_id


class ResupplyCoverage:
    def __init__(self, session: AsyncSession) -> None:
        self._policies = SqlPolicyStore(session)

    async def policy(self, tenant_id: UUID, contact_id: UUID, day: date) -> PolicyState:
        policies = await self._policies.of_contact(tenant_id, contact_id)
        in_force = any(p.active and p.in_force(day) for p in policies)
        primary = coverage_on(policies, day).primary
        return PolicyState(
            in_force=in_force, payer_id=primary.payer_id if primary is not None else ""
        )


class ResupplySchedules:
    """A payer's replacement schedule per item: the most specific current rule set of the
    kind `replacement_schedule` for the payer and the code."""

    def __init__(self, session: AsyncSession) -> None:
        self._rules = rule_service(session)

    async def schedules(
        self, tenant_id: UUID, payer_id: str, codes: Sequence[str], day: date
    ) -> Mapping[str, PayerSchedule]:
        found: dict[str, PayerSchedule] = {}
        for code in codes:
            rule = await self._rules.resolve(
                tenant_id, OWNER, SCHEDULE_RULES, {"payer_id": payer_id, "code": code}, day
            )
            if rule is not None:
                found[code] = payer_schedule(rule.body, rule_set_id=rule.id, version=rule.version)
        return found


class EquipmentState:
    """Whether an order's equipment came back (a return movement in `inventory`) or its
    rental ended (every rental of the order ended in `billing`)."""

    def __init__(self, session: AsyncSession) -> None:
        self._inventory = inventory_service(session)
        self._claims = SqlClaimStore(session)

    async def ended(self, tenant_id: UUID, order_id: UUID) -> str:
        _returns, returned = await self._inventory.movements(
            tenant_id, order_id=order_id, kind="return", limit=1
        )
        if returned:
            return "the equipment was returned"
        rentals, total = await self._claims.rentals(
            tenant_id, order_id=order_id, status=None, limit=50, offset=0
        )
        if total and all(r.status == "ended" for r in rentals):
            return "the rental ended"
        return ""


class ResupplyBranches:
    def __init__(self, session: AsyncSession) -> None:
        self._branches = TenantBranches(session)

    async def time_zone(self, tenant_id: UUID, branch_id: UUID | None) -> str:
        if branch_id is not None:
            found = await self._branches.time_zone(tenant_id, branch_id)
            if found:
                return found
        return await self._branches.default_zone(tenant_id)


class ResupplyOutreach:
    """The ask through `messaging`: by text where the contact agreed to texts, else by email
    where they agreed to email; with neither, messaging keeps it as blocked with its
    reason. A provider's failure is kept by messaging and logged here by cycle id only."""

    def __init__(self, session: AsyncSession, messaging: MessagingService) -> None:
        self._reach = ContactReach(SqlContactStore(session))
        self._messaging = messaging

    async def ask(
        self, cycle: Cycle, program: Program, attempt: int, link: str = "", channel: str = ""
    ) -> bool:
        reach = await self._reach.reach(cycle.tenant_id, cycle.contact_id)
        if channel in ("text", "email", "voice"):
            # The resupply employee chose it by the contact permission.
            return await self._ask_on(cycle, attempt, link, channel, reach)
        chosen: Channel = "text"
        address = reach.phone
        if not (reach.text and reach.phone) and reach.email and reach.email_address:
            chosen, address = "email", reach.email_address
        return await self._send(cycle, attempt, link, chosen, address)

    async def _ask_on(
        self, cycle: Cycle, attempt: int, link: str, channel: str, reach: Reach
    ) -> bool:
        if channel == "email":
            return await self._send(cycle, attempt, link, "email", reach.email_address)
        if channel == "voice":
            return await self._send(cycle, attempt, link, "voice", reach.phone)
        return await self._send(cycle, attempt, link, "text", reach.phone)

    async def _send(
        self, cycle: Cycle, attempt: int, link: str, channel: Channel, address: str
    ) -> bool:
        definition = ask_template(channel)
        saved = await self._messaging.saved_template(cycle.tenant_id, OWNER, ASK, channel)
        values = {
            "supplies": ", ".join(i.label for i in cycle.items),
            "due_date": f"{cycle.due_on:%B} {cycle.due_on.day}",
            "link": link,
        }
        body = render(definition, saved.body if saved else "", values)
        if link and link not in body:
            # The client's words did not place the link: it goes at the end.
            body = f"{body} Answer online: {link}"
        try:
            await self._messaging.send(
                Outgoing(
                    tenant_id=cycle.tenant_id,
                    channel=channel,
                    contact_id=cycle.contact_id,
                    address=address,
                    body=body,
                    purpose=definition.purpose,
                    module=OWNER,
                    idempotency_key=f"resupply:ask:{cycle.id}:{attempt}",
                    record_type=CYCLE_RECORD,
                    record_id=cycle.id,
                    template_key=ASK,
                    template_version=saved.version if saved else 0,
                    audience="contact",
                    key=f"ask:{cycle.id}:{attempt}",
                    attempt=attempt,
                    # A text reply (1, 2 or 3) is passed back to resupply.
                    asks=ASKS if channel == "text" else "",
                    # A call from the resupply employee is an AI voice: the person must
                    # have agreed to it.
                    ai_voice=channel == "voice",
                )
            )
        except OutsideSystemError:
            log.info("resupply.ask_not_sent", cycle_id=str(cycle.id), attempt=attempt)
        return True


class ResupplyNeedsYou:
    def __init__(self, session: AsyncSession) -> None:
        self._work = workqueue_service(session)

    async def raise_item(self, cycle: Cycle, kind: str, summary: str) -> None:
        await self._work.raise_item(
            WorkItem(
                id=uuid4(),
                tenant_id=cycle.tenant_id,
                kind=kind,
                record_type=CYCLE_RECORD,
                record_id=cycle.id,
                summary=summary,
                raised_by="resupply",
                raised_by_module=OWNER,
                opened_at=utcnow(),
                details={"cycle_id": str(cycle.id), "enrolment_id": str(cycle.enrolment_id)},
                source="resupply",
            )
        )


class EmployeeNeedsYou:
    """Resupply's "Needs you" items, also kept by the resupply employee as hand-offs. The
    no-answer item is kept by the employee as "no answer" already."""

    def __init__(self, inner: ResupplyNeedsYou, employee: ResupplyEmployee) -> None:
        self._inner = inner
        self._employee = employee

    async def raise_item(self, cycle: Cycle, kind: str, summary: str) -> None:
        await self._inner.raise_item(cycle, kind, summary)
        if kind != NO_ANSWER:
            await self._employee.handed_off(cycle, kind)


class ResupplyLinks:
    """Secure links to a cycle through `portal`'s shared link service. Only the token's
    hash is kept; the address puts the token after `#` so it reaches no server log."""

    def __init__(self, session: AsyncSession, web_base: str) -> None:
        self._links = SecureLinkService(SqlLinkStore(session))
        self._base = web_base.rstrip("/")

    async def issue(self, tenant_id: UUID, *, contact_id: UUID, cycle_id: UUID, days: int) -> str:
        issued = await self._links.issue(
            tenant_id,
            purpose=LINK_PURPOSE,
            contact_id=contact_id,
            record_type=CYCLE_RECORD,
            record_id=cycle_id,
            days=days,
            single_use=True,
            by_module=OWNER,
        )
        return f"{self._base}/p/resupply/{tenant_id}#t={issued.token}"

    async def open(self, tenant_id: UUID, token: str, *, count: bool) -> OpenedLink:
        found = await self._links.find(tenant_id, token, LINK_PURPOSE)
        if found.record_type != CYCLE_RECORD:
            raise NotFoundError(NOT_VALID)
        state = found.state(utcnow())
        if count and state == "open":
            found = await self._links.open(tenant_id, token, LINK_PURPOSE)
        return OpenedLink(
            link_id=found.id,
            record_id=found.record_id,
            contact_id=found.contact_id,
            state=state,
            message=refusal(state),
        )

    async def use(self, tenant_id: UUID, link_id: UUID) -> None:
        await self._links.use(tenant_id, link_id)


class ResupplyBroadcasts:
    """A draft broadcast in `messaging`, approved there by a second person."""

    def __init__(self, messaging: MessagingService) -> None:
        self._messaging = messaging

    async def draft(
        self,
        tenant_id: UUID,
        *,
        by: UUID,
        name: str,
        body: str,
        purpose: str,
        contact_ids: Sequence[UUID],
    ) -> UUID:
        view = await self._messaging.write_broadcast(
            tenant_id, by=by, name=name, body=body, purpose=purpose, contact_ids=contact_ids
        )
        return view.broadcast.id


class ResupplyCandidates:
    """Contacts with an order (not cancelled) that fits, asked of `orders`: one line per
    contact, their newest fitting order."""

    PAGE = 200
    MOST_ORDERS = 10000

    def __init__(self, session: AsyncSession) -> None:
        self._orders = order_service(session)

    async def candidates(
        self, tenant_id: UUID, where: CandidateFilter, *, limit: int
    ) -> list[Candidate]:
        newest: dict[UUID, Order] = {}
        offset = 0
        while offset < self.MOST_ORDERS:
            page, total = await self._orders.page(
                tenant_id,
                OrderFilter(order_type=where.order_type, branch_id=where.branch_id),
                limit=self.PAGE,
                offset=offset,
            )
            for order in page:
                if order.status == "cancelled" or order.purpose != "delivery":
                    continue
                if where.code and where.code not in order.codes:
                    continue
                day = order.created_at.date()
                if where.ordered_from is not None and day < where.ordered_from:
                    continue
                if where.ordered_to is not None and day > where.ordered_to:
                    continue
                kept = newest.get(order.contact_id)
                if kept is None or kept.created_at < order.created_at:
                    newest[order.contact_id] = order
            offset += self.PAGE
            if offset >= total or not page:
                break
        found = sorted(newest.values(), key=lambda o: o.created_at, reverse=True)
        return [
            Candidate(contact_id=o.contact_id, order_id=o.id, branch_id=o.branch_id)
            for o in found[:limit]
        ]


def resupply_with(
    session: AsyncSession,
    messaging: MessagingService | None,
    checks: CoverageCheck | None = None,
    *,
    web_base: str = "",
    employee_switch: ControlPlaneSwitch | FixedSwitch | None = None,
) -> ResupplyService:
    """Resupply on a tenant's session, asking through this messaging (none: it asks
    nobody and tells a person instead). With a switch, the resupply AI employee works on
    it for an organization that has it (`composition/resupply/employee.py`); without one, or
    for an organization without it, resupply works as before."""
    employee = employee_with(session, employee_switch) if employee_switch is not None else None
    needs_you = ResupplyNeedsYou(session)
    return ResupplyService(
        SqlResupplyStore(session),
        contacts=ResupplyContacts(session),
        orders=ResupplyOrders(session),
        coverage=ResupplyCoverage(session),
        schedules=ResupplySchedules(session),
        equipment=EquipmentState(session),
        branches=ResupplyBranches(session),
        outreach=ResupplyOutreach(session, messaging) if messaging is not None else None,
        queue=EmployeeNeedsYou(needs_you, employee) if employee is not None else needs_you,
        employee=employee,
        # Coverage checked before a confirmed cycle's order is made.
        checks=checks,
        releases=SqlReleaseStore(session),
        questions=SqlQuestionStore(session),
        # The ask's link to the contact's own page, when the web address is known.
        links=ResupplyLinks(session, web_base) if web_base else None,
        broadcasts=ResupplyBroadcasts(messaging) if messaging is not None else None,
        candidates=ResupplyCandidates(session),
    )


_ANSWERS: dict[TextKind, str] = {
    "confirmed": REPLY_CONFIRMED,
    "held": REPLY_HELD,
    "not_now": REPLY_NOT_NOW,
    "declined": REPLY_DECLINED,
    "not_understood": REPLY_NOT_UNDERSTOOD,
}
_NOTES: dict[TextKind, str] = {
    "confirmed": "taken as the answer: the order is made",
    "held": "taken as the answer: the order waits for a person",
    "not_now": "taken as the answer: asked again later",
    "declined": "taken as the answer: nothing this time",
    "question": "taken as the answer: the next question is asked",
    "not_understood": "not understood: passed to a person",
    "closed": "the cycle is already closed: nothing changed",
}


class ResupplyReplies:
    """Implements messaging's `ReplyRouter` for resupply: a contact's text reply to the ask
    or to a question goes to the cycle, and what to text back is in the client's words
    (resupply's reply templates) or the next question."""

    def __init__(
        self,
        session: AsyncSession,
        messaging: MessagingService,
        switch: ControlPlaneSwitch | FixedSwitch | None = None,
    ) -> None:
        self._session = session
        self._messaging = messaging
        # The resupply employee is told of the answer (and keeps one order per patient,
        # period and items) for an organization that has it.
        self._switch = switch if switch is not None else ControlPlaneSwitch()

    async def _words(self, tenant_id: UUID, key: str) -> str:
        definition = next(d for d in REPLIES if d.key == key)
        saved = await self._messaging.saved_template(tenant_id, OWNER, key, "text")
        return render(definition, saved.body if saved else "", {})

    async def answer(self, question: Message, reply: Message) -> ReplyAnswer:
        if question.record_type != CYCLE_RECORD or question.record_id is None:
            return ReplyAnswer(handled=False, note="it answers nothing resupply asked")
        service = resupply_with(self._session, self._messaging, employee_switch=self._switch)
        outcome = await service.text_reply(
            question.tenant_id,
            question.record_id,
            asks=question.asks,
            text=reply.body,
            reference=str(reply.id),
        )
        note = _NOTES[outcome.kind]
        if outcome.kind == "closed":
            return ReplyAnswer(handled=False, note=note)
        if outcome.kind == "question":
            if outcome.question is None or outcome.question_set_id is None:
                return ReplyAnswer(handled=True, note=note)
            return ReplyAnswer(
                handled=True,
                reply=prompt(outcome.question),
                asks=question_asks(outcome.question_set_id, outcome.question.key),
                note=note,
            )
        key = _ANSWERS[outcome.kind]
        return ReplyAnswer(
            handled=outcome.kind != "not_understood",
            reply=await self._words(question.tenant_id, key),
            # Not understood: the ask stands, so the next reply is read as its answer.
            asks=question.asks if outcome.kind == "not_understood" else "",
            template_key=key,
            note=note,
        )


def resupply_services(settings: Settings) -> Callable[[AsyncSession], ResupplyService]:
    messaging = messaging_services(settings)
    checks = resupply_eligibility(settings)

    def build(session: AsyncSession) -> ResupplyService:
        return resupply_with(
            session,
            messaging(session),
            checks(session),
            web_base=settings.web_base_url,
            employee_switch=ControlPlaneSwitch(settings),
        )

    return build


def build_resupply_runtime(settings: Settings) -> ResupplyRuntime:
    return ResupplyRuntime(service=resupply_services(settings))


def build_resupply_employee_runtime(settings: Settings) -> ResupplyEmployeeRuntime:
    """The resupply employee's routes. No voice line is connected for it yet: a call is a
    person's task until one is."""
    return ResupplyEmployeeRuntime(
        has_employee=has_employee,
        employee=lambda session, on: employee_with(session, FixedSwitch(on)),
        resupply=resupply_services(settings),
        voice_connected=False,
    )
