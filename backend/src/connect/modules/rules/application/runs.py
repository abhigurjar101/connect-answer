"""Check runs and what reads them (wave 3, master prompt v4 sections 4B, 5 and 7B):

- a run of an order's checks, kept with the versions it used (on completion, on a claim made
  ready, when a person asks, on an event or a schedule);
- re-evaluation of the open orders a rule or setting change can touch: a job with a result
  list, reporting only;
- approved policy checks judged on an order, review only;
- custom checks that run on an event or a schedule, recorded for review;
- the impact of a setting change before it is made, and a "what applies" preview for an
  order type and a payer with no order yet;
- monitoring of the results kept.

Nothing here moves an order, changes a status, blocks anything or sends anything. The one
new thing a person may see raised is a "Needs you" item for a custom check that fails on an
event or a schedule and was approved with `escalate`.
"""

from __future__ import annotations

import builtins
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from uuid import UUID, uuid4

from connect.modules.rules.application.check_ports import (
    FailureQueue,
    OrderChecking,
    OrderFacts,
    PolicyEvaluator,
    RunStore,
)
from connect.modules.rules.application.checks import CheckStudioService
from connect.modules.rules.application.service import RuleService
from connect.modules.rules.domain.approval import ApprovalConflict
from connect.modules.rules.domain.catalog import check_of
from connect.modules.rules.domain.custom import (
    CUSTOM_CHECK,
    OWNER,
    CustomResult,
    runs_on_event,
    runs_on_schedule,
)
from connect.modules.rules.domain.custom import judge as judge_custom
from connect.modules.rules.domain.effective import (
    EffectiveCheck,
    OrderScope,
    RuleApplies,
    effective_checks,
    fits,
    lookups,
)
from connect.modules.rules.domain.results import result_of
from connect.modules.rules.domain.rules import RuleSet, clean_lookup
from connect.modules.rules.domain.runs import (
    MAX_MONITOR_DAYS,
    MAX_REEVALUATE,
    CheckRun,
    CheckTrend,
    PolicyCheckResult,
    ReevaluatedOrder,
    Reevaluation,
    RunLine,
    Trigger,
    affected,
    policy_line,
    reevaluated,
    trends,
)
from connect.modules.rules.domain.studio import Scope
from connect.platform.common.errors import ConnectError, NotFoundError, ValidationError
from connect.platform.common.time import utcnow

KNOWLEDGE = "knowledge"
POLICY_CHECKS = "policy_checks"
MAX_IMPACT = 200
"""Open orders an impact preview reads at most."""
SCOPE_ALIASES: dict[str, str] = {"item_code": "hcpcs", "code": "hcpcs"}


def custom_line(found: CustomResult) -> RunLine:
    return RunLine(
        key=found.key,
        label=found.label,
        engine="custom",
        result=result_of("custom", found.outcome),
        severity=found.severity,
        own=found.outcome,
        detail=found.detail[:500],
    )


@dataclass(frozen=True, slots=True)
class Preview:
    """What applies to an order type and a payer (and item codes, a plan, a branch) before
    any order exists."""

    scope: OrderScope
    checks: tuple[EffectiveCheck, ...]
    rules: tuple[RuleApplies, ...]
    custom: tuple[RuleSet, ...]
    policies: tuple[RuleSet, ...]
    conflicts: tuple[ApprovalConflict, ...]


@dataclass(frozen=True, slots=True)
class Impact:
    """What a setting change would do to the open orders it can touch, before it is made."""

    key: str
    severity: str
    scanned: int
    limited: bool
    would_stop: tuple[UUID, ...]
    """Orders the check fails on now that it would stop."""
    would_warn: tuple[UUID, ...]
    """Orders the check fails on now that it would warn on."""
    would_release: tuple[UUID, ...]
    """Orders it stops now that it would no longer stop."""
    note: str = ""


