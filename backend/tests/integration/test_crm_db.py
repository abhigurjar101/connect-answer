# pyright: reportPrivateUsage=false
"""The CRM against PostgreSQL, wired to the real directory, orders, work queue and
scheduling: an account per directory record, its status moves with history, referral
counts read from orders by NPI (a place counting its people's), activities with a
follow-up task, a visit plan whose stop is visited or skipped, goals with progress, the
"gone quiet" job raising one "Needs you" item, the database refusing changes to an
activity or a history line, and nothing found from another organization. All names and
numbers are invented."""

from datetime import UTC, date, datetime, time, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession
from test_outreach_send_db import OTHER, TENANT, _tenants

from connect.composition.contacts.wiring import contact_service
from connect.composition.crm.wiring import crm_with
from connect.composition.directory.wiring import directory_service
from connect.composition.orders.wiring import order_service
from connect.composition.workqueue.wiring import workqueue_service
from connect.modules.contacts.domain.people import Person as ContactPerson
from connect.modules.directory.domain.entries import Person, Place, npi_valid
from connect.modules.orders.application.service import ItemDraft, OrderDraft
from connect.modules.orders.infrastructure.reports import period_starts
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError
from connect.platform.common.time import utcnow
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration]

OWNER = UUID("33333333-3333-4333-8333-333333333333")
STRANGER = UUID("44444444-4444-4444-8444-444444444444")
NOW = datetime(2026, 11, 26, 15, 0, tzinfo=UTC)


def _npi(first_nine: str) -> str:
    return next(first_nine + d for d in "0123456789" if npi_valid(first_nine + d))


async def _member(tenant_dbs: TenantDatabases, user_id: UUID, role: str = "owner") -> None:
    """One of the organization's people, in its own database."""
    async with tenant_dbs.session(TENANT, admin=True) as session:
        await session.execute(
            text(
                "INSERT INTO app_user (id, email, full_name, email_verified_at, created_at,"
                " updated_at) VALUES (:id, :email, 'Rep', now(), now(), now())"
            ),
            {"id": user_id, "email": f"{user_id.hex[:8]}@example.test"},
        )
        await session.execute(
            text(
                "INSERT INTO user_role (id, tenant_id, user_id, role, created_at)"
                " VALUES (:id, :tenant, :user, :role, now())"
            ),
            {"id": uuid4(), "tenant": TENANT, "user": user_id, "role": role},
        )
        await session.commit()


async def _order(session: AsyncSession, contact_id: UUID, npi: str) -> None:
    await order_service(session).add(
        TENANT,
        OWNER,
        OrderDraft(contact_id=contact_id, self_pay=True, prescriber_npi=npi),
        [ItemDraft("A4604")],
    )


def test_period_starts() -> None:
    assert period_starts(date(2026, 11, 25), date(2026, 12, 2), "week") == [
        date(2026, 11, 23),
        date(2026, 11, 30),
    ]
    assert period_starts(date(2026, 11, 15), date(2027, 1, 1), "month") == [
        date(2026, 11, 1),
        date(2026, 12, 1),
        date(2027, 1, 1),
    ]


