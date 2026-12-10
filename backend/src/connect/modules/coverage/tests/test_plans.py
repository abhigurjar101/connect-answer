"""A payer's plans and groups, and the deductible figures published as eligibility facts
(t_0095). Invented payers, codes and amounts only."""

from __future__ import annotations

import builtins
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest

from connect.modules.coverage.application.plans import PlanService
from connect.modules.coverage.domain.facts import money_figures
from connect.modules.coverage.domain.payers import Payer
from connect.modules.coverage.domain.plans import PayerPlan, match_plan
from connect.modules.coverage.domain.verdict import Money, Verdict
from connect.modules.coverage.tests.fakes import MemoryPayerStore
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError

TENANT = uuid4()
USER = uuid4()
NOW = datetime(2026, 12, 6, 12, tzinfo=UTC)


class MemoryPlanStore:
    def __init__(self) -> None:
        self.kept: dict[UUID, PayerPlan] = {}

    async def of_payer(self, tenant_id: UUID, payer_id: str) -> builtins.list[PayerPlan]:
        return [p for p in self.kept.values() if p.payer_id == payer_id]

    async def get(self, tenant_id: UUID, plan_id: UUID) -> PayerPlan | None:
        return self.kept.get(plan_id)

    async def add(self, plan: PayerPlan) -> None:
        self.kept[plan.id] = plan

    async def save(self, plan: PayerPlan) -> None:
        self.kept[plan.id] = plan


def plan(kind: str = "plan", code: str = "gold 1", **kw: object) -> PayerPlan:
    values: dict[str, object] = {
        "id": uuid4(),
        "tenant_id": TENANT,
        "payer_id": "SHP01",
        "kind": kind,
        "code": code,
        "created_at": NOW,
        "updated_at": NOW,
    }
    values.update(kw)
    return PayerPlan(**values)  # type: ignore[arg-type]


def service() -> PlanService:
    payers = MemoryPayerStore()
    payers.lists[TENANT] = [Payer("SHP01", "Sample Health Plan"), Payer("SHP02", "Other Plan")]
    return PlanService(MemoryPlanStore(), payers, now=lambda: NOW)


async def test_plans_and_groups_sit_beside_the_payer() -> None:
    plans = service()
    gold = await plans.add(TENANT, USER, plan(name="Gold"))
    assert gold.code == "GOLD 1"
    group = await plans.add(
        TENANT, USER, plan("group", "G-100", employer="Acme Widgets", plan_id=gold.id)
    )
    listed = await plans.plans(TENANT, "SHP01")
    assert [p.kind for p in listed] == ["group", "plan"]
    assert match_plan(listed, "plan", "gold1") == gold
    assert match_plan(listed, "group", "g-100") == group
    assert match_plan(listed, "plan", "silver") is None

    with pytest.raises(ConflictError):
        await plans.add(TENANT, USER, plan(code="GOLD 1"))
    with pytest.raises(NotFoundError):
        await plans.add(TENANT, USER, plan(payer_id="NOPE"))
    with pytest.raises(ValidationError, match="employer"):
        await plans.add(TENANT, USER, plan(code="P2", employer="Acme"))
    # A group's plan must be one of the same payer's plans.
    with pytest.raises(ValidationError, match="this payer's plans"):
        await plans.add(TENANT, USER, plan("group", "G-200", payer_id="SHP02", plan_id=gold.id))

    off = await plans.change(TENANT, USER, gold.id, plan(code="GOLD 1", active=False))
    assert not off.active and off.payer_id == "SHP01"
    assert match_plan(await plans.plans(TENANT, "SHP01"), "plan", "GOLD 1") is None


def test_family_and_total_figures_are_facts_and_unknown_stays_null() -> None:
    assert all(v is None for v in money_figures(None, "in").values())
    verdict = Verdict(
        money=(
            Money("deductible", "individual", "in", total_cents=150000, remaining_cents=50000),
            Money("deductible", "family", "in", total_cents=300000, remaining_cents=0),
            Money("out_of_pocket", "family", "out", total_cents=900000),
        )
    )
    found = money_figures(verdict, "in")
    assert found["eligibility.deductible_total_minor"] == 150000
    assert found["eligibility.family_deductible_total_minor"] == 300000
    # Zero given by the payer is kept as zero; a figure not given is null.
    assert found["eligibility.family_deductible_remaining_minor"] == 0
    assert found["eligibility.out_of_pocket_total_minor"] is None
    assert found["eligibility.family_out_of_pocket_total_minor"] is None
    assert money_figures(verdict, "out")["eligibility.family_out_of_pocket_total_minor"] == 900000
