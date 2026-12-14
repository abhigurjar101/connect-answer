# pyright: reportPrivateUsage=false
"""Billing remittances against PostgreSQL: a payer's payment typed from paper posted once
as ledger rows through the real modules; the database refuses the same remittance
reference twice and any change to an acknowledgement; a deposit groups what was posted;
and a member may not post payments. All names are invented."""

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from test_outreach_send_db import TENANT, _tenants

from connect.composition.billing.wiring import claim_service, pricing_service, remittance_services
from connect.composition.contacts.wiring import contact_service
from connect.composition.coverage.wiring import policy_service
from connect.composition.orders.wiring import delivery_service, order_service
from connect.hosts.api.app import create_app
from connect.modules.billing.application.remittance import ManualLine
from connect.modules.billing.domain.pricing import FeeLine
from connect.modules.billing.domain.remittance import Adjustment
from connect.modules.contacts.domain.people import Person
from connect.modules.coverage.domain.policies import Policy
from connect.modules.orders.application.service import ItemDraft, OrderDraft
from connect.platform.common.errors import ConflictError
from connect.platform.config.settings import Settings
from connect.platform.persistence.engine import dispose_engine
from testsupport import DatabaseUrls, TenantDatabases

pytestmark = [pytest.mark.integration]

OWNER = UUID("33333333-3333-4333-8333-333333333333")
MEMBER = UUID("44444444-4444-4444-8444-444444444444")
NOW = datetime(2026, 11, 26, 15, 0, tzinfo=UTC)


@pytest.mark.isolation
async def test_a_paper_payment_is_posted_once_and_deposited(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    async with tenant_dbs.session(TENANT) as session:
        pricing = pricing_service(session)
        schedule = await pricing.add_schedule(TENANT, OWNER, name="Default")
        await pricing.add_version(TENANT, OWNER, schedule.id, [FeeLine(uuid4(), "A7030", 4000)])
        added = await contact_service(session).add(
            TENANT, OWNER, Person(uuid4(), TENANT, "Riley", "Fixture", NOW, NOW, dob="1960-01-02")
        )
        assert added.contact is not None
        await policy_service(session).add(
            TENANT,
            OWNER,
            Policy(
                id=uuid4(),
                tenant_id=TENANT,
                contact_id=added.contact.id,
                level="P",
                created_at=NOW,
                updated_at=NOW,
                payer_id="P1",
                member_id="ZZT0001234",
                starts="2026-01-01",
            ),
        )
        order = await order_service(session).add(
            TENANT, OWNER, OrderDraft(contact_id=added.contact.id), [ItemDraft("A7030", 1)]
        )
        await delivery_service(session).deliver(TENANT, order.id, by=OWNER, method="pickup")
        claims = claim_service(session)
        await claims.charge_order(TENANT, order.id, by=OWNER)
        [claim] = await claims.create_claims(TENANT, order.id, by=OWNER)
        line = (await claims.view(TENANT, claim.id)).lines[0]
        remittances = remittance_services(Settings(env="local", auth_dev_bypass=False))(session)
        posted = await remittances.post_manual(
            TENANT,
            OWNER,
            reference="EOB-1",
            payer_id="P1",
            paid_on=NOW.date(),
            lines=[
                ManualLine(
                    line.id, 2500, (Adjustment("CO", "45", 1000), Adjustment("PR", "2", 500))
                )
            ],
        )
        assert posted.lines[0].status == "posted"
        view = await claims.view(TENANT, claim.id)
        assert view.balance_cents == 0
        with pytest.raises(ConflictError):
            await remittances.post_manual(
                TENANT,
                OWNER,
                reference="EOB-1",
                payer_id="P1",
                paid_on=NOW.date(),
                lines=[ManualLine(line.id, 1)],
            )
        deposit = await remittances.add_deposit(
            TENANT, OWNER, deposited_on=NOW.date(), branch_id=None
        )
        held = await remittances.put_in_deposit(TENANT, deposit.id, posted.remittance.id)
        assert held.total_cents == 2500
        await remittances.close_deposit(TENANT, OWNER, deposit.id)
        await session.commit()
    async with tenant_dbs.session(TENANT, admin=True) as session:
        kinds = (
            await session.execute(
                text("SELECT kind, party, amount_cents FROM billing_ledger ORDER BY seq")
            )
        ).all()
        assert ("payer_payment", "insurance", -2500) in kinds
        assert ("patient_share", "patient", 500) in kinds
        with pytest.raises(IntegrityError, match="billing_remittances_once"):
            await session.execute(
                text(
                    "INSERT INTO billing_remittances (id, tenant_id, reference, source, paid_on,"
                    " total_cents, status, received_at) SELECT gen_random_uuid(), tenant_id,"
                    " reference, source, paid_on, 1, 'received', now() FROM billing_remittances"
                )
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
def test_a_member_looks_at_remittances_but_does_not_post(rig: Rig) -> None:
    body = {
        "reference": "EOB-9",
        "paid_on": "2026-11-26",
        "lines": [{"claim_line_id": str(uuid4()), "paid_cents": 100}],
    }
    assert rig.call(MEMBER, "POST", "/remittances", body).status_code == 403
    assert rig.call(OWNER, "POST", "/remittances", body).status_code == 404
    listed = rig.call(MEMBER, "GET", "/remittances")
    assert listed.status_code == 200 and listed.json()["total"] == 0
    deposit = {"deposited_on": "2026-11-26"}
    assert rig.call(MEMBER, "POST", "/deposits", deposit).status_code == 403
    assert rig.call(OWNER, "POST", "/deposits", deposit).status_code == 200
    write_off = {"amount_cents": 1, "reason": "x"}
    assert rig.call(MEMBER, "POST", f"/claims/{uuid4()}/write-off", write_off).status_code == 403