@pytest.mark.isolation
async def test_accounts_referrals_visits_and_quiet(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    today = utcnow().date()
    doctor_npi, colleague_npi = _npi("123456789"), _npi("223456789")
    await _member(tenant_dbs, OWNER)
    async with tenant_dbs.session(TENANT) as session:
        directory = directory_service(session)
        doctor = await directory.add_person(
            TENANT, OWNER, Person(uuid4(), TENANT, "Avery", "Sample", NOW, NOW, npi=doctor_npi)
        )
        colleague = await directory.add_person(
            TENANT, OWNER, Person(uuid4(), TENANT, "Jordan", "Fixture", NOW, NOW, npi=colleague_npi)
        )
        clinic = await directory.add_place(
            TENANT, OWNER, Place(uuid4(), TENANT, "Fixture Clinic", NOW, NOW)
        )
        added = await contact_service(session).add(
            TENANT,
            OWNER,
            ContactPerson(uuid4(), TENANT, "Riley", "Fixture", NOW, NOW, dob="1960-01-02"),
        )
        assert added.contact is not None
        for npi in (doctor_npi, doctor_npi, colleague_npi):
            await _order(session, added.contact.id, npi)

        crm = crm_with(session)
        person = await crm.add_account(
            TENANT,
            OWNER,
            directory_kind="person",
            directory_id=doctor.id,
            owner_user_id=OWNER,
            territory="North",
        )
        assert person.name == "Avery Sample" and person.account.status == "prospect"
        with pytest.raises(ConflictError, match="already has an account"):
            await crm.add_account(TENANT, OWNER, directory_kind="person", directory_id=doctor.id)
        with pytest.raises(ValidationError, match="not one of your people"):
            await crm.add_account(
                TENANT,
                OWNER,
                directory_kind="place",
                directory_id=clinic.id,
                owner_user_id=STRANGER,
            )
        place = await crm.add_account(
            TENANT, OWNER, directory_kind="place", directory_id=clinic.id, tier="a"
        )
        await crm.add_contact(
            TENANT,
            place.account.id,
            name="Jordan Fixture",
            role="Office manager",
            email="Office@Example.TEST",
            directory_person_id=colleague.id,
        )

        found, total = await crm.accounts(TENANT, q="clinic")
        assert total == 1 and found[0].account.id == place.account.id
        found, total = await crm.accounts(TENANT, q="north", sort="-tier")
        assert total == 1 and found[0].account.id == person.account.id

        ranked, total = await crm.ranked(TENANT, start=today - timedelta(days=30), end=today)
        assert total == 2
        assert [(r.view.account.id, r.referrals) for r in ranked] == [
            (person.account.id, 2),
            (place.account.id, 1),
        ]
        series = await crm.referral_series(
            TENANT, person.account.id, today - timedelta(days=2), today, "day"
        )
        assert sum(c for _d, c in series) == 2 and len(series) == 3

        moved = await crm.move_account(TENANT, OWNER, person.account.id, "active")
        assert moved.account.status == "active"
        with pytest.raises(ValidationError, match="say why"):
            await crm.move_account(TENANT, OWNER, person.account.id, "lost")
        history = await crm.history(TENANT, "account", person.account.id)
        assert [(h.from_status, h.to_status) for h in history] == [
            (None, "prospect"),
            ("prospect", "active"),
        ]

        call = await crm.record_activity(
            TENANT,
            OWNER,
            person.account.id,
            kind="call",
            outcome="Asked for new order forms",
            notes="Prefers mornings",
            follow_up_on=today + timedelta(days=3),
        )
        assert call.task_id is not None
        tasks = await crm.tasks(TENANT, OWNER, person.account.id)
        assert [t.id for t in tasks] == [call.task_id] and tasks[0].assigned_to == OWNER

        plan = await crm.add_plan(TENANT, OWNER, rep_user_id=OWNER, day=today + timedelta(days=1))
        with pytest.raises(ConflictError, match="already has a visit plan"):
            await crm.add_plan(TENANT, OWNER, rep_user_id=OWNER, day=today + timedelta(days=1))
        first = await crm.add_stop(
            TENANT, OWNER, plan.id, account_id=person.account.id, planned_at=time(10, 0), book=True
        )
        assert first.appointment_id is not None
        second = await crm.add_stop(TENANT, OWNER, plan.id, account_id=place.account.id)
        visited, visit = await crm.visit_stop(
            TENANT, OWNER, plan.id, first.id, outcome="Dropped off brochures"
        )
        assert visited.status == "visited" and visit.stop_id == first.id
        cancelled = await crm.move_plan(TENANT, OWNER, plan.id, "cancelled", "Rep is ill")
        assert cancelled.status == "cancelled"
        _plan, stops = await crm.plan(TENANT, plan.id)
        assert {s.id: s.status for s in stops} == {first.id: "visited", second.id: "skipped"}

        visits = await crm.add_goal(
            TENANT,
            OWNER,
            rep_user_id=OWNER,
            metric="visits",
            period_start=today,
            period_end=today,
            target=4,
        )
        assert visits.actual == 1
        referrals = await crm.add_goal(
            TENANT,
            OWNER,
            rep_user_id=OWNER,
            metric="referrals",
            period_start=today - timedelta(days=1),
            period_end=today,
            target=10,
        )
        assert referrals.actual == 2
        won = await crm.add_goal(
            TENANT,
            OWNER,
            rep_user_id=OWNER,
            metric="new_accounts",
            period_start=today,
            period_end=today,
            target=2,
        )
        assert won.actual == 1
        listed, total = await crm.goals(TENANT, rep_user_id=OWNER, sort="metric")
        assert total == 3 and listed[0].goal.metric == "new_accounts"

        later = crm_with(session, now=lambda: utcnow() + timedelta(days=90))
        assert await later.find_quiet(TENANT) == 1
        assert await later.find_quiet(TENANT) == 0
        items = await workqueue_service(session).module_items(TENANT, module="crm")
        assert [i.kind for i in items] == ["crm_gone_quiet"]
        assert items[0].record_id == person.account.id and items[0].assigned_to == OWNER
        await session.commit()
    async with tenant_dbs.session(TENANT, admin=True) as session:
        sealed = (await session.execute(text("SELECT notes_sealed FROM crm_activities"))).scalars()
        assert all(s is None or b"Prefers mornings" not in bytes(s) for s in sealed)
        for statement in (
            "UPDATE crm_activities SET outcome = ''",
            "DELETE FROM crm_status_history",
        ):
            with pytest.raises(DBAPIError, match="cannot be changed"):
                await session.execute(text(statement))
            await session.rollback()
    async with tenant_dbs.session(OTHER) as session:
        with pytest.raises(NotFoundError):
            await crm_with(session).account(OTHER, person.account.id)