class CheckRunService:
    def __init__(
        self,
        store: RunStore,
        studio: CheckStudioService,
        rules: RuleService,
        checking: OrderChecking,
        *,
        policies: PolicyEvaluator | None = None,
        failures: FailureQueue | None = None,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._store = store
        self._studio = studio
        self._rules = rules
        self._checking = checking
        self._policies = policies
        self._failures = failures
        self._now = now
        self._new_id = new_id

    def _facts(self) -> OrderFacts:
        return self._studio.order_facts()

    async def custom_check(self, tenant_id: UUID, rule_set_id: UUID) -> RuleSet:
        """One version of a custom check, for its definition."""
        found = await self._rules.existing(tenant_id, rule_set_id)
        if (found.owner, found.kind) != (OWNER, CUSTOM_CHECK):
            raise NotFoundError("that is not a custom check")
        return found

    # ---- runs ------------------------------------------------------------------------

    async def record(
        self,
        tenant_id: UUID,
        order_id: UUID,
        trigger: Trigger,
        lines: Sequence[RunLine],
        *,
        claim_id: UUID | None = None,
        status: str = "",
        by: UUID | None = None,
        note: str = "",
        reevaluation_id: UUID | None = None,
    ) -> CheckRun:
        """Keep one run with the versions that apply to the order now."""
        run = CheckRun(
            id=self._new_id(),
            tenant_id=tenant_id,
            order_id=order_id,
            trigger=trigger,
            at=self._now(),
            lines=tuple(lines),
            pins=await self._checking.pins(tenant_id, order_id),
            claim_id=claim_id,
            status=status,
            by_user=by,
            reevaluation_id=reevaluation_id,
            note=" ".join(note.split())[:500],
        )
        await self._store.add_run(run)
        return run

    async def current_lines(self, tenant_id: UUID, order_id: UUID) -> list[RunLine]:
        """The order's checks as they answer now, and its approved policy checks."""
        lines = list(await self._checking.lines(tenant_id, order_id))
        lines.extend(policy_line(p) for p in await self.policy_results(tenant_id, order_id))
        return lines

    async def run_now(self, tenant_id: UUID, by: UUID, order_id: UUID) -> CheckRun:
        """A person asks for the order's checks now: kept as a run. Reads only."""
        lines = await self.current_lines(tenant_id, order_id)
        scope = await self._facts().scope(tenant_id, order_id)
        return await self.record(tenant_id, order_id, "request", lines, status=scope.status, by=by)

    async def order_runs(
        self, tenant_id: UUID, order_id: UUID, limit: int = 50
    ) -> builtins.list[CheckRun]:
        return await self._store.runs(tenant_id, order_id=order_id, limit=max(1, min(limit, 200)))

    # ---- policy checks (review only) -------------------------------------------------

    def _has_policies(self) -> bool:
        return any((k.owner, k.key) == (KNOWLEDGE, POLICY_CHECKS) for k in self._rules.kinds())

    async def policy_sets(
        self, tenant_id: UUID, scope: OrderScope, day: date | None = None
    ) -> builtins.list[RuleSet]:
        """Every approved policy check set in force whose scope fits: several policies may
        apply to one order (a public policy and a contract), each is judged."""
        if not self._has_policies():
            return []
        kind = self._rules.kind(KNOWLEDGE, POLICY_CHECKS)
        current = await self._rules.current(tenant_id, KNOWLEDGE, POLICY_CHECKS, day)
        found: dict[str, RuleSet] = {}
        for lookup in lookups(scope):
            cleaned = clean_lookup(kind, lookup)
            for rule_set in current:
                if fits(rule_set.scope, cleaned):
                    found[str(rule_set.id)] = rule_set
        return list(found.values())

    async def policy_results(
        self, tenant_id: UUID, order_id: UUID
    ) -> builtins.list[PolicyCheckResult]:
        """Approved policy checks judged on the order (review only)."""
        if self._policies is None:
            return []
        scope = await self._facts().scope(tenant_id, order_id)
        sets = await self.policy_sets(tenant_id, scope)
        if not sets:
            return []
        return await self._policies.evaluate(tenant_id, order_id, sets)

    # ---- re-evaluation ---------------------------------------------------------------

    @staticmethod
    def scope_of(rule_set: RuleSet) -> dict[str, str]:
        """What a rule set's change can touch, in the order's terms."""
        found: dict[str, str] = {}
        for key, value in rule_set.scope.items():
            name = SCOPE_ALIASES.get(key, key)
            if name in ("payer_id", "order_type", "hcpcs", "plan_id", "contract_id", "branch_id"):
                found[name] = value
        return found

    async def reevaluate(
        self,
        tenant_id: UUID,
        by: UUID | None,
        *,
        reason: str,
        scope: Mapping[str, str] | None = None,
        rule_set_id: UUID | None = None,
        check_key: str = "",
    ) -> Reevaluation:
        """Read the open orders the change can touch and list, per order, the checks that
        fail or need review now. Each order read is kept as a run. Reports only: no order
        moves and no status changes."""
        touched: dict[str, str] = dict(scope or {})
        if rule_set_id is not None:
            touched = self.scope_of(await self._rules.existing(tenant_id, rule_set_id)) | touched
        if check_key:
            check_of(check_key)
        text = " ".join(reason.split())[:500] or "a rule or setting changed"
        job = Reevaluation(
            id=self._new_id(),
            tenant_id=tenant_id,
            state="running",
            reason=text,
            scope=touched,
            started_at=self._now(),
            by_user=by,
            rule_set_id=rule_set_id,
            check_key=check_key,
        )
        await self._store.add_reevaluation(job)
        facts = self._facts()
        orders: list[ReevaluatedOrder] = []
        scanned = 0
        try:
            ids = await facts.open_orders(tenant_id, MAX_REEVALUATE + 1)
            for order_id in ids[:MAX_REEVALUATE]:
                order_scope = await facts.scope(tenant_id, order_id)
                if not affected(touched, order_scope):
                    continue
                scanned += 1
                lines = await self.current_lines(tenant_id, order_id)
                if check_key:
                    impl = check_of(check_key).impl.key
                    lines = [line for line in lines if line.key in (impl, check_key)]
                await self.record(
                    tenant_id,
                    order_id,
                    "reevaluation",
                    lines,
                    status=order_scope.status,
                    by=by,
                    reevaluation_id=job.id,
                )
                found = reevaluated(order_id, lines)
                if found.failing or found.review:
                    orders.append(found)
            done = replace(
                job,
                state="done",
                finished_at=self._now(),
                scanned=scanned,
                limited=len(ids) > MAX_REEVALUATE,
                orders=tuple(orders),
            )
        except ConnectError as problem:
            done = replace(
                job, state="failed", finished_at=self._now(), scanned=scanned, error=problem.message
            )
        await self._store.save_reevaluation(done)
        if by is not None:
            await self._studio.note(
                tenant_id,
                by,
                "reevaluated",
                check_key,
                reevaluation_id=str(done.id),
                scanned=done.scanned,
                listed=len(done.orders),
                state=done.state,
            )
        return done

    async def reevaluation(self, tenant_id: UUID, job_id: UUID) -> Reevaluation:
        found = await self._store.reevaluation(tenant_id, job_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that re-evaluation is not in your records")
        return found

    async def reevaluations(self, tenant_id: UUID, limit: int = 50) -> builtins.list[Reevaluation]:
        return await self._store.reevaluations(tenant_id, max(1, min(limit, 200)))

    # ---- events and schedules --------------------------------------------------------

    async def _triggered(
        self, tenant_id: UUID, order_id: UUID, wanted: Callable[[RuleSet], bool]
    ) -> tuple[list[RunLine], list[tuple[RuleSet, CustomResult]]]:
        scope = await self._facts().scope(tenant_id, order_id)
        sets = [s for s in await self._studio.custom_fitting(tenant_id, scope) if wanted(s)]
        if not sets:
            return [], []
        values = await self._facts().values(tenant_id, order_id)
        known = scope.shared()
        judged = [(s, judge_custom(s.scope, s.body, known, values)) for s in sets]
        return [custom_line(r) for _, r in judged], judged

    async def _escalate(
        self,
        tenant_id: UUID,
        order_id: UUID,
        judged: Sequence[tuple[RuleSet, CustomResult]],
        why: str,
    ) -> int:
        if self._failures is None:
            return 0
        raised = 0
        already = await self._failures.open_fingerprints(tenant_id, order_id)
        for rule_set, found in judged:
            if found.outcome != "fail" or not rule_set.body.get("escalate"):
                continue
            fingerprint = f"custom_failed:{found.key}:v{rule_set.version}"
            if fingerprint in already:
                continue
            await self._failures.raise_failure(
                tenant_id,
                order_id,
                fingerprint,
                f"The custom check '{found.label}' failed {why}: {found.detail}",
            )
            raised += 1
        return raised

    async def on_event(self, tenant_id: UUID, order_id: UUID, event: str) -> CheckRun | None:
        """The approved custom checks that name this event, judged on the order and kept as
        a run. None when no check names it. Never stops or changes anything."""
        if not self._studio.has_kind(OWNER, CUSTOM_CHECK):
            return None
        current = await self._rules.current(tenant_id, OWNER, CUSTOM_CHECK)
        if not any(runs_on_event(s.body, event) for s in current):
            return None
        lines, judged = await self._triggered(
            tenant_id, order_id, lambda s: runs_on_event(s.body, event)
        )
        if not lines:
            return None
        run = await self.record(tenant_id, order_id, "event", lines, note=event)
        await self._escalate(tenant_id, order_id, judged, f"on {event.replace('_', ' ')}")
        return run

    async def run_schedule(self, tenant_id: UUID, schedule: str) -> int:
        """The approved custom checks on this schedule, judged on every open order they fit
        (at most `MAX_REEVALUATE`). Counts the runs kept."""
        if not self._studio.has_kind(OWNER, CUSTOM_CHECK):
            return 0
        current = await self._rules.current(tenant_id, OWNER, CUSTOM_CHECK)
        if not any(runs_on_schedule(s.body, schedule) for s in current):
            return 0
        kept = 0
        for order_id in await self._facts().open_orders(tenant_id, MAX_REEVALUATE):
            lines, judged = await self._triggered(
                tenant_id, order_id, lambda s: runs_on_schedule(s.body, schedule)
            )
            if not lines:
                continue
            await self.record(tenant_id, order_id, "schedule", lines, note=schedule)
            await self._escalate(tenant_id, order_id, judged, f"on the {schedule} run")
            kept += 1
        return kept

    async def scheduled(self, tenant_id: UUID, day: date) -> int:
        """The daily pass: the daily checks, and on a Monday the weekly ones."""
        kept = await self.run_schedule(tenant_id, "daily")
        if day.weekday() == 0:
            kept += await self.run_schedule(tenant_id, "weekly")
        return kept

    # ---- what applies, impact, monitoring ---------------------------------------------

    async def what_applies(self, tenant_id: UUID, scope: OrderScope) -> Preview:
        """Every check and rule that would apply to an order of this scope, before one
        exists. Reads only; raises nothing."""
        if not scope.order_type and not scope.payer_id:
            raise ValidationError("choose an order type or a payer")
        switches = await self._studio.switches(tenant_id)
        rows = effective_checks(
            await self._checking.preview_lines(tenant_id, scope),
            scope,
            mandatory_lock=switches.mandatory_lock,
        )
        rules = await self._studio.rule_fits(tenant_id, scope)
        custom = await self._studio.custom_fitting(tenant_id, scope)
        policies = await self.policy_sets(tenant_id, scope)
        conflicts: list[ApprovalConflict] = []
        if len(policies) > 1:
            ids = {str(p.id) for p in policies}
            conflicts = [
                c
                for c in await self._rules.conflicts(tenant_id, KNOWLEDGE, POLICY_CHECKS)
                if c.rule_set_id in ids and c.other_id in ids
            ]
        return Preview(scope, rows, rules, custom, tuple(policies), tuple(conflicts))

    async def impact(self, tenant_id: UUID, key: str, scope: Scope, severity: str) -> Impact:
        """What setting the check to `severity` for `scope` would do to the open orders it
        can touch (at most `MAX_IMPACT`): those it would now stop or warn on, and those it
        would no longer stop. Reads only."""
        check = check_of(key)
        touched = {
            "order_type": scope.order_type,
            "payer_id": scope.payer_id,
            "hcpcs": scope.hcpcs,
        }
        facts = self._facts()
        ids = await facts.open_orders(tenant_id, MAX_IMPACT + 1)
        stop: list[UUID] = []
        warn: list[UUID] = []
        release: list[UUID] = []
        scanned = 0
        if check.impl.kind != "order_check":
            for order_id in ids[:MAX_IMPACT]:
                if affected(touched, await facts.scope(tenant_id, order_id)):
                    scanned += 1
            note = (
                "a claim check applies when a claim is made ready: these open orders' claims"
                " would be scrubbed with it"
                if check.impl.kind == "scrub"
                else "this check does not stop orders"
            )
            return Impact(key, severity, scanned, len(ids) > MAX_IMPACT, (), (), (), note)
        impl = check.impl.key
        for order_id in ids[:MAX_IMPACT]:
            if not affected(touched, await facts.scope(tenant_id, order_id)):
                continue
            scanned += 1
            lines = await self._checking.lines(tenant_id, order_id)
            line = next((x for x in lines if x.key == impl), None)
            if line is None or line.result != "fail":
                continue
            if severity == "error" and line.severity != "error":
                stop.append(order_id)
            elif line.severity == "error" and severity != "error":
                release.append(order_id)
            elif severity == "warning" and line.severity != "warning":
                warn.append(order_id)
        return Impact(
            key,
            severity,
            scanned,
            len(ids) > MAX_IMPACT,
            tuple(stop),
            tuple(warn),
            tuple(release),
            "status moves other than completion are read as completion",
        )

    async def monitoring(
        self, tenant_id: UUID, days: int = 30
    ) -> tuple[builtins.list[CheckTrend], int]:
        """Per check, how its results fell across the runs of the last `days` days, and how
        many runs were read."""
        span = max(1, min(days, MAX_MONITOR_DAYS))
        runs = await self._store.runs(
            tenant_id, since=self._now() - timedelta(days=span), limit=5000
        )
        return trends(runs), len(runs)
