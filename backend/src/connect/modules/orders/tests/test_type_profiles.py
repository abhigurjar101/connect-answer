"""A type's profile, the legacy status list and loaded order type drafts, with no database.
All codes and names are invented.

Covered from 14A/14B: an expired configuration (a type whose last day has passed is not in
effect), legacy statuses mapped to a status without a fixed sequence, and an import that
never overwrites (a draft for a code already in the list is refused and the type is
unchanged; an AI config with a name the type already has is refused).
"""

from __future__ import annotations

import builtins
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime
from uuid import UUID, uuid4

import pytest

from connect.modules.orders.application.order_types import OrderTypeService
from connect.modules.orders.application.type_profiles import (
    TypeImportService,
    TypeProfileService,
)
from connect.modules.orders.domain.lists import DEFAULT_LISTS
from connect.modules.orders.domain.order_types import (
    AiConfig,
    ImportState,
    LegacyStatus,
    OrderTypeRecord,
    TypeImport,
    TypeProfile,
    TypeSetup,
    clean_legacy_status,
    clean_profile,
    in_effect,
    mapped_status,
)
from connect.modules.orders.tests.fakes import MemoryOrderStore
from connect.modules.orders.tests.type_fakes import EditableLists, MemoryTypeStore
from connect.modules.reference.domain.lists import Option
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError

TENANT = UUID("11111111-1111-4111-8111-111111111111")
USER = UUID("33333333-3333-4333-8333-333333333333")
NOW = datetime(2026, 12, 6, 9, tzinfo=UTC)


@dataclass
class MemoryProfiles:
    kept: dict[str, TypeProfile] = field(default_factory=dict[str, TypeProfile])
    statuses: dict[str, LegacyStatus] = field(default_factory=dict[str, LegacyStatus])

    async def profile(self, tenant_id: UUID, code: str) -> TypeProfile | None:
        return self.kept.get(code)

    async def profiles(self, tenant_id: UUID) -> dict[str, TypeProfile]:
        return dict(self.kept)

    async def save_profile(self, tenant_id: UUID, code: str, profile: TypeProfile) -> None:
        self.kept[code] = profile

    async def legacy_statuses(self, tenant_id: UUID) -> builtins.list[LegacyStatus]:
        return list(self.statuses.values())

    async def save_legacy_status(self, tenant_id: UUID, entry: LegacyStatus) -> None:
        self.statuses[entry.key] = entry


@dataclass
class MemoryImports:
    kept: dict[UUID, TypeImport] = field(default_factory=dict[UUID, TypeImport])

    async def add_import(self, item: TypeImport) -> None:
        self.kept[item.id] = item

    async def save_import(self, item: TypeImport) -> None:
        self.kept[item.id] = item

    async def get_import(self, tenant_id: UUID, import_id: UUID) -> TypeImport | None:
        return self.kept.get(import_id)

    async def import_by_legacy(
        self, tenant_id: UUID, kind: str, legacy_id: str
    ) -> TypeImport | None:
        return next(
            (i for i in self.kept.values() if (i.kind, i.legacy_id) == (kind, legacy_id)), None
        )

    async def imports(
        self, tenant_id: UUID, *, state: ImportState | None, limit: int, offset: int
    ) -> tuple[builtins.list[TypeImport], int]:
        found = [i for i in self.kept.values() if state is None or i.state == state]
        return found[offset : offset + limit], len(found)


class Rig:
    def __init__(self) -> None:
        self.lists = EditableLists(DEFAULT_LISTS)
        self.lists.lists = [
            replace(d, options=(Option("RUSH", "Rush"),)) if d.key == "order_tag" else d
            for d in self.lists.lists
        ]
        self.store = MemoryTypeStore()
        self.types = OrderTypeService(
            self.store, MemoryOrderStore(), self.lists, type_list=self.lists, now=lambda: NOW
        )
        self.profile_store = MemoryProfiles()
        self.profiles = TypeProfileService(self.profile_store, self.types, now=lambda: NOW)
        self.import_store = MemoryImports()
        self.imports = TypeImportService(
            self.import_store,
            self.types,
            self.lists,
            self.lists,
            self.profiles,
            now=lambda: NOW,
        )


