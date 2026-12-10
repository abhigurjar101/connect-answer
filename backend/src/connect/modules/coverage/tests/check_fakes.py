"""In-memory stand-ins for the eligibility checks' ports, for coverage's tests and any
module's tests that check eligibility (Intake's use it). Every name and number is invented."""

from __future__ import annotations

import builtins
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from uuid import UUID, uuid4

from connect.integrations.ports import (
    CoverageAsk,
    CoverageReply,
    OverBudget,
    PayerListing,
    PayerRules,
    PayerRulesAnswer,
    SourcePayer,
)
from connect.modules.coverage.application.check_ports import (
    Batch,
    BatchSort,
    CataloguePayer,
    CheckSort,
    LineShare,
    Ongoing,
    PersonIdentity,
    Provider,
    ShareSummary,
    UsageKind,
    UsageRow,
    Visit,
)
from connect.modules.coverage.domain.checks import (
    OPEN_STATES,
    SENDABLE,
    USABLE,
    Check,
    CheckMove,
    CheckState,
    Decision,
    EligibilitySettings,
    Reason,
    Requirements,
    check_material,
    identifier_key,
)
from connect.modules.coverage.domain.checks import member_material as _member_material
from connect.modules.coverage.domain.verdict import (
    EstimateAnswer,
    EstimateAsk,
    EstimateLineAnswer,
    OrderLine,
)
from connect.platform.common.errors import ValidationError


def _material(check: Check) -> str:
    return check_material(
        check.source_payer_id, check.member.member_id, check.service_types, check.service_date
    )


