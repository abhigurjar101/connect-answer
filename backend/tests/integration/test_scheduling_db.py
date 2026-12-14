# pyright: reportPrivateUsage=false
"""Scheduling against PostgreSQL: t_0031 renames Intake's setup times and keeps their sealed
addresses bound where they were written; the database itself refuses two holds on one seat
at overlapping times and a seat past the capacity; Intake keeps asking for, confirming and
listing setups through its store; the order checks see an order's appointments; and over
HTTP a member books and moves an appointment but may not change the settings, and nothing
of one organization is found from another. All names are invented."""

from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime, time, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, pool, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from test_outreach_send_db import OTHER, TENANT, _tenants

from connect.composition.intake.wiring import intake_store
from connect.composition.scheduling.wiring import OrderSchedule, scheduling_service
from connect.hosts.api.app import create_app
from connect.modules.intake.domain.setup import Appointment as IntakeAppointment
from connect.modules.scheduling.domain.appointments import Booker, BookingDraft
from connect.modules.scheduling.domain.calendar import Interval
from connect.platform.common.errors import ConflictError, NotFoundError
from connect.platform.persistence import migrations
from connect.platform.persistence.engine import dispose_engine
from connect.platform.persistence.field_keys import field_cipher
from connect.platform.security.field_crypto import place
from testsupport import (
    DatabaseUrls,
    TenantDatabases,
    drop_database,
    recreate_database,
    with_database,
)

pytestmark = [pytest.mark.integration]

OWNER = UUID("33333333-3333-4333-8333-333333333333")
MEMBER = UUID("44444444-4444-4444-8444-444444444444")
FAX = UUID("55555555-5555-4555-8555-555555555551")
CASE = UUID("66666666-6666-4666-8666-666666666661")
SETUP = UUID("77777777-7777-4777-8777-777777777771")
PATIENT = UUID("88888888-8888-4888-8888-888888888881")
ORDER = UUID("99999999-9999-4999-8999-999999999991")
# Monday 30 November 2026, 09:00 in New York (UTC-5).
MONDAY_9 = datetime(2026, 11, 30, 14, 0, tzinfo=UTC)
PERSON = Booker(origin="person", user_id=MEMBER)


@pytest.mark.migration
def test_t_0031_renames_intake_setup_times(database_urls: DatabaseUrls) -> None:
    name = f"{database_urls.prefix}_sch_t0031"
    recreate_database(database_urls.server, name)
    url = with_database(database_urls.server, name)
    try:
        migrations.upgrade("tenant", url, "t_0030")
        engine = create_engine(url, poolclass=pool.NullPool)
        values = {
            "tenant": TENANT,
            "fax": FAX,
            "case": CASE,
            "setup": SETUP,
            "patient": PATIENT,
            "order": ORDER,
            "at": MONDAY_9,
        }
        with engine.begin() as connection:
            for statement in (
                "INSERT INTO intake_faxes (id, tenant_id, source, received_at, state, document_id)"
                " VALUES (:fax, :tenant, 'upload', now(), 'sorted', :fax)",
                "INSERT INTO intake_cases (id, tenant_id, fax_id, number, part, kind, documents,"
                " stage, state, marks, missing, created_at, updated_at, patient_id, order_id)"
                " VALUES (:case, :tenant, :fax, 'IN-000001', 1, 'new_order', '[]', 'patient',"
                " 'needs_person', '[]', '[]', now(), now(), :patient, :order)",
                "INSERT INTO intake_appointments (id, tenant_id, case_id, kind, starts_at,"
                " ends_at, status, reminder, address_sealed, requested_at) VALUES (:setup,"
                " :tenant, :case, 'home', :at, :at + interval '2 hours', 'requested', true,"
                " 'x', :at - interval '3 days')",
            ):
                connection.execute(text(statement), values)
        migrations.upgrade("tenant", url, "t_0031")
        with engine.connect() as connection:
            assert (
                connection.execute(text("SELECT to_regclass('intake_appointments')")).scalar()
                is None
            )
            row = connection.execute(
                text(
                    "SELECT record_type, record_id, order_id, contact_id, mode, purpose, status,"
                    " time_zone, notify, booked_origin, booked_by_module, source, legacy_id,"
                    " held_until FROM scheduling_appointments"
                )
            ).one()
            assert tuple(row) == (
                "intake_case",
                CASE,
                ORDER,
                PATIENT,
                "delivery",
                "setup",
                "requested",
                "America/New_York",
                False,
                "public_link",
                "intake",
                "intake",
                None,
                None,
            )
            history = connection.execute(
                text("SELECT from_status, to_status, origin FROM scheduling_appointment_history")
            ).one()
            assert tuple(history) == (None, "requested", "public_link")
            keys = connection.execute(
                text(
                    "SELECT conname FROM pg_constraint WHERE contype = 'f'"
                    " AND conrelid = 'scheduling_appointments'::regclass"
                )
            ).scalars()
            assert not any(k.startswith("intake_") for k in keys)
            names = connection.execute(
                text(
                    "SELECT conname FROM pg_constraint"
                    " WHERE conrelid = 'scheduling_appointments'::regclass"
                )
            ).scalars()
            assert "scheduling_appointments_no_double_booking" in set(names)
        engine.dispose()
    finally:
        drop_database(database_urls.server, name)


