"""Payer and plan master data (t_0107): end dates and history, administrators and networks,
source ids, typed fees and the payer directory. Invented payers, codes and amounts only."""

from __future__ import annotations

import builtins
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import UUID, uuid4

import pytest

from connect.modules.coverage.application.master import (
    HistoryRecorder,
    PartyService,
    PayerDirectory,
    SourceIdService,
)
from connect.modules.coverage.application.payers import PayerService
from connect.modules.coverage.application.plans import PlanService
from connect.modules.coverage.domain.master import (
    EntityKind,
    HistoryLine,
    MappedKind,
    PlanParty,
    SourceId,
    field_changes,
    read_typed,
    typed_details,
)
from connect.modules.coverage.domain.payers import Payer
from connect.modules.coverage.tests.fakes import MemoryPayerStore
from connect.modules.coverage.tests.test_plans import MemoryPlanStore, plan
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError

TENANT = uuid4()
OTHER = uuid4()
USER = uuid4()
NOW = datetime(2026, 12, 7, 12, tzinfo=UTC)


class MemoryHistory:
    def __init__(self) -> None:
        self.lines: list[HistoryLine] = []

    async def add(self, line: HistoryLine) -> None:
        self.lines.append(line)

    async def of(
        self, tenant_id: UUID, entity_kind: EntityKind, entity_key: str, *, limit: int
    ) -> builtins.list[HistoryLine]:
        found = [
            x
            for x in self.lines
            if x.tenant_id == tenant_id
            and x.entity_kind == entity_kind
            and x.entity_key == entity_key
        ]
        return list(reversed(found))[:limit]


class MemoryParties:
    def __init__(self) -> None:
        self.kept: dict[UUID, PlanParty] = {}

    async def all(self, tenant_id: UUID) -> builtins.list[PlanParty]:
        return [p for p in self.kept.values() if p.tenant_id == tenant_id]

    async def get(self, tenant_id: UUID, party_id: UUID) -> PlanParty | None:
        found = self.kept.get(party_id)
        return found if found and found.tenant_id == tenant_id else None

    async def add(self, party: PlanParty) -> None:
        self.kept[party.id] = party

    async def save(self, party: PlanParty) -> None:
        self.kept[party.id] = party


class MemorySourceIds:
    def __init__(self) -> None:
        self.kept: dict[UUID, SourceId] = {}

    def _of(self, tenant_id: UUID) -> list[SourceId]:
        return [s for s in self.kept.values() if s.tenant_id == tenant_id]

    async def of_entity(
        self, tenant_id: UUID, entity_kind: MappedKind, entity_key: str
    ) -> builtins.list[SourceId]:
        return [
            s
            for s in self._of(tenant_id)
            if s.entity_kind == entity_kind and s.entity_key == entity_key
        ]

    async def matching(
        self, tenant_id: UUID, entity_kind: MappedKind, system: str, source_id: str
    ) -> builtins.list[SourceId]:
        return [
            s
            for s in self._of(tenant_id)
            if (s.entity_kind, s.system, s.source_id) == (entity_kind, system, source_id)
        ]

    async def of_tenant(self, tenant_id: UUID, entity_kind: MappedKind) -> builtins.list[SourceId]:
        return [s for s in self._of(tenant_id) if s.entity_kind == entity_kind and s.active]

    async def get(self, tenant_id: UUID, item_id: UUID) -> SourceId | None:
        found = self.kept.get(item_id)
        return found if found and found.tenant_id == tenant_id else None

    async def add(self, item: SourceId) -> None:
        self.kept[item.id] = item

    async def save(self, item: SourceId) -> None:
        self.kept[item.id] = item


