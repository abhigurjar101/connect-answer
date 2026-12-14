# pyright: reportPrivateUsage=false
"""The old dashboard's other buckets, its filter and the grid facts against PostgreSQL
(t_0084): the therapy indexes kept, each bucket's query, the facts read from orders,
coverage, scheduling and the work queue, and "Mark as Long Term". All names and numbers
are invented."""

from datetime import UTC, datetime, time, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy.engine import Engine
from test_outreach_send_db import TENANT, _tenants

from connect.composition.compliance.wiring import compliance_with
from connect.composition.contacts.wiring import contact_service
from connect.composition.orders.wiring import delivery_service, order_service
from connect.composition.rules.wiring import rule_service
from connect.integrations.usage.fake import FakeUsageData
from connect.modules.compliance.domain.devices import DEVICE_ISSUES
from connect.modules.contacts.domain.people import Person
from connect.modules.directory.infrastructure.models import DirectoryPlaceRow
from connect.modules.orders.application.service import ItemDraft, OrderDraft
from connect.modules.orders.domain.details import OrderDetails
from connect.modules.orders.infrastructure.desk import SqlDeskStore
from connect.modules.rules.domain.rules import Actor
from connect.platform.common.time import utcnow
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration]

OWNER = UUID("33333333-3333-4333-8333-333333333333")
NOW = datetime(2026, 11, 26, 15, 0, tzinfo=UTC)
PATTERN = {"min_minutes": 240, "percent": 70, "window_days": 30, "within_days": 90}


@pytest.mark.isolation
async def test_the_other_buckets_and_the_grid_facts(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    noon = datetime.combine(utcnow().date(), time(17, 0), UTC)
    setup = noon.date() - timedelta(days=40)
    async with tenant_dbs.session(TENANT) as session:
        added = await contact_service(session).add(
            TENANT, OWNER, Person(uuid4(), TENANT, "Riley", "Fixture", NOW, NOW, dob="1960-01-02")
        )
        assert added.contact is not None
        order = await order_service(session).add(
            TENANT,
            OWNER,
            OrderDraft(
                contact_id=added.contact.id,
                self_pay=True,
                prescriber_name="Dr. Invented",
                prescriber_npi="1234567893",
            ),
            [ItemDraft("E0601")],
        )
        await delivery_service(session).deliver(TENANT, order.id, by=OWNER, method="pickup")
        await rule_service(session).approve_now(
            TENANT, Actor.person(OWNER), "compliance", "usage_pattern", {}, PATTERN
        )
        compliance = compliance_with(session, None, FakeUsageData(), now=lambda: noon)
        device = await compliance.monitor(
            TENANT,
            OWNER,
            contact_id=added.contact.id,
            order_id=order.id,
            item_code="E0601",
            setup_on=setup,
            patient_reference="PT-FIXTURE",
        )
        await compliance.fetch(TENANT)
        therapy = await compliance.therapy(TENANT, device.id, setup, setup)
        assert therapy[0].central_ai is not None and therapy[0].rera_index is not None

        found = {
            issue: (await compliance.devices(TENANT, issue=issue))[1] for issue in DEVICE_ISSUES
        }
        assert found["ad_hoc"] == 0 and found["no_data"] == 0
        therapy_issue = found["therapy"] or found["ahi"] or found["central_apnea"]
        assert found["no_issue"] == (0 if therapy_issue else 1)

        assert (await compliance.devices(TENANT, prescriber_npi="1234567893"))[1] == 1
        assert (await compliance.devices(TENANT, prescriber_npi="1111111111"))[1] == 0
        place = uuid4()
        session.add(
            DirectoryPlaceRow(
                id=place,
                tenant_id=TENANT,
                name="Sample Care Home",
                source="person",
                created_at=NOW,
                updated_at=NOW,
            )
        )
        await SqlDeskStore(session).save_details(
            OrderDetails(
                TENANT,
                order.id,
                {"facility_id": str(place), "primary_marketing_id": str(OWNER), "stat": "Yes"},
            )
        )
        [(kept, facts, window, days)] = await compliance.device_facts(TENANT, [device.id])
        assert kept.id == device.id and facts.prescriber_name == "Dr. Invented"
        assert facts.primary_payer == "" and window is not None and days >= 30
        assert (facts.facility, facts.marketing_rep_id, facts.stat) == (
            "Sample Care Home",
            OWNER,
            "Yes",
        )
        assert facts.referral_source == ""
        choices = await compliance.filter_choices(TENANT)
        assert [f.prescriber_npi for _d, f in choices] == ["1234567893"]

        status = (await compliance.device(TENANT, device.id)).status
        if status == "met" and kept.long_term_since is None:
            marked = await compliance.mark_long_term(TENANT, OWNER, device.id)
            assert marked.long_term_since is not None
            assert (await compliance.devices(TENANT, issue="long_term"))[1] == 1
        await session.commit()