PROVENANCE = {"loader": "connect-load", "file": "order_types.csv"}


def _type_row(**values: object) -> dict[str, object]:
    row: dict[str, object] = {
        "legacy_id": "OT-1",
        "code": "slp",
        "name": "Sleep study",
        "description": "Home sleep test",
        "parent_code": "",
        "delivery_type": "pickup",
        "urgency": "urgent",
        "service_kind": "service",
        "effective_from": "2026-01-01",
        "effective_to": None,
        "claim_route": "clearinghouse",
        "tags": ["RUSH", "OLDTAG"],
        "skip_billing_validation": False,
        "skip_insurance_claim": True,
        "appointment_minutes": 60,
        "legacy_status": "Ready To Schedule",
    }
    row.update(values)
    return row


def test_a_profile_is_cleaned_and_an_expired_one_is_not_in_effect() -> None:
    profile = clean_profile(
        TypeProfile(
            urgency="stat",
            service_kind="equipment",
            effective_from=date(2026, 1, 1),
            effective_to=date(2026, 6, 30),
            claim_route="paper_hcfa",
        )
    )
    assert in_effect(profile, date(2026, 3, 1))
    assert not in_effect(profile, date(2026, 12, 6))
    assert not in_effect(profile, date(2025, 12, 31))
    assert in_effect(TypeProfile(), date(2026, 12, 6))
    with pytest.raises(ValidationError):
        clean_profile(TypeProfile(effective_from=date(2026, 2, 1), effective_to=date(2026, 1, 1)))
    with pytest.raises(ValidationError):
        clean_profile(TypeProfile(claim_route="carrier_pigeon"))
    with pytest.raises(ValidationError):
        clean_profile(TypeProfile(urgency="soon"))  # type: ignore[arg-type]


async def test_a_profile_is_kept_for_a_known_type_only() -> None:
    rig = Rig()
    assert await rig.profiles.profile(TENANT, "CP") == TypeProfile()
    saved = await rig.profiles.save_profile(
        TENANT,
        USER,
        "CP",
        TypeProfile(service_kind="equipment", effective_to=date(2026, 11, 30)),
    )
    assert saved.updated_by == USER and saved.updated_at == NOW
    assert not await rig.profiles.in_effect(TENANT, "CP")
    with pytest.raises(NotFoundError):
        await rig.profiles.save_profile(TENANT, USER, "NOPE", TypeProfile())
    assert (await rig.types.setup(TENANT, "CP")) == TypeSetup()


async def test_legacy_statuses_map_to_a_status_or_stay_unmapped() -> None:
    rig = Rig()
    await rig.profiles.save_legacy_status(TENANT, USER, LegacyStatus("Building  Orders", "open"))
    await rig.profiles.save_legacy_status(TENANT, USER, LegacyStatus("Billing"))
    entries = await rig.profiles.legacy_statuses(TENANT)
    assert [(e.legacy_status, e.order_status) for e in entries] == [
        ("Billing", ""),
        ("Building Orders", "open"),
    ]
    assert mapped_status(entries, "building orders") == "open"
    assert mapped_status(entries, "billing") is None
    assert mapped_status(entries, "Invoice readiness") is None
    with pytest.raises(ValidationError):
        clean_legacy_status(LegacyStatus("Billing", "billed"))  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        clean_legacy_status(LegacyStatus("  "))


