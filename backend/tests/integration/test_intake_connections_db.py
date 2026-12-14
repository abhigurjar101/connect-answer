# pyright: reportPrivateUsage=false
"""Intake's connections and resupply's coverage-before-release against PostgreSQL (t_0054):
the fax route and Parachute kept per organization, the new fax sources accepted and others
refused, and each cycle's latest release check with the payer it was released with.
Synthetic data."""

from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession
from test_outreach_send_db import TENANT, _tenants

from connect.composition.contacts.wiring import contact_service
from connect.composition.messaging.wiring import messaging_service
from connect.composition.orders.wiring import delivery_service, order_service
from connect.composition.resupply.wiring import resupply_with
from connect.modules.contacts.domain.people import Person
from connect.modules.intake.domain.connections import (
    Connections,
    changed_connections,
    login_changed,
    settled,
    switched,
    with_sign_in_test,
)
from connect.modules.intake.infrastructure.connections_repository import SqlConnections
from connect.modules.orders.application.service import ItemDraft, OrderDraft
from connect.modules.resupply.application.service import ProgramDraft
from connect.modules.resupply.domain.cycles import Confirmation
from connect.modules.resupply.domain.programs import ProgramItem
from connect.modules.resupply.domain.release import ReleaseCheck, ReleaseSettings
from connect.modules.resupply.infrastructure.release_repository import SqlReleaseStore
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration, pytest.mark.isolation]

OWNER = UUID("33333333-3333-4333-8333-333333333333")
NOW = datetime(2026, 11, 29, 15, 0, tzinfo=UTC)
CUSHION = ProgramItem(code="A7032", label="Mask cushion", every_days=1, quantity=2, max_quantity=2)


async def _contact(session: AsyncSession) -> UUID:
    added = await contact_service(session).add(
        TENANT, OWNER, Person(uuid4(), TENANT, "Riley", "Fixture", NOW, NOW, dob="1960-01-02")
    )
    assert added.contact is not None
    return added.contact.id


async def test_connections_and_release_checks_on_real_storage(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    async with tenant_dbs.session(TENANT) as session:
        store = SqlConnections(session)
        assert (await store.connections(TENANT)).fax_route == "mailbox"
        chosen = changed_connections(
            Connections(tenant_id=TENANT),
            fax_route="efax",
            parachute_on=True,
            fax_gateway="",
            by=OWNER,
            now=NOW,
        )
        await store.save_connections(chosen)
        await session.commit()
        found = await store.connections(TENANT)
        assert (found.fax_route, found.fax_started_at, found.parachute_on) == ("efax", NOW, True)

        releases = SqlReleaseStore(session)
        await releases.save_release_settings(
            ReleaseSettings(tenant_id=TENANT, check_coverage="on", updated_at=NOW, updated_by=OWNER)
        )
        assert (await releases.release_settings(TENANT)).check_coverage == "on"
        await session.commit()

    async with tenant_dbs.session(TENANT, admin=True) as session:
        constraint = (
            await session.execute(
                text(
                    "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                    "WHERE conname = 'intake_faxes_source'"
                )
            )
        ).scalar_one()
        assert "parachute" in constraint and "'fax'" in constraint
        with pytest.raises(DBAPIError):
            await session.execute(
                text("INSERT INTO intake_connections (tenant_id, fax_route) VALUES (:t, 'fax2go')"),
                {"t": uuid4()},
            )
        await session.rollback()
        with pytest.raises(DBAPIError):
            await session.execute(
                text(
                    "INSERT INTO resupply_release_checks (cycle_id, tenant_id, enrolment_id, "
                    "checked_at, outcome, coverage) VALUES (:c, :t, :e, now(), 'held', 'active')"
                ),
                {"c": uuid4(), "t": TENANT, "e": uuid4()},
            )
        await session.rollback()


async def test_a_release_check_on_a_real_cycle_names_the_payer_released_with(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    async with tenant_dbs.session(TENANT) as session:
        contact_id = await _contact(session)
        original = await order_service(session).add(
            TENANT,
            OWNER,
            OrderDraft(contact_id=contact_id, self_pay=True, prescriber_npi="1234567893"),
            [ItemDraft("E0601"), ItemDraft("A7032", 2)],
        )
        await delivery_service(session).deliver(TENANT, original.id, by=OWNER, method="pickup")
        resupply = resupply_with(session, messaging_service(session))
        program = await resupply.add_program(
            TENANT, OWNER, ProgramDraft(name="Sleep supplies", items=(CUSHION,))
        )
        enrolment = await resupply.enrol(
            TENANT, OWNER, program_id=program.id, contact_id=contact_id, order_id=original.id
        )
        assert await resupply.run(TENANT) == 1
        (cycle,), _n = await resupply.cycles(TENANT, enrolment_id=enrolment.id)
        releases = SqlReleaseStore(session)
        await releases.save_release_check(
            ReleaseCheck(TENANT, cycle.id, enrolment.id, NOW, "held", "inactive", "Not active.")
        )
        assert await releases.last_released_payer(TENANT, enrolment.id) == ""
        await releases.save_release_check(
            ReleaseCheck(TENANT, cycle.id, enrolment.id, NOW, "released", "active", "", "P1")
        )
        kept = await releases.release_check(TENANT, cycle.id)
        assert kept is not None and kept.outcome == "released"
        assert await releases.last_released_payer(TENANT, enrolment.id) == "P1"
        await resupply.confirm(TENANT, cycle.id, Confirmation("person", (("A7032", 1),)), by=OWNER)
        await session.commit()


async def test_website_switches_and_login_changes_on_real_storage(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    """t_0059: a switch never chosen reads back as None, a choice and who changed a login
    are kept, nothing of the login itself is, and a sign-in test run is a run like any
    other."""
    _tenants(admin_engine, tenant_dbs)
    async with tenant_dbs.session(TENANT) as session:
        store = SqlConnections(session)
        await store.save_connections(Connections(tenant_id=TENANT))
        await session.commit()
        fresh = await store.connections(TENANT)
        assert (fresh.bonafide_on, fresh.mycgs_on, fresh.noridian_on) == (None, None, None)
        chosen = with_sign_in_test(
            login_changed(
                switched(fresh, "mycgs", True, by=OWNER, now=NOW), "mycgs", by=OWNER, now=NOW
            ),
            "mycgs",
            outcome="code_refused",
            by=OWNER,
            now=NOW,
            pictures=3,
        )
        await store.save_connections(settled(chosen, {}))
        await session.commit()
        found = await store.connections(TENANT)
        assert (found.bonafide_on, found.mycgs_on, found.noridian_on) == (False, True, False)
        log = found.site_logs["mycgs"]
        assert (log.login_changed_at, log.login_changed_by) == (NOW, OWNER)
        assert (log.test_outcome, log.test_at, log.test_pictures) == ("code_refused", NOW, 3)

    async with tenant_dbs.session(TENANT, admin=True) as session:
        kept = (
            await session.execute(
                text("SELECT site_logs::text FROM intake_connections WHERE tenant_id = :t"),
                {"t": TENANT},
            )
        ).scalar_one()
        assert "password" not in kept and "username" not in kept
        await session.execute(
            text(
                "INSERT INTO intake_browser_runs (id, tenant_id, agent_id, agent_name, version,"
                " trigger, started_at, duration_ms, outcome) VALUES (:i, :t, :a, 'Fixture', 1,"
                " 'login_test', now(), 0, 'done')"
            ),
            {"i": uuid4(), "t": TENANT, "a": uuid4()},
        )
        await session.rollback()
