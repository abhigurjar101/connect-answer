# pyright: reportPrivateUsage=false
"""Routes, repeating hours and yearly holidays against PostgreSQL (t_0073): series and
one-day changes are kept and read back; one change per day; a yearly holiday's next year is
added once; the calendar counts by local day; one open route per resource and day and one
live stop per appointment are refused by the database; a technician's position is sealed,
one per resource, and forgotten. All names and places are invented."""

from datetime import UTC, date, datetime, time, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from test_outreach_send_db import TENANT, _tenants

from connect.composition.scheduling.routes import route_service
from connect.composition.scheduling.wiring import scheduling_service
from connect.modules.scheduling.domain.appointments import Booker, BookingDraft
from connect.modules.scheduling.domain.calendar import Interval
from connect.modules.scheduling.domain.routes import Position, PushDevice, Route, Stop, TransferLeg
from connect.modules.scheduling.infrastructure.routes import SqlPushDevices, SqlRouteStore
from connect.platform.common.errors import ConflictError
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration]

USER = UUID("44444444-4444-4444-8444-444444444444")
ORDER = UUID("99999999-9999-4999-8999-999999999992")
# Monday 30 November 2026, 09:00 in New York (UTC-5).
MONDAY_9 = datetime(2026, 11, 30, 14, 0, tzinfo=UTC)
MONDAY = date(2026, 11, 30)
PERSON = Booker(origin="person", user_id=USER)