async def test_a_loaded_type_is_a_draft_until_accepted_and_keeps_its_source() -> None:
    rig = Rig()
    item = await rig.imports.stage_order_type(TENANT, _type_row(), PROVENANCE)
    assert item.state == "draft" and item.code == "SLP" and item.source == "legacy"
    assert item.provenance == PROVENANCE
    assert "SLP" not in {v.code for v in await rig.types.types(TENANT)}
    statuses = await rig.profiles.legacy_statuses(TENANT)
    assert [(e.legacy_status, e.order_status) for e in statuses] == [("Ready To Schedule", "")]
    with pytest.raises(ConflictError):
        await rig.imports.stage_order_type(TENANT, _type_row(name="Changed"), PROVENANCE)
    with pytest.raises(ValidationError):
        await rig.imports.stage_order_type(
            TENANT, _type_row(legacy_id="OT-2", urgency="whenever"), PROVENANCE
        )

    accepted = await rig.imports.accept(TENANT, USER, item.id)
    assert accepted.state == "accepted" and accepted.decided_by == USER
    assert "OLDTAG" in accepted.result
    view = await rig.types.view(TENANT, "SLP")
    assert view.label == "Sleep study" and view.record.delivery_type == "pickup"
    setup = await rig.types.setup(TENANT, "SLP")
    assert setup.tags == ("RUSH",) and setup.skip_insurance_claim and setup.legacy_id == "OT-1"
    profile = await rig.profiles.profile(TENANT, "SLP")
    assert profile.urgency == "urgent" and profile.service_kind == "service"
    assert profile.effective_from == date(2026, 1, 1) and profile.claim_route == "clearinghouse"
    with pytest.raises(ConflictError):
        await rig.imports.accept(TENANT, USER, item.id)


async def test_an_import_never_overwrites_a_type_or_an_ai_config() -> None:
    rig = Rig()
    await rig.types.save_record(TENANT, USER, OrderTypeRecord(TENANT, "CP", description="Ours"))
    config = AiConfig(uuid4(), "CPAP qualification", minimum_percent=80)
    await rig.types.save_setup(TENANT, USER, "CP", TypeSetup(ai_configs=(config,)))
    clash = await rig.imports.stage_order_type(
        TENANT, _type_row(legacy_id="OT-9", code="cp", name="Theirs"), PROVENANCE
    )
    with pytest.raises(ConflictError):
        await rig.imports.accept(TENANT, USER, clash.id)
    assert (await rig.types.record(TENANT, "CP")).description == "Ours"
    assert (await rig.imports.get(TENANT, clash.id)).state == "draft"
    dismissed = await rig.imports.dismiss(TENANT, USER, clash.id, "ours is right")
    assert dismissed.state == "dismissed" and dismissed.result == "ours is right"

    same = await rig.imports.stage_ai_config(
        TENANT,
        {"legacy_id": "AI-1", "order_type_code": "CP", "name": "cpap QUALIFICATION"},
        PROVENANCE,
    )
    with pytest.raises(ConflictError):
        await rig.imports.accept(TENANT, USER, same.id)
    kept = await rig.types.setup(TENANT, "CP")
    assert [(c.name, c.minimum_percent) for c in kept.ai_configs] == [("CPAP qualification", 80)]

    added = await rig.imports.stage_ai_config(
        TENANT,
        {
            "legacy_id": "AI-2",
            "order_type_code": "CP",
            "name": "CPAP documents",
            "kind": "documentation",
            "minimum_percent": 70,
        },
        PROVENANCE,
    )
    await rig.imports.accept(TENANT, USER, added.id)
    names = [c.name for c in (await rig.types.setup(TENANT, "CP")).ai_configs]
    assert names == ["CPAP qualification", "CPAP documents"]


async def test_an_ai_config_of_a_loaded_type_waits_for_the_type() -> None:
    rig = Rig()
    parent = await rig.imports.stage_order_type(TENANT, _type_row(), PROVENANCE)
    config = await rig.imports.stage_ai_config(
        TENANT,
        {"legacy_id": "AI-3", "name": "Sleep rules", "minimum_percent": 80},
        PROVENANCE,
        order_type_import=parent.id,
    )
    assert config.code == "SLP"
    with pytest.raises(ConflictError):
        await rig.imports.accept(TENANT, USER, config.id)
    await rig.imports.accept(TENANT, USER, parent.id)
    await rig.imports.accept(TENANT, USER, config.id)
    assert [c.name for c in (await rig.types.setup(TENANT, "SLP")).ai_configs] == ["Sleep rules"]
    drafts, total = await rig.imports.list(TENANT, state="accepted")
    assert total == 2 and {d.kind for d in drafts} == {"order_type", "ai_config"}
    with pytest.raises(ValidationError):
        await rig.imports.stage_ai_config(TENANT, {"legacy_id": "AI-4", "name": "X"}, PROVENANCE)
