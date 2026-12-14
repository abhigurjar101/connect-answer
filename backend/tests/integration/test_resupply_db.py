# pyright: reportPrivateUsage=false
"""Resupply against PostgreSQL: a delivered order's contact is enrolled, the job opens one
cycle and asks through messaging, a staff member's confirmation makes one open order in
`orders` (source "resupply") once; the database refuses a second live cycle, an order
without a recorded confirmation, `ordered` without an order and any change to a history
line; a merge keeps one enrolment per program; and nothing is found from another
organization. All names are invented."""

from dataclasses import replace
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from test_outreach_send_db import OTHER, TENANT, _tenants

from connect.composition.contacts.wiring import contact_service
from connect.composition.messaging.wiring import messaging_service
from connect.composition.orders.wiring import delivery_service, order_service
from connect.composition.resupply.wiring import order_id_for, resupply_with
from connect.modules.contacts.domain.people import Person
from connect.modules.orders.application.service import ItemDraft, OrderDraft
from connect.modules.resupply.application.service import ProgramDraft
from connect.modules.resupply.domain.cycles import Confirmation
from connect.modules.resupply.domain.programs import ProgramItem
from connect.modules.resupply.infrastructure.repository import SqlResupplyStore
from connect.platform.common.errors import ConflictError, NotFoundError
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration]

OWNER = UUID("33333333-3333-4333-8333-333333333333")
NOW = datetime(2026, 11, 26, 15, 0, tzinfo=UTC)
CUSHION = ProgramItem(code="A7032", label="Mask cushion", every_days=1, quantity=2, max_quantity=2)


async def _contact(session: AsyncSession, first: str) -> UUID:
    added = await contact_service(session).add(
        TENANT, OWNER, Person(uuid4(), TENANT, first, "Fixture", NOW, NOW, dob="1960-01-02")
    )
    assert added.contact is not None
    return added.contact.id


@pytest.mark.isolation
async def test_a_confirmed_cycle_makes_one_order(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    async with tenant_dbs.session(TENANT) as session:
        contact_id = await _contact(session, "Riley")
        orders = order_service(session)
        original = await orders.add(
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
        assert enrolment.next_due_on is not None
        assert await resupply.run(TENANT) == 1
        (cycle,), _ = await resupply.cycles(TENANT, enrolment_id=enrolment.id)
        assert cycle.status == "asking" and cycle.attempts == 1
        messages = await messaging_service(session).for_record(TENANT, "resupply_cycle", cycle.id)
        assert len(messages) == 1
        with pytest.raises(ConflictError, match="cycle in hand"):
            await SqlResupplyStore(session).add_cycle(replace(cycle, id=uuid4(), items=()))

        done = await resupply.confirm(
            TENANT,
            cycle.id,
            Confirmation(
                "person",
                (("A7032", 2),),
                insurance_changed=True,
                insurance_note="New invented plan",
                reference="call",
            ),
            by=OWNER,
        )
        assert done.status == "ordered" and done.order_id == order_id_for(cycle.id)
        assert done.order_id is not None
        made = await orders.existing(TENANT, done.order_id)
        assert made.source == "resupply" and made.status == "open"
        assert [(i.code, i.quantity) for i in made.items] == [("A7032", 2)]
        assert made.self_pay and made.prescriber_npi == "1234567893"
        again = await resupply.confirm(
            TENANT, cycle.id, Confirmation("person", (("A7032", 1),)), by=OWNER
        )
        assert again.order_id == done.order_id
        assert len([o for o in await orders.of_contact(TENANT, contact_id)]) == 2
        await session.commit()
    async with tenant_dbs.session(TENANT, admin=True) as session:
        sealed = (
            await session.execute(text("SELECT insurance_note_sealed FROM resupply_cycles"))
        ).scalar_one()
        assert sealed is not None and b"invented" not in bytes(sealed)
        for statement, error in (
            ("UPDATE resupply_cycle_history SET reason = 'x'", "cannot be changed"),
            ("DELETE FROM resupply_enrolment_history", "cannot be changed"),
            ("UPDATE resupply_cycles SET order_id = NULL", "resupply_cycles_ordered"),
            (
                "UPDATE resupply_cycles SET confirmed_at = NULL, confirmed_by = NULL",
                "resupply_cycles_order_needs_confirmation",
            ),
        ):
            with pytest.raises(DBAPIError, match=error):
                await session.execute(text(statement))
            await session.rollback()
        with pytest.raises(IntegrityError, match="resupply_cycle_items_not_early"):
            await session.execute(text("UPDATE resupply_cycle_items SET eligible_on = due_on + 1"))
        await session.rollback()
    async with tenant_dbs.session(OTHER) as session:
        with pytest.raises(NotFoundError):
            await resupply_with(session, None).enrolment(OTHER, enrolment.id)


@pytest.mark.isolation
async def test_a_merge_keeps_one_enrolment_per_program(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    async with tenant_dbs.session(TENANT) as session:
        kept = await _contact(session, "Riley")
        merged = await _contact(session, "Rylee")
        resupply = resupply_with(session, None)
        program = await resupply.add_program(
            TENANT, OWNER, ProgramDraft(name="Filters", items=(CUSHION,))
        )
        first = await resupply.enrol(TENANT, OWNER, program_id=program.id, contact_id=kept)
        second = await resupply.enrol(TENANT, OWNER, program_id=program.id, contact_id=merged)
        await SqlResupplyStore(session).repoint_contact(TENANT, merged, kept)
        left = await resupply.enrolment(TENANT, second.id)
        assert left.contact_id == kept and left.status == "stopped"
        assert (await resupply.enrolment(TENANT, first.id)).status == "active"
        history = await resupply.enrolment_history(TENANT, second.id)
        assert [m.to_status for m in history] == ["active", "stopped"]
        assert history[-1].origin == "system" and "merged" in history[-1].reason
        await session.commit()
