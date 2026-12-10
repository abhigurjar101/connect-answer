"""Governing fee schedules and contracts (t_0107): the approval switch is off by default and
needs its preview; a version that waits never prices until a second person approves it;
loaded records never wait; reverting saves an earlier version again; a saved column map
imports a file with other column names while the fixed names keep working; contract
precedence warns by default and names a governing contract when set. All names and numbers
are invented."""

from __future__ import annotations

from datetime import date, timedelta
from uuid import UUID, uuid4

import pytest

from connect.modules.billing.application.fee_governance import FeeGovernanceService
from connect.modules.billing.application.pricing import PricingService
from connect.modules.billing.domain.contracts import Contract
from connect.modules.billing.domain.fee_governance import clean_columns
from connect.modules.billing.domain.pricing import FeeLine, PriceAsk
from connect.modules.billing.tests.fakes import (
    NOW,
    TENANT,
    USER,
    MemoryGovernanceStore,
    MemoryPricingStore,
)
from connect.modules.billing.tests.routing_fakes import MemoryContractStore
from connect.platform.audit import AuditRecord
from connect.platform.common.errors import ConflictError, ValidationError

OTHER = UUID("44444444-4444-4444-8444-444444444444")
TODAY = NOW.date()


class Audit:
    def __init__(self) -> None:
        self.entries: list[AuditRecord] = []

    async def record(self, entry: AuditRecord) -> None:
        self.entries.append(entry)


def line(code: str, cents: int) -> FeeLine:
    return FeeLine(id=uuid4(), code=code, charge_cents=cents)


class Rig:
    def __init__(self) -> None:
        self.store = MemoryPricingStore()
        self.kept = MemoryGovernanceStore()
        self.contracts = MemoryContractStore()
        self.audit = Audit()
        self.pricing = PricingService(self.store, governance=self.kept, now=lambda: NOW)
        self.governance = FeeGovernanceService(
            self.kept, self.store, contracts=self.contracts, audit=self.audit, now=lambda: NOW
        )

    async def charge(self, schedule_id: UUID) -> int | None:
        del schedule_id
        quotes = await self.pricing.price(
            TENANT, [PriceAsk(code="E0601", day=TODAY)], payer_id="P1"
        )
        return quotes[0].charge_cents

    async def schedule(self) -> UUID:
        made = await self.pricing.add_schedule(TENANT, USER, name="Payer one", payer_id="P1")
        await self.pricing.add_version(TENANT, USER, made.id, [line("E0601", 10000)])
        return made.id

    async def switch_on(self) -> None:
        preview = await self.governance.approval_preview(TENANT, on=True)
        await self.governance.set_approval(TENANT, USER, on=True, previewed=preview.recent_versions)


async def test_approval_is_off_by_default_and_a_new_version_prices_at_once() -> None:
    rig = Rig()
    schedule = await rig.schedule()
    assert (await rig.governance.settings(TENANT)).versions_need_approval is False
    await rig.pricing.add_version(TENANT, USER, schedule, [line("E0601", 12000)])
    assert await rig.charge(schedule) == 12000
    assert await rig.governance.waiting(TENANT) == []


async def test_switching_approval_on_needs_the_preview_and_is_audited() -> None:
    rig = Rig()
    await rig.schedule()
    with pytest.raises(ValidationError):
        await rig.governance.set_approval(TENANT, USER, on=True, previewed=None)
    preview = await rig.governance.approval_preview(TENANT, on=True)
    assert preview.recent_versions == 1
    assert preview.schedules == 1
    assert any("wait" in note for note in preview.notes)
    with pytest.raises(ConflictError):
        await rig.governance.set_approval(TENANT, USER, on=True, previewed=5)
    saved = await rig.governance.set_approval(TENANT, USER, on=True, previewed=1)
    assert saved.versions_need_approval
    entry = rig.audit.entries[-1]
    assert entry.action == "billing.pricing.approval_switched"
    assert entry.detail["on"] is True and entry.detail["previewed"] == 1


