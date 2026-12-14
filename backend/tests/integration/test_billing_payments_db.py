# pyright: reportPrivateUsage=false
"""Billing patient payments against PostgreSQL: a self-pay order paid through the local fake
provider and refunded through the real modules; the database refuses a payment recorded
twice, a refund above what was paid and any change to a refund; Intake's payment requests
moved here; and over HTTP a member may not refund, while a forged provider notice is
refused. All names are invented."""

import json
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError, IntegrityError
from test_outreach_send_db import TENANT, _tenants

from connect.composition.billing.wiring import claim_service, payment_services, pricing_service
from connect.composition.orders.wiring import delivery_service, order_lists
from connect.composition.workflows.wiring import order_status_flow
from connect.hosts.api.app import create_app
from connect.modules.billing.domain.pricing import FeeLine
from connect.modules.orders.application.service import ItemDraft, OrderDraft, OrderService
from connect.modules.orders.infrastructure.repository import SqlOrderStore
from connect.platform.config.settings import Settings
from connect.platform.persistence.engine import dispose_engine
from testsupport import DatabaseUrls, TenantDatabases

pytestmark = [pytest.mark.integration]

OWNER = UUID("33333333-3333-4333-8333-333333333333")
MEMBER = UUID("44444444-4444-4444-8444-444444444444")
NOW = datetime(2026, 11, 26, 15, 0, tzinfo=UTC)
LOCAL = Settings(env="local", auth_dev_bypass=False)


@pytest.mark.isolation
async def test_a_self_pay_order_is_paid_and_refunded_on_real_storage(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    contact = uuid4()
    async with tenant_dbs.session(TENANT) as session:
        pricing = pricing_service(session)
        schedule = await pricing.add_schedule(TENANT, OWNER, name="Default")
        await pricing.add_version(TENANT, OWNER, schedule.id, [FeeLine(uuid4(), "A7030", 4000)])
        # Orders without the contact check: no contact is made here.
        orders = OrderService(
            SqlOrderStore(session), order_lists(session), flow=order_status_flow(session)
        )
        order = await orders.add(
            TENANT, OWNER, OrderDraft(contact_id=contact, self_pay=True), [ItemDraft("A7030", 1)]
        )
        await delivery_service(session).deliver(TENANT, order.id, by=OWNER, method="pickup")
        await claim_service(session).charge_order(TENANT, order.id, by=OWNER)
        account = payment_services(LOCAL)(session)
        request = await account.request(
            TENANT,
            OWNER,
            contact_id=contact,
            amount_cents=4000,
            description="Order",
            return_url="",
        )
        paid = await account.refresh(TENANT, request.id)
        assert paid.status == "paid" and paid.payment_id is not None
        assert (await account.account(TENANT, contact)).balance_cents == 0
        await account.refund(TENANT, OWNER, paid.payment_id, amount_cents=1000, reason="Returned")
        assert (await account.account(TENANT, contact)).balance_cents == 1000
        await session.commit()
    async with tenant_dbs.session(TENANT, admin=True) as session:
        with pytest.raises(IntegrityError, match="billing_payments_refunded"):
            await session.execute(text("UPDATE billing_payments SET refunded_cents = 5000"))
        await session.rollback()
        with pytest.raises(IntegrityError, match="billing_payments_once"):
            await session.execute(
                text(
                    "INSERT INTO billing_payments (id, tenant_id, contact_id, amount_cents,"
                    " method, source, provider, provider_ref, received_at)"
                    " SELECT gen_random_uuid(), tenant_id, contact_id, amount_cents, method,"
                    " source, provider, provider_ref, now() FROM billing_payments"
                )
            )
        await session.rollback()
        with pytest.raises(DBAPIError, match="cannot be changed"):
            await session.execute(text("DELETE FROM billing_refunds"))
        await session.rollback()
        with pytest.raises(IntegrityError, match="billing_ledger_on_account"):
            await session.execute(
                text(
                    "INSERT INTO billing_ledger (id, tenant_id, posting_id, at, kind, party,"
                    " contact_id, amount_cents) VALUES (gen_random_uuid(), :t,"
                    " gen_random_uuid(), now(), 'patient_payment', 'patient', :c, -1)"
                ),
                {"t": TENANT, "c": contact},
            )
        await session.rollback()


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
def test_a_member_does_not_refund_and_a_forged_notice_is_refused(rig: Rig) -> None:
    contact = str(uuid4())
    cash = {"contact_id": contact, "amount_cents": 500, "method": "cash", "reference": "R-1"}
    assert rig.call(MEMBER, "POST", "/payments", cash).status_code == 403
    made = rig.call(OWNER, "POST", "/payments", cash)
    assert made.status_code == 200, made.text
    refund = {"amount_cents": 100, "reason": "Asked back"}
    path = f"/payments/{made.json()['id']}/refunds"
    assert rig.call(MEMBER, "POST", path, refund).status_code == 403
    assert rig.call(OWNER, "POST", path, refund).status_code == 200
    too_much = rig.call(OWNER, "POST", path, {"amount_cents": 500, "reason": "Again"})
    assert too_much.status_code == 409
    account = rig.call(MEMBER, "GET", f"/accounts/{contact}")
    assert account.status_code == 200 and account.json()["balance_cents"] == -400
    body = json.dumps({"session_id": "nope", "state": "paid"})
    notice = rig.client.post(
        f"/api/v1/public/billing/{TENANT}/payment-events",
        content=body,
        headers={"x-payment-signature": "forged"},
    )
    assert notice.status_code == 200 and notice.json() == {"taken": False}