class World:
    def __init__(self) -> None:
        self.payer_store = MemoryPayerStore()
        self.payer_store.lists[TENANT] = [
            Payer(
                "SHP01",
                "Sample Health Plan",
                route="portal",
                website="https://portal.sample.test",
                details={
                    "portal_type": "Availity",
                    "portal_email": "claims@sample.test",
                    "admin_fee_percent": "12.5%",
                    "admin_fee_flat": "about ten dollars",
                    "edi_837p": True,
                    "edi_835": True,
                    "transmission_type": "Electronic",
                },
                route_ids=(("claims", "SHPCL"),),
            ),
            Payer("SHP02", "Other Plan", details={"portal_type": "Own portal"}),
            Payer("SHP03", "Closed Plan", active=False),
        ]
        self.history_store = MemoryHistory()
        self.history = HistoryRecorder(self.history_store, now=lambda: NOW)
        self.parties_store = MemoryParties()
        self.plan_store = MemoryPlanStore()
        self.source_store = MemorySourceIds()
        self.payers = PayerService(self.payer_store, history=self.history)
        self.plans = PlanService(
            self.plan_store,
            self.payer_store,
            now=lambda: NOW,
            history=self.history,
            parties=self.parties_store,
        )
        self.parties = PartyService(self.parties_store, history=self.history, now=lambda: NOW)
        self.source_ids = SourceIdService(
            self.source_store,
            payers=self.payer_store,
            plans=self.plan_store,
            parties=self.parties_store,
            history=self.history,
            now=lambda: NOW,
        )
        self.directory = PayerDirectory(self.payer_store, self.source_store)


def party(kind: str, name: str) -> PlanParty:
    return PlanParty(
        id=uuid4(),
        tenant_id=TENANT,
        kind=kind,  # type: ignore[arg-type]
        name=name,
        created_at=NOW,
        updated_at=NOW,
    )


# ---- payers: end date and history ---------------------------------------------------------


async def test_a_payer_change_is_kept_with_before_and_after_and_who() -> None:
    world = World()
    before = await world.payers.existing(TENANT, "SHP01")
    await world.payers.change(
        TENANT, "SHP01", Payer("SHP01", "Sample Health Plan West", phone="5125550100"), by=USER
    )
    lines = await world.history.of(TENANT, "payer", "SHP01")
    assert len(lines) == 1
    line = lines[0]
    assert (line.action, line.by, line.at) == ("changed", USER, NOW)
    changes = {c.field: (c.before, c.after) for c in line.changes}
    assert changes["name"] == ("Sample Health Plan", "Sample Health Plan West")
    assert changes["phone"] == ("", "5125550100")
    assert before.name == "Sample Health Plan"


async def test_saving_a_payer_unchanged_adds_no_history() -> None:
    world = World()
    same = await world.payers.existing(TENANT, "SHP02")
    await world.payers.change(TENANT, "SHP02", same, by=USER)
    assert await world.history.of(TENANT, "payer", "SHP02") == []


async def test_a_payer_end_date_is_kept_through_changes_and_list_saves() -> None:
    world = World()
    ended = await world.payers.set_end_date(
        TENANT, "SHP01", date(2027, 1, 31), by=USER, note="contract ends"
    )
    assert ended.end_date == date(2027, 1, 31)
    changed = await world.payers.change(TENANT, "SHP01", Payer("SHP01", "Sample Health"), by=USER)
    assert changed.end_date == date(2027, 1, 31)
    saved = await world.payers.replace_all(
        TENANT, [Payer("SHP01", "Sample Health"), Payer("NEW1", "New Payer")], by=USER
    )
    assert {p.payer_id: p.end_date for p in saved} == {"SHP01": date(2027, 1, 31), "NEW1": None}
    actions = [x.action for x in await world.history.of(TENANT, "payer", "SHP01")]
    assert actions[-1] == "ended"
    assert "ended" in actions and "changed" in actions
    assert [x.action for x in await world.history.of(TENANT, "payer", "SHP02")] == ["removed"]
    assert [x.action for x in await world.history.of(TENANT, "payer", "NEW1")] == ["added"]


async def test_an_end_date_does_not_change_matching() -> None:
    world = World()
    await world.payers.set_end_date(TENANT, "SHP01", date(2020, 1, 1), by=USER)
    payer = await world.payers.existing(TENANT, "SHP01")
    assert payer.active is True


async def test_deactivating_a_payer_is_in_its_history() -> None:
    world = World()
    await world.payers.set_active(TENANT, "SHP01", False, by=USER)
    await world.payers.set_active(TENANT, "SHP01", True, by=USER)
    actions = [x.action for x in await world.history.of(TENANT, "payer", "SHP01")]
    assert actions == ["reactivated", "deactivated"]


