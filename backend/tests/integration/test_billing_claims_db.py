# pyright: reportPrivateUsage=false
"""Billing charges and claims against PostgreSQL: a delivered order charged once and claimed
once through the real modules; the database refuses a second charge for the same item and
month, any change to a ledger row or a claim's history, a row whose sign does not fit its
kind, a transfer that does not sum to zero and a reversal that is not exact; a claim's
diagnoses are sealed; orders refuse reopening while a claim bills the order; and a member
looks but does not make claims. All names are invented."""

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

from connect.composition.billing.wiring import claim_service, pricing_service
from connect.composition.contacts.wiring import contact_service
from connect.composition.coverage.wiring import policy_service
from connect.composition.orders.wiring import delivery_service, order_lists, order_service
from connect.composition.workflows.wiring import order_status_flow
from connect.hosts.api.app import create_app
from connect.modules.billing.domain.pricing import FeeLine
from connect.modules.contacts.domain.people import Person
from connect.modules.coverage.domain.policies import Policy
from connect.modules.orders.application.service import (
    ItemDraft,
    LineDraft,
    OrderDraft,
    OrderService,
)
from connect.modules.orders.infrastructure.repository import SqlOrderStore
from connect.platform.common.errors import ConflictError
from connect.platform.persistence.engine import dispose_engine
from testsupport import DatabaseUrls, TenantDatabases

pytestmark = [pytest.mark.integration]

OWNER = UUID("33333333-3333-4333-8333-333333333333")
MEMBER = UUID("44444444-4444-4444-8444-444444444444")
NOW = datetime(2026, 11, 26, 15, 0, tzinfo=UTC)


async def _delivered_order(session: Any) -> UUID:
    pricing = pricing_service(session)
    schedule = await pricing.add_schedule(TENANT, OWNER, name="Default")
    await pricing.add_version(TENANT, OWNER, schedule.id, [FeeLine(uuid4(), "A7030", 4000)])
    # Orders without the contact check: no contact is made here.
    orders = OrderService(
        SqlOrderStore(session), order_lists(session), flow=order_status_flow(session)
    )
    order = await orders.add(
        TENANT, OWNER, OrderDraft(contact_id=uuid4(), self_pay=True), [ItemDraft("A7030", 2)]
    )
    await delivery_service(session).deliver(TENANT, order.id, by=OWNER, method="pickup")
    return order.id


