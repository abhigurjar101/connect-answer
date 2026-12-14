"""Check runs, re-evaluations and the Studio's wave 3 tools, wired to the modules around
`rules` on the tenant's session.

- `OrderRunChecking`: an order's checks as orders runs them (`OrderService.run_checks`),
  each mapped to the shared result; the versions in force (rule sets, order check and claim
  check settings, the fee schedule and contract, the claim routing matrix); and, for a scope
  with no order, what orders' merge and billing's settings would choose.
- `PolicyOnOrder`: approved policy checks judged on the facts Intake read of the order, by
  the knowledge module's own rules. Review only.
- `CheckFailedNeedsYou` and `RuleConflictNeedsYou`: "Needs you" items in the work queue,
  each raised once.
- `OrderMoveRuns`: orders' `CheckRunRecorder`. A completion is kept as a run with its pins,
  and every move runs the custom checks that name `order_moved`. Reads only.
- `PinnedClaimRouting`: billing's `ClaimRouting`, routed as before, then a run with the
  versions in force is kept for the claim and the custom checks that name `claim_ready` run.
- `check_writer`: the model in our own Azure subscription, else (local and test) the
  sentence-shape writer that calls nothing outside.

Nothing here moves an order, changes a status or stops anything that was not stopped
before.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from connect.composition.checks.wiring import BILLING, CheckOrderFacts, studio_service
from connect.composition.orders.wiring import ORDER_OWNER, order_service
from connect.composition.rules.wiring import rule_service
from connect.composition.workqueue.wiring import workqueue_service
from connect.modules.billing.domain.claims import Claim
from connect.modules.billing.domain.routing import ROUTING_RULES
from connect.modules.knowledge.domain.policy_rules import (
    OWNER as KNOWLEDGE,
)
from connect.modules.knowledge.domain.policy_rules import (
    evaluate as evaluate_policy,
)
from connect.modules.knowledge.domain.policy_rules import (
    requirements_of,
)
from connect.modules.orders.domain.checks import ANY_TYPE, Outcome
from connect.modules.orders.domain.checks import BY_KEY as ORDER_CHECKS
from connect.modules.orders.domain.checks import Result as OrderResult
from connect.modules.orders.domain.orders import Order, OrderStatus
from connect.modules.rules.application.runs import CheckRunService
from connect.modules.rules.application.words import CheckWriter, ModelCheckWriter
from connect.modules.rules.domain.approval import ApprovalConflict
from connect.modules.rules.domain.effective import ConfigLine, OrderScope, Was
from connect.modules.rules.domain.results import result_of
from connect.modules.rules.domain.rules import RuleSet
from connect.modules.rules.domain.runs import (
    PinnedSet,
    Pins,
    PolicyCheckResult,
    RunLine,
)
from connect.modules.rules.infrastructure.local_writer import LocalCheckWriter
from connect.modules.rules.infrastructure.runs_repository import SqlRunStore
from connect.modules.workqueue.domain.work import Item as WorkItem
from connect.platform.common.errors import ConnectError, ValidationError
from connect.platform.common.time import utcnow
from connect.platform.config.settings import Settings

CHECK_FAILED = "check_failed"
"""A custom check that failed on an event or a schedule and asks to escalate."""
RULE_CONFLICT = "rule_conflict"
"""Two approved rule sets for one scope disagree, or a specific one loosens a broader one."""
RULE_SET = "rule_set"
NEEDS_REVIEW_PREFIX = "needs review: "


def run_line(result: OrderResult) -> RunLine:
    """An order check's result (or a custom check's, as orders shows it) with the shared
    result beside the engine's own word."""
    detail = result.detail[:500]
    if result.key.startswith("custom."):
        own = (
            "pass"
            if result.state == "passed"
            else ("needs_review" if result.detail.startswith(NEEDS_REVIEW_PREFIX) else "fail")
        )
        return RunLine(
            result.key,
            result.label,
            "custom",
            result_of("custom", own),
            result.severity,
            own,
            detail,
        )
    return RunLine(
        result.key,
        result.label,
        "order_check",
        result_of("order_check", result.state, result.detail),
        result.severity,
        result.state,
        detail,
    )


