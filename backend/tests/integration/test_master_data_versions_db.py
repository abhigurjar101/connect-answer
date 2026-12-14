"""Wave 3 master data against PostgreSQL (t_0107): an order type's version history and links
(C0117, C0118), the product master on inventory items and HCPCS codes (C0324, C0359), and
template versions with approval and the off-by-default switch (C0345, C0346). All names,
codes and wording are invented."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from test_outreach_send_db import OTHER, TENANT, _tenants  # pyright: ignore[reportPrivateUsage]

from connect.composition.orders.order_types import InventoryProducts
from connect.composition.orders.wiring import order_lists
from connect.modules.inventory.application.products import ProductMasterService
from connect.modules.inventory.domain.products import FamilyDraft
from connect.modules.inventory.domain.stock import Item
from connect.modules.inventory.infrastructure.products import SqlProductStore
from connect.modules.inventory.infrastructure.repository import SqlInventoryStore
from connect.modules.messaging.application.service import MessagingService
from connect.modules.messaging.domain.templates import TemplateDef
from connect.modules.messaging.infrastructure.repository import SqlMessagingStore
from connect.modules.messaging.infrastructure.template_versions import SqlTemplateVersionStore
from connect.modules.messaging.tests.fakes import FixedReach
from connect.modules.orders.application.order_types import OrderTypeService
from connect.modules.orders.domain.order_types import OrderTypeRecord
from connect.modules.orders.infrastructure.order_types import SqlOrderTypeStore
from connect.modules.orders.infrastructure.repository import SqlOrderStore
from connect.modules.orders.infrastructure.type_versions import SqlTypeVersionStore
from connect.platform.common.errors import NotFoundError
from connect.platform.persistence.audit_log import SqlAuditLog
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration]

NOW = datetime(2026, 12, 7, 9, tzinfo=UTC)
WRITER = UUID("33333333-3333-4333-8333-333333333331")
APPROVER = UUID("33333333-3333-4333-8333-333333333332")
DOCTOR = TemplateDef(
    owner="intake",
    key="doctor_request",
    channel="fax",
    label="Request to the doctor",
    audience="doctor",
    built_in="Please send the order for {patient_name}.",
    fields=("patient_name",),
    known={"patient_name": "Patient"},
    refusal="{field} cannot go here",
    owner_name="Intake",
)


def _types(session: object) -> OrderTypeService:
    return OrderTypeService(
        SqlOrderTypeStore(session),  # type: ignore[arg-type]
        SqlOrderStore(session),  # type: ignore[arg-type]
        order_lists(session),  # type: ignore[arg-type]
        versions=SqlTypeVersionStore(session),  # type: ignore[arg-type]
        products=InventoryProducts(session),  # type: ignore[arg-type]
        now=lambda: NOW,
    )


def _item(code: str, hcpcs: str) -> Item:
    return Item(
        id=uuid4(),
        tenant_id=TENANT,
        code=code,
        name=f"Sample {code}",
        created_at=NOW,
        updated_at=NOW,
        billing_code=hcpcs,
    )


@pytest.mark.isolation
async def test_order_type_versions_links_and_the_product_master_on_real_storage(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    device, mask = _item("CPAP-1", "E0601"), _item("MASK-1", "A7034")
    async with tenant_dbs.session(TENANT) as session:
        items = SqlInventoryStore(session)
        await items.add_item(device)
        await items.add_item(mask)

        types = _types(session)
        await types.save_record(TENANT, WRITER, OrderTypeRecord(TENANT, "CP", description="CPAP"))
        await types.save_diagnoses(TENANT, WRITER, "CP", ["G47.33"])
        await types.save_diagnoses(TENANT, WRITER, "CP", ["G47.33"])
        await types.save_links(
            TENANT, WRITER, "CP", capabilities=["intake:doctor_request"], product_ids=[device.id]
        )
        found = await types.type_versions(TENANT, "CP")
        assert [(v.version, v.changed) for v in found] == [
            (3, ("links",)),
            (2, ("diagnoses",)),
            (1, ("record", "setup", "lines", "diagnoses", "messages", "fields", "links")),
        ]
        first = await types.type_version(TENANT, "CP", 1)
        assert first.snapshot["record"]["description"] == "CPAP"  # type: ignore[index]
        assert (await types.links(TENANT, "CP")).product_ids == (device.id,)

        products = ProductMasterService(SqlProductStore(session), items, now=lambda: NOW)
        family = await products.add_family(
            TENANT,
            WRITER,
            FamilyDraft(
                code="CPAP",
                name="CPAP devices",
                hcpcs=["E0601"],
                required_documents=["Written order"],
            ),
        )
        await products.set_family(TENANT, WRITER, device.id, family.id, ["Sleep study"])
        await products.relate(
            TENANT,
            WRITER,
            source_kind="item",
            source=str(mask.id),
            kind="accessory_of",
            target_kind="hcpcs",
            target="E0601",
        )
        master = await products.item_master(TENANT, device.id)
        assert master.family is not None and master.family.code == "CPAP"
        assert master.required_documents == ("Written order", "Sleep study")
        assert [(r.kind, r.target.ref) for r in master.relationships] == [("accessory_of", "E0601")]
        assert await products.add_starter(TENANT, WRITER) == (3, 2)
        assert any(f.needs_review for f in await products.families(TENANT))
        await session.commit()

    async with tenant_dbs.session(TENANT, admin=True) as session:
        with pytest.raises(DBAPIError):
            await session.execute(text("UPDATE order_type_versions SET note = 'x'"))
        await session.rollback()

    async with tenant_dbs.session(OTHER) as session:
        products = ProductMasterService(
            SqlProductStore(session), SqlInventoryStore(session), now=lambda: NOW
        )
        assert await products.families(OTHER) == []
        with pytest.raises(NotFoundError):
            await products.item_master(OTHER, device.id)


@pytest.mark.isolation
async def test_template_versions_approval_and_the_switch_on_real_storage(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    async with tenant_dbs.session(TENANT) as session:
        service = MessagingService(
            SqlMessagingStore(session),
            FixedReach(),
            templates=(DOCTOR,),
            now=lambda: NOW,
            versions=SqlTemplateVersionStore(session),
            audit=SqlAuditLog(session),
        )
        versions = service.template_versions
        assert not (await versions.setting(TENANT)).approved_only
        await service.save_template(
            TENANT, "intake", "doctor_request", "fax", "One {patient_name}", by=WRITER
        )
        await service.save_template(
            TENANT, "intake", "doctor_request", "fax", "Two {patient_name}", by=WRITER
        )
        kept = await versions.versions(TENANT, "intake", "doctor_request", "fax")
        assert [(v.version, v.state) for v in kept] == [(2, "in_use"), (1, "replaced")]

        preview = await versions.preview(TENANT)
        await versions.switch(
            TENANT, APPROVER, approved_only=True, previewed=len(preview.unapproved)
        )
        await service.save_template(
            TENANT, "intake", "doctor_request", "fax", "Three {patient_name}", by=WRITER
        )
        live = await service.saved_template(TENANT, "intake", "doctor_request", "fax")
        assert live is not None and live.body == "Two {patient_name}"
        await versions.approve(TENANT, APPROVER, "intake", "doctor_request", "fax", 3, "ok")
        live = await service.saved_template(TENANT, "intake", "doctor_request", "fax")
        assert live is not None and (live.body, live.version) == ("Three {patient_name}", 3)
        await session.commit()

    async with tenant_dbs.session(TENANT, admin=True) as session:
        actions = (
            (
                await session.execute(
                    text("SELECT action FROM audit_entry WHERE action LIKE 'messaging.template%'")
                )
            )
            .scalars()
            .all()
        )
        assert sorted(actions) == [
            "messaging.template.approved",
            "messaging.templates.approval_switched",
        ]