@pytest.mark.isolation
async def test_charges_and_the_ledger_are_kept_whole(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    async with tenant_dbs.session(TENANT) as session:
        order_id = await _delivered_order(session)
        claims = claim_service(session)
        run = await claims.charge_order(TENANT, order_id, by=OWNER)
        assert [(c.amount_cents, c.party) for c in run.made] == [(8000, "patient")]
        assert (await claims.charge_order(TENANT, order_id, by=OWNER)).made == ()
        rows = await claims.ledger(TENANT, contact_id=run.made[0].contact_id)
        assert [(r.kind, r.amount_cents) for r in rows] == [("charge", 8000)]
        await session.commit()
    async with tenant_dbs.session(TENANT, admin=True) as session:
        for statement in (
            "UPDATE billing_ledger SET amount_cents = 1",
            "DELETE FROM billing_ledger",
        ):
            with pytest.raises(DBAPIError, match="cannot be changed"):
                await session.execute(text(statement))
            await session.rollback()
        with pytest.raises(IntegrityError, match="billing_charges_once"):
            await session.execute(
                text(
                    "INSERT INTO billing_charges (id, tenant_id, order_id, order_item_id,"
                    " contact_id, code, units, service_from, service_to, amount_cents, party,"
                    " status, created_at)"
                    " SELECT gen_random_uuid(), tenant_id, order_id, order_item_id, contact_id,"
                    " code, units, service_from, service_to, amount_cents, party, 'open', now()"
                    " FROM billing_charges"
                )
            )
        await session.rollback()
        insert_row = (
            "INSERT INTO billing_ledger (id, tenant_id, posting_id, at, kind, party,"
            " contact_id, charge_id, amount_cents, reverses_id)"
            " SELECT gen_random_uuid(), tenant_id, :posting, now(), :kind, party, contact_id,"
            " charge_id, :amount, :reverses FROM billing_ledger LIMIT 1"
        )
        with pytest.raises(IntegrityError, match="billing_ledger_sign"):
            await session.execute(
                text(insert_row),
                {"posting": uuid4(), "kind": "patient_payment", "amount": 500, "reverses": None},
            )
        await session.rollback()
        with pytest.raises(DBAPIError, match="exact opposite"):
            original = (await session.execute(text("SELECT id FROM billing_ledger"))).scalar_one()
            await session.execute(
                text(insert_row),
                {"posting": uuid4(), "kind": "reversal", "amount": -1, "reverses": original},
            )
        await session.rollback()
        with pytest.raises(DBAPIError, match="sum to zero"):
            await session.execute(
                text(insert_row),
                {"posting": uuid4(), "kind": "unbill", "amount": 300, "reverses": None},
            )
            await session.commit()
        await session.rollback()


@pytest.mark.isolation
async def test_an_insured_order_is_claimed_with_sealed_diagnoses_and_cannot_reopen(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    async with tenant_dbs.session(TENANT) as session:
        pricing = pricing_service(session)
        schedule = await pricing.add_schedule(TENANT, OWNER, name="Payer one", payer_id="P1")
        await pricing.add_version(TENANT, OWNER, schedule.id, [FeeLine(uuid4(), "A7030", 4000)])
        added = await contact_service(session).add(
            TENANT, OWNER, Person(uuid4(), TENANT, "Riley", "Fixture", NOW, NOW, dob="1960-01-02")
        )
        assert added.contact is not None
        contact_id = added.contact.id
        await policy_service(session).add(
            TENANT,
            OWNER,
            Policy(
                id=uuid4(),
                tenant_id=TENANT,
                contact_id=contact_id,
                level="P",
                created_at=NOW,
                updated_at=NOW,
                payer_id="P1",
                member_id="ZZT0001234",
                starts="2026-01-01",
            ),
        )
        orders = order_service(session)
        order = await orders.add(
            TENANT, OWNER, OrderDraft(contact_id=contact_id), [ItemDraft("A7030", 1)]
        )
        await orders.put_medical(
            TENANT, OWNER, order.id, [LineDraft(order.items[0].id, ("G47.33",))], ""
        )
        await delivery_service(session).deliver(TENANT, order.id, by=OWNER, method="pickup")
        claims = claim_service(session)
        run = await claims.charge_order(TENANT, order.id, by=OWNER)
        assert run.made[0].party == "insurance"
        [claim] = await claims.create_claims(TENANT, order.id, by=OWNER)
        assert claim.payer_id == "P1" and claim.diagnoses == ("G47.33",)
        assert (await claims.view(TENANT, claim.id)).balance_cents == 4000
        await orders.move(TENANT, order.id, "done", by=OWNER, run_checks=False)
        with pytest.raises(ConflictError, match="claim"):
            await orders.move(
                TENANT, order.id, "open", by=OWNER, reason="Fixture", run_checks=False
            )
        await session.commit()
    async with tenant_dbs.session(TENANT, admin=True) as session:
        sealed = (
            await session.execute(text("SELECT diagnoses_sealed FROM billing_claims"))
        ).scalar_one()
        assert b"G47.33" not in bytes(sealed)
        with pytest.raises(DBAPIError, match="cannot be changed"):
            await session.execute(text("DELETE FROM billing_claim_history"))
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
def test_a_member_looks_at_claims_but_does_not_charge_or_send(rig: Rig) -> None:
    order = uuid4()
    assert rig.call(MEMBER, "POST", f"/charges/orders/{order}").status_code == 403
    assert rig.call(MEMBER, "POST", f"/claims/orders/{order}").status_code == 403
    assert rig.call(OWNER, "POST", f"/claims/orders/{order}").status_code == 404
    body = {"how": "paper"}
    assert rig.call(MEMBER, "POST", f"/claims/{uuid4()}/submit", body).status_code == 403
    listed = rig.call(MEMBER, "GET", "/claims")
    assert listed.status_code == 200 and listed.json()["total"] == 0
    assert rig.call(MEMBER, "PUT", "/settings", {"rental_cap_months": 10}).status_code == 403
    saved = rig.call(OWNER, "PUT", "/settings", {"rental_cap_months": 10})
    assert saved.status_code == 200 and saved.json()["rental_cap_months"] == 10
    checks = rig.call(MEMBER, "GET", "/scrub-checks").json()["checks"]
    assert any(c["key"] == "subscriber_id_present" for c in checks)
