"""Wave 3 H1 order entry checks against PostgreSQL (t_0102): the referring provider and PCP
kept on the order, the order entry switches and attestations stored per organization, and
every new check run through the real host facts (shown as information, never blocking).
All names and numbers are invented."""

from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from test_order_desk_db import OWNER, _contact  # pyright: ignore[reportPrivateUsage]
from test_outreach_send_db import TENANT, _tenants  # pyright: ignore[reportPrivateUsage]

from connect.composition.orders.wiring import order_entry_service, order_service
from connect.modules.orders.application.service import ItemDraft, OrderDraft
from connect.modules.orders.domain.entry import ENTRY_KEYS, EntrySwitches
from connect.platform.common.errors import ValidationError
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration]


@pytest.mark.isolation
async def test_order_entry_fields_switches_attestations_and_checks(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    reviewer = uuid4()
    async with tenant_dbs.session(TENANT) as session:
        contact = await _contact(session)
        orders = order_service(session)
        order = await orders.add(
            TENANT,
            OWNER,
            OrderDraft(
                contact_id=contact,
                order_type="CP",
                self_pay=True,
                referring_name="Dr. Referring Example",
                referring_npi="1679576722",
                pcp_name="Dr. Primary Example",
                pcp_npi="1245319599",
            ),
            [ItemDraft("E0601")],
        )
        assert (order.referring_npi, order.pcp_npi) == ("1679576722", "1245319599")

        entry = order_entry_service(session)
        # Off for every organization until switched on, and on only after a preview.
        assert await entry.switches(TENANT) == EntrySwitches(TENANT)
        proposed = EntrySwitches(TENANT, intake_validation=True)
        with pytest.raises(ValidationError):
            await entry.save(TENANT, OWNER, proposed, previewed=None)
        shown = await entry.preview(TENANT, proposed)
        saved = await entry.save(TENANT, OWNER, proposed, previewed=shown.scanned)
        assert saved.intake_validation and saved.updated_by == OWNER

        await entry.attest(TENANT, order.id, OWNER, "clinical_review", note="First look")
        await entry.attest(TENANT, order.id, reviewer, "clinical_review")
        await entry.attest(TENANT, order.id, OWNER, "disclosure", code="supplier_standards")
        kept = await entry.attestations(TENANT, order.id)
        assert sorted(a.kind for a in kept) == ["clinical_review", "clinical_review", "disclosure"]

        found = {r.key: r for r in (await orders.run_checks(TENANT, order.id)).results}
        # Every wave 3 check shown is information only, run through the real host facts.
        shown_keys = set(found) & ENTRY_KEYS
        assert "duplicate_order" in shown_keys
        assert all(found[k].severity == "information" for k in shown_keys)
        assert found["duplicate_order"].state == "passed"
        await session.commit()

    async with tenant_dbs.session(TENANT, admin=True) as session:
        row = (
            await session.execute(
                text(
                    "SELECT referring_name, pcp_npi, contract_id FROM orders_orders WHERE id = :id"
                ),
                {"id": order.id},
            )
        ).one()
        assert row == ("Dr. Referring Example", "1245319599", None)
        switches = (
            await session.execute(
                text("SELECT intake_validation, value_approval FROM orders_entry_switches")
            )
        ).one()
        assert tuple(switches) == (True, False)
        count = (
            await session.execute(
                text("SELECT count(*) FROM orders_attestations WHERE order_id = :id"),
                {"id": order.id},
            )
        ).scalar_one()
        assert count == 3
