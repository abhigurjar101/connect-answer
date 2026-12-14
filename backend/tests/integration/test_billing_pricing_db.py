# pyright: reportPrivateUsage=false
"""Billing pricing against PostgreSQL: a fee version, its lines and a share estimate can never
be changed or removed; Intake's fee schedule screen keeps working on billing's schedules;
an order is priced from the default schedule on the day it was delivered; and over HTTP a
member looks but does not change, and nothing of one organization is found from another.
All names are invented."""

from collections.abc import Iterator
from datetime import UTC, date, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from test_outreach_send_db import OTHER, TENANT, _tenants

from connect.composition.billing.wiring import pricing_service
from connect.composition.intake.wiring import intake_store
from connect.composition.orders.wiring import delivery_service, order_lists
from connect.composition.workflows.wiring import order_status_flow
from connect.hosts.api.app import create_app
from connect.modules.billing.domain.pricing import FeeLine
from connect.modules.intake.domain.rules import FeeLine as IntakeFeeLine
from connect.modules.orders.application.service import ItemDraft, OrderDraft, OrderService
from connect.modules.orders.infrastructure.repository import SqlOrderStore
from connect.platform.common.errors import NotFoundError
from connect.platform.persistence.engine import dispose_engine
from testsupport import DatabaseUrls, TenantDatabases

pytestmark = [pytest.mark.integration]

OWNER = UUID("33333333-3333-4333-8333-333333333333")
MEMBER = UUID("44444444-4444-4444-8444-444444444444")
NOW = datetime(2026, 11, 26, 15, 0, tzinfo=UTC)


@pytest.mark.isolation
async def test_versions_lines_and_estimates_are_kept_as_written(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    async with tenant_dbs.session(TENANT) as session:
        pricing = pricing_service(session)
        schedule = await pricing.add_schedule(TENANT, OWNER, name="Default")
        await pricing.add_version(
            TENANT,
            OWNER,
            schedule.id,
            [
                FeeLine(uuid4(), "E0601", 9000, price_type="RENT", rental_month_to=3),
                FeeLine(uuid4(), "E0601", 7000, price_type="RENT", rental_month_from=4),
            ],
        )
        estimate = await pricing.estimate_share(
            TENANT, OWNER, contact_id=uuid4(), allowed_cents=10000
        )
        assert estimate.result.patient_cents == 0
        await session.commit()
    async with tenant_dbs.session(TENANT, admin=True) as session:
        for statement in (
            "UPDATE billing_fee_lines SET charge_cents = 1",
            "DELETE FROM billing_fee_lines",
            "UPDATE billing_fee_versions SET number = 9",
            "DELETE FROM billing_share_estimates",
        ):
            with pytest.raises(DBAPIError, match="cannot be changed"):
                await session.execute(text(statement))
            await session.rollback()
        with pytest.raises(DBAPIError, match="billing_fee_lines_months"):
            await session.execute(
                text(
                    "INSERT INTO billing_fee_lines (id, tenant_id, version_id, code, price_type,"
                    " charge_cents, authorization_required, rental_month_from)"
                    " SELECT gen_random_uuid(), tenant_id, id, 'A7030', 'PUR', 1, false, 2"
                    " FROM billing_fee_versions LIMIT 1"
                )
            )
        await session.rollback()
    async with tenant_dbs.session(OTHER) as session:
        with pytest.raises(NotFoundError):
            await pricing_service(session).schedule(OTHER, schedule.id)


@pytest.mark.isolation
async def test_intake_fee_lines_live_in_billing_and_price_an_order(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    async with tenant_dbs.session(TENANT) as session:
        store = intake_store(session)
        lines = [
            IntakeFeeLine("", "E0601", 90000, True, price_type="RENT"),
            IntakeFeeLine("", "A7030", 4000, False, begins="2026-01-01"),
            IntakeFeeLine("PAYER1", "E0601", 80000, False),
        ]
        await store.replace_fee_lines(TENANT, lines)
        await store.replace_fee_lines(TENANT, lines)
        kept = sorted(await store.fee_lines(TENANT), key=lambda line: (line.payer_id, line.hcpcs))
        assert kept == sorted(lines, key=lambda line: (line.payer_id, line.hcpcs))
        pricing = pricing_service(session)
        schedules, total = await pricing.schedules(TENANT)
        assert total == 2 and {s.source for s in schedules} == {"intake"}
        default = next(s for s in schedules if s.default)
        assert [v.number for v in await pricing.versions(TENANT, default.id)] == [1]
        # An order delivered today, priced from the default schedule (no policy).
        orders = OrderService(
            SqlOrderStore(session), order_lists(session), flow=order_status_flow(session)
        )
        order = await orders.add(
            TENANT,
            OWNER,
            OrderDraft(contact_id=uuid4(), order_date="2025-12-01"),
            [ItemDraft("A7030", 2)],
        )
        _o, payer, priced = await pricing.quote_order(TENANT, order.id)
        # Ordered before the line started: no price on the order day.
        assert payer == "" and priced[0].quote.found is False
        await delivery_service(session).deliver(TENANT, order.id, by=OWNER, method="pickup")
        _o, _p, priced = await pricing.quote_order(TENANT, order.id)
        assert priced[0].quote.day >= date(2026, 1, 1)
        assert (priced[0].quote.charge_cents, priced[0].quote.total_cents) == (4000, 8000)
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
            method, f"/api/v1/tenants/{TENANT}/billing{path}", json=body, headers=headers
        )


@pytest.fixture
def rig(
    database_urls: DatabaseUrls,
    admin_engine: Engine,
    tenant_dbs: TenantDatabases,
    clean_database: None,
) -> Iterator[Rig]:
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
        yield Rig(TestClient(app))
    finally:
        dispose_engine()


@pytest.mark.isolation
def test_a_member_looks_at_prices_but_does_not_change_them(rig: Rig) -> None:
    body = {"name": "Default"}
    assert rig.call(MEMBER, "POST", "/pricing/schedules", body).status_code == 403
    made = rig.call(OWNER, "POST", "/pricing/schedules", body)
    assert made.status_code == 200, made.text
    assert "legacy_id" not in made.json()
    schedule = made.json()["id"]
    lines = {"lines": [{"code": "A7030", "charge_cents": 4000}]}
    path = f"/pricing/schedules/{schedule}/versions"
    assert rig.call(MEMBER, "POST", path, lines).status_code == 403
    assert rig.call(OWNER, "POST", path, lines).status_code == 200
    seen = rig.call(MEMBER, "GET", f"{path}/1")
    assert seen.status_code == 200 and seen.json()["lines"][0]["charge_cents"] == 4000
    assert rig.call(MEMBER, "GET", "/pricing/schedules").json()["total"] == 1
    assert rig.call(OWNER, "GET", f"/pricing/schedules/{uuid4()}").status_code == 404
