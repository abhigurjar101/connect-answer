# pyright: reportPrivateUsage=false
"""Order type setup against PostgreSQL: t_0079 makes the tables; a type's record, default
lines, allowed diagnoses, outside codes, device settings and automatic moves are kept; a
new order gets its default lines and its event lands in the tenant's outbox; device values
and prescription drafts are sealed; a CMN shared with another order follows its
replacement; and the ICD lookup keeps a loaded file. All names and codes are invented."""

from datetime import UTC, date, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, pool, text
from sqlalchemy.engine import Engine
from test_outreach_send_db import TENANT, _tenants

from connect.composition.contacts.wiring import contact_service
from connect.composition.documents.wiring import NoFiles, document_service
from connect.composition.orders.wiring import order_service, order_type_basics, paperwork_service
from connect.modules.contacts.domain.people import Person
from connect.modules.documents.domain.documents import Document
from connect.modules.orders.application.cmn import CmnService
from connect.modules.orders.application.order_types import LineDraft
from connect.modules.orders.application.service import ItemDraft, OrderDraft
from connect.modules.orders.domain.cmn import RxBody, RxLine
from connect.modules.orders.domain.events import ORDER_CREATED
from connect.modules.orders.domain.order_types import (
    AiConfig,
    AutoMove,
    DeviceField,
    OrderTypeRecord,
    TypeSetup,
)
from connect.modules.orders.infrastructure.cmn import SqlCmnStore
from connect.modules.orders.infrastructure.paperwork import SqlPaperworkStore
from connect.modules.orders.infrastructure.repository import SqlOrderStore
from connect.modules.reference.application.icd import IcdLookup
from connect.modules.reference.domain.icd import IcdCode
from connect.modules.reference.infrastructure.icd_repository import SqlIcdStore
from connect.platform.persistence import migrations
from testsupport import (
    DatabaseUrls,
    TenantDatabases,
    drop_database,
    recreate_database,
    with_database,
)

pytestmark = [pytest.mark.integration]

NOW = datetime(2026, 12, 3, 15, 0, tzinfo=UTC)
OWNER = UUID("33333333-3333-4333-8333-333333333333")

_TABLES = (
    "orders_types",
    "orders_type_lines",
    "orders_type_diagnoses",
    "orders_type_templates",
    "orders_type_messages",
    "orders_type_codes",
    "orders_device_fields",
    "orders_device_values",
    "orders_auto_moves",
    "orders_paper_links",
    "orders_question_sets",
    "orders_rx_drafts",
    "reference_icd_codes",
)


@pytest.mark.migration
def test_t_0079_makes_the_order_type_tables(database_urls: DatabaseUrls) -> None:
    name = f"{database_urls.prefix}_types_t0077c"
    recreate_database(database_urls.server, name)
    url = with_database(database_urls.server, name)
    try:
        migrations.upgrade("tenant", url, "t_0079")
        engine = create_engine(url, poolclass=pool.NullPool)
        with engine.connect() as connection:
            found = set(
                connection.execute(
                    text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
                ).scalars()
            )
            assert set(_TABLES) <= found
            secured = connection.execute(
                text(
                    "SELECT count(*) FROM pg_class WHERE relrowsecurity AND relname = ANY(:names)"
                ),
                {"names": list(_TABLES)},
            ).scalar_one()
            assert secured == 0
        engine.dispose()
    finally:
        drop_database(database_urls.server, name)


async def _contact(session: Any) -> UUID:
    person = Person(
        id=uuid4(),
        tenant_id=TENANT,
        first_name="Testa",
        last_name="Sampleton",
        created_at=NOW,
        updated_at=NOW,
    )
    await contact_service(session).record(person)
    return person.id


