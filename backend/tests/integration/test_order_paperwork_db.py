# pyright: reportPrivateUsage=false
"""Order paperwork against PostgreSQL: t_0029 makes the paperwork tables and lets orders
raise "Needs you" items; a paper is asked for, received with a document, signed, warned
and recertified on real storage; what it says is sealed in the order's medical part; the
database keeps one current paper per need; Intake's records reach the paperwork through the
host; and over HTTP a member works the paperwork. All names and codes are invented."""

from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, pool, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from test_outreach_send_db import OTHER, TENANT, _tenants

from connect.composition.documents.wiring import NoFiles, document_service
from connect.composition.intake.wiring import intake_paperwork
from connect.composition.orders.wiring import order_service, paperwork_service
from connect.composition.workqueue.wiring import workqueue_service
from connect.hosts.api.app import create_app
from connect.modules.contacts.domain.people import Person
from connect.modules.documents.domain.documents import Document
from connect.modules.orders.application.service import ItemDraft, OrderDraft
from connect.platform.persistence import migrations
from connect.platform.persistence.engine import dispose_engine
from testsupport import (
    DatabaseUrls,
    TenantDatabases,
    drop_database,
    recreate_database,
    with_database,
)

pytestmark = [pytest.mark.integration]

NOW = datetime(2026, 11, 26, 15, 0, tzinfo=UTC)
OWNER = UUID("33333333-3333-4333-8333-333333333333")
MEMBER = UUID("44444444-4444-4444-8444-444444444444")

_NAMES = (
    "SELECT conname FROM pg_constraint WHERE conrelid = to_regclass(:table)"
    " UNION SELECT indexname FROM pg_indexes WHERE tablename = :bare"
)


@pytest.mark.migration
def test_t_0029_makes_the_paperwork_tables(database_urls: DatabaseUrls) -> None:
    name = f"{database_urls.prefix}_paper_t0029"
    recreate_database(database_urls.server, name)
    url = with_database(database_urls.server, name)
    try:
        migrations.upgrade("tenant", url, "t_0029")
        engine = create_engine(url, poolclass=pool.NullPool)
        with engine.connect() as connection:
            for table, expected in (
                ("orders_paperwork", {"orders_paperwork_pkey", "orders_paperwork_current_idx"}),
                ("orders_paperwork_history", {"orders_paperwork_history_pkey"}),
                ("orders_paperwork_settings", {"orders_paperwork_settings_pkey"}),
            ):
                names = set(
                    connection.execute(
                        text(_NAMES), {"table": f"public.{table}", "bare": table}
                    ).scalars()
                )
                assert expected <= names
            keys = connection.execute(
                text(
                    "SELECT conname FROM pg_constraint WHERE contype = 'f'"
                    " AND conrelid = 'orders_paperwork'::regclass"
                )
            ).all()
            assert keys == []
            check = connection.execute(
                text(
                    "SELECT pg_get_constraintdef(oid) FROM pg_constraint"
                    " WHERE conname = 'workqueue_items_source'"
                )
            ).scalar_one()
            assert "orders" in check
        engine.dispose()
    finally:
        drop_database(database_urls.server, name)


async def _setup(session: Any) -> tuple[UUID, UUID]:
    """A contact, an order with one item, and a document of the organization."""
    from connect.composition.contacts.wiring import contact_service

    person = Person(
        id=uuid4(),
        tenant_id=TENANT,
        first_name="Testa",
        last_name="Sampleton",
        created_at=NOW,
        updated_at=NOW,
    )
    await contact_service(session).record(person)
    order = await order_service(session).add(
        TENANT, OWNER, OrderDraft(contact_id=person.id, order_type="CP"), [ItemDraft("E0601")]
    )
    document = Document(
        id=uuid4(),
        tenant_id=TENANT,
        kind="",
        title="Fixture prescription",
        owner_type="order",
        owner_id=order.id,
        content_type="application/pdf",
        storage_key=f"fixture/{order.id}.pdf",
        received_at=NOW,
        updated_at=NOW,
    )
    await document_service(session, NoFiles()).record(document)
    return order.id, document.id