async def _resource(tenant_dbs: TenantDatabases, capacity: int = 1) -> UUID:
    async with tenant_dbs.session(TENANT) as session:
        scheduling = scheduling_service(session)
        resource = await scheduling.add_resource(
            TENANT, name="Van one", kind="vehicle", branch_id=None, capacity=capacity
        )
        week = [Interval(d, time(8), time(18)) for d in range(5)]
        await scheduling.set_week(TENANT, "resource", resource.id, week)
        await session.commit()
        return resource.id


def _draft(resource_id: UUID | None, start: datetime = MONDAY_9) -> BookingDraft:
    return BookingDraft(
        record_type="order",
        record_id=ORDER,
        order_id=ORDER,
        starts_at=start,
        ends_at=start + timedelta(hours=1),
        mode="delivery",
        resource_id=resource_id,
        address="1 Fixture Lane",
    )


@pytest.mark.isolation
async def test_the_database_refuses_a_seat_held_twice(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    resource_id = await _resource(tenant_dbs)
    async with tenant_dbs.session(TENANT) as session:
        scheduling = scheduling_service(session)
        booked = await scheduling.book(TENANT, _draft(resource_id), PERSON)
        assert booked.seat == 1 and booked.time_zone == "America/New_York"
        await session.commit()
    async with tenant_dbs.session(TENANT, admin=True) as session:
        copy = (
            "INSERT INTO scheduling_appointments (id, tenant_id, record_type, record_id, mode,"
            " resource_id, seat, held_until, starts_at, ends_at, time_zone, status, booked_origin,"
            " created_at, updated_at, source) VALUES (:id, :tenant, 'order', :order, 'delivery',"
            " :resource, :seat, :until, :start, :until, 'UTC', 'booked', 'person', now(), now(),"
            " 'person')"
        )
        overlapping: dict[str, Any] = {
            "id": uuid4(),
            "tenant": TENANT,
            "order": ORDER,
            "resource": resource_id,
            "seat": 1,
            "start": MONDAY_9 + timedelta(minutes=30),
            "until": MONDAY_9 + timedelta(minutes=90),
        }
        with pytest.raises(IntegrityError, match="no_double_booking"):
            await session.execute(text(copy), overlapping)
        await session.rollback()
        with pytest.raises(IntegrityError, match="capacity"):
            await session.execute(text(copy), {**overlapping, "seat": 2})
        await session.rollback()
        # Touching end to start is allowed.
        await session.execute(
            text(copy),
            {
                **overlapping,
                "start": MONDAY_9 + timedelta(hours=1),
                "until": MONDAY_9 + timedelta(hours=2),
            },
        )
        await session.rollback()
    async with tenant_dbs.session(TENANT) as session:
        scheduling = scheduling_service(session)
        with pytest.raises(ConflictError):
            await scheduling.book(
                TENANT, _draft(resource_id, MONDAY_9 + timedelta(minutes=30)), PERSON
            )
        cancelled = await scheduling.move(TENANT, booked.id, "cancelled", PERSON, "Fixture")
        assert cancelled.held_until is None
        again = await scheduling.book(TENANT, _draft(resource_id), PERSON)
        assert again.seat == 1
        await session.commit()
    async with tenant_dbs.session(TENANT, admin=True) as session:
        sealed = (
            await session.execute(
                text("SELECT address_sealed FROM scheduling_appointments WHERE id = :id"),
                {"id": again.id},
            )
        ).scalar_one()
        assert b"Fixture" not in bytes(sealed)
        cipher = await field_cipher(session)
        assert (
            cipher.open(bytes(sealed), place("scheduling_appointments", "address", again.id))
            == "1 Fixture Lane"
        )
    async with tenant_dbs.session(OTHER) as session:
        with pytest.raises(NotFoundError):
            await scheduling_service(session).appointment(OTHER, again.id)


@pytest.mark.isolation
async def test_intake_setups_are_kept_by_scheduling_and_seen_by_the_order_checks(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    setup = IntakeAppointment(
        id=uuid4(),
        tenant_id=TENANT,
        case_id=CASE,
        kind="home",
        starts_at=MONDAY_9,
        ends_at=MONDAY_9 + timedelta(hours=2),
        status="requested",
        requested_at=MONDAY_9 - timedelta(days=2),
        reminder=True,
        address="12 Example Street",
        contact_id=PATIENT,
        order_id=ORDER,
    )
    async with tenant_dbs.session(TENANT) as session:
        store = intake_store(session)
        await store.add_appointment(setup)
        assert await store.appointments(TENANT, CASE) == [setup]
        assert await store.taken_slots(TENANT, MONDAY_9, MONDAY_9 + timedelta(minutes=1)) == [
            MONDAY_9
        ]
        assert not await OrderSchedule(session).appointment_booked(TENANT, ORDER)
        await store.save_appointment(
            replace(setup, status="confirmed", decided_by=MEMBER, decided_at=MONDAY_9)
        )
        [kept] = await store.appointments(TENANT, CASE)
        assert (kept.status, kept.decided_by, kept.address) == ("confirmed", MEMBER, setup.address)
        assert await OrderSchedule(session).delivery_booked(TENANT, ORDER)
        history = await scheduling_service(session).history(TENANT, setup.id)
        assert [(m.to_status, m.origin, m.by_module) for m in history] == [
            ("requested", "public_link", "intake"),
            ("confirmed", "person", "intake"),
        ]
        await session.commit()
    async with tenant_dbs.session(TENANT, admin=True) as session:
        sealed = (
            await session.execute(
                text("SELECT address_sealed FROM scheduling_appointments WHERE id = :id"),
                {"id": setup.id},
            )
        ).scalar_one()
        cipher = await field_cipher(session)
        # Still bound to where Intake first sealed setup addresses.
        assert cipher.open(bytes(sealed), place("intake_appointments", "address", setup.id)) == (
            "12 Example Street"
        )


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
            method, f"/api/v1/tenants/{TENANT}/scheduling{path}", json=body, headers=headers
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
            {"id": TENANT, "now": MONDAY_9},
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
def test_a_member_books_and_moves_but_an_owner_keeps_the_settings(rig: Rig) -> None:
    resource = {"name": "Room one", "kind": "room"}
    assert rig.call(MEMBER, "POST", "/resources", resource).status_code == 403
    made = rig.call(OWNER, "POST", "/resources", resource)
    assert made.status_code == 200, made.text
    resource_id = made.json()["id"]
    week = [{"weekday": d, "starts": "08:00", "ends": "18:00"} for d in range(5)]
    assert (
        rig.call(OWNER, "PUT", f"/resources/{resource_id}/hours", {"intervals": week}).status_code
        == 200
    )
    kind = rig.call(
        OWNER,
        "POST",
        "/types",
        {
            "code": "VISIT",
            "name": "Visit",
            "minutes": 30,
            "resource_kinds": ["room"],
            "mode": "in_person",
        },
    ).json()
    body = {
        "record_type": "contact",
        "record_id": str(uuid4()),
        "type_id": kind["id"],
        "starts_at": "2026-11-30T10:00:00",
        "resource_id": resource_id,
    }
    booked = rig.call(MEMBER, "POST", "/appointments", body)
    assert booked.status_code == 200, booked.text
    assert "legacy_id" not in booked.json() and booked.json()["local_starts"] == "2026-11-30T10:00"
    assert rig.call(MEMBER, "POST", "/appointments", body).status_code == 409
    path = f"/appointments/{booked.json()['id']}"
    assert (
        rig.call(MEMBER, "POST", f"{path}/status", {"to": "no_show", "reason": "Fixture"}).json()[
            "status"
        ]
        == "no_show"
    )
    assert rig.call(MEMBER, "GET", "/appointments").json()["total"] == 1
    assert rig.call(MEMBER, "GET", f"/appointments/{uuid4()}").status_code == 404
    assert (
        rig.call(
            MEMBER,
            "PUT",
            "/settings",
            {"reminder_hours": 1, "confirm_alert_hours": 1, "send_confirmations": True},
        ).status_code
        == 403
    )
