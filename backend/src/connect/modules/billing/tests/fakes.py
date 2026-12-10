"""In-memory stand-ins for billing's ports. All names and numbers are invented."""

from __future__ import annotations

import builtins
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime
from typing import Any
from uuid import UUID, uuid4

from connect.modules.billing.application.ports import EligibilityFacts, PolicyFacts
from connect.modules.billing.domain.claims import (
    BillingSettings,
    Charge,
    ChargeStatus,
    Claim,
    ClaimLine,
    ClaimMove,
    ClaimStatus,
    LedgerRow,
    Rental,
    RentalStatus,
)
from connect.modules.billing.domain.fee_governance import (
    ImportMap,
    PricingSettings,
    VersionDecision,
    with_decision,
)
from connect.modules.billing.domain.orders import BillingOrder
from connect.modules.billing.domain.payments import (
    InstalmentStatus,
    Invoice,
    Payment,
    PaymentPlan,
    PaymentRequest,
    Refund,
)
from connect.modules.billing.domain.pricing import (
    FeeLine,
    FeeSchedule,
    FeeVersion,
    ShareEstimate,
    ShareRule,
)
from connect.modules.billing.domain.pricing_extras import (
    FeePackage,
    MedicarePart,
    MedicarePeriod,
    MedicareRate,
)
from connect.modules.billing.domain.remittance import (
    Acknowledgement,
    Batch,
    Deposit,
    ProviderAdjustment,
    RemittanceLineRecord,
    RemittanceRecord,
    RemittanceSource,
    RemittanceStatus,
)
from connect.modules.billing.domain.scrub import AuthFacts, BranchIdentity
from connect.modules.reference.domain.lists import ListDef, options_from
from connect.platform.common.errors import ConflictError

TENANT = UUID("11111111-1111-4111-8111-111111111111")
OTHER = UUID("22222222-2222-4222-8222-222222222222")
USER = UUID("33333333-3333-4333-8333-333333333333")
NOW = datetime(2026, 11, 26, 15, 0, tzinfo=UTC)


