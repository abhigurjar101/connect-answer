"""The revenue review (wave 2): underpayments against the contracted fee schedule, revenue
leakage leads and denial suggestions. All numbers and codes are invented."""

from __future__ import annotations

import builtins
from collections.abc import Sequence
from datetime import UTC, date, datetime
from uuid import UUID

import pytest

from connect.modules.billing.application.revenue import RevenueReview
from connect.modules.billing.domain.contracts import Contract
from connect.modules.billing.domain.pricing import FeeLine, FeeVersion
from connect.modules.billing.domain.revenue import (
    SUGGESTIONS_REVIEWED,
    DeliveredItem,
    OpenCharge,
    PaidLine,
    RentalState,
    ResupplyDue,
    leaks,
    months_between,
    suggest,
    underpayments,
)

CLAIM = UUID("77777777-7777-4777-8777-777777777771")
ORDER = UUID("88888888-8888-4888-8888-888888888881")
ITEM = UUID("88888888-8888-4888-8888-888888888882")
CHARGED = UUID("88888888-8888-4888-8888-888888888883")
TODAY = date(2026, 12, 6)
TENANT = UUID("11111111-1111-4111-8111-111111111111")
SCHEDULE = UUID("99999999-9999-4999-8999-999999999991")
VERSION = UUID("99999999-9999-4999-8999-999999999992")
CONTRACT = UUID("99999999-9999-4999-8999-999999999993")
NOW = datetime(2026, 12, 6, 9, tzinfo=UTC)


def _line(**kw: object) -> PaidLine:
    base: dict[str, object] = {
        "claim_id": CLAIM,
        "claim_number": "C-1",
        "payer_id": "P1",
        "code": "E0601",
        "units": 1,
        "service_from": date(2026, 11, 1),
        "paid_cents": 6000,
        "patient_cents": 1500,
        "contracted_allowed_cents": 9000,
    }
    return PaidLine(**(base | kw))  # type: ignore[arg-type]


def test_an_allowed_amount_below_the_contract_is_an_underpayment() -> None:
    [found] = underpayments([_line()])
    assert (found.expected_cents, found.allowed_cents, found.short_cents) == (9000, 7500, 1500)


def test_within_tolerance_denied_or_uncontracted_lines_are_not_judged() -> None:
    assert underpayments([_line(paid_cents=7450)]) == []
    assert underpayments([_line(denied=True)]) == []
    assert underpayments([_line(contracted_allowed_cents=None)]) == []


def test_units_multiply_the_contracted_amount() -> None:
    [found] = underpayments([_line(units=2, paid_cents=12000, patient_cents=3000)])
    assert found.expected_cents == 18000 and found.short_cents == 3000


def test_rental_months_count_the_starting_month() -> None:
    assert months_between(date(2026, 3, 3), date(2026, 3, 3)) == 1
    assert months_between(date(2026, 3, 3), date(2026, 4, 3)) == 2
    assert months_between(date(2026, 3, 3), date(2026, 4, 2)) == 1
    assert months_between(date(2026, 3, 3), date(2026, 2, 1)) == 0


def test_every_kind_of_leak_is_found_oldest_first() -> None:
    found = leaks(
        delivered=[
            DeliveredItem(ORDER, ITEM, "E0601", date(2026, 11, 20)),
            DeliveredItem(ORDER, CHARGED, "A7030", date(2026, 11, 20)),
        ],
        charged_items=frozenset({CHARGED}),
        open_charges=[
            OpenCharge(CLAIM, ORDER, "A7034", date(2026, 10, 1)),
            OpenCharge(ITEM, ORDER, "A7035", date(2026, 12, 1)),
        ],
        rentals=[
            RentalState(CLAIM, ORDER, "E0601", date(2026, 9, 6), 13, 2),
            RentalState(ITEM, ORDER, "E0562", date(2026, 9, 6), 13, 1, active=False),
        ],
        resupply=[
            ResupplyDue(CLAIM, date(2026, 11, 1), has_order=False),
            ResupplyDue(ITEM, date(2026, 12, 1), has_order=False),
            ResupplyDue(CHARGED, date(2026, 10, 1), has_order=True),
        ],
        today=TODAY,
    )
    assert [leak.kind for leak in found] == [
        "rental_month_missing",
        "charge_not_billed",
        "resupply_due",
        "item_not_charged",
    ]
    rental = found[0]
    assert "2 of 4 rental months charged" in rental.words