class MemoryCheckStore:
    def __init__(self) -> None:
        self.checks: dict[UUID, Check] = {}
        self.kept_moves: list[CheckMove] = []
        self.kept_batches: dict[UUID, Batch] = {}
        self.kept_settings: dict[UUID, EligibilitySettings] = {}
        self.counts: dict[tuple[UUID, date, str, str, str], int] = {}
        self.policy_changes: dict[UUID, list[UUID]] = {}

    async def add(self, check: Check, move: CheckMove) -> None:
        assert check.id not in self.checks
        self.checks[check.id] = check
        self.kept_moves.append(move)

    async def save(self, check: Check, move: CheckMove | None = None) -> None:
        assert check.id in self.checks
        self.checks[check.id] = check
        if move is not None:
            self.kept_moves.append(move)

    async def get(self, tenant_id: UUID, check_id: UUID) -> Check | None:
        found = self.checks.get(check_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def lock(self, tenant_id: UUID, check_id: UUID) -> Check | None:
        return await self.get(tenant_id, check_id)

    async def fresh(self, tenant_id: UUID, material: str, since: datetime) -> Check | None:
        found = [
            c
            for c in self.checks.values()
            if c.tenant_id == tenant_id
            and _material(c) == material
            and c.requested_at >= since
            and (c.state in OPEN_STATES or c.state == "complete")
        ]
        return max(found, key=lambda c: c.requested_at) if found else None

    async def previous(
        self, tenant_id: UUID, member_material: str, before: datetime, not_id: UUID
    ) -> Check | None:
        wanted = member_material
        found = [
            c
            for c in self.checks.values()
            if c.tenant_id == tenant_id
            and _member_material(c.source_payer_id, c.member.member_id) == wanted
            and c.state == "complete"
            and c.completed_at is not None
            and c.completed_at < before
            and c.id != not_id
        ]
        return max(found, key=lambda c: c.completed_at or before) if found else None

    async def due(self, tenant_id: UUID, now: datetime, limit: int) -> builtins.list[UUID]:
        return [
            c.id
            for c in self.checks.values()
            if c.tenant_id == tenant_id
            and c.state in SENDABLE
            and (c.next_try_at is None or c.next_try_at <= now)
        ][:limit]

    async def soonest(self, tenant_id: UUID) -> datetime | None:
        times = [
            c.next_try_at
            for c in self.checks.values()
            if c.tenant_id == tenant_id and c.state == "in_progress" and c.next_try_at
        ]
        return min(times) if times else None

    async def page(
        self,
        tenant_id: UUID,
        *,
        q: str = "",
        member_key: str = "",
        states: Sequence[CheckState] = (),
        payer_id: str = "",
        contact_id: UUID | None = None,
        policy_id: UUID | None = None,
        batch_id: UUID | None = None,
        order_id: UUID | None = None,
        decisions: Sequence[Decision] = (),
        since: datetime | None = None,
        until: datetime | None = None,
        service_from: date | None = None,
        service_to: date | None = None,
        sort: CheckSort = "-requested_at",
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[builtins.list[Check], int]:
        found = [
            c
            for c in self.checks.values()
            if c.tenant_id == tenant_id
            and (not states or c.state in states)
            and (not payer_id or c.payer_id == payer_id)
            and (contact_id is None or c.contact_id == contact_id)
            and (policy_id is None or c.policy_id == policy_id)
            and (batch_id is None or c.batch_id == batch_id)
            and (order_id is None or c.order_id == order_id)
            and (not decisions or c.decision in decisions)
            and (not member_key or identifier_key(c.member.member_id) == member_key)
            and (
                not q
                or q.casefold() in c.payer_id.casefold()
                or identifier_key(c.member.member_id) == identifier_key(q)
            )
        ]
        found.sort(key=lambda c: c.requested_at, reverse=sort.startswith("-"))
        return found[offset : offset + limit], len(found)

    async def moves(self, tenant_id: UUID, check_id: UUID) -> builtins.list[CheckMove]:
        return [m for m in self.kept_moves if m.check_id == check_id and m.tenant_id == tenant_id]

    async def known_on(self, tenant_id: UUID, policy_id: UUID, until: datetime) -> Check | None:
        found = [
            c
            for c in self.checks.values()
            if c.tenant_id == tenant_id
            and c.policy_id == policy_id
            and c.state == "complete"
            and c.completed_at is not None
            and c.completed_at < until
        ]
        return max(found, key=lambda c: c.completed_at or until) if found else None

    async def latest_complete(
        self, tenant_id: UUID, *, order_id: UUID | None = None, policy_id: UUID | None = None
    ) -> Check | None:
        found = [
            c
            for c in self.checks.values()
            if c.tenant_id == tenant_id
            and c.state == "complete"
            and (order_id is None or c.order_id == order_id)
            and (policy_id is None or c.policy_id == policy_id)
        ]
        return max(found, key=lambda c: c.completed_at or c.requested_at) if found else None

    async def latest_usable(
        self, tenant_id: UUID, policy_id: UUID, since: datetime
    ) -> Check | None:
        found = [
            c
            for c in self.checks.values()
            if c.tenant_id == tenant_id
            and c.policy_id == policy_id
            and c.state == "complete"
            and c.decision in USABLE
            and c.completed_at is not None
            and c.completed_at >= since
        ]
        return max(found, key=lambda c: c.completed_at or since) if found else None

    async def has_reason(
        self,
        tenant_id: UUID,
        policy_id: UUID,
        reasons: Sequence[Reason],
        *,
        since: datetime | None = None,
        service_date: date | None = None,
    ) -> bool:
        return any(
            c.tenant_id == tenant_id
            and c.policy_id == policy_id
            and c.reason in reasons
            and (since is None or c.requested_at >= since)
            and (service_date is None or c.service_date == service_date)
            for c in self.checks.values()
        )

    async def policies_changed(self, tenant_id: UUID, since: datetime) -> builtins.list[UUID]:
        return list(self.policy_changes.pop(tenant_id, []))

    async def add_batch(self, batch: Batch) -> None:
        self.kept_batches[batch.id] = batch

    async def get_batch(self, tenant_id: UUID, batch_id: UUID) -> Batch | None:
        found = self.kept_batches.get(batch_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def batches(
        self,
        tenant_id: UUID,
        *,
        q: str = "",
        since: datetime | None = None,
        until: datetime | None = None,
        sort: BatchSort = "-created_at",
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[builtins.list[Batch], int]:
        found = [
            b
            for b in self.kept_batches.values()
            if b.tenant_id == tenant_id
            and (not q or q.casefold() in b.name.casefold() or q.casefold() in b.reason)
            and (since is None or b.created_at >= since)
            and (until is None or b.created_at < until)
        ]
        key = sort.lstrip("-")
        found.sort(key=lambda b: (getattr(b, key), b.created_at), reverse=sort.startswith("-"))
        return found[offset : offset + limit], len(found)

    async def batch_counts(self, tenant_id: UUID, batch_id: UUID) -> dict[str, int]:
        counts: dict[str, int] = {}
        for c in self.checks.values():
            if c.tenant_id == tenant_id and c.batch_id == batch_id:
                counts[c.state] = counts.get(c.state, 0) + 1
        return counts

    async def settings(self, tenant_id: UUID) -> EligibilitySettings | None:
        return self.kept_settings.get(tenant_id)

    async def save_settings(self, settings: EligibilitySettings) -> None:
        self.kept_settings[settings.tenant_id] = settings

    async def count(
        self, tenant_id: UUID, day: date, payer_id: str, kind: UsageKind, outcome: str, n: int
    ) -> None:
        key = (tenant_id, day, payer_id, kind, outcome)
        self.counts[key] = self.counts.get(key, 0) + n

    async def calls_on(self, tenant_id: UUID, day: date) -> int:
        return sum(
            n
            for (t, d, _p, kind, _o), n in self.counts.items()
            if t == tenant_id and d == day and kind == "provider_call"
        )

    async def usage(self, tenant_id: UUID, since: date, until: date) -> builtins.list[UsageRow]:
        return [
            UsageRow(
                day=d,
                payer_id=p,
                kind="provider_call" if k == "provider_call" else "check_started",
                outcome=o,
                count=n,
            )
            for (t, d, p, k, o), n in sorted(self.counts.items(), key=lambda kv: str(kv[0]))
            if t == tenant_id and since <= d <= until
        ]


class MemoryCatalogue:
    def __init__(self, payers: Sequence[CataloguePayer] = ()) -> None:
        self.payers: dict[str, CataloguePayer] = {p.payer_id.upper(): p for p in payers}
        self.kept_rules: dict[str, Requirements | None] = {}
        self.wanted: list[str] = []
        self.listed: datetime | None = None

    async def page(
        self, source: str, *, q: str = "", limit: int = 50, offset: int = 0
    ) -> tuple[builtins.list[CataloguePayer], int]:
        found = [p for p in self.payers.values() if q.casefold() in p.name.casefold()]
        return found[offset : offset + limit], len(found)

    async def payer(self, source: str, payer_id: str) -> CataloguePayer | None:
        return self.payers.get(payer_id.upper())

    async def count(self, source: str) -> int:
        return len(self.payers)

    async def listed_at(self, source: str) -> datetime | None:
        return self.listed

    async def rules(self, source: str, payer_id: str) -> Requirements | None:
        return self.kept_rules.get(payer_id.upper())

    async def want(self, source: str, payer_id: str, at: datetime) -> None:
        self.wanted.append(payer_id)
        if payer_id.upper() not in self.payers:
            # As the platform store: a payer in use is recorded before any list is fetched.
            self.payers[payer_id.upper()] = CataloguePayer(payer_id, payer_id, None, datetime.min)

    async def save_listing(self, source: str, payers: Sequence[SourcePayer], at: datetime) -> None:
        for p in payers:
            before = self.payers.get(p.payer_id.upper())
            self.payers[p.payer_id.upper()] = CataloguePayer(
                p.payer_id, p.name, p.eligibility, at, before.rules_at if before else None
            )
        self.listed = at

    async def save_rules(
        self, source: str, payer_id: str, rules: Requirements | None, at: datetime
    ) -> None:
        self.kept_rules[payer_id.upper()] = rules
        known = self.payers.get(payer_id.upper())
        if known is not None:
            self.payers[payer_id.upper()] = replace(known, rules_at=at)

    async def rules_due(self, source: str, older_than: datetime, limit: int) -> builtins.list[str]:
        due = [w for w in dict.fromkeys(self.wanted) if w.upper() not in self.kept_rules]
        return due[:limit]


@dataclass
class RaisedItem:
    id: UUID
    tenant_id: UUID
    check_id: UUID
    kind: str
    summary: str
    details: Mapping[str, object]
    severity: str
    state: str = "open"
    words: str = ""


class MemoryNeedsYou:
    def __init__(self) -> None:
        self.items: dict[UUID, RaisedItem] = {}

    async def raise_item(
        self,
        tenant_id: UUID,
        check_id: UUID,
        *,
        kind: str,
        summary: str,
        details: Mapping[str, object],
        severity: str = "normal",
    ) -> UUID:
        item = RaisedItem(uuid4(), tenant_id, check_id, kind, summary, details, severity)
        self.items[item.id] = item
        return item.id

    async def settle(self, tenant_id: UUID, item_id: UUID, *, resolved: bool, words: str) -> None:
        item = self.items[item_id]
        item.state = "resolved" if resolved else "withdrawn"
        item.words = words

    def open(self) -> list[RaisedItem]:
        return [i for i in self.items.values() if i.state == "open"]


class MemoryShares:
    def __init__(self, *, refuse: str = "") -> None:
        self.refuse = refuse
        self.asked: list[dict[str, object]] = []
        self.kept: dict[UUID, ShareSummary] = {}

    async def estimate(
        self,
        tenant_id: UUID,
        *,
        contact_id: UUID,
        order_id: UUID,
        result_id: UUID,
        policy_id: UUID | None,
    ) -> ShareSummary:
        self.asked.append({"contact_id": contact_id, "order_id": order_id, "result_id": result_id})
        if self.refuse:
            raise ValidationError(self.refuse)
        summary = ShareSummary(
            uuid4(),
            patient_cents=4200,
            payer_cents=15800,
            rule_version=2,
            lines=(LineShare("E0601", 20000, 4000, 0, 200, 4200, 15800),),
        )
        self.kept[summary.estimate_id] = summary
        return summary

    async def get(self, tenant_id: UUID, estimate_id: UUID) -> ShareSummary | None:
        return self.kept.get(estimate_id)


class MemoryPeople:
    def __init__(self) -> None:
        self.people: dict[UUID, PersonIdentity] = {}
        self.orders: dict[UUID, UUID] = {}

    async def identity(self, tenant_id: UUID, contact_id: UUID) -> PersonIdentity | None:
        return self.people.get(contact_id)

    async def order_contact(self, tenant_id: UUID, order_id: UUID) -> UUID | None:
        return self.orders.get(order_id)


class FixedProvider:
    def __init__(
        self,
        npi: str = "1234567893",
        name: str = "Fixture Medical Supply",
        tax_id: str = "00-0000001",
    ) -> None:
        self.npi = npi
        self.name = name
        self.tax_id = tax_id
        self.branches: set[UUID] = set()

    async def billing(self, tenant_id: UUID, branch_id: UUID | None) -> Provider | None:
        if branch_id is not None and branch_id not in self.branches:
            return None
        return Provider(self.npi, self.name, self.tax_id)


class MemoryOrderLines:
    """An order's items, priced as a test says."""

    def __init__(self) -> None:
        self.orders: dict[UUID, list[OrderLine]] = {}

    async def lines(self, tenant_id: UUID, order_id: UUID) -> builtins.list[OrderLine]:
        return list(self.orders.get(order_id, []))


class SimpleEstimator:
    """Billing's default rule in brief: the deductible left first, line by line, then the
    co-insurance on the rest, the co-payment added; the out-of-pocket left caps it."""

    def __init__(self, rule_version: int | None = 3) -> None:
        self.rule_version = rule_version
        self.asked: list[EstimateAsk] = []

    async def estimate(
        self, tenant_id: UUID, payer_id: str, day: date, ask: EstimateAsk
    ) -> EstimateAnswer:
        self.asked.append(ask)
        deductible_left = ask.deductible_remaining_cents or 0
        cap = ask.out_of_pocket_remaining_cents
        found: list[EstimateLineAnswer] = []
        for line in ask.lines:
            deductible = min(line.allowed_cents, deductible_left) if line.deductible_applies else 0
            deductible_left -= deductible
            rest = line.allowed_cents - deductible
            coinsurance = round(rest * (line.coinsurance_percent or 0) / 100)
            copay = min(line.copay_cents or 0, rest - coinsurance)
            patient = deductible + coinsurance + copay
            if cap is not None:
                patient = min(patient, cap)
                cap -= patient
            found.append(
                EstimateLineAnswer(
                    line.key,
                    line.allowed_cents,
                    deductible,
                    coinsurance,
                    copay,
                    patient,
                    line.allowed_cents - patient,
                )
            )
        return EstimateAnswer(self.rule_version, tuple(found))


class MemoryCorrections:
    def __init__(self) -> None:
        self.made: list[tuple[UUID, str, str]] = []

    async def correct(
        self, tenant_id: UUID, by: UUID, contact_id: UUID, field: str, value: str
    ) -> None:
        self.made.append((contact_id, field, value))


@dataclass
class MemoryUpcoming:
    visits_: list[Visit] = field(default_factory=lambda: [])
    rentals_: list[Ongoing] = field(default_factory=lambda: [])
    enrolments_: list[Ongoing] = field(default_factory=lambda: [])

    async def visits(self, tenant_id: UUID, start: date, end: date) -> list[Visit]:
        return [v for v in self.visits_ if start <= v.day <= end]

    async def rentals(self, tenant_id: UUID) -> list[Ongoing]:
        return list(self.rentals_)

    async def enrolments(self, tenant_id: UUID) -> list[Ongoing]:
        return list(self.enrolments_)


class ScriptedSource:
    """A provider that answers from a script, one reply per call, and remembers what it
    was asked. With nothing scripted it answers active coverage."""

    name = "scripted"

    def __init__(self, *replies: CoverageReply, over_budget: int = 0) -> None:
        self.replies = list(replies)
        self.asked: list[CoverageAsk] = []
        self.polled: list[str] = []
        self.cancelled: list[str] = []
        self.over_budget = over_budget
        self.rules: PayerRules | None = None
        self.rules_asked: list[str] = []
        self.rules_over_budget = 0

    @property
    def configured(self) -> bool:
        return True

    def _next(self) -> CoverageReply:
        if self.over_budget > 0:
            self.over_budget -= 1
            raise OverBudget("no calls left", calls=1)
        if self.replies:
            return self.replies.pop(0)
        return CoverageReply("complete", reference="REF-1", status_code="4", calls=1)

    async def start(self, ask: CoverageAsk) -> CoverageReply:
        self.asked.append(ask)
        return self._next()

    async def poll(self, reference: str, ask: CoverageAsk) -> CoverageReply:
        self.polled.append(reference)
        return self._next()

    async def cancel(self, reference: str) -> int:
        self.cancelled.append(reference)
        return 1

    async def payers(self) -> PayerListing:
        return PayerListing((SourcePayer("SYN01", "Synthetic Health", True),), calls=1)

    async def payer_rules(self, payer_id: str) -> PayerRulesAnswer:
        self.rules_asked.append(payer_id)
        if self.rules_over_budget > 0:
            self.rules_over_budget -= 1
            raise OverBudget("no calls left", calls=1)
        return PayerRulesAnswer(self.rules, calls=1)


# ---- payer answers in the neutral document's shape ------------------------------------------


def entry(group: str, network: str, where: str, **fields: object) -> dict[str, object]:
    return {"group": group, "network": network, "where": where, **fields}


def neutral_document(
    *,
    member_id: str = "SYN0001234",
    first: str = "Testa",
    last: str = "Sampleton",
    birth_date: str = "1970-01-01",
    status_code: str = "1",
    plan: str = "Fixture Gold PPO",
    group: str = "GRP-SYN",
    deductible_left: str = "400",
    coinsurance: str = ".2",
    authorization: bool | None = False,
    service_types: tuple[str, ...] = ("12",),
    additional_payers: tuple[dict[str, object], ...] = (),
    insurance_type_code: str = "PR",
    responding: str = "",
    relationship_code: str = "18",
    subscriber: dict[str, object] | None = None,
    update_your_records: bool = False,
    entries: tuple[dict[str, object], ...] | None = None,
    plan_notes: tuple[str, ...] = (),
    coverage_end: str = "9999-12-31",
) -> dict[str, object]:
    """A complete answer with one active plan and one benefit per service type: a
    deductible and out-of-pocket in network, and a co-insurance line."""
    benefits: list[dict[str, object]] = []
    for index, code in enumerate(service_types):
        at = f"plans[0].benefits[{index}]"
        rows = (
            list(entries)
            if entries is not None and index == 0
            else [
                entry("status", "in", f"{at}.statusDetails.inNetwork[0]", status_code="1"),
                entry(
                    "deductible",
                    "in",
                    f"{at}.amounts.deductibles.inNetwork[0]",
                    total="1500",
                    remaining=deductible_left,
                    level="individual",
                ),
                entry(
                    "out_of_pocket",
                    "in",
                    f"{at}.amounts.outOfPocket.inNetwork[0]",
                    total="5000",
                    remaining="3000",
                    level="individual",
                ),
                entry(
                    "coinsurance",
                    "in",
                    f"{at}.amounts.coInsurance.inNetwork[0]",
                    amount=coinsurance,
                    units="Percent",
                    authorization_required=authorization,
                ),
                entry("copay", "in", f"{at}.amounts.coPayment.inNetwork[0]", amount="0"),
            ]
        )
        benefits.append(
            {
                "service_type": code,
                "name": "Durable Medical Equipment",
                "status_code": "1",
                "entries": rows,
                "where": at,
            }
        )
    person = {
        "first_name": first,
        "last_name": last,
        "birth_date": birth_date,
        "member_id": member_id,
        "where": "patient",
        "relationship_code": relationship_code,
        "update_your_records": update_your_records,
    }
    return {
        "reference": "SYN-REF-1",
        "status_code": "4",
        "payer": {
            "name": "Synthetic Health Plan",
            "payer_id": "SYN01",
            "response_payer_id": responding or "SYN01",
            "where": "payer",
        },
        "patient": person,
        "subscriber": subscriber or {**person, "where": "subscriber"},
        "plans": [
            {
                "status": "Active Coverage" if status_code == "1" else "Inactive",
                "status_code": status_code,
                "plan_name": plan,
                "group_number": group,
                "insurance_type_code": insurance_type_code,
                "dates": {"coverage_start": "2026-01-01", "coverage_end": coverage_end},
                "additional_payers": list(additional_payers),
                "benefits": benefits,
                "contacts": [
                    {
                        "type_code": "PR",
                        "name": "Member services",
                        "phones": ["555-0100"],
                        "where": "plans[0].contacts[0]",
                    }
                ],
                "notes": [
                    {"text": text, "where": f"plans[0].payerNotes[{i}]"}
                    for i, text in enumerate(plan_notes)
                ],
                "where": "plans[0]",
            }
        ],
    }
