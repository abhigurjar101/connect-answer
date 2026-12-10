"""The rule test bench (GF4): one place to try any rule set version, of any kind, before it
goes live, on golden cases and on the organization's past orders.

It composes what was built before rather than repeating it: the version that applies is found
as the Check Studio's simulation finds it (`effective.fit_kind`), a custom check is judged by
`custom.judge`, Intake's qualification and process by Intake's own `qualify` and process try,
and a policy check by the knowledge module's evaluation, through the judges the host
registers. The knowledge module's policy golden cases are read beside the bench's own.

A run reads rule sets, golden cases and orders. It writes nothing to an order, a case, a rule
set or a work item and sends nothing. Only when a person asks is the run kept, as a record
pinned to the versions it tried. Who may do what is decided by the route.
"""

from __future__ import annotations

import builtins
import random
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime
from typing import Any
from uuid import UUID, uuid4

from connect.modules.rules.application.bench_ports import (
    BenchStore,
    CaseFeed,
    PastOrders,
)
from connect.modules.rules.application.service import RuleService
from connect.modules.rules.domain.bench import (
    BUILT_IN_JUDGES,
    MAX_CASES,
    MAX_ORDERS,
    MAX_TARGETS,
    RESOLVE_JUDGE,
    BenchCase,
    BenchRow,
    BenchRun,
    KindJudge,
    Sources,
    as_live,
    explain_fit,
    in_force,
    kind_key,
    pin,
    scrub_judgement,
    totals_of,
)
from connect.modules.rules.domain.bench_cases import (
    GoldenCase,
    clean_expected,
    clean_facts,
    clean_kinds,
    clean_name,
    clean_note,
    from_order,
    merge_needs,
)
from connect.modules.rules.domain.rules import RuleKind, RuleSet
from connect.platform.common.errors import NotFoundError, ValidationError
from connect.platform.common.time import utcnow

STATUSES: tuple[str, ...] = ("open", "on_hold", "done", "cancelled")


@dataclass(frozen=True, slots=True)
class KindSupport:
    kind: RuleKind
    judged_by: str
    specific: bool
    """True when the owner judges pass or fail; False: the bench shows which version
    applies."""


@dataclass(frozen=True, slots=True)
class _Plan:
    target: RuleSet
    kind: RuleKind
    judge: KindJudge
    alone: tuple[RuleSet, ...]
    before: tuple[RuleSet, ...]
    after: tuple[RuleSet, ...]


def _shift() -> int:
    """Days every date of a case made from an order moves by: back 30 to 400 days."""
    return -random.randint(30, 400)