def outcome_lines(outcome: Outcome) -> list[RunLine]:
    return [run_line(r) for r in outcome.results]


class OrderRunChecking:
    """`rules`' `OrderChecking` on the tenant's session. Reads only."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._facts = CheckOrderFacts(session)

    async def lines(self, tenant_id: UUID, order_id: UUID) -> list[RunLine]:
        return outcome_lines(await order_service(self._session).run_checks(tenant_id, order_id))

    async def pins(self, tenant_id: UUID, order_id: UUID) -> Pins:
        scope = await self._facts.scope(tenant_id, order_id)
        return await self.pins_for(tenant_id, scope)

    async def pins_for(self, tenant_id: UUID, scope: OrderScope) -> Pins:
        studio = studio_service(self._session)
        sets: dict[str, PinnedSet] = {}
        for fit in await studio.rule_fits(tenant_id, scope):
            if fit.chosen is not None:
                sets[fit.chosen.id] = PinnedSet(
                    fit.owner, fit.kind, fit.chosen.id, fit.chosen.version
                )
        for custom in await studio.custom_fitting(tenant_id, scope):
            sets[str(custom.id)] = PinnedSet(
                custom.owner, custom.kind, str(custom.id), custom.version
            )
        return Pins(
            rule_sets=tuple(sets.values()),
            settings=await self._settings(tenant_id, scope),
            fee=await self._fee(tenant_id, scope),
            route=await self._route(tenant_id),
        )

    async def _settings(self, tenant_id: UUID, scope: OrderScope) -> dict[str, str]:
        from connect.composition.billing.wiring import claim_service

        found: dict[str, str] = {}
        kept = await order_service(self._session).check_settings(tenant_id)
        mine = next(
            (s for s in kept if s.order_type == scope.order_type and s.status == "done"), None
        ) or next((s for s in kept if s.order_type == ANY_TYPE and s.status == "done"), None)
        found["order_checks"] = (
            f"{mine.order_type or 'every type'}@{mine.updated_at.isoformat()}"
            if mine is not None
            else "default"
        )
        billing = await claim_service(self._session).settings(tenant_id)
        found["claim_checks"] = billing.updated_at.isoformat() if billing.updated_at else "default"
        switches = await studio_service(self._session).switches(tenant_id)
        found["safety_switches"] = (
            f"lock={'on' if switches.mandatory_lock else 'off'},"
            f"payer_adds={'on' if switches.payer_adds else 'off'}"
        )
        return found

    async def _fee(self, tenant_id: UUID, scope: OrderScope) -> dict[str, str]:
        from connect.modules.billing.infrastructure.pricing_repository import SqlPricingStore

        found: dict[str, str] = {}
        if not scope.payer_id:
            return found
        contract = await self._facts.contract_for(tenant_id, scope.payer_id, scope.plan_id)
        pricing = SqlPricingStore(self._session)
        schedule_id: UUID | None = None
        if contract is not None:
            found["contract_id"] = str(contract.id)
            found["contract_version"] = str(contract.version)
            schedule_id = contract.fee_schedule_id
        if schedule_id is None:
            schedules, _ = await pricing.schedules(
                tenant_id, payer_id=scope.payer_id, active_only=True, limit=1, offset=0
            )
            schedule_id = schedules[0].id if schedules else None
        if schedule_id is not None:
            schedule = await pricing.get_schedule(tenant_id, schedule_id)
            if schedule is not None:
                found["fee_schedule_id"] = str(schedule.id)
                found["fee_schedule_changed"] = schedule.updated_at.isoformat()
        return found

    async def _route(self, tenant_id: UUID) -> dict[str, str]:
        rules = rule_service(self._session)
        if not any((k.owner, k.key) == (BILLING, ROUTING_RULES) for k in rules.kinds()):
            return {}
        current = await rules.current(tenant_id, BILLING, ROUTING_RULES)
        if not current:
            return {}
        newest = max(current, key=lambda s: s.version)
        return {"id": str(newest.id), "version": str(newest.version)}

    async def preview_lines(self, tenant_id: UUID, scope: OrderScope) -> list[ConfigLine]:
        choice = await order_service(self._session).preview_choice(
            tenant_id,
            order_type=scope.order_type,
            payer_id=scope.payer_id,
            codes=scope.hcpcs,
        )
        lines: list[ConfigLine] = []
        for chosen in choice.chosen:
            check = ORDER_CHECKS.get(chosen.setting.key)
            skipped = check is not None and check.insurance and not scope.payer_id
            lines.append(
                ConfigLine(
                    impl_kind="order_check",
                    key=chosen.setting.key,
                    severity=chosen.setting.severity,
                    source=chosen.source,
                    overrode=tuple(Was(o.source, o.severity) for o in chosen.overrode),
                    locked=chosen.locked,
                    applicable=not skipped,
                    note="no payer: an insurance check is skipped" if skipped else "",
                )
            )
        for dropped in choice.dropped:
            lines.append(
                ConfigLine(
                    impl_kind="order_check",
                    key=dropped.setting.key,
                    severity="off",
                    source="none",
                    overrode=(Was(dropped.source, dropped.setting.severity),),
                    note="the payer's list replaces the order type's for this status",
                )
            )
        lines.extend(await self._facts.scrub_lines_for(tenant_id, scope.payer_id))
        return lines


def _policy_facts(case: Any) -> dict[str, object]:
    """The facts Intake read of the order, by name, and the kinds of its documents."""
    found: dict[str, object] = {}
    for name in case.field_names:
        value = case.value(name)
        if value:
            found[str(name)] = value
    for document in case.documents:
        found[f"has_{document.kind}"] = True
    return found


class PolicyOnOrder:
    """`rules`' `PolicyEvaluator`: each approved policy check set judged on the facts
    Intake read of the order. A fact not known is review. Reads only."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def evaluate(
        self, tenant_id: UUID, order_id: UUID, sets: Sequence[RuleSet]
    ) -> list[PolicyCheckResult]:
        from connect.composition.intake.wiring import intake_store

        case = await intake_store(self._session).case_for_order(tenant_id, order_id)
        facts = _policy_facts(case) if case is not None else {}
        found: list[PolicyCheckResult] = []
        for rule_set in sets:
            if rule_set.owner != KNOWLEDGE:
                continue
            try:
                requirements = requirements_of(rule_set.body.get("requirements"))
            except ValidationError:
                continue
            judged = evaluate_policy(requirements, facts)
            labels = {r.key: r.label for r in requirements}
            source = rule_set.body.get("source")
            title = (
                str(source.get("title") or "")  # pyright: ignore[reportUnknownMemberType]
                if isinstance(source, dict)
                else ""
            ) or rule_set.name
            found.append(
                PolicyCheckResult(
                    rule_set_id=str(rule_set.id),
                    version=rule_set.version,
                    title=title[:200],
                    verdict=judged.verdict,
                    result=result_of("policy", judged.verdict),
                    failing=tuple(labels[k] for k, o in judged.outcomes if o == "fail"),
                    unknown=tuple(labels[k] for k, o in judged.outcomes if o == "unknown"),
                )
            )
        return found


