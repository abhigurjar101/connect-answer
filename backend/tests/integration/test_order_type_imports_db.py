# pyright: reportPrivateUsage=false
"""Order type profiles, the legacy status list and loaded order type drafts against
PostgreSQL (t_0095): a profile changes only its own column; a load folder's order types and
AI configs become drafts with their source; loading again changes nothing; a changed row is
a conflict, never an overwrite; accepting adds a new type, and a draft for a code already in
the list is refused with the type unchanged. All codes and names are invented."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from test_loader_db import MemoryFiles, _folder, _load
from test_outreach_send_db import TENANT, _tenants

from connect.composition.loader.wiring import loader_with
from connect.composition.orders.order_types import OrderTypeList
from connect.composition.orders.wiring import order_lists, order_type_basics
from connect.modules.loader.infrastructure.legacy_tables import LegacyTablesFolder
from connect.modules.orders.application.type_profiles import (
    TypeImportService,
    TypeProfileService,
)
from connect.modules.orders.domain.order_types import (
    LegacyStatus,
    OrderTypeRecord,
    TypeProfile,
    TypeSetup,
)
from connect.modules.orders.infrastructure.type_profiles import (
    SqlTypeImportStore,
    SqlTypeProfileStore,
)
from connect.platform.common.errors import ConflictError
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration]

OWNER = UUID("33333333-3333-4333-8333-333333333333")


def _services(session: object) -> tuple[TypeProfileService, TypeImportService]:
    types = order_type_basics(session)  # type: ignore[arg-type]
    profiles = TypeProfileService(SqlTypeProfileStore(session), types)  # type: ignore[arg-type]
    imports = TypeImportService(
        SqlTypeImportStore(session),  # type: ignore[arg-type]
        types,
        OrderTypeList(session),  # type: ignore[arg-type]
        order_lists(session),  # type: ignore[arg-type]
        profiles,
    )
    return profiles, imports


def _records(name: str = "Sleep study") -> dict[str, list[dict[str, str]]]:
    return {
        "order_types": [
            {
                "legacy_id": "OT-1",
                "code": "SLP",
                "name": name,
                "urgency": "routine",
                "service_kind": "service",
                "effective_from": "2026-01-01",
                "claim_route": "clearinghouse",
                "legacy_status": "Ready To Schedule",
            },
            {
                "legacy_id": "OT-2",
                "code": "CP",
                "name": "Theirs",
                "urgency": "",
                "service_kind": "",
                "effective_from": "",
                "claim_route": "",
                "legacy_status": "",
            },
        ],
        "order_type_ai_configs": [
            {"legacy_id": "AI-1", "order_type": "OT-1", "name": "Sleep rules"},
        ],
    }


@pytest.mark.isolation
async def test_profiles_and_loaded_drafts_on_real_storage(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None, tmp_path: Path
) -> None:
    _tenants(admin_engine, tenant_dbs)
    async with tenant_dbs.session(TENANT) as session:
        profiles, _imports = _services(session)
        types = order_type_basics(session)
        await types.save_setup(TENANT, OWNER, "CP", TypeSetup(legacy_id="7"))
        await types.save_record(TENANT, OWNER, OrderTypeRecord(TENANT, "CP", description="Ours"))
        await profiles.save_profile(
            TENANT,
            OWNER,
            "CP",
            TypeProfile(service_kind="equipment", effective_to=date(2026, 1, 31)),
        )
        assert (await types.setup(TENANT, "CP")).legacy_id == "7"
        assert (await types.record(TENANT, "CP")).description == "Ours"
        assert not await profiles.in_effect(TENANT, "CP", date(2026, 12, 6))
        await profiles.save_legacy_status(TENANT, OWNER, LegacyStatus("Billing", "done"))
        await session.commit()

    files = MemoryFiles()
    folder = _folder(tmp_path / "first", _records())
    loaded = await _load(tenant_dbs, files, folder, "load")
    assert loaded.status == "done", loaded.counts
    assert loaded.counts["order_types"]["created"] == 2
    assert loaded.counts["order_type_ai_configs"]["created"] == 1
    again = await _load(tenant_dbs, files, folder, "load")
    assert again.counts["order_types"]["unchanged"] == 2

    changed = await _load(
        tenant_dbs, files, _folder(tmp_path / "second", _records("Renamed")), "load"
    )
    assert changed.counts["order_types"]["conflict"] == 1
    async with tenant_dbs.session(TENANT) as session:
        problems = await loader_with(session, TENANT, files).problems(TENANT, changed.id)
        assert any("never overwritten" in p.reason for p in problems), problems

    async with tenant_dbs.session(TENANT) as session:
        profiles, imports = _services(session)
        drafts, total = await imports.list(TENANT, state="draft")
        assert total == 3 and all(d.source == "legacy" for d in drafts)
        by_code = {(d.kind, d.code): d for d in drafts}
        sleep = by_code[("order_type", "SLP")]
        assert sleep.name == "Sleep study" and sleep.provenance["file"] == "order_types.csv"
        await imports.accept(TENANT, OWNER, sleep.id)
        await imports.accept(TENANT, OWNER, by_code[("ai_config", "SLP")].id)
        with pytest.raises(ConflictError):
            await imports.accept(TENANT, OWNER, by_code[("order_type", "CP")].id)
        await session.commit()

    async with tenant_dbs.session(TENANT) as session:
        profiles, imports = _services(session)
        types = order_type_basics(session)
        assert (await types.view(TENANT, "SLP")).label == "Sleep study"
        assert [c.name for c in (await types.setup(TENANT, "SLP")).ai_configs] == ["Sleep rules"]
        assert (await profiles.profile(TENANT, "SLP")).claim_route == "clearinghouse"
        assert (await types.record(TENANT, "CP")).description == "Ours"
        statuses = {e.legacy_status: e.order_status for e in await profiles.legacy_statuses(TENANT)}
        assert statuses == {"Billing": "done", "Ready To Schedule": ""}
        left = await session.scalar(
            text("SELECT count(*) FROM orders_type_imports WHERE state = 'draft'")
        )
        assert left == 1


@pytest.mark.isolation
async def test_the_existing_products_table_exports_load_as_drafts(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None, tmp_path: Path
) -> None:
    """A folder of `order_type_ref.csv` and `ai_config.csv` exports loads as drafts; the
    minimum qualification is kept for display only; loading again changes nothing."""
    _tenants(admin_engine, tenant_dbs)
    (tmp_path / "order_type_ref.csv").write_text(
        "ORDER_TYPE_ID,STATUS_ID,ORDER_TYPE_NM,SAME_DAY_FLG\n21,1,Invented Setup,Y\n",
        encoding="utf-8",
    )
    (tmp_path / "ai_config.csv").write_text(
        "AI_CONFIG_ID,ENTITY_TYPE,ENTITY_ID,CONFIG_NAME,MINIMUM_QUALIFICATION,IS_ENABLED\n"
        "601,ORDER_TYPE,21,Invented rules,80.00,1\n",
        encoding="utf-8",
    )
    files = MemoryFiles()
    for expected in ("created", "unchanged"):
        async with tenant_dbs.session(TENANT) as session:
            run = await loader_with(session, TENANT, files).run(
                TENANT, LegacyTablesFolder(tmp_path), "load", run_by="staff test"
            )
            await session.commit()
        assert run.status == "done", run.counts
        assert run.counts["order_types"][expected] == 1
        assert run.counts["order_type_ai_configs"][expected] == 1
    async with tenant_dbs.session(TENANT) as session:
        _profiles, imports = _services(session)
        drafts, _total = await imports.list(TENANT, state="draft")
        by_kind = {d.kind: d for d in drafts}
        assert by_kind["order_type"].code == "INVENTEDSETUP"
        assert by_kind["order_type"].data["legacy_flags"] == ["same day"]
        config = by_kind["ai_config"]
        assert config.data["minimum_score_display"] == "80"
        assert config.data["minimum_percent"] == 0