class RuleBenchService:
    def __init__(
        self,
        rules: RuleService,
        store: BenchStore,
        *,
        judges: Mapping[tuple[str, str], KindJudge] | None = None,
        past: PastOrders | None = None,
        feeds: Sequence[CaseFeed] = (),
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
        shift: Callable[[], int] = _shift,
    ) -> None:
        self._rules = rules
        self._store = store
        self._judges: dict[tuple[str, str], KindJudge] = {**BUILT_IN_JUDGES, **(judges or {})}
        self._past = past
        self._feeds = tuple(feeds)
        self._now = now
        self._new_id = new_id
        self._shift = shift

    # ---- what can be tried -----------------------------------------------------------

    def judge_of(self, kind: RuleKind) -> KindJudge:
        return self._judges.get((kind.owner, kind.key), RESOLVE_JUDGE)

    def kinds(self) -> list[KindSupport]:
        return [
            KindSupport(
                kind,
                self.judge_of(kind).label,
                (kind.owner, kind.key) in self._judges,
            )
            for kind in self._rules.kinds()
        ]

    # ---- a run -------------------------------------------------------------------------

    async def _plan(self, tenant_id: UUID, targets: Sequence[RuleSet], day: date) -> list[_Plan]:
        plans: list[_Plan] = []
        for target in targets:
            kind = self._rules.kind(target.owner, target.kind)
            judge = self.judge_of(kind)
            family = judge.family(kind)
            every: list[RuleSet] = []
            for owner, key in family:
                every.extend(await self._rules.listed(tenant_id, owner, key))
            live = [as_live(t, day) for t in targets if (t.owner, t.kind) in family]
            live_ids = {t.id for t in live}
            plans.append(
                _Plan(
                    target=target,
                    kind=kind,
                    judge=judge,
                    alone=(as_live(target, day),),
                    before=tuple(in_force(every, day)),
                    after=tuple(in_force([s for s in every if s.id not in live_ids] + live, day)),
                )
            )
        return plans

    async def _golden(self, tenant_id: UUID, sources: Sources) -> tuple[list[BenchCase], int]:
        found: list[BenchCase] = []
        wanted = set(sources.case_ids)
        for case in await self._store.cases(tenant_id, active_only=True):
            if wanted and str(case.id) not in wanted:
                continue
            found.append(
                BenchCase(
                    ref=str(case.id),
                    source="golden",
                    label=case.name,
                    facts=case.facts,
                    expected=case.expected,
                    kinds=case.kinds,
                    order_id=case.source_order_id,
                )
            )
        fed = 0
        if not wanted:
            for feed in self._feeds:
                more = await feed.cases(tenant_id)
                fed += len(more)
                found.extend(more)
        return found[:MAX_CASES], fed

    async def _orders(self, tenant_id: UUID, sources: Sources, notes: list[str]) -> list[BenchCase]:
        if self._past is None:
            if sources.orders or sources.order_ids:
                notes.append("Past orders are not connected here: none were read.")
            return []
        ids: list[UUID] = []
        for text in sources.order_ids:
            try:
                ids.append(UUID(text))
            except ValueError:
                raise ValidationError(f"{text} is not an order id") from None
        if sources.orders:
            ids.extend(
                await self._past.recent(tenant_id, limit=sources.orders, statuses=sources.statuses)
            )
        found: list[BenchCase] = []
        missing = 0
        for order_id in dict.fromkeys(ids):
            order = await self._past.read(tenant_id, order_id)
            if order is None:
                missing += 1
                continue
            found.append(
                BenchCase(
                    ref=str(order.order_id),
                    source="order",
                    label=order.label,
                    facts=order.facts,
                    order_id=order.order_id,
                )
            )
        if missing:
            notes.append(f"{missing} order(s) asked for are not in your records: left out.")
        return found[:MAX_ORDERS]

    async def run(
        self,
        tenant_id: UUID,
        by: UUID,
        rule_set_ids: Sequence[UUID],
        sources: Sources,
        *,
        save: bool = False,
        note: str = "",
    ) -> BenchRun:
        """Each version tried on each case: alone, with the versions live today, and with
        this one live. Writes nothing unless `save`, and then only the run's record."""
        ids = list(dict.fromkeys(rule_set_ids))
        if not 1 <= len(ids) <= MAX_TARGETS:
            raise ValidationError(f"try 1 to {MAX_TARGETS} rule sets at once")
        if not 0 <= sources.orders <= MAX_ORDERS:
            raise ValidationError(f"read 0 to {MAX_ORDERS} past orders")
        bad = [s for s in sources.statuses if s not in STATUSES]
        if bad:
            raise ValidationError(f"{bad[0]} is not an order status")
        targets = [await self._rules.existing(tenant_id, rule_set_id) for rule_set_id in ids]
        day = self._now().date()
        plans = await self._plan(tenant_id, targets, day)
        notes: list[str] = []
        cases: list[BenchCase] = []
        if sources.golden:
            golden, fed = await self._golden(tenant_id, sources)
            cases.extend(golden)
            if fed:
                notes.append(f"{fed} policy golden case(s) kept by Knowledge were read too.")
        cases.extend(await self._orders(tenant_id, sources, notes))
        rows: list[BenchRow] = []
        for case in cases:
            for plan in plans:
                key = kind_key(plan.kind.owner, plan.kind.key)
                if not case.for_kind(key):
                    continue
                rows.append(self._row(plan, case, day, key))
        if not cases:
            notes.append("No case was read: add golden cases or choose past orders.")
        if any(p.judge.label == RESOLVE_JUDGE.label for p in plans):
            notes.append(
                "Kinds that shape how a module works (no pass or fail) show which version"
                " applies and what it says."
            )
        if any(c.source == "order" for c in cases):
            notes.append(
                "Past orders were read as they are now; words read from their pages are not"
                " shown. Nothing was written to any order or case."
            )
        else:
            notes.append("Nothing was written to any order or case.")
        run = BenchRun(
            id=self._new_id(),
            tenant_id=tenant_id,
            at=self._now(),
            targets=tuple(pin(p.target, p.kind, p.judge) for p in plans),
            sources=sources,
            rows=tuple(rows),
            totals=totals_of(len(cases), rows),
            notes=tuple(notes),
            by_user=by,
            note=clean_note(note),
            saved=save,
        )
        if save:
            await self._store.add_run(run)
        return run

    def _row(self, plan: _Plan, case: BenchCase, day: date, key: str) -> BenchRow:
        judge = plan.judge

        def say(sets: Sequence[RuleSet], *, alone: bool) -> Any:
            found = judge.judge(plan.kind, plan.target, case, sets, day, alone=alone)
            return scrub_judgement(found) if case.source == "order" else found

        return BenchRow(
            case_ref=case.ref,
            source=case.source,
            label=case.label,
            target_id=str(plan.target.id),
            owner=plan.kind.owner,
            kind=plan.kind.key,
            version=plan.target.version,
            alone=say(plan.alone, alone=True),
            before=say(plan.before, alone=False),
            after=say(plan.after, alone=False),
            fit=explain_fit(plan.kind, plan.target.scope, case.facts),
            expected=case.expects(key),
            order_id=str(case.order_id) if case.order_id else "",
        )

    async def runs(self, tenant_id: UUID, limit: int = 50) -> builtins.list[BenchRun]:
        return await self._store.runs(tenant_id, max(1, min(limit, 200)))

    async def saved_run(self, tenant_id: UUID, run_id: UUID) -> BenchRun:
        found = await self._store.run(tenant_id, run_id)
        if found is None:
            raise NotFoundError("that bench run is not in your records")
        return found

    # ---- golden cases ------------------------------------------------------------------

    async def cases(self, tenant_id: UUID, *, active_only: bool = False) -> list[GoldenCase]:
        return await self._store.cases(tenant_id, active_only=active_only)

    async def case(self, tenant_id: UUID, case_id: UUID) -> GoldenCase:
        found = await self._store.case(tenant_id, case_id)
        if found is None:
            raise NotFoundError("that golden case is not in your records")
        return found

    def _check_kinds(self, kinds: Sequence[str]) -> None:
        known = {kind_key(k.owner, k.key) for k in self._rules.kinds()}
        for key in kinds:
            if key not in known:
                raise ValidationError(f"{key} is not a kind of rule set")

    async def add_case(
        self,
        tenant_id: UUID,
        by: UUID,
        *,
        name: object,
        facts: object,
        expected: object = None,
        kinds: object = None,
        note: object = "",
    ) -> GoldenCase:
        """An invented or approved test order, typed by a person."""
        at = self._now()
        found_kinds = clean_kinds(kinds)
        found_expected = clean_expected(expected)
        self._check_kinds([*found_kinds, *(k for k in found_expected if k != "*")])
        case = GoldenCase(
            id=self._new_id(),
            tenant_id=tenant_id,
            name=clean_name(name),
            facts=clean_facts(facts),
            created_at=at,
            updated_at=at,
            expected=found_expected,
            kinds=found_kinds,
            note=clean_note(note),
            created_by=by,
            updated_by=by,
        )
        await self._store.add_case(case)
        return case

    async def change_case(
        self,
        tenant_id: UUID,
        by: UUID,
        case_id: UUID,
        change: Mapping[str, object],
    ) -> GoldenCase:
        """Only the parts named change. A case made from an order keeps its facts: they
        were kept to what its rules read."""
        found = await self.case(tenant_id, case_id)
        updated = found
        if "name" in change:
            updated = replace(updated, name=clean_name(change["name"]))
        if "note" in change:
            updated = replace(updated, note=clean_note(change["note"]))
        if "facts" in change:
            if found.origin == "order":
                raise ValidationError("a case made from an order keeps the facts it was made with")
            updated = replace(updated, facts=clean_facts(change["facts"]))
        if "expected" in change:
            expected = clean_expected(change["expected"])
            self._check_kinds([k for k in expected if k != "*"])
            updated = replace(updated, expected=expected)
        if "kinds" in change:
            kinds = clean_kinds(change["kinds"])
            self._check_kinds(kinds)
            updated = replace(updated, kinds=kinds)
        if "active" in change:
            updated = replace(updated, active=change["active"] is True)
        updated = replace(updated, updated_at=self._now(), updated_by=by)
        await self._store.save_case(updated)
        return updated

    async def case_from_order(
        self,
        tenant_id: UUID,
        by: UUID,
        order_id: UUID,
        rule_set_ids: Sequence[UUID],
        *,
        name: object,
        expected: object = None,
        note: object = "",
    ) -> GoldenCase:
        """A golden case from a past order's facts, keeping only what the chosen rule sets
        read, with names and identifiers as tokens and the dates moved (`from_order`)."""
        if self._past is None:
            raise ValidationError("past orders are not connected here")
        ids = list(dict.fromkeys(rule_set_ids))
        if not 1 <= len(ids) <= MAX_TARGETS:
            raise ValidationError(f"name 1 to {MAX_TARGETS} rule sets the case is for")
        order = await self._past.read(tenant_id, order_id)
        if order is None:
            raise NotFoundError("that order is not in your records")
        needs = []
        kinds: list[str] = []
        for rule_set_id in ids:
            target = await self._rules.existing(tenant_id, rule_set_id)
            kind = self._rules.kind(target.owner, target.kind)
            needs.append(self.judge_of(kind).needs(kind, target))
            kinds.append(kind_key(kind.owner, kind.key))
        found_expected = clean_expected(expected)
        self._check_kinds([k for k in found_expected if k != "*"])
        at = self._now()
        case = GoldenCase(
            id=self._new_id(),
            tenant_id=tenant_id,
            name=clean_name(name),
            facts=from_order(order.facts, merge_needs(needs), self._shift(), at.date()),
            created_at=at,
            updated_at=at,
            expected=found_expected,
            kinds=tuple(dict.fromkeys(kinds)),
            origin="order",
            source_order_id=order.order_id,
            note=clean_note(note),
            created_by=by,
            updated_by=by,
        )
        await self._store.add_case(case)
        return case
