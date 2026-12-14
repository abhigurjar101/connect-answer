# pyright: reportPrivateUsage=false
"""The work around a monitored device against PostgreSQL (t_0078): therapy detail fetched
from the local fake maker, the settings kept, notes, follow-ups, a report read and
accepted, an order made from compliance through orders' own service (once, its source
"compliance"), a long-term check that is never changed, error and out of the bucket, the
counts, and a second trial linked to the first. All names and numbers are invented."""

from datetime import UTC, date, datetime, time, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from test_outreach_send_db import TENANT, _tenants

from connect.composition.compliance.wiring import ComplianceOrderMaker, compliance_with
from connect.composition.contacts.wiring import contact_service
from connect.composition.orders.wiring import delivery_service, order_service
from connect.composition.rules.wiring import rule_service
from connect.integrations.usage.fake import FakeUsageData
from connect.modules.compliance.application.ports import ComplianceOrderDraft
from connect.modules.compliance.domain.work import LongTermCheck, ProposedDay
from connect.modules.compliance.tests.fakes import MemoryFiles, ScriptedReader
from connect.modules.contacts.domain.people import Person
from connect.modules.orders.application.service import ItemDraft, OrderDraft
from connect.modules.rules.domain.rules import Actor
from connect.platform.common.time import utcnow
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration]

OWNER = UUID("33333333-3333-4333-8333-333333333333")
NOW = datetime(2026, 11, 26, 15, 0, tzinfo=UTC)
PATTERN = {"min_minutes": 240, "percent": 70, "window_days": 30, "within_days": 90}


@pytest.mark.isolation
async def test_the_work_around_a_device_is_kept(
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
        contact_id = added.contact.id
        order = await order_service(session).add(
            TENANT, OWNER, OrderDraft(contact_id=contact_id, self_pay=True), [ItemDraft("E0601")]
        )
        await delivery_service(session).deliver(TENANT, order.id, by=OWNER, method="pickup")
        await rule_service(session).approve_now(
            TENANT, Actor.person(OWNER), "compliance", "usage_pattern", {}, PATTERN
        )
        reader = ScriptedReader([[ProposedDay(setup + timedelta(days=1), 300, 1, "q")]])
        compliance = compliance_with(
            session, None, FakeUsageData(), now=lambda: noon, files=MemoryFiles(), reader=reader
        )
        await compliance.save_settings(
            TENANT,
            OWNER,
            coaching=False,
            alerts=True,
            follow_up_days={"monitoring": 5},
            met_order_codes=["a7034"],
            long_term=True,
            long_term_every_days=30,
        )
        kept = await compliance.settings(TENANT)
        assert kept.follow_up_days == {"monitoring": 5} and kept.met_order_codes == ("A7034",)
        device = await compliance.monitor(
            TENANT,
            OWNER,
            contact_id=contact_id,
            order_id=order.id,
            item_code="E0601",
            setup_on=setup,
            patient_reference="PT-FIXTURE",
        )
        assert device.device_reference and device.maker == "default"
        assert await compliance.fetch(TENANT) == 40
        therapy = await compliance.therapy(TENANT, device.id, setup, setup + timedelta(days=2))
        assert len(therapy) == 3 and len(therapy[0].hourly) == 24 and therapy[0].ahi is not None

        note = await compliance.add_note(TENANT, OWNER, device.id, "Called")
        await compliance.close_note(TENANT, OWNER, note.id)
        assert not (await compliance.notes(TENANT, device.id))[0].open
        follow_ups, total = await compliance.follow_ups(TENANT, device_id=device.id)
        assert total >= 1 and follow_ups[0].origin == "schedule"

        report = await compliance.add_report(
            TENANT, OWNER, device.id, data=b"%PDF", content_type="application/pdf"
        )
        assert report.read_status == "proposed"
        accepted = await compliance.accept_report(
            TENANT, OWNER, report.id, [(setup + timedelta(days=1), 280)]
        )
        assert accepted.read_status == "accepted"

        after = await compliance.record_usage(
            TENANT, device.id, [(setup + timedelta(days=i), 300) for i in range(21)]
        )
        assert after.status == "met" and after.long_term_since is not None
        made = await compliance.make_order(TENANT, OWNER, device.id)
        assert made.met_order_id is not None
        again = await ComplianceOrderMaker(session).create(
            TENANT,
            ComplianceOrderDraft(order_id=made.met_order_id, contact_id=contact_id, codes=("X",)),
        )
        assert again == made.met_order_id
        made_order = await order_service(session).get(TENANT, made.met_order_id)
        assert made_order is not None and made_order.source == "compliance"
        assert made_order.codes == frozenset({"A7034"})
        await session.commit()

    async with tenant_dbs.session(TENANT) as session:
        compliance = compliance_with(session, None, FakeUsageData(), now=lambda: noon)
        store = compliance._store
        await store.add_check(
            LongTermCheck(
                id=uuid4(),
                tenant_id=TENANT,
                device_id=device.id,
                period_start=date(2026, 1, 1),
                period_end=date(2026, 1, 30),
                checked_at=noon,
                result="low",
                days_known=10,
                days_counting=5,
                days_required=21,
                min_minutes=240,
            )
        )
        wrong = await compliance.to_error(TENANT, OWNER, device.id, "Wrong serial")
        assert wrong.status == "error"
        counts = await compliance.counts(TENANT)
        assert counts["error"] == 1 and counts["reports_to_review"] == 0
        await compliance.restore(TENANT, OWNER, device.id)
        await compliance.remove(TENANT, OWNER, device.id, "Open order")
        assert (await compliance.counts(TENANT))["removed"] == 1
        await session.commit()

    async with tenant_dbs.session(TENANT, admin=True) as session:
        with pytest.raises(DBAPIError, match="cannot be changed"):
            await session.execute(text("UPDATE compliance_long_term_checks SET days_known = 0"))
        await session.rollback()