@pytest.mark.isolation
async def test_a_paper_is_worked_on_real_storage_and_its_content_is_sealed(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    today = datetime.now(UTC).date()
    async with tenant_dbs.session(TENANT) as session:
        order_id, document_id = await _setup(session)
        papers = paperwork_service(session)
        await papers.save_settings(
            TENANT,
            OWNER,
            by_type={"CP": ["RX"]},
            by_item={"E0601": ["CMN"]},
            signed_window_days=90,
            reask_limit=2,
            reask_days=3,
        )
        made = await papers.sync(TENANT, order_id, by=OWNER)
        assert [p.kind for p in made] == ["RX", "CMN"]
        rx, cmn = made
        await papers.request(TENANT, order_id, rx.id, how="fax", by=OWNER)
        await papers.receive(TENANT, order_id, rx.id, document_id, by=OWNER)
        signed = await papers.sign(
            TENANT,
            order_id,
            rx.id,
            signed_on=today,
            valid_until=today + timedelta(days=10),
            by=OWNER,
        )
        assert signed.valid_on(today)
        await papers.put_medical(
            TENANT, OWNER, order_id, cmn.id, diagnoses=["G47.33"], answers={"Q": "Fixture"}
        )
        assert await papers.watch(TENANT) == 1
        items = await workqueue_service(session).module_items(
            TENANT, module="orders", record_type="order", record_id=order_id
        )
        assert [(i.kind, i.source) for i in items] == [("paperwork_expiring", "orders")]
        renewed = await papers.recertify(TENANT, order_id, rx.id, by=OWNER)
        assert renewed.replaces_id == rx.id
        # A document kind of Intake's that is not paperwork is left out.
        await intake_paperwork(session).came_back(
            TENANT, order_id, "study", document_id=document_id, signed_on=""
        )
        await session.commit()
    async with tenant_dbs.session(TENANT, admin=True) as session:
        sealed = (
            await session.execute(
                text("SELECT medical_sealed FROM orders_orders WHERE id = :id"), {"id": order_id}
            )
        ).scalar_one()
        assert b"G47.33" not in bytes(sealed)
        actions = (
            await session.execute(
                text(
                    "SELECT action FROM orders_paperwork_history WHERE paper_id = :id"
                    " ORDER BY at, seq"
                ),
                {"id": rx.id},
            )
        ).scalars()
        assert list(actions) == [
            "added",
            "requested",
            "received",
            "signed",
            "warned",
            "replaced",
        ]
        with pytest.raises(IntegrityError):
            await session.execute(
                text(
                    "INSERT INTO orders_paperwork (id, tenant_id, order_id, kind, state, purpose,"
                    " created_at, updated_at, source) VALUES (:id, :tenant, :order, 'RX',"
                    " 'needed', 'initial', now(), now(), 'person')"
                ),
                {"id": uuid4(), "tenant": TENANT, "order": order_id},
            )
    async with tenant_dbs.session(TENANT) as session:
        papers = paperwork_service(session)
        assert (await papers.medical(TENANT, order_id, cmn.id)).answers == {"Q": "Fixture"}
        assert {p.id for p in await papers.of_order(TENANT, order_id)} == {
            rx.id,
            cmn.id,
            renewed.id,
        }
    async with tenant_dbs.session(OTHER) as session:
        with pytest.raises(Exception):  # noqa: B017 - the order is not that organization's
            await paperwork_service(session).of_order(OTHER, order_id)


@pytest.mark.isolation
async def test_intake_s_requests_and_results_become_paperwork(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    today = datetime.now(UTC).date()
    async with tenant_dbs.session(TENANT) as session:
        order_id, document_id = await _setup(session)
        intake = intake_paperwork(session)
        for _round in range(4):
            # The fourth is past the limit: left as it was, and Intake goes on.
            await intake.asked(TENANT, order_id, "prescription", how="fax", next_on=today, limit=2)
        await intake.asked(TENANT, order_id, "chart_notes", how="fax", next_on=today, limit=2)
        (paper,) = await paperwork_service(session).of_order(TENANT, order_id)
        assert (paper.kind, paper.state, paper.reask_count, paper.source) == (
            "RX",
            "requested",
            2,
            "intake",
        )
        await intake.came_back(
            TENANT,
            order_id,
            "prescription",
            document_id=document_id,
            signed_on=(today - timedelta(days=400)).isoformat(),
        )
        # A signed date outside the window: received, not signed.
        (paper,) = await paperwork_service(session).of_order(TENANT, order_id)
        assert paper.state == "received" and paper.signed_on is None
        await session.commit()


class Rig:
    def __init__(self, client: TestClient) -> None:
        self.client = client

    def call(self, who: UUID, method: str, path: str, body: Any = None) -> Any:
        headers = {
            "x-connect-dev-kind": "client",
            "x-connect-dev-user-id": str(who),
            "x-connect-dev-email": f"{who.hex[:12]}@example.test",
            "x-connect-dev-tenant-ids": str(TENANT),
        }
        return self.client.request(
            method, f"/api/v1/tenants/{TENANT}/orders{path}", json=body, headers=headers
        )


@pytest.fixture
def rig(
    database_urls: DatabaseUrls,
    admin_engine: Engine,
    tenant_dbs: TenantDatabases,
    clean_database: None,
) -> Iterator[tuple[Rig, TenantDatabases]]:
    with admin_engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO tenants (id, name, slug, healthcare_enabled, created_at,"
                " updated_at, organization_type, lifecycle_status)"
                " VALUES (:id, 'Example', 'example', false, :now, :now, 'business', 'active')"
            ),
            {"id": TENANT, "now": NOW},
        )
    tenant_dbs.provision(TENANT)
    tenant_dbs.set_role(TENANT, OWNER, "owner")
    tenant_dbs.set_role(TENANT, MEMBER, "member")
    dispose_engine()
    app = create_app(database_urls.settings(auth_dev_bypass=True))
    try:
        yield Rig(TestClient(app)), tenant_dbs
    finally:
        dispose_engine()


@pytest.mark.isolation
async def test_a_member_works_an_order_s_paperwork_over_http(
    rig: tuple[Rig, TenantDatabases],
) -> None:
    client, dbs = rig
    async with dbs.session(TENANT) as session:
        order_id, document_id = await _setup(session)
        await session.commit()
    made = client.call(MEMBER, "POST", f"/{order_id}/paperwork", {"kind": "RX"})
    assert made.status_code == 200, made.text
    path = f"/{order_id}/paperwork/{made.json()['id']}"
    assert client.call(MEMBER, "POST", f"{path}/request", {"how": "fax"}).status_code == 200
    got = client.call(MEMBER, "POST", f"{path}/receive", {"document_id": str(document_id)})
    assert got.status_code == 200, got.text
    signed = client.call(
        MEMBER,
        "POST",
        f"{path}/sign",
        {"signed_on": date.today().isoformat(), "length_of_need_months": 12},
    )
    assert signed.status_code == 200 and signed.json()["valid_today"]
    assert client.call(MEMBER, "GET", f"{path}/history").json()["moves"][-1]["action"] == "signed"
    assert client.call(MEMBER, "GET", "/paperwork/expiring").json()["total"] == 0
    assert client.call(MEMBER, "GET", "/paperwork/settings").json()["signed_window_days"] == 90