@dataclass
class MemoryPricingStore:
    schedules_by_id: dict[UUID, FeeSchedule] = field(default_factory=dict[UUID, FeeSchedule])
    versions_by_id: dict[UUID, FeeVersion] = field(default_factory=dict[UUID, FeeVersion])
    lines_by_version: dict[UUID, list[FeeLine]] = field(default_factory=dict[UUID, list[FeeLine]])
    estimates_by_id: dict[UUID, ShareEstimate] = field(default_factory=dict[UUID, ShareEstimate])
    decisions: dict[UUID, VersionDecision] = field(default_factory=dict[UUID, VersionDecision])

    def _decided(self, version: FeeVersion) -> FeeVersion:
        return with_decision(version, self.decisions.get(version.id))

    async def add_decision(self, decision: VersionDecision) -> None:
        if decision.version_id in self.decisions:
            raise ConflictError("this version was just decided")
        self.decisions[decision.version_id] = decision

    async def schedules(
        self,
        tenant_id: UUID,
        *,
        payer_id: str | None,
        active_only: bool,
        limit: int,
        offset: int,
    ) -> tuple[builtins.list[FeeSchedule], int]:
        found = [
            s
            for s in await self.all_schedules(tenant_id)
            if (payer_id is None or s.payer_id == payer_id) and (s.active or not active_only)
        ]
        return found[offset : offset + limit], len(found)

    async def all_schedules(self, tenant_id: UUID) -> builtins.list[FeeSchedule]:
        found = [s for s in self.schedules_by_id.values() if s.tenant_id == tenant_id]
        return sorted(found, key=lambda s: (s.payer_id, str(s.branch_id or ""), s.region))

    async def get_schedule(self, tenant_id: UUID, schedule_id: UUID) -> FeeSchedule | None:
        found = self.schedules_by_id.get(schedule_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def lock_schedule(self, tenant_id: UUID, schedule_id: UUID) -> FeeSchedule | None:
        return await self.get_schedule(tenant_id, schedule_id)

    async def add_schedule(self, schedule: FeeSchedule) -> None:
        for other in self.schedules_by_id.values():
            if (
                other.tenant_id,
                other.payer_id,
                other.plan_id,
                other.billing_entity_id,
                other.branch_id,
                other.region,
            ) == (
                schedule.tenant_id,
                schedule.payer_id,
                schedule.plan_id,
                schedule.billing_entity_id,
                schedule.branch_id,
                schedule.region,
            ):
                raise ConflictError("that payer already has a schedule for this branch and region")
        self.schedules_by_id[schedule.id] = schedule

    async def save_schedule(self, schedule: FeeSchedule) -> None:
        self.schedules_by_id[schedule.id] = schedule

    async def versions(self, tenant_id: UUID, schedule_id: UUID) -> builtins.list[FeeVersion]:
        found = [
            self._decided(v)
            for v in self.versions_by_id.values()
            if v.tenant_id == tenant_id and v.schedule_id == schedule_id
        ]
        return sorted(found, key=lambda v: v.number, reverse=True)

    async def versions_of(
        self, tenant_id: UUID, schedule_ids: Sequence[UUID]
    ) -> builtins.list[FeeVersion]:
        return [
            self._decided(v)
            for v in self.versions_by_id.values()
            if v.tenant_id == tenant_id and v.schedule_id in schedule_ids
        ]

    async def lines(self, tenant_id: UUID, version_id: UUID) -> builtins.list[FeeLine]:
        version = self.versions_by_id.get(version_id)
        if version is None or version.tenant_id != tenant_id:
            return []
        return list(self.lines_by_version.get(version_id, []))

    async def add_version(self, version: FeeVersion, lines: Sequence[FeeLine]) -> None:
        assert version.id not in self.versions_by_id, "a version is only added"
        self.versions_by_id[version.id] = version
        self.lines_by_version[version.id] = list(lines)

    async def add_estimate(self, estimate: ShareEstimate) -> None:
        self.estimates_by_id[estimate.id] = estimate

    async def get_estimate(self, tenant_id: UUID, estimate_id: UUID) -> ShareEstimate | None:
        found = self.estimates_by_id.get(estimate_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def estimates(
        self, tenant_id: UUID, *, contact_id: UUID | None, limit: int, offset: int
    ) -> tuple[builtins.list[ShareEstimate], int]:
        found = [
            e
            for e in self.estimates_by_id.values()
            if e.tenant_id == tenant_id and (contact_id is None or e.contact_id == contact_id)
        ]
        found.sort(key=lambda e: e.created_at, reverse=True)
        return found[offset : offset + limit], len(found)


@dataclass
class KnownOrders:
    orders: dict[UUID, BillingOrder] = field(default_factory=dict[UUID, BillingOrder])

    async def order(self, tenant_id: UUID, order_id: UUID) -> BillingOrder | None:
        found = self.orders.get(order_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def open_with_codes(
        self, tenant_id: UUID, codes: Sequence[str], *, limit: int
    ) -> builtins.list[BillingOrder]:
        return [
            o
            for o in self.orders.values()
            if o.tenant_id == tenant_id
            and o.status in ("open", "on_hold")
            and any(i.code in codes for i in o.items)
        ][:limit]


@dataclass
class FixedDefaults:
    modifier: str = ""

    async def default_modifier(self, tenant_id: UUID) -> str:
        return self.modifier


@dataclass
class MemoryPricingExtrasStore:
    packages_by_id: dict[UUID, FeePackage] = field(default_factory=dict[UUID, FeePackage])
    periods_by_id: dict[UUID, MedicarePeriod] = field(default_factory=dict[UUID, MedicarePeriod])
    rates: dict[UUID, list[MedicareRate]] = field(default_factory=dict[UUID, list[MedicareRate]])
    zips: dict[UUID, set[str]] = field(default_factory=dict[UUID, set[str]])

    async def packages(self, tenant_id: UUID, *, active_only: bool) -> builtins.list[FeePackage]:
        return sorted(
            (
                p
                for p in self.packages_by_id.values()
                if p.tenant_id == tenant_id and (p.active or not active_only)
            ),
            key=lambda p: p.name,
        )

    async def package(self, tenant_id: UUID, package_id: UUID) -> FeePackage | None:
        found = self.packages_by_id.get(package_id)
        return found if found and found.tenant_id == tenant_id else None

    async def save_package(self, package: FeePackage) -> None:
        self.packages_by_id[package.id] = package

    async def name_taken(self, tenant_id: UUID, name: str, but: UUID | None) -> bool:
        return any(
            p.tenant_id == tenant_id and p.name.lower() == name.lower() and p.id != but
            for p in self.packages_by_id.values()
        )

    async def periods(self, tenant_id: UUID) -> builtins.list[MedicarePeriod]:
        return [p for p in self.periods_by_id.values() if p.tenant_id == tenant_id]

    async def save_period(
        self,
        period: MedicarePeriod,
        part: MedicarePart,
        rates: Sequence[MedicareRate],
        zips: Sequence[str],
    ) -> None:
        self.periods_by_id[period.id] = period
        if part == "rates":
            self.rates[period.id] = list(rates)
        else:
            self.zips[period.id] = set(zips)

    async def medicare_rate(
        self, tenant_id: UUID, period_id: UUID, code: str, modifiers: str, state: str, rural: bool
    ) -> int | None:
        for rate in self.rates.get(period_id, []):
            if (rate.code, rate.modifiers, rate.state, rate.rural) == (
                code,
                modifiers,
                state,
                rural,
            ):
                return rate.cents
        return None

    async def rural(self, tenant_id: UUID, period_id: UUID, zip5: str) -> bool:
        return zip5 in self.zips.get(period_id, set())


@dataclass
class KnownCoverage:
    policies: list[PolicyFacts] = field(default_factory=list[PolicyFacts])
    results: list[EligibilityFacts] = field(default_factory=list[EligibilityFacts])

    async def policies_on(
        self, tenant_id: UUID, contact_id: UUID, day: date
    ) -> builtins.list[PolicyFacts]:
        found = [
            p
            for p in self.policies
            if p.contact_id == contact_id
            and p.active
            and (not p.starts or p.starts <= day.isoformat())
            and (not p.ends or p.ends >= day.isoformat())
        ]
        order = {"P": 0, "S": 1, "T": 2, "W": 3}
        return sorted(found, key=lambda p: order.get(p.level, 9))

    async def policy(self, tenant_id: UUID, policy_id: UUID) -> PolicyFacts | None:
        return next((p for p in self.policies if p.id == policy_id), None)

    async def eligibility(self, tenant_id: UUID, result_id: UUID) -> EligibilityFacts | None:
        return next((r for r in self.results if r.id == result_id), None)

    async def latest_eligibility(
        self, tenant_id: UUID, contact_id: UUID, policy_id: UUID | None
    ) -> EligibilityFacts | None:
        found = [
            r
            for r in self.results
            if r.contact_id == contact_id and (policy_id is None or r.policy_id == policy_id)
        ]
        return max(found, key=lambda r: r.checked_at) if found else None


@dataclass
class KnownContacts:
    regions: dict[UUID, str] = field(default_factory=dict[UUID, str])
    zips: dict[UUID, str] = field(default_factory=dict[UUID, str])

    async def region(self, tenant_id: UUID, contact_id: UUID) -> str:
        return self.regions.get(contact_id, "")

    async def postal_code(self, tenant_id: UUID, contact_id: UUID) -> str:
        return self.zips.get(contact_id, "")


@dataclass
class KnownShareRules:
    rules: dict[str, ShareRule] = field(default_factory=dict[str, ShareRule])

    async def rule(self, tenant_id: UUID, payer_id: str, day: date) -> ShareRule | None:
        return self.rules.get(payer_id)


@dataclass
class KnownBranches:
    branches: set[UUID] = field(default_factory=set[UUID])

    async def exists(self, tenant_id: UUID, branch_id: UUID) -> bool:
        return branch_id in self.branches


class PriceTypeList:
    async def current(self, tenant_id: UUID) -> tuple[ListDef, ...]:
        return (
            ListDef(
                owner="intake",
                key="price_type",
                label="Rental or purchase",
                group="Order",
                options=options_from("PUR=Purchase; RENT=Rental; MS=Maintenance service"),
            ),
        )


# ---- charges and claims ------------------------------------------------------------------


@dataclass
class MemoryClaimStore:
    charges_by_id: dict[UUID, Charge] = field(default_factory=dict[UUID, Charge])
    rentals_by_id: dict[UUID, Rental] = field(default_factory=dict[UUID, Rental])
    claims_by_id: dict[UUID, Claim] = field(default_factory=dict[UUID, Claim])
    lines_by_id: dict[UUID, ClaimLine] = field(default_factory=dict[UUID, ClaimLine])
    history: list[ClaimMove] = field(default_factory=list[ClaimMove])
    ledger: list[LedgerRow] = field(default_factory=list[LedgerRow])
    counter: int = 0
    kept_settings: dict[UUID, BillingSettings] = field(default_factory=dict[UUID, BillingSettings])

    async def add_charge(self, charge: Charge) -> bool:
        for other in self.charges_by_id.values():
            if (other.tenant_id, other.order_item_id, other.rental_month) == (
                charge.tenant_id,
                charge.order_item_id,
                charge.rental_month,
            ):
                return False
        self.charges_by_id[charge.id] = charge
        return True

    async def get_charge(self, tenant_id: UUID, charge_id: UUID) -> Charge | None:
        found = self.charges_by_id.get(charge_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def lock_charges(
        self, tenant_id: UUID, charge_ids: Sequence[UUID]
    ) -> builtins.list[Charge]:
        found = [c for c in self.charges_by_id.values() if c.id in charge_ids]
        return sorted(found, key=lambda c: (c.service_from, c.created_at))

    async def save_charge(self, charge: Charge) -> None:
        self.charges_by_id[charge.id] = charge

    async def charges(
        self,
        tenant_id: UUID,
        *,
        order_id: UUID | None,
        contact_id: UUID | None,
        status: ChargeStatus | None,
        limit: int,
        offset: int,
    ) -> tuple[builtins.list[Charge], int]:
        found = [
            c
            for c in self.charges_by_id.values()
            if c.tenant_id == tenant_id
            and (order_id is None or c.order_id == order_id)
            and (contact_id is None or c.contact_id == contact_id)
            and (status is None or c.status == status)
        ]
        found.sort(key=lambda c: (c.service_from, c.created_at))
        return found[offset : offset + limit], len(found)

    async def rental_of_item(self, tenant_id: UUID, order_item_id: UUID) -> Rental | None:
        return next(
            (r for r in self.rentals_by_id.values() if r.order_item_id == order_item_id), None
        )

    async def add_rental(self, rental: Rental) -> None:
        self.rentals_by_id[rental.id] = rental

    async def lock_rental(self, tenant_id: UUID, rental_id: UUID) -> Rental | None:
        found = self.rentals_by_id.get(rental_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def save_rental(self, rental: Rental) -> None:
        self.rentals_by_id[rental.id] = rental

    async def rentals(
        self,
        tenant_id: UUID,
        *,
        order_id: UUID | None,
        status: RentalStatus | None,
        limit: int,
        offset: int,
    ) -> tuple[builtins.list[Rental], int]:
        found = [
            r
            for r in self.rentals_by_id.values()
            if r.tenant_id == tenant_id
            and (order_id is None or r.order_id == order_id)
            and (status is None or r.status == status)
        ]
        return found[offset : offset + limit], len(found)

    async def next_number(self, tenant_id: UUID) -> str:
        self.counter += 1
        return f"CLM-{self.counter:06d}"

    async def add_claim(self, claim: Claim, lines: Sequence[ClaimLine]) -> None:
        self.claims_by_id[claim.id] = claim
        for line in lines:
            self.lines_by_id[line.id] = line

    async def get_claim(self, tenant_id: UUID, claim_id: UUID) -> Claim | None:
        found = self.claims_by_id.get(claim_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def lock_claim(self, tenant_id: UUID, claim_id: UUID) -> Claim | None:
        return await self.get_claim(tenant_id, claim_id)

    async def save_claim(self, claim: Claim) -> None:
        self.claims_by_id[claim.id] = claim

    async def lines(self, tenant_id: UUID, claim_id: UUID) -> builtins.list[ClaimLine]:
        return sorted(
            (x for x in self.lines_by_id.values() if x.claim_id == claim_id),
            key=lambda x: x.number,
        )

    async def save_line(self, line: ClaimLine) -> None:
        self.lines_by_id[line.id] = line

    async def claims(
        self,
        tenant_id: UUID,
        *,
        status: ClaimStatus | None,
        contact_id: UUID | None,
        order_id: UUID | None,
        payer_id: str | None,
        limit: int,
        offset: int,
    ) -> tuple[builtins.list[Claim], int]:
        found = [
            c
            for c in self.claims_by_id.values()
            if c.tenant_id == tenant_id
            and (status is None or c.status == status)
            and (contact_id is None or c.contact_id == contact_id)
            and (order_id is None or c.order_id == order_id)
            and (payer_id is None or c.payer_id == payer_id)
        ]
        found.sort(key=lambda c: c.number, reverse=True)
        return found[offset : offset + limit], len(found)

    async def live_claims_of_charges(
        self, tenant_id: UUID, charge_ids: Sequence[UUID]
    ) -> builtins.list[tuple[Claim, ClaimLine]]:
        found: list[tuple[Claim, ClaimLine]] = []
        for line in self.lines_by_id.values():
            claim = self.claims_by_id[line.claim_id]
            if line.charge_id in charge_ids and claim.live and claim.frequency != "void":
                found.append((claim, line))
        return found

    async def secondaries(self, tenant_id: UUID, primary_claim_id: UUID) -> builtins.list[Claim]:
        return [c for c in self.claims_by_id.values() if c.primary_claim_id == primary_claim_id]

    async def claim_by_number(self, tenant_id: UUID, number: str) -> Claim | None:
        return next((c for c in self.claims_by_id.values() if c.number == number), None)

    async def claim_line(self, tenant_id: UUID, line_id: UUID) -> tuple[ClaimLine, Claim] | None:
        line = self.lines_by_id.get(line_id)
        if line is None:
            return None
        return line, self.claims_by_id[line.claim_id]

    async def replaced_by(self, tenant_id: UUID, claim_id: UUID) -> builtins.list[Claim]:
        return [c for c in self.claims_by_id.values() if c.original_claim_id == claim_id]

    async def add_move(self, move: ClaimMove) -> None:
        self.history.append(move)

    async def moves(self, tenant_id: UUID, claim_id: UUID) -> builtins.list[ClaimMove]:
        return [m for m in self.history if m.claim_id == claim_id]

    async def add_rows(self, rows: Sequence[LedgerRow]) -> None:
        for row in rows:
            assert row.amount_cents != 0, "the database refuses a zero row"
            if row.party == "patient":
                assert row.claim_id is None
        self.ledger.extend(rows)

    async def rows(
        self,
        tenant_id: UUID,
        *,
        claim_id: UUID | None = None,
        charge_ids: Sequence[UUID] | None = None,
        contact_id: UUID | None = None,
    ) -> builtins.list[LedgerRow]:
        return [
            r
            for r in self.ledger
            if r.tenant_id == tenant_id
            and (claim_id is None or r.claim_id == claim_id)
            and (charge_ids is None or r.charge_id in charge_ids)
            and (
                contact_id is None
                or (
                    r.charge_id is not None
                    and self.charges_by_id[r.charge_id].contact_id == contact_id
                )
                or (r.charge_id is None and r.contact_id == contact_id)
            )
        ]

    async def settings(self, tenant_id: UUID) -> BillingSettings | None:
        return self.kept_settings.get(tenant_id)

    async def save_settings(self, settings: BillingSettings) -> None:
        self.kept_settings[settings.tenant_id] = settings


@dataclass
class KnownMedical:
    diagnoses_by_order: dict[UUID, dict[UUID, tuple[str, ...]]] = field(
        default_factory=dict[UUID, dict[UUID, tuple[str, ...]]]
    )
    missing: tuple[str, ...] | None = ()

    async def diagnoses(self, tenant_id: UUID, order_id: UUID) -> dict[UUID, tuple[str, ...]]:
        return self.diagnoses_by_order.get(order_id, {})

    async def paperwork_missing(
        self, tenant_id: UUID, order_id: UUID, day: date
    ) -> tuple[str, ...] | None:
        return self.missing


@dataclass
class KnownAuthorizations:
    auths: list[AuthFacts] = field(default_factory=list[AuthFacts])
    used: list[tuple[UUID, str, int]] = field(default_factory=list[tuple[UUID, str, int]])

    async def of_order(self, tenant_id: UUID, order_id: UUID) -> builtins.list[AuthFacts]:
        return list(self.auths)

    async def use_units(
        self, tenant_id: UUID, by: UUID, authorization_id: UUID, code: str, units: int
    ) -> None:
        self.used.append((authorization_id, code, units))


@dataclass
class KnownIdentities:
    found: BranchIdentity | None = None

    async def identity(self, tenant_id: UUID, branch_id: UUID | None) -> BranchIdentity | None:
        return self.found


@dataclass
class RaisedItems:
    items: list[tuple[str, str, UUID]] = field(default_factory=list[tuple[str, str, UUID]])

    async def raise_item(
        self,
        tenant_id: UUID,
        *,
        kind: str,
        record_type: str,
        record_id: UUID,
        summary: str,
        details: dict[str, str],
    ) -> None:
        self.items.append((kind, record_type, record_id))


@dataclass
class KnownScrubRules:
    bodies: dict[str, dict[str, Any]] = field(default_factory=dict[str, dict[str, Any]])

    async def checks(self, tenant_id: UUID, payer_id: str, day: date) -> dict[str, Any] | None:
        return self.bodies.get(payer_id)


# ---- remittances -------------------------------------------------------------------------


@dataclass
class MemoryRemittanceStore:
    counters: dict[str, int] = field(default_factory=dict[str, int])
    batches_kept: list[Batch] = field(default_factory=list[Batch])
    acks_kept: list[Acknowledgement] = field(default_factory=list[Acknowledgement])
    remittances_by_id: dict[UUID, RemittanceRecord] = field(
        default_factory=dict[UUID, RemittanceRecord]
    )
    lines_by_id: dict[UUID, RemittanceLineRecord] = field(
        default_factory=dict[UUID, RemittanceLineRecord]
    )
    deposits_by_id: dict[UUID, Deposit] = field(default_factory=dict[UUID, Deposit])
    cursors: dict[str, str] = field(default_factory=dict[str, str])
    adjustments_kept: list[ProviderAdjustment] = field(default_factory=list[ProviderAdjustment])

    async def next_number(self, tenant_id: UUID, series: str) -> str:
        self.counters[series] = self.counters.get(series, 0) + 1
        return f"{series}-{self.counters[series]:06d}"

    async def add_provider_adjustment(self, adjustment: ProviderAdjustment) -> None:
        self.adjustments_kept.append(adjustment)

    async def provider_adjustments(
        self, tenant_id: UUID, remittance_id: UUID
    ) -> builtins.list[ProviderAdjustment]:
        return [
            a
            for a in self.adjustments_kept
            if a.tenant_id == tenant_id and a.remittance_id == remittance_id
        ]

    async def get_batch(self, tenant_id: UUID, batch_id: UUID) -> Batch | None:
        return next(
            (b for b in self.batches_kept if b.id == batch_id and b.tenant_id == tenant_id), None
        )

    async def save_batch(self, batch: Batch) -> None:
        self.batches_kept[:] = [batch if b.id == batch.id else b for b in self.batches_kept]

    async def add_batch(self, batch: Batch) -> None:
        self.batches_kept.append(batch)

    async def batches(
        self, tenant_id: UUID, *, limit: int, offset: int
    ) -> tuple[builtins.list[Batch], int]:
        found = list(reversed(self.batches_kept))
        return found[offset : offset + limit], len(found)

    async def add_ack(self, ack: Acknowledgement) -> None:
        self.acks_kept.append(ack)

    async def acks(self, tenant_id: UUID, claim_id: UUID) -> builtins.list[Acknowledgement]:
        return [a for a in self.acks_kept if a.claim_id == claim_id]

    async def remittance_by_reference(
        self, tenant_id: UUID, source: RemittanceSource, reference: str
    ) -> RemittanceRecord | None:
        return next(
            (
                r
                for r in self.remittances_by_id.values()
                if (r.tenant_id, r.source, r.reference) == (tenant_id, source, reference)
            ),
            None,
        )

    async def add_remittance(
        self, record: RemittanceRecord, lines: Sequence[RemittanceLineRecord]
    ) -> None:
        assert (
            await self.remittance_by_reference(record.tenant_id, record.source, record.reference)
            is None
        ), "the database keeps one per reference"
        self.remittances_by_id[record.id] = record
        for line in lines:
            self.lines_by_id[line.id] = line

    async def get_remittance(self, tenant_id: UUID, remittance_id: UUID) -> RemittanceRecord | None:
        found = self.remittances_by_id.get(remittance_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def lock_remittance(
        self, tenant_id: UUID, remittance_id: UUID
    ) -> RemittanceRecord | None:
        return await self.get_remittance(tenant_id, remittance_id)

    async def save_remittance(self, record: RemittanceRecord) -> None:
        self.remittances_by_id[record.id] = record

    async def remittance_lines(
        self, tenant_id: UUID, remittance_id: UUID
    ) -> builtins.list[RemittanceLineRecord]:
        return sorted(
            (x for x in self.lines_by_id.values() if x.remittance_id == remittance_id),
            key=lambda x: x.number,
        )

    async def save_remittance_line(self, line: RemittanceLineRecord) -> None:
        self.lines_by_id[line.id] = line

    async def remittances(
        self, tenant_id: UUID, *, status: RemittanceStatus | None, limit: int, offset: int
    ) -> tuple[builtins.list[RemittanceRecord], int]:
        found = [
            r
            for r in self.remittances_by_id.values()
            if r.tenant_id == tenant_id and (status is None or r.status == status)
        ]
        return found[offset : offset + limit], len(found)

    async def add_deposit(self, deposit: Deposit) -> None:
        self.deposits_by_id[deposit.id] = deposit

    async def get_deposit(self, tenant_id: UUID, deposit_id: UUID) -> Deposit | None:
        found = self.deposits_by_id.get(deposit_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def lock_deposit(self, tenant_id: UUID, deposit_id: UUID) -> Deposit | None:
        return await self.get_deposit(tenant_id, deposit_id)

    async def save_deposit(self, deposit: Deposit) -> None:
        self.deposits_by_id[deposit.id] = deposit

    async def deposits(
        self, tenant_id: UUID, *, limit: int, offset: int
    ) -> tuple[builtins.list[Deposit], int]:
        found = list(self.deposits_by_id.values())
        return found[offset : offset + limit], len(found)

    async def remittances_of_deposit(
        self, tenant_id: UUID, deposit_id: UUID
    ) -> builtins.list[RemittanceRecord]:
        return [r for r in self.remittances_by_id.values() if r.deposit_id == deposit_id]

    async def cursor(self, tenant_id: UUID, kind: str) -> str:
        return self.cursors.get(kind, "")

    async def save_cursor(self, tenant_id: UUID, kind: str, value: str) -> None:
        self.cursors[kind] = value


@dataclass
class KnownSendingFacts:
    member: str = "ZZT0001234"
    branch_tax_id: str = "123456789"

    async def member_id(self, tenant_id: UUID, policy_id: UUID | None) -> str:
        return self.member if policy_id is not None else ""

    async def tax_id(self, tenant_id: UUID, branch_id: UUID | None) -> str:
        return self.branch_tax_id

    async def claims_payer_id(self, tenant_id: UUID, payer_id: str) -> str:
        return payer_id


# ---- patient payments --------------------------------------------------------------------


@dataclass
class MemoryPaymentStore:
    counters: dict[str, int] = field(default_factory=dict[str, int])
    requests_by_id: dict[UUID, PaymentRequest] = field(default_factory=dict[UUID, PaymentRequest])
    payments_by_id: dict[UUID, Payment] = field(default_factory=dict[UUID, Payment])
    refunds_kept: list[Refund] = field(default_factory=list[Refund])
    invoices_by_id: dict[UUID, Invoice] = field(default_factory=dict[UUID, Invoice])
    plans_by_id: dict[UUID, PaymentPlan] = field(default_factory=dict[UUID, PaymentPlan])

    async def next_number(self, tenant_id: UUID, series: str) -> str:
        self.counters[series] = self.counters.get(series, 0) + 1
        return f"{series}-{self.counters[series]:06d}"

    async def save_request(self, request: PaymentRequest) -> None:
        self.requests_by_id[request.id] = request

    async def lock_request(self, tenant_id: UUID, request_id: UUID) -> PaymentRequest | None:
        found = self.requests_by_id.get(request_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def request_of_record(
        self, tenant_id: UUID, record_type: str, record_id: UUID
    ) -> PaymentRequest | None:
        found = [
            r
            for r in self.requests_by_id.values()
            if (r.tenant_id, r.record_type, r.record_id) == (tenant_id, record_type, record_id)
        ]
        return max(found, key=lambda r: r.created_at) if found else None

    async def request_by_session(self, tenant_id: UUID, session_id: str) -> PaymentRequest | None:
        return next((r for r in self.requests_by_id.values() if r.session_id == session_id), None)

    async def requests(
        self, tenant_id: UUID, *, contact_id: UUID | None, limit: int, offset: int
    ) -> tuple[builtins.list[PaymentRequest], int]:
        found = [
            r
            for r in self.requests_by_id.values()
            if contact_id is None or r.contact_id == contact_id
        ]
        return found[offset : offset + limit], len(found)

    async def add_payment(self, payment: Payment) -> None:
        assert (
            await self.payment_by_reference(
                payment.tenant_id, payment.provider, payment.provider_ref
            )
            is None
        ), "the database keeps one per reference"
        self.payments_by_id[payment.id] = payment

    async def payment_by_reference(
        self, tenant_id: UUID, provider: str, reference: str
    ) -> Payment | None:
        return next(
            (
                p
                for p in self.payments_by_id.values()
                if (p.tenant_id, p.provider, p.provider_ref) == (tenant_id, provider, reference)
            ),
            None,
        )

    async def get_payment(self, tenant_id: UUID, payment_id: UUID) -> Payment | None:
        found = self.payments_by_id.get(payment_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def lock_payment(self, tenant_id: UUID, payment_id: UUID) -> Payment | None:
        return await self.get_payment(tenant_id, payment_id)

    async def save_payment(self, payment: Payment) -> None:
        assert 0 <= payment.refunded_cents <= payment.amount_cents, "the database holds it"
        self.payments_by_id[payment.id] = payment

    async def payments(
        self, tenant_id: UUID, *, contact_id: UUID | None, limit: int, offset: int
    ) -> tuple[builtins.list[Payment], int]:
        found = [
            p
            for p in self.payments_by_id.values()
            if contact_id is None or p.contact_id == contact_id
        ]
        return found[offset : offset + limit], len(found)

    async def add_refund(self, refund: Refund) -> None:
        self.refunds_kept.append(refund)

    async def refunds(self, tenant_id: UUID, payment_id: UUID) -> builtins.list[Refund]:
        return [r for r in self.refunds_kept if r.payment_id == payment_id]

    async def add_invoice(self, invoice: Invoice) -> None:
        self.invoices_by_id[invoice.id] = invoice

    async def get_invoice(self, tenant_id: UUID, invoice_id: UUID) -> Invoice | None:
        found = self.invoices_by_id.get(invoice_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def save_invoice(self, invoice: Invoice) -> None:
        self.invoices_by_id[invoice.id] = invoice

    async def invoices(
        self, tenant_id: UUID, *, contact_id: UUID | None, limit: int, offset: int
    ) -> tuple[builtins.list[Invoice], int]:
        found = [
            i
            for i in self.invoices_by_id.values()
            if contact_id is None or i.contact_id == contact_id
        ]
        return found[offset : offset + limit], len(found)

    async def open_invoices(self, tenant_id: UUID, contact_id: UUID) -> builtins.list[Invoice]:
        return [
            i
            for i in self.invoices_by_id.values()
            if i.contact_id == contact_id and i.status == "open"
        ]

    async def add_plan(self, plan: PaymentPlan) -> None:
        self.plans_by_id[plan.id] = plan

    async def get_plan(self, tenant_id: UUID, plan_id: UUID) -> PaymentPlan | None:
        found = self.plans_by_id.get(plan_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def save_plan(self, plan: PaymentPlan) -> None:
        kept = self.plans_by_id[plan.id]
        self.plans_by_id[plan.id] = replace(
            kept, status=plan.status, cancel_reason=plan.cancel_reason
        )

    async def plans(
        self, tenant_id: UUID, *, contact_id: UUID | None, limit: int, offset: int
    ) -> tuple[builtins.list[PaymentPlan], int]:
        found = [
            p for p in self.plans_by_id.values() if contact_id is None or p.contact_id == contact_id
        ]
        return found[offset : offset + limit], len(found)

    async def active_plans(self, tenant_id: UUID) -> builtins.list[PaymentPlan]:
        return [p for p in self.plans_by_id.values() if p.status == "active"]

    async def mark_instalment(
        self,
        tenant_id: UUID,
        instalment_id: UUID,
        status: InstalmentStatus,
        *,
        raised_at: datetime | None = None,
    ) -> None:
        for plan in list(self.plans_by_id.values()):
            items = tuple(
                replace(i, status=status, raised_at=raised_at or i.raised_at)
                if i.id == instalment_id
                else i
                for i in plan.instalments
            )
            self.plans_by_id[plan.id] = replace(plan, instalments=items)


@dataclass
class KeptFiles:
    kept: list[tuple[str, bytes]] = field(default_factory=list[tuple[str, bytes]])

    async def keep(
        self, tenant_id: UUID, by: UUID, contact_id: UUID, title: str, text: bytes
    ) -> UUID:
        self.kept.append((title, text))
        return uuid4()


@dataclass
class SentStatements:
    sent: list[tuple[UUID, str]] = field(default_factory=list[tuple[UUID, str]])

    async def send(
        self,
        tenant_id: UUID,
        by: UUID,
        contact_id: UUID,
        invoice_id: UUID,
        text: str,
        *,
        key: str,
    ) -> UUID | None:
        self.sent.append((invoice_id, key))
        return uuid4()


@dataclass
class MemoryGovernanceStore:
    """The approval switch, contract precedence and column maps (t_0107)."""

    kept: dict[UUID, PricingSettings] = field(default_factory=dict[UUID, PricingSettings])
    maps_by_id: dict[UUID, ImportMap] = field(default_factory=dict[UUID, ImportMap])

    async def settings(self, tenant_id: UUID) -> PricingSettings | None:
        return self.kept.get(tenant_id)

    async def save_settings(self, settings: PricingSettings) -> None:
        self.kept[settings.tenant_id] = settings

    async def maps(self, tenant_id: UUID) -> builtins.list[ImportMap]:
        return [m for m in self.maps_by_id.values() if m.tenant_id == tenant_id]

    async def map(self, tenant_id: UUID, map_id: UUID) -> ImportMap | None:
        found = self.maps_by_id.get(map_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def save_map(self, found: ImportMap) -> None:
        for other in self.maps_by_id.values():
            same = other.tenant_id == found.tenant_id and other.name == found.name
            if same and other.id != found.id:
                raise ConflictError("another column map has this name")
        self.maps_by_id[found.id] = found
