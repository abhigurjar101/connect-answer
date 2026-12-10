"""The client's own process, as the engine uses it.

One place answers what a process changes for a case: which approved version applies, the
settings the case runs with at its stage (order of the steps, which are on, autonomy and
timings), the facts its conditions read, what its rules say on entering or finishing a
step or after waiting in one, which custom step is next, and the time limits. The engine
only carries out what it is told here, through its usual paths, so every floor of the
built-in process still holds.

Facts are built from what is already kept: the case, its order, the patient's consent,
the payer list, the authorizations and the messages on the timeline. Nothing here calls
a system outside Connect Answer, and nothing here asks a model.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from uuid import UUID

import structlog

from connect.modules.coverage.domain.payer_class import payer_class_of
from connect.modules.intake.application.patients import PatientRecords
from connect.modules.intake.application.ports import (
    Authorizations,
    IntakeAgent,
    Payers,
    Store,
)
from connect.modules.intake.domain.authorization import current
from connect.modules.intake.domain.case import Case, overall
from connect.modules.intake.domain.orders import Order
from connect.modules.intake.domain.process import (
    ORDER_TYPE,
    OVER_TIME,
    PAYER_ID,
    Applied,
    CustomStep,
    FactValue,
    Fired,
    Moment,
    effective_settings,
    fire,
    pending_custom,
    process_of,
    time_limit,
    uses_facts,
)
from connect.modules.intake.domain.rules import decide_authorization
from connect.modules.intake.domain.workflow import Stage
from connect.modules.rules.domain.scope_keys import SharedFacts
from connect.platform.common.errors import ValidationError
from connect.platform.common.time import utcnow

_log = structlog.get_logger()

ASKED = frozenset({"queued", "sent", "delivered"})
"""Message rows that went out."""


@dataclass(frozen=True, slots=True)
class Plan:
    """What a case runs with at its stage."""

    applied: Applied | None
    """The client's approved process, or None for the built-in one."""
    agent: IntakeAgent
    """The Intake employee with the settings the case runs with at its stage."""
    order: Order | None

    @property
    def custom_built(self) -> bool:
        return self.applied is not None