async def test_a_payer_service_without_history_works_as_before() -> None:
    store = MemoryPayerStore()
    store.lists[TENANT] = [Payer("SHP01", "Sample Health Plan")]
    changed = await PayerService(store).change(TENANT, "SHP01", Payer("SHP01", "Renamed"))
    assert changed.name == "Renamed"


# ---- plans: end date, administrator and network as records, history -----------------------


async def test_a_plan_names_its_administrator_and_network_by_record() -> None:
    world = World()
    admin = await world.parties.add(TENANT, USER, party("administrator", " Acme  TPA "))
    network = await world.parties.add(TENANT, USER, party("network", "Lone Star Network"))
    assert admin.name == "Acme TPA"
    gold = await world.plans.add(
        TENANT,
        USER,
        plan(
            administrator="Acme TPA",
            administrator_id=admin.id,
            network_id=network.id,
            end_date=date(2027, 6, 30),
        ),
    )
    assert (gold.administrator_id, gold.network_id) == (admin.id, network.id)
    assert gold.administrator == "Acme TPA"
    assert gold.end_date == date(2027, 6, 30)
    with pytest.raises(ValidationError):
        await world.plans.add(TENANT, USER, plan(code="P2", administrator_id=network.id))
    with pytest.raises(ValidationError):
        await world.plans.add(TENANT, USER, plan(code="P3", network_id=uuid4()))
    lines = await world.history.of(TENANT, "plan", str(gold.id))
    assert [x.action for x in lines] == ["added"]


async def test_a_plan_change_and_switch_off_are_in_its_history() -> None:
    world = World()
    gold = await world.plans.add(TENANT, USER, plan(name="Gold"))
    await world.plans.change(TENANT, USER, gold.id, plan(name="Gold Plus"))
    await world.plans.change(TENANT, USER, gold.id, plan(name="Gold Plus", active=False))
    lines = await world.history.of(TENANT, "plan", str(gold.id))
    assert [x.action for x in lines] == ["deactivated", "changed", "added"]
    assert {c.field for c in lines[1].changes} == {"name"}


async def test_administrators_and_networks_are_unique_by_name_and_switched_off() -> None:
    world = World()
    admin = await world.parties.add(TENANT, USER, party("administrator", "Acme TPA"))
    with pytest.raises(ConflictError):
        await world.parties.add(TENANT, USER, party("administrator", "acme tpa"))
    await world.parties.add(TENANT, USER, party("network", "Acme TPA"))
    off = await world.parties.change(TENANT, USER, admin.id, _off(admin))
    assert off.active is False
    listed = await world.parties.parties(TENANT, kind="administrator", include_inactive=False)
    assert listed == []
    lines = await world.history.of(TENANT, "administrator", str(admin.id))
    assert [x.action for x in lines] == ["deactivated", "added"]
    with pytest.raises(ValidationError):
        await world.parties.add(TENANT, USER, _site())
    with pytest.raises(NotFoundError):
        await world.parties.party(OTHER, admin.id)


def _off(found: PlanParty) -> PlanParty:
    return replace(found, active=False)


def _site() -> PlanParty:
    return replace(party("network", "Bad Site"), website="not a site")


# ---- source ids ---------------------------------------------------------------------------


async def test_an_other_systems_id_names_one_record_and_is_resolved() -> None:
    world = World()
    added = await world.source_ids.add(
        TENANT, USER, entity_kind="payer", entity_key="SHP01", system="Legacy", source_id="17"
    )
    assert added.system == "legacy"
    assert await world.source_ids.resolve(TENANT, "payer", "legacy", "17") == "SHP01"
    assert await world.source_ids.resolve(TENANT, "payer", "legacy", "18") is None
    with pytest.raises(ConflictError):
        await world.source_ids.add(
            TENANT, USER, entity_kind="payer", entity_key="SHP02", system="legacy", source_id="17"
        )
    with pytest.raises(NotFoundError):
        await world.source_ids.add(
            TENANT, USER, entity_kind="payer", entity_key="NOPE", system="legacy", source_id="9"
        )
    off = await world.source_ids.switch_off(TENANT, USER, added.id)
    assert off.active is False
    assert await world.source_ids.resolve(TENANT, "payer", "legacy", "17") is None
    again = await world.source_ids.add(
        TENANT, USER, entity_kind="payer", entity_key="SHP02", system="legacy", source_id="17"
    )
    assert again.entity_key == "SHP02"
    actions = [x.action for x in await world.history.of(TENANT, "payer", "SHP01")]
    assert actions == ["removed", "added"]