class CheckFailedNeedsYou:
    """`rules`' `FailureQueue`: a "Needs you" item on the order, raised once."""

    def __init__(self, session: AsyncSession) -> None:
        self._work = workqueue_service(session)

    async def open_fingerprints(self, tenant_id: UUID, order_id: UUID) -> frozenset[str]:
        items = await self._work.module_items(
            tenant_id, module="rules", record_type=ORDER_OWNER, record_id=order_id
        )
        return frozenset(
            str((i.details or {}).get("fingerprint", ""))
            for i in items
            if i.kind == CHECK_FAILED and isinstance(i.details, dict)
        )

    async def raise_failure(
        self, tenant_id: UUID, order_id: UUID, fingerprint: str, summary: str
    ) -> None:
        await self._work.raise_item(
            WorkItem(
                id=uuid4(),
                tenant_id=tenant_id,
                kind=CHECK_FAILED,
                record_type=ORDER_OWNER,
                record_id=order_id,
                summary=summary[:500],
                raised_by="check_runs",
                raised_by_module="rules",
                opened_at=utcnow(),
                severity="normal",
                details={"fingerprint": fingerprint},
                source="orders",
            )
        )


class RuleConflictNeedsYou:
    """`rules`' `ConflictInbox`: a conflict found when a rule set is approved, as a "Needs
    you" item on the rule set for the organization's rule approver. Raised once."""

    def __init__(self, session: AsyncSession) -> None:
        self._work = workqueue_service(session)

    async def raise_conflict(
        self, tenant_id: UUID, rule_set: RuleSet, conflict: ApprovalConflict
    ) -> None:
        items = await self._work.module_items(
            tenant_id, module="rules", record_type=RULE_SET, record_id=rule_set.id
        )
        if any(
            i.kind == RULE_CONFLICT
            and isinstance(i.details, dict)
            and i.details.get("fingerprint") == conflict.fingerprint
            for i in items
        ):
            return
        await self._work.raise_item(
            WorkItem(
                id=uuid4(),
                tenant_id=tenant_id,
                kind=RULE_CONFLICT,
                record_type=RULE_SET,
                record_id=rule_set.id,
                summary=f"{rule_set.name or rule_set.kind}: {conflict.summary}"[:500],
                raised_by="rule_approval",
                raised_by_module="rules",
                opened_at=utcnow(),
                severity="high" if conflict.kind == "mandatory_lowered" else "normal",
                details={
                    "fingerprint": conflict.fingerprint,
                    "conflict": conflict.kind,
                    "other_id": conflict.other_id,
                },
                source="orders",
            )
        )