def _hours(since: datetime | None, now: datetime) -> int | None:
    if since is None:
        return None
    return max(0, int((now - since).total_seconds() // 3600))


def _same_similar_found(case: Case) -> bool | None:
    if "process:ss:found" in case.marks:
        return True
    if "process:ss:none" in case.marks:
        return False
    return None


class Processes:
    """The client's process for each case, read from `rules` through Intake's store."""

    def __init__(
        self,
        store: Store,
        *,
        payers: Payers,
        patients: PatientRecords,
        authorizations: Authorizations,
        now: Callable[[], datetime] = utcnow,
        shared: Callable[[Case, Order | None], Awaitable[SharedFacts]] | None = None,
    ) -> None:
        self._store = store
        self._payers = payers
        self._patients = patients
        self._auths = authorizations
        self._now = now
        # GF1: the payer's class and the patient facts (the engine's `shared_facts`).
        # None: only the payer's own class or its record's default, and no patient facts.
        self._shared = shared

    async def _order(self, case: Case) -> Order | None:
        if case.order_id is None:
            return None
        return await self._store.get_order(case.tenant_id, case.order_id)

    async def applied(self, case: Case, order: Order | None) -> Applied | None:
        """The approved process that fits the case now. Before the order exists only a
        process with no scope fits. A kept body that no longer reads is not used: the
        built-in process applies, and the log says which version."""
        return await self._applied_in(case.tenant_id, _scope(case, order))

    async def _applied_in(self, tenant_id: UUID, scope: Mapping[str, str]) -> Applied | None:
        found = await self._store.process(tenant_id, scope)
        if found is None:
            return None
        try:
            process = process_of(found.body)
        except ValidationError:
            _log.warning("intake.process_unreadable", rule_set_id=str(found.id))
            return None
        return Applied(process, str(found.id), found.version, found.name)

    async def plan(self, case: Case, agent: IntakeAgent) -> Plan:
        """The settings the case runs with at its stage. With no approved process they are
        the client's Intake settings, unchanged."""
        order = await self._order(case)
        applied = await self.applied(case, order)
        settings = effective_settings(agent.settings, applied, case.stage, case.marks)
        return Plan(applied, replace(agent, settings=settings), order)

    async def plans(self, cases: Sequence[Case], agent: IntakeAgent) -> dict[UUID, Plan]:
        """`plan` for many cases of one organization at once, as the background pass needs
        them: their orders read together and each process scope looked up once, not two
        reads and a look-up for every open order (volume test, 1 December 2026)."""
        if not cases:
            return {}
        tenant_id = cases[0].tenant_id
        orders = {
            order.id: order
            for order in await self._store.get_orders(
                tenant_id, [case.order_id for case in cases if case.order_id is not None]
            )
        }
        resolved: dict[tuple[tuple[str, str], ...], Applied | None] = {}
        found: dict[UUID, Plan] = {}
        for case in cases:
            order = orders.get(case.order_id) if case.order_id is not None else None
            scope = _scope(case, order)
            key = tuple(sorted(scope.items()))
            if key not in resolved:
                resolved[key] = await self._applied_in(tenant_id, scope)
            applied = resolved[key]
            settings = effective_settings(agent.settings, applied, case.stage, case.marks)
            found[case.id] = Plan(applied, replace(agent, settings=settings), order)
        return found

    # ---- facts --------------------------------------------------------------------------

    async def facts(self, case: Case, plan: Plan) -> dict[str, FactValue]:
        """Every fact known for the case now. A fact not known is left out."""
        if not uses_facts(plan.applied):
            return {}
        return await self.known_facts(case, plan.agent, plan.order)

    async def known_facts(
        self, case: Case, agent: IntakeAgent, order: Order | None
    ) -> dict[str, FactValue]:
        now = self._now()
        found: dict[str, FactValue] = {}
        sure = overall(case)
        found["case.confidence"] = sure.level
        fax = await self._store.get_fax(case.tenant_id, case.fax_id)
        if fax is not None:
            found["case.source"] = fax.source if fax.source in ("upload", "parachute") else "fax"
            found["case.hours_open"] = _hours(fax.received_at, now)
        else:
            found["case.hours_open"] = _hours(case.created_at, now)
        found["case.hours_in_step"] = _hours(case.step_since, now)
        if "patient:new" in case.marks:
            found["patient.is_new"] = True
        elif case.patient_id is not None:
            found["patient.is_new"] = False
        if case.patient_id is not None:
            consent = await self._patients.consent(case.tenant_id, case.patient_id)
            found["patient.has_phone"] = bool(consent.phone)
            found["patient.has_email"] = bool(consent.email_address)
            found["patient.consents_text"] = consent.text and bool(consent.phone)
        if order is not None:
            found["order.type"] = order.extras.order_type or None
            found["order.new_setup"] = order.new_setup
            found["order.item_codes"] = tuple(sorted(order.codes))
            charges = [item.charge_cents for item in order.items]
            if charges and all(charge is not None for charge in charges):
                found["order.total_charge_minor"] = sum(
                    (charge or 0) * item.units
                    for charge, item in zip(charges, order.items, strict=True)
                )
            found["order.self_pay"] = "auth:self_pay" in case.marks
            if "auth_needed" in case.marks:
                found["authorization.needed"] = "needed"
            elif "auth_not_needed" in case.marks:
                found["authorization.needed"] = "not_needed"
            elif case.checks:
                # The same decision the authorization step makes.
                facts = case.eligibility_facts
                found["authorization.needed"] = decide_authorization(
                    order.items,
                    agent.settings.confirm_charge_over,
                    facts.get("eligibility.authorization_required", "unknown"),
                ).need
        payer_id = (order.payer_id if order is not None else "") or case.payer_id
        if payer_id:
            found["payer.id"] = payer_id
            payer = next(
                (p for p in await self._payers.all(case.tenant_id) if p.payer_id == payer_id),
                None,
            )
            if payer is not None:
                # `payer.type` keeps its two values; `payer.class` (GF1) tells the classes
                # apart (Medicare replacement, Medicaid, commercial and the client's own).
                found["payer.type"] = "medicare" if payer.medicare else "other"
                found["payer.class"] = payer_class_of(payer).code or None
        if self._shared is not None:
            shared = await self._shared(case, order)
            if shared.payer_class:
                found["payer.class"] = shared.payer_class
            found["patient.age_years"] = shared.patient_age_years
            found["patient.state"] = shared.patient_state or None
            found["patient.county"] = shared.patient_county or None
            found["patient.zip"] = shared.patient_zip or None
        if case.checks or "qualified_by_hand" in case.marks:
            found["qualification.passed"] = "qualified_by_hand" in case.marks or (
                all(check.passed or case.marked.get(check.id, False) for check in case.checks)
            )
            found["qualification.missing_count"] = len(case.missing)
        messages = await self._store.messages(case.tenant_id, case.id)
        found["documents.requests_sent"] = sum(
            1 for m in messages if m.kind == "doctor_request" and m.status in ASKED
        )
        similar = _same_similar_found(case)
        if similar is not None:
            found["same_similar.found"] = similar
        if case.order_id is not None:
            auth = current(await self._auths.for_case(case.tenant_id, case.id))
            if auth is not None:
                found["authorization.state"] = auth.status
        found["registration.done"] = "registered" in case.marks
        for key, value in case.eligibility_facts.items():
            found[key] = _fact(value)
        return {key: value for key, value in found.items() if value is not None}

    # ---- what the process says ------------------------------------------------------

    def fired(
        self,
        plan: Plan,
        moment: Moment,
        stage: Stage,
        facts: Mapping[str, FactValue],
        case: Case,
    ) -> list[Fired]:
        if plan.applied is None:
            return []
        hours = _hours(case.step_since, self._now()) if moment == "waiting_hours" else None
        return fire(plan.applied.process, moment, stage, facts, case.marks, hours=hours)

    def next_custom(
        self, plan: Plan, case: Case, facts: Mapping[str, FactValue]
    ) -> CustomStep | None:
        return pending_custom(plan.applied, plan.agent.settings, case.stage, facts, case.marks)

    def over_time(self, plan: Plan, case: Case) -> tuple[str, int] | None:
        """The step (or custom step) the case is over its time limit in, and the limit,
        when it is and nobody was told yet."""
        if case.state not in ("running", "waiting", "needs_person"):
            return None
        hours = _hours(case.step_since, self._now())
        if hours is None:
            return None
        what = case.custom_step or case.stage
        limit = time_limit(plan.applied, case.stage, case.custom_step)
        if limit is None or hours < limit or f"{OVER_TIME}{what}" in case.marks:
            return None
        return what, limit


def _fact(value: object) -> FactValue:
    if value is None or isinstance(value, bool | int | str):
        return value
    if isinstance(value, list | tuple):
        return tuple(str(item) for item in value)  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]
    return str(value)


def process_ref(applied: Applied | None) -> tuple[UUID | None, int, str]:
    """What a case keeps of the process it follows."""
    if applied is None:
        return None, 0, ""
    return UUID(applied.rule_set_id), applied.version, applied.name


def _scope(case: Case, order: Order | None) -> dict[str, str]:
    """What a process is chosen by: the order's payer and order type. Before the order
    exists, nothing (only a process with no scope fits)."""
    scope: dict[str, str] = {}
    if order is not None:
        payer = order.payer_id or case.payer_id
        if payer:
            scope[PAYER_ID] = payer
        if order.extras.order_type:
            scope[ORDER_TYPE] = order.extras.order_type
    return scope