async def test_a_waiting_version_prices_only_after_a_second_person_approves() -> None:
    rig = Rig()
    schedule = await rig.schedule()
    await rig.switch_on()
    version, _ = await rig.pricing.add_version(TENANT, USER, schedule, [line("E0601", 15000)])
    assert version.needs_approval and version.state == "waiting"
    assert await rig.charge(schedule) == 10000
    waiting = await rig.governance.waiting(TENANT)
    assert [w.version.number for w in waiting] == [2]
    with pytest.raises(ValidationError):
        await rig.governance.decide(TENANT, USER, schedule, 2, approve=True)
    approved = await rig.governance.decide(TENANT, OTHER, schedule, 2, approve=True)
    assert approved.state == "in_use"
    assert await rig.charge(schedule) == 15000
    with pytest.raises(ConflictError):
        await rig.governance.decide(TENANT, OTHER, schedule, 2, approve=False, note="late")
    assert rig.audit.entries[-1].action == "billing.pricing.version_decided"


async def test_a_rejected_version_never_prices_and_is_not_the_base_for_the_next() -> None:
    rig = Rig()
    schedule = await rig.schedule()
    await rig.switch_on()
    await rig.pricing.add_version(TENANT, USER, schedule, [line("E0601", 99900)])
    with pytest.raises(ValidationError):
        await rig.governance.decide(TENANT, OTHER, schedule, 2, approve=False)
    rejected = await rig.governance.decide(
        TENANT, OTHER, schedule, 2, approve=False, note="typo in the charge"
    )
    assert rejected.state == "rejected"
    assert await rig.charge(schedule) == 10000
    newest = await rig.pricing.newest_lines(TENANT, schedule)
    assert [x.charge_cents for x in newest] == [10000]
    with pytest.raises(ValidationError):
        await rig.pricing.revert_to(TENANT, USER, schedule, 2)


async def test_versions_loaded_by_staff_never_wait() -> None:
    rig = Rig()
    schedule = await rig.schedule()
    await rig.switch_on()
    version, _ = await rig.pricing.add_version(
        TENANT, None, schedule, [line("E0601", 13000)], by_module="loader"
    )
    assert not version.needs_approval
    assert await rig.charge(schedule) == 13000


async def test_reverting_saves_an_earlier_version_again_and_keeps_every_version() -> None:
    rig = Rig()
    schedule = await rig.schedule()
    await rig.pricing.add_version(TENANT, USER, schedule, [line("E0601", 20000)])
    version, lines = await rig.pricing.revert_to(TENANT, USER, schedule, 1)
    assert version.number == 3
    assert version.note == "Reverted to version 1"
    assert [x.charge_cents for x in lines] == [10000]
    assert await rig.charge(schedule) == 10000
    assert [v.number for v in await rig.pricing.versions(TENANT, schedule)] == [3, 2, 1]


async def test_reverting_with_approval_on_waits_like_any_version() -> None:
    rig = Rig()
    schedule = await rig.schedule()
    await rig.pricing.add_version(TENANT, USER, schedule, [line("E0601", 20000)])
    await rig.switch_on()
    version, _ = await rig.pricing.revert_to(TENANT, USER, schedule, 1)
    assert version.state == "waiting"
    assert await rig.charge(schedule) == 20000


PAYER_FILE = "HCPCS,Fee,Mod 1,Comment\nE0601,123.45,NU,ignored\nE0470,50.00,,\n"


async def test_a_column_map_imports_a_file_with_its_own_column_names() -> None:
    rig = Rig()
    schedule = await rig.schedule()
    with pytest.raises(ValidationError):
        await rig.pricing.import_preview(TENANT, schedule, PAYER_FILE, merge=False)
    saved = await rig.governance.save_map(
        TENANT,
        USER,
        map_id=None,
        name="Payer one's file",
        columns={"HCPCS": "code", "Fee": "charge", "Mod 1": "modifiers", "Comment": ""},
    )
    preview = await rig.pricing.import_preview(
        TENANT, schedule, PAYER_FILE, merge=False, map_id=saved.id
    )
    assert not preview.errors
    assert [(x.code, x.charge_cents, x.modifiers) for x in preview.lines] == [
        ("E0601", 12345, ("NU",)),
        ("E0470", 5000, ()),
    ]
    version, _ = await rig.pricing.import_lines(
        TENANT, USER, schedule, PAYER_FILE, merge=False, map_id=saved.id
    )
    assert version.number == 2