def run_service(session: AsyncSession) -> CheckRunService:
    """Check runs on a tenant's session, with every port wired."""
    return CheckRunService(
        SqlRunStore(session),
        studio_service(session),
        rule_service(session),
        OrderRunChecking(session),
        policies=PolicyOnOrder(session),
        failures=CheckFailedNeedsYou(session),
    )


class OrderMoveRuns:
    """orders' `CheckRunRecorder`: a completion is kept as a run with the versions in
    force, and every move runs the custom checks that name `order_moved`. A record that
    cannot be read is skipped; the move is never stopped here."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def moved(
        self, order: Order, from_status: OrderStatus, outcome: Outcome, *, by: UUID | None
    ) -> None:
        runs = run_service(self._session)
        try:
            if order.status == "done":
                await runs.record(
                    order.tenant_id,
                    order.id,
                    "completion",
                    outcome_lines(outcome),
                    status=order.status,
                    by=by,
                    note=f"from {from_status}",
                )
            await runs.on_event(order.tenant_id, order.id, "order_moved")
        except ConnectError:
            return


class PinnedClaimRouting:
    """billing's `ClaimRouting`: routes as before, then keeps a run for the claim with the
    versions in force (rule sets, settings, fee schedule and contract, route), and runs the
    custom checks that name `claim_ready`. Never changes the route or the claim."""

    def __init__(self, inner: Any, session: AsyncSession) -> None:
        self._inner = inner
        self._session = session

    async def route(
        self,
        claim: Claim,
        day: date,
        *,
        by: UUID | None = None,
        by_module: str = "",
        authorization: str = "",
    ) -> object:
        routed = await self._inner.route(
            claim, day, by=by, by_module=by_module, authorization=authorization
        )
        runs = run_service(self._session)
        try:
            await runs.record(
                claim.tenant_id,
                claim.order_id,
                "claim",
                (),
                claim_id=claim.id,
                status=str(claim.status),
                by=by,
                note="claim made ready",
            )
            await runs.on_event(claim.tenant_id, claim.order_id, "claim_ready")
        except ConnectError:
            pass
        return routed


def check_writer(settings: Settings) -> CheckWriter:
    """The model in our own Azure subscription when one is set up; otherwise the local
    writer, which reads sentence shapes and calls nothing outside."""
    from connect.composition.ai.wiring import azure_model

    model = azure_model(settings, employee="rules", feature="custom_checks")
    if model is not None:
        return ModelCheckWriter(model)
    return LocalCheckWriter()
