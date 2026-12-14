# pyright: reportPrivateUsage=false
"""Reporting against PostgreSQL: every report of the first set runs its owner module's
own query (orders, the work queue, scheduling, inventory, billing, resupply, compliance,
crm and payables) with what was recorded, a person's grants come from the organization's
own database, a medical column is left out without its permission, saved views and
dashboards are kept, and nothing is found from another organization. All names and
numbers are invented."""

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy.engine import Engine
from test_crm_db import _member
from test_outreach_send_db import OTHER, TENANT, _tenants

from connect.composition.contacts.wiring import contact_service
from connect.composition.inventory.wiring import inventory_service
from connect.composition.orders.wiring import order_service
from connect.composition.reporting.wiring import reporting_service
from connect.composition.workqueue.wiring import workqueue_service
from connect.modules.contacts.domain.people import Person
from connect.modules.inventory.domain.stock import Actor
from connect.modules.orders.application.service import ItemDraft, OrderDraft
from connect.modules.reporting.application.service import Viewer
from connect.modules.reporting.domain.reports import Tile
from connect.modules.workqueue.domain.work import Item
from connect.platform.auth.permissions import granted_codes
from connect.platform.common.errors import ConflictError, NotFoundError
from connect.platform.common.time import utcnow
from connect.platform.security.catalog import CONTACTS_PATIENT_PROFILE_SEE, FUNCTIONALITIES
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration]

OWNER = UUID("33333333-3333-4333-8333-333333333333")
NOW = datetime(2026, 11, 26, 15, 0, tzinfo=UTC)
EVERYTHING = Viewer(OWNER, FUNCTIONALITIES)


@pytest.mark.isolation
async def test_the_first_reports_run_on_their_owners_queries(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    await _member(tenant_dbs, OWNER)
    today = utcnow().date()
    span = {"start": (today - timedelta(days=7)).isoformat(), "end": today.isoformat()}
    async with tenant_dbs.session(TENANT) as session:
        grants = await granted_codes(session, OWNER)
        assert {"reporting.see", "reporting.export", "crm.see", "payables.pay"} <= grants
        added = await contact_service(session).add(
            TENANT, OWNER, Person(uuid4(), TENANT, "Riley", "Fixture", NOW, NOW, dob="1960-01-02")
        )
        assert added.contact is not None
        for _ in range(2):
            await order_service(session).add(
                TENANT,
                OWNER,
                OrderDraft(contact_id=added.contact.id, self_pay=True),
                [ItemDraft("A4604")],
            )
        await workqueue_service(session).raise_item(
            Item(
                id=uuid4(),
                tenant_id=TENANT,
                kind="fixture_check",
                record_type="order",
                record_id=uuid4(),
                summary="Check the fixture",
                raised_by="fixture",
                raised_by_module="orders",
                opened_at=utcnow(),
                source="orders",
            )
        )
        stock = inventory_service(session)
        item = await stock.add_item(TENANT, code="MASK-S", name="Fixture mask", reorder_point=5)
        shelf = await stock.add_location(
            TENANT, code="MAIN", name="Main shelf", kind="warehouse", branch_id=None
        )
        await stock.receive(
            TENANT, Actor(user_id=OWNER), item_id=item.id, location_id=shelf.id, quantity=3
        )

        reporting = reporting_service(session)
        ids = [r.id for r in reporting.reports(EVERYTHING)]
        assert len(ids) == 15
        orders = await reporting.run(TENANT, EVERYTHING, "orders.by_status_age")
        assert orders.rows == [{"status": "open", "age": "0-7 days", "orders": 2}]
        work = await reporting.run(
            TENANT, EVERYTHING, "workqueue.open_items", params={"module": "orders"}
        )
        assert work.rows == [
            {"module": "orders", "kind": "fixture_check", "age": "0-7 days", "items": 1}
        ]
        low = await reporting.run(TENANT, EVERYTHING, "inventory.stock", params={"low_only": "yes"})
        assert [(r["code"], r["available"], r["low"]) for r in low.rows] == [("MASK-S", 3, "yes")]
        dated = {
            "scheduling.appointments_by_day",
            "billing.payments_by_day",
            "billing.denials_by_reason",
            "crm.referrals_by_account",
        }
        for report_id in ids:
            found = await reporting.run(
                TENANT, EVERYTHING, report_id, params=span if report_id in dated else {}
            )
            assert found.total >= 0, report_id
        _report, lines = await reporting.export(TENANT, EVERYTHING, "orders.by_status_age")
        assert list(lines) == ["Status,Age,Orders\r\n", "open,0-7 days,2\r\n"]

        no_medical = Viewer(OWNER, FUNCTIONALITIES - {CONTACTS_PATIENT_PROFILE_SEE})
        patients = await reporting.run(TENANT, no_medical, "billing.receivables_by_patient")
        assert [c.name for c in patients.columns] == ["age", "balance"]

        view = await reporting.add_view(
            TENANT,
            EVERYTHING,
            report_id="orders.by_status_age",
            name="Recent orders",
            params={"created_from": today.isoformat()},
            columns=["status", "orders"],
            sort="orders",
            descending=True,
        )
        with pytest.raises(ConflictError):
            await reporting.add_view(
                TENANT,
                EVERYTHING,
                report_id="orders.by_status_age",
                name="recent ORDERS",
                params={},
            )
        board = await reporting.add_dashboard(
            TENANT,
            EVERYTHING,
            name="Today",
            tiles=[
                Tile("orders.by_status_age", "Orders"),
                Tile("workqueue.open_items", "", {"module": "orders"}),
            ],
            shared=True,
        )
        await session.commit()
    async with tenant_dbs.session(TENANT) as session:
        reporting = reporting_service(session)
        kept = await reporting.view(TENANT, EVERYTHING, view.id)
        assert kept.params == {"created_from": today.isoformat()} and kept.descending
        _board, values = await reporting.values(TENANT, EVERYTHING, board.id)
        assert [v.counts for v in values] == [(("open", 2),), (("fixture_check", 1),)]
    async with tenant_dbs.session(OTHER) as session:
        with pytest.raises(NotFoundError):
            await reporting_service(session).dashboard(OTHER, EVERYTHING, board.id)
