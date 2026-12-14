# pyright: reportPrivateUsage=false
"""Compliance against PostgreSQL: a delivered order's device is monitored, usage typed from a
report is kept once per day, the usage pattern a person approved in `rules` decides met,
and the evaluation is kept with the rule version; the database refuses a second live
device for one order item, a met window without enough days, and any change to a window
or a history line; the maker's reference is sealed; and nothing is found from another
organization. All names and numbers are invented."""

from datetime import UTC, datetime, time, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError, IntegrityError
from test_outreach_send_db import OTHER, TENANT, _tenants

from connect.composition.compliance.wiring import compliance_with
from connect.composition.contacts.wiring import contact_service
from connect.composition.orders.wiring import delivery_service, order_service
from connect.composition.rules.wiring import rule_service
from connect.modules.contacts.domain.people import Person
from connect.modules.orders.application.service import ItemDraft, OrderDraft
from connect.modules.rules.domain.rules import Actor
from connect.platform.common.errors import ConflictError, NotFoundError
from connect.platform.common.time import utcnow
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration]

OWNER = UUID("33333333-3333-4333-8333-333333333333")
NOW = datetime(2026, 11, 26, 15, 0, tzinfo=UTC)
PATTERN = {"min_minutes": 240, "percent": 70, "window_days": 30, "within_days": 90}


@pytest.mark.isolation
async def test_usage_meets_an_approved_pattern(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    # Noon in New York on today's UTC date, so the rule approved today is in force there.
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
        compliance = compliance_with(session, None, None, now=lambda: noon)
        device = await compliance.monitor(
            TENANT,
            OWNER,
            contact_id=contact_id,
            order_id=order.id,
            item_code="E0601",
            setup_on=setup,
            patient_reference="PT-FIXTURE",
        )
        assert device.status == "monitoring"
        with pytest.raises(ConflictError, match="already monitored"):
            await compliance.monitor(
                TENANT,
                OWNER,
                contact_id=contact_id,
                order_id=order.id,
                item_code="E0601",
                setup_on=setup,
            )
        days = [(setup + timedelta(days=i), 300) for i in range(20)]
        assert (await compliance.record_usage(TENANT, device.id, days)).status == "monitoring"
        again = [(setup + timedelta(days=19), 300), (setup + timedelta(days=20), 241)]
        met = await compliance.record_usage(TENANT, device.id, again)
        assert met.status == "met" and met.met_on == setup + timedelta(days=29)
        assert len(await compliance.usage(TENANT, device.id, None, None)) == 21
        (latest, *_rest) = await compliance.windows(TENANT, device.id)
        assert latest.result == "met" and latest.rule_version == 1 and latest.days_met == 21
        await session.commit()
    async with tenant_dbs.session(TENANT, admin=True) as session:
        sealed = (
            await session.execute(text("SELECT patient_reference_sealed FROM compliance_devices"))
        ).scalar_one()
        assert sealed is not None and b"PT-FIXTURE" not in bytes(sealed)
        for statement, error in (
            ("UPDATE compliance_windows SET days_met = 0", "cannot be changed"),
            ("DELETE FROM compliance_device_history", "cannot be changed"),
        ):
            with pytest.raises(DBAPIError, match=error):
                await session.execute(text(statement))
            await session.rollback()
        with pytest.raises(IntegrityError, match="compliance_windows_met_enough"):
            await session.execute(
                text(
                    "INSERT INTO compliance_windows (id, tenant_id, device_id, evaluated_at,"
                    " result, window_start, window_end, days_required, days_met, inputs)"
                    " SELECT gen_random_uuid(), tenant_id, id, now(), 'met', setup_on, setup_on"
                    " + 29, 21, 3, '{}' FROM compliance_devices"
                )
            )
        await session.rollback()
        with pytest.raises(IntegrityError, match="compliance_usage_minutes"):
            await session.execute(text("UPDATE compliance_usage SET minutes = 1441"))
        await session.rollback()
    async with tenant_dbs.session(OTHER) as session:
        with pytest.raises(NotFoundError):
            await compliance_with(session, None, None).device(OTHER, device.id)