async def test_source_ids_name_plans_and_networks_by_their_record() -> None:
    world = World()
    gold = await world.plans.add(TENANT, USER, plan(name="Gold"))
    network = await world.parties.add(TENANT, USER, party("network", "Lone Star Network"))
    await world.source_ids.add(
        TENANT, USER, entity_kind="plan", entity_key=str(gold.id), system="fee_file", source_id="G1"
    )
    await world.source_ids.add(
        TENANT,
        USER,
        entity_kind="network",
        entity_key=str(network.id),
        system="availity",
        source_id="LSN",
    )
    with pytest.raises(NotFoundError):
        await world.source_ids.add(
            TENANT,
            USER,
            entity_kind="administrator",
            entity_key=str(network.id),
            system="availity",
            source_id="X",
        )
    with pytest.raises(ValidationError):
        await world.source_ids.add(
            TENANT, USER, entity_kind="plan", entity_key="gold", system="x", source_id="1"
        )
    with pytest.raises(ValidationError):
        await world.source_ids.add(
            TENANT, USER, entity_kind="payer", entity_key="SHP01", system="Bad!", source_id="1"
        )


# ---- typed money and percent --------------------------------------------------------------


def test_money_and_percent_are_read_beside_what_is_written() -> None:
    assert read_typed("admin_fee_flat", "money", "$1,250.00").value == Decimal("1250.00")
    assert read_typed("admin_fee_percent", "percent", "12.5%").value == Decimal("12.5")
    word = read_typed("admin_fee_flat", "money", "about ten dollars")
    assert word.value is None and "not a number" in word.warning
    assert "more than 100%" in read_typed("penalty_percent", "percent", "150").warning
    assert "below zero" in read_typed("penalty_flat", "money", "-5").warning
    assert "decimal places" in read_typed("penalty_flat", "money", "1.005").warning
    typed = {t.key: t for t in typed_details({"admin_fee_percent": "10", "tax_type": "x"})}
    assert list(typed) == ["admin_fee_percent"]


async def test_a_payer_saves_its_fee_text_as_today_even_when_not_a_number() -> None:
    world = World()
    saved = await world.payers.change(
        TENANT,
        "SHP02",
        Payer("SHP02", "Other Plan", details={"penalty_flat": "see contract"}),
        by=USER,
    )
    assert saved.details["penalty_flat"] == "see contract"


def test_field_changes_list_only_what_differs() -> None:
    changes = field_changes({"a": 1, "b": [1], "c": None}, {"a": 1, "b": [2], "d": True})
    assert [(c.field, c.before, c.after) for c in changes] == [
        ("b", "[1]", "[2]"),
        ("d", "", "yes"),
    ]


# ---- the payer directory ------------------------------------------------------------------


async def test_the_directory_lists_each_payers_portal_and_integrations() -> None:
    world = World()
    await world.source_ids.add(
        TENANT, USER, entity_kind="payer", entity_key="SHP01", system="legacy", source_id="17"
    )
    entries = await world.directory.entries(TENANT)
    assert [e.payer.payer_id for e in entries] == ["SHP02", "SHP01"]
    sample = entries[1]
    assert sample.portal["portal_type"] == "Availity"
    assert sample.portal["transmission_type"] == "Electronic"
    assert sample.edi == ("837P", "835")
    assert [(s.system, s.source_id) for s in sample.source_ids] == [("legacy", "17")]
    assert {t.key: t.value for t in sample.typed}["admin_fee_percent"] == Decimal("12.5")
    assert sample.payer.id_for("claims") == "SHPCL"
    only = await world.directory.entries(TENANT, portal="availity")
    assert [e.payer.payer_id for e in only] == ["SHP01"]
    every = await world.directory.entries(TENANT, include_inactive=True, query="closed")
    assert [e.payer.payer_id for e in every] == ["SHP03"]