async def test_the_fixed_column_names_still_import_without_a_map() -> None:
    rig = Rig()
    schedule = await rig.schedule()
    preview = await rig.pricing.import_preview(
        TENANT, schedule, "code,charge\nE0601,110.00\n", merge=False
    )
    assert not preview.errors and preview.lines[0].charge_cents == 11000


def test_a_column_map_refuses_unknown_targets_and_two_columns_for_one() -> None:
    with pytest.raises(ValidationError):
        clean_columns({"HCPCS": "the code"})
    with pytest.raises(ValidationError):
        clean_columns({"HCPCS": "code", "Code 2": "code"})
    assert clean_columns({" Fee  Amount ": "Charge"}) == {"fee amount": "charge"}


async def test_column_map_names_are_unique() -> None:
    rig = Rig()
    await rig.governance.save_map(TENANT, USER, map_id=None, name="A", columns={"x": "code"})
    with pytest.raises(ConflictError):
        await rig.governance.save_map(TENANT, USER, map_id=None, name="A", columns={})


# ---- contract precedence ------------------------------------------------------------------


def contract(name: str, start: date, **kw: object) -> Contract:
    new = uuid4()
    values: dict[str, object] = {
        "id": new,
        "tenant_id": TENANT,
        "family_id": new,
        "version": 1,
        "payer_id": "P1",
        "name": name,
        "effective_from": start,
        "created_at": NOW,
        "updated_at": NOW,
    }
    values.update(kw)
    return Contract(**values)  # type: ignore[arg-type]


async def overlapping_rig() -> Rig:
    rig = Rig()
    await rig.contracts.add(contract("Old", TODAY - timedelta(days=400), priority=1))
    await rig.contracts.add(contract("New", TODAY - timedelta(days=30), priority=2))
    return rig


async def test_overlapping_contracts_only_warn_by_default() -> None:
    rig = await overlapping_rig()
    found = await rig.governance.governing(TENANT, payer_id="P1", day=TODAY)
    assert found.precedence == "warn"
    assert found.conflict and found.governing is None
    assert len(found.in_force) == 2


async def test_latest_effective_precedence_picks_the_contract_that_started_last() -> None:
    rig = await overlapping_rig()
    saved = await rig.governance.set_precedence(TENANT, USER, "latest_effective")
    assert saved.contract_precedence == "latest_effective"
    assert rig.audit.entries[-1].action == "billing.contracts.precedence_set"
    found = await rig.governance.governing(TENANT, payer_id="P1", day=TODAY)
    assert not found.conflict
    assert found.governing is not None and found.governing.name == "New"


async def test_priority_precedence_picks_the_lowest_number_and_a_tie_is_a_conflict() -> None:
    rig = await overlapping_rig()
    await rig.governance.set_precedence(TENANT, USER, "priority")
    found = await rig.governance.governing(TENANT, payer_id="P1", day=TODAY)
    assert found.governing is not None and found.governing.name == "Old"
    await rig.contracts.add(contract("Third", TODAY - timedelta(days=10), priority=1))
    tie = await rig.governance.governing(TENANT, payer_id="P1", day=TODAY)
    assert tie.conflict and tie.governing is None
    with pytest.raises(ValidationError):
        await rig.governance.set_precedence(TENANT, USER, "loudest")


async def test_a_restricted_governing_contract_hides_its_terms() -> None:
    rig = Rig()
    await rig.contracts.add(
        contract("Secret", TODAY - timedelta(days=5), restricted=True, terms="120% of Medicare")
    )
    found = await rig.governance.governing(TENANT, payer_id="P1", day=TODAY)
    assert found.governing is not None and found.governing.terms == ""
    seen = await rig.governance.governing(TENANT, payer_id="P1", day=TODAY, sees_rates=True)
    assert seen.governing is not None and seen.governing.terms == "120% of Medicare"