@pytest.mark.isolation
async def test_type_setup_default_lines_events_and_sealing_on_real_storage(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    async with tenant_dbs.session(TENANT) as session:
        contact = await _contact(session)
        types = order_type_basics(session)
        await types.save_record(
            TENANT,
            OWNER,
            OrderTypeRecord(TENANT, "RCP", description="Resupply", parent_code="CP"),
        )
        assert (await types.view(TENANT, "CP")).sub_types == ("RCP",)
        await types.save_lines(
            TENANT,
            OWNER,
            "CP",
            [LineDraft("A7030"), LineDraft("E0601", setup_minutes=40, main=True)],
        )
        assert [(x.code, x.setup_minutes, x.main) for x in await types.lines(TENANT, "CP")] == [
            ("A7030", None, False),
            ("E0601", 40, True),
        ]
        await types.save_setup(
            TENANT,
            OWNER,
            "CP",
            TypeSetup(
                legacy_id="7",
                compliance_days=90,
                ai_configs=(AiConfig(uuid4(), "Qualify", minimum_percent=70),),
            ),
        )
        kept = await types.setup(TENANT, "CP")
        assert kept.legacy_id == "7" and kept.compliance_days == 90
        assert kept.ai_configs[0].created_by == OWNER
        assert (await types.setup(TENANT, "RS")).legacy_id == ""
        await types.save_diagnoses(TENANT, OWNER, "CP", ["G47.33", "g47.3"])
        await types.save_codes(TENANT, OWNER, "CP", [("Partner feed", "PAP")])
        await types.save_fields(
            TENANT,
            OWNER,
            "CP",
            [
                DeviceField(
                    uuid4(), TENANT, "CP", "pressure", "Pressure", "number", default_value="10"
                )
            ],
        )
        assert (await types.fields(TENANT, "CP"))[0].default_value == "10"
        await types.save_auto_move(
            TENANT,
            OWNER,
            AutoMove(uuid4(), TENANT, "open", "on_hold", ("items_present",), "CP"),
        )
        order = await order_service(session).add(
            TENANT, OWNER, OrderDraft(contact_id=contact, order_type="CP"), [ItemDraft("A7030")]
        )
        assert [i.code for i in order.items] == ["A7030", "E0601"]
        await types.save_device(TENANT, OWNER, order.id, {"pressure": "11"})
        assert await types.translate(TENANT, "pap") == "CP"
        assert sorted(await types.diagnoses(TENANT, "CP")) == ["G47.3", "G47.33"]
        drafts = CmnService(
            SqlCmnStore(session),
            SqlPaperworkStore(session),
            SqlOrderStore(session),
            paperwork_service(session),
        )
        draft = await drafts.add_draft(
            TENANT,
            OWNER,
            contact_id=contact,
            order_id=order.id,
            body=RxBody(lines=(RxLine("CPAP device", "Nightly at 11 cm"),)),
        )
        assert (await drafts.draft(TENANT, draft.id)).body.lines[0].item == "CPAP device"
        await session.commit()
    async with tenant_dbs.session(TENANT, admin=True) as session:
        events = (
            await session.execute(
                text("SELECT event_type, payload FROM messaging_outbox ORDER BY occurred_at")
            )
        ).all()
        assert [e for e, _ in events] == [ORDER_CREATED]
        assert "contact_id" not in events[0][1]
        values = (
            await session.execute(
                text("SELECT values_sealed FROM orders_device_values WHERE order_id = :id"),
                {"id": order.id},
            )
        ).scalar_one()
        assert b"11" not in bytes(values)
        body = (
            await session.execute(
                text("SELECT body_sealed FROM orders_rx_drafts WHERE id = :id"), {"id": draft.id}
            )
        ).scalar_one()
        assert b"CPAP" not in bytes(body)


@pytest.mark.isolation
async def test_a_shared_cmn_follows_its_replacement_and_the_icd_file_is_kept(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    today = date.today()
    async with tenant_dbs.session(TENANT) as session:
        contact = await _contact(session)
        orders = order_service(session)
        first = await orders.add(
            TENANT, OWNER, OrderDraft(contact_id=contact, order_type="MI"), [ItemDraft("E0601")]
        )
        second = await orders.add(
            TENANT, OWNER, OrderDraft(contact_id=contact, order_type="MI"), [ItemDraft("A7030")]
        )
        document = Document(
            id=uuid4(),
            tenant_id=TENANT,
            kind="",
            title="Fixture certificate",
            owner_type="order",
            owner_id=first.id,
            content_type="application/pdf",
            storage_key=f"fixture/{first.id}.pdf",
            received_at=NOW,
            updated_at=NOW,
        )
        await document_service(session, NoFiles()).record(document)
        papers = paperwork_service(session)
        paper = await papers.add(TENANT, OWNER, first.id, "CMN")
        await papers.receive(TENANT, first.id, paper.id, document.id, by=OWNER)
        await papers.sign(TENANT, first.id, paper.id, signed_on=today, by=OWNER)
        cmn = CmnService(
            SqlCmnStore(session), SqlPaperworkStore(session), SqlOrderStore(session), papers
        )
        await cmn.conjoin(TENANT, OWNER, first.id, paper.id, second.id)
        assert [x.paper.id for x in await cmn.linked_into(TENANT, second.id)] == [paper.id]
        renewed = await papers.recertify(TENANT, first.id, paper.id, by=OWNER)
        assert [x.paper.id for x in await cmn.linked_into(TENANT, second.id)] == [renewed.id]
        assert await cmn.links_of_paper(TENANT, first.id, paper.id) == []
        moved = await cmn.links_of_paper(TENANT, first.id, renewed.id)
        assert [(x.order_id, x.live) for x, _ in moved] == [(second.id, True)]
        lookup = IcdLookup(SqlIcdStore(session))
        await lookup.load(
            TENANT,
            [
                IcdCode("G47.33", "Obstructive sleep apnea (adult) (pediatric)"),
                IcdCode("Z99.81", "Dependence on supplemental oxygen"),
            ],
            source="fixture",
        )
        assert [c.code for c in await lookup.search(TENANT, "g4733")] == ["G47.33"]
        assert [c.code for c in await lookup.search(TENANT, "oxygen dependence")] == ["Z99.81"]
        assert set(await lookup.codes(TENANT, ["G47.33", "J44.9"])) == {"G47.33"}
        await session.commit()