async def test_hours_series_changes_holidays_and_calendar_are_kept(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    async with tenant_dbs.session(TENANT) as session:
        scheduling = scheduling_service(session)
        tech = await scheduling.add_resource(
            TENANT, name="Tech Able", kind="person", branch_id=None, user_id=USER, feed_ref="D-1"
        )
        week = [Interval(d, time(8), time(18)) for d in range(5)]
        await scheduling.set_week(TENANT, "resource", tech.id, week)
        rule, _ = await scheduling.add_hour_rule(
            TENANT,
            USER,
            "resource",
            tech.id,
            starts_on=MONDAY,
            intervals=[Interval(d, time(9), time(15)) for d in range(5)],
            every_weeks=2,
        )
        await scheduling.add_hour_exception(
            TENANT, USER, "resource", tech.id, day=MONDAY, stretches=[], reason="Course"
        )
        await scheduling.add_hour_exception(
            TENANT,
            USER,
            "resource",
            tech.id,
            day=MONDAY,
            stretches=[(time(12), time(16))],
            reason="Half day",
        )
        await scheduling.book(
            TENANT,
            BookingDraft(
                record_type="order",
                record_id=ORDER,
                order_id=ORDER,
                starts_at=MONDAY_9 + timedelta(hours=4),
                ends_at=MONDAY_9 + timedelta(hours=5),
                mode="delivery",
                resource_id=tech.id,
                address="1 Fixture Lane",
            ),
            PERSON,
        )
        start = datetime(2026, 12, 25, 5, tzinfo=UTC)
        await scheduling.add_block(
            TENANT,
            USER,
            kind="holiday",
            starts_at=start - timedelta(days=366),
            ends_at=start - timedelta(days=365),
            reason="Winter holiday",
            yearly=True,
        )
        await session.commit()
    async with tenant_dbs.session(TENANT) as session:
        scheduling = scheduling_service(session)
        rules = await scheduling.hour_rules(TENANT, "resource", tech.id)
        assert [(r.id, r.every_weeks) for r in rules] == [(rule.id, 2)]
        changes = await scheduling.hour_exceptions(TENANT, "resource", tech.id, MONDAY, MONDAY)
        assert [c.reason for c in changes] == ["Half day"]
        assert (await scheduling.resource(TENANT, tech.id)).feed_ref == "D-1"
        series = [
            b
            for b in await scheduling_service(session).blocks(
                TENANT, start - timedelta(days=400), start + timedelta(days=400)
            )
            if b.yearly
        ]
        assert len(series) >= 2
        assert await scheduling.roll_yearly(TENANT) == 0
        zone_name, counts = await scheduling.calendar(
            TENANT, first_day=MONDAY, last_day=MONDAY + timedelta(days=6)
        )
        assert zone_name == "America/New_York" and counts == [(MONDAY, "booked", 1)]


async def test_routes_stops_and_positions_in_the_database(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    now = datetime.now(UTC)
    async with tenant_dbs.session(TENANT) as session:
        scheduling = scheduling_service(session)
        tech = await scheduling.add_resource(
            TENANT, name="Tech Able", kind="person", branch_id=None, user_id=USER
        )
        week = [Interval(d, time(8), time(18)) for d in range(5)]
        await scheduling.set_week(TENANT, "resource", tech.id, week)
        booked = await scheduling.book(
            TENANT,
            BookingDraft(
                record_type="order",
                record_id=ORDER,
                order_id=ORDER,
                starts_at=MONDAY_9,
                ends_at=MONDAY_9 + timedelta(hours=1),
                mode="delivery",
                resource_id=tech.id,
                address="2 Fixture Lane",
            ),
            PERSON,
        )
        routes = route_service(session)
        route = await routes.plan(TENANT, USER, MONDAY, tech.id)
        view = await routes.add_stops(TENANT, USER, route.id, [booked.id])
        assert [v.stop.appointment_id for v in view.stops] == [booked.id]
        assert await routes.queue(TENANT, MONDAY) == []
        await session.commit()

    async with tenant_dbs.session(TENANT) as session:
        store = SqlRouteStore(session)
        with pytest.raises(ConflictError):
            await store.add_route(
                Route(
                    id=uuid4(),
                    tenant_id=TENANT,
                    day=MONDAY,
                    resource_id=tech.id,
                    status="planned",
                    created_at=now,
                    updated_at=now,
                )
            )
        with pytest.raises(ConflictError):
            await store.add_stop(
                Stop(
                    id=uuid4(),
                    tenant_id=TENANT,
                    route_id=route.id,
                    appointment_id=booked.id,
                    position=2,
                    status="waiting",
                    created_at=now,
                    updated_at=now,
                )
            )
        for latitude in (39.1, 39.2):
            await store.save_position(
                Position(
                    tenant_id=TENANT,
                    resource_id=tech.id,
                    user_id=USER,
                    route_id=route.id,
                    latitude=latitude,
                    longitude=-95.3,
                    reported_at=now - timedelta(hours=13),
                    accuracy_m=10,
                )
            )
        found = await store.positions(TENANT)
        assert [(p.latitude, p.longitude, p.accuracy_m) for p in found] == [(39.2, -95.3, 10)]
        await session.commit()

    async with tenant_dbs.session(TENANT, admin=True) as session:
        raw = (
            await session.execute(text("SELECT place_sealed FROM scheduling_positions"))
        ).scalar()
        assert raw is not None and b"39.2" not in bytes(raw)

    async with tenant_dbs.session(TENANT) as session:
        assert await route_service(session).forget_positions(TENANT) == 1
        assert await SqlRouteStore(session).positions(TENANT) == []
        await session.commit()


async def test_transfer_stops_and_push_devices_in_the_database(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    """t_0078: a transfer leg is a stop with no appointment, once per leg while open; a stop
    is an appointment or a transfer leg, never both; phones are one row per token."""
    _tenants(admin_engine, tenant_dbs)
    now = datetime.now(UTC)
    transfer = uuid4()
    other_user = uuid4()
    async with tenant_dbs.session(TENANT) as session:
        tech = await scheduling_service(session).add_resource(
            TENANT, name="Tech Able", kind="person", branch_id=None, user_id=USER
        )
        route = await route_service(session).plan(TENANT, USER, MONDAY, tech.id)
        store = SqlRouteStore(session)

        def leg(position: int, which: TransferLeg) -> Stop:
            return Stop(
                id=uuid4(),
                tenant_id=TENANT,
                route_id=route.id,
                appointment_id=None,
                transfer_id=transfer,
                leg=which,
                position=position,
                status="waiting",
                created_at=now,
                updated_at=now,
            )

        await store.add_stop(leg(1, "pickup"))
        await store.add_stop(leg(2, "drop"))
        found = await store.transfer_stops_of(TENANT, [transfer])
        assert sorted(s.leg or "" for s in found) == ["drop", "pickup"]
        await session.commit()
        with pytest.raises(ConflictError):
            await store.add_stop(leg(3, "pickup"))
        await session.rollback()

    async with tenant_dbs.session(TENANT, admin=True) as session:
        with pytest.raises(IntegrityError, match="scheduling_route_stops_kind"):
            await session.execute(
                text(
                    "INSERT INTO scheduling_route_stops (id, tenant_id, route_id, position,"
                    " status, created_at, updated_at) VALUES (:id, :t, :r, 9, 'waiting', now(),"
                    " now())"
                ),
                {"id": uuid4(), "t": TENANT, "r": route.id},
            )

    async with tenant_dbs.session(TENANT) as session:
        phones = SqlPushDevices(session)

        def phone(token: str, user: UUID, minutes: int) -> PushDevice:
            at = now - timedelta(minutes=minutes)
            return PushDevice(
                id=uuid4(),
                tenant_id=TENANT,
                user_id=user,
                token=token,
                platform="android",
                created_at=at,
                last_seen_at=at,
            )

        for n in range(3):
            await phones.register(phone(f"ExponentPushToken[phone-{n}xx]", USER, 10 - n), keep=2)
        mine = await phones.devices(TENANT, USER)
        assert [d.token for d in mine] == [
            "ExponentPushToken[phone-2xx]",
            "ExponentPushToken[phone-1xx]",
        ]
        # The phone changes hands: the same token now belongs to the other person.
        await phones.register(phone("ExponentPushToken[phone-2xx]", other_user, 0), keep=2)
        assert [d.token for d in await phones.devices(TENANT, USER)] == [
            "ExponentPushToken[phone-1xx]"
        ]
        assert not await phones.forget(TENANT, "ExponentPushToken[phone-2xx]", user_id=USER)
        assert await phones.forget(TENANT, "ExponentPushToken[phone-2xx]")
        await session.commit()