def test_denial_suggestions_are_a_reviewed_starter_list_and_never_for_patient_share() -> None:
    assert SUGGESTIONS_REVIEWED is False
    found = {s.code: s for s in suggest(["CO-16", "PR-1", "N290", "CO-99999", "co-16"])}
    assert set(found) == {"CO-16", "N290", "CO-99999"}
    assert found["N290"].known
    assert not found["CO-99999"].known


# ---- the review service ------------------------------------------------------------------


class FakeFacts:
    def __init__(self, lines: list[PaidLine]) -> None:
        self.lines = lines
        self.read: list[str] = []

    async def paid_lines(self, tenant_id: UUID, since: date) -> builtins.list[PaidLine]:
        self.read.append("paid")
        return list(self.lines)

    async def charged_items(
        self, tenant_id: UUID, order_item_ids: Sequence[UUID]
    ) -> frozenset[UUID]:
        self.read.append("charged")
        return frozenset()

    async def open_charges(self, tenant_id: UUID) -> builtins.list[OpenCharge]:
        return []

    async def rentals(self, tenant_id: UUID) -> builtins.list[RentalState]:
        return []

    async def claim_codes(self, tenant_id: UUID, claim_id: UUID) -> tuple[str, ...] | None:
        return ("CO-16",) if claim_id == CLAIM else None


class Levels:
    def __init__(self, **kept: str) -> None:
        self.kept = kept

    async def levels(self, tenant_id: UUID) -> dict[str, str]:
        return dict(self.kept)


def _review(facts: FakeFacts, levels: Levels) -> RevenueReview:
    from connect.modules.billing.tests.fakes import MemoryPricingStore
    from connect.modules.billing.tests.routing_fakes import MemoryContractStore

    contracts = MemoryContractStore()
    contracts.kept[CONTRACT] = Contract(
        id=CONTRACT,
        tenant_id=TENANT,
        family_id=CONTRACT,
        version=1,
        payer_id="P1",
        name="Sample contract",
        effective_from=date(2026, 1, 1),
        created_at=NOW,
        updated_at=NOW,
        fee_schedule_id=SCHEDULE,
        restricted=True,
    )
    pricing = MemoryPricingStore()
    pricing.versions_by_id[VERSION] = FeeVersion(VERSION, TENANT, SCHEDULE, 1, NOW)
    pricing.lines_by_version[VERSION] = [
        FeeLine(id=VERSION, code="E0601", charge_cents=20000, allowed_cents=9000)
    ]
    return RevenueReview(facts, contracts, pricing, levels=levels, now=lambda: NOW)


async def test_a_review_switched_off_reads_nothing() -> None:
    facts = FakeFacts([_line(contracted_allowed_cents=None)])
    report = await _review(facts, Levels()).review(TENANT)
    assert report.underpayments == () and report.leaks == () and facts.read == []
    advice = await _review(facts, Levels()).denial_advice(TENANT, CLAIM)
    assert not advice.switched_on and advice.suggestions == ()


async def test_the_contract_in_force_gives_the_expected_amount() -> None:
    facts = FakeFacts([_line(contracted_allowed_cents=None)])
    report = await _review(facts, Levels(underpayments="warning")).review(TENANT)
    [found] = report.underpayments
    assert found.contract_id == CONTRACT and found.restricted and found.short_cents == 1500
    assert (report.contracted_lines, report.uncontracted_lines) == (1, 0)
    other = FakeFacts([_line(payer_id="P2", contracted_allowed_cents=None)])
    report = await _review(other, Levels(underpayments="warning")).review(TENANT)
    assert report.underpayments == () and report.uncontracted_lines == 1


async def test_denial_advice_when_switched_on() -> None:
    from connect.platform.common.errors import NotFoundError

    review = _review(FakeFacts([]), Levels(denial_recommendations="warning"))
    advice = await review.denial_advice(TENANT, CLAIM)
    assert advice.switched_on and [s.code for s in advice.suggestions] == ["CO-16"]
    with pytest.raises(NotFoundError):
        await review.denial_advice(TENANT, ORDER)
