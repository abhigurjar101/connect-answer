# pyright: reportPrivateUsage=false
"""The resupply employee against PostgreSQL: in Shadow the job works out the ask and sends
nothing, keeping the attempt with the contact permission's reason and the "due" event in the
outbox; the starter questions are a draft rule set until a person approves them, and then a
resupply question set; a staff confirmation makes one order and keeps its key; the database
keeps one key per patient, period and items and one activity line per key, and refuses any
change to an activity line. All names are invented."""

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
from connect.composition.resupply.employee import FixedSwitch, employee_with
from connect.composition.resupply.wiring import resupply_with
from connect.modules.contacts.domain.people import Person
from connect.modules.orders.application.service import ItemDraft, OrderDraft
from connect.modules.resupply.application.service import ProgramDraft
from connect.modules.resupply.domain.cycles import Confirmation
from connect.modules.resupply.domain.employee import OrderClaim
from connect.modules.resupply.domain.programs import ProgramItem
from connect.modules.resupply.infrastructure.employee_repository import SqlEmployeeStore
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


async def test_the_employee_in_shadow_then_one_reorder_with_its_key(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    async with tenant_dbs.session(TENANT) as session:
        contact_id = await _contact(session, "Quinn")
        original = await order_service(session).add(
            TENANT,
            OWNER,
            OrderDraft(contact_id=contact_id, self_pay=True, prescriber_npi="1234567893"),
            [ItemDraft("E0601"), ItemDraft("A7032", 2)],
        )
        await delivery_service(session).deliver(TENANT, original.id, by=OWNER, method="pickup")
        switch = FixedSwitch(True)
        resupply = resupply_with(session, messaging_service(session), employee_switch=switch)
        employee = employee_with(session, switch)

        (starter,) = await employee.questionnaires(TENANT)
        assert starter.state == "draft" and starter.body["needs_review"] is True

        program = await resupply.add_program(
            TENANT, OWNER, ProgramDraft(name="Sleep supplies", items=(CUSHION,))
        )
        enrolment = await resupply.enrol(
            TENANT, OWNER, program_id=program.id, contact_id=contact_id, order_id=original.id
        )
        await resupply.run(TENANT)
        (cycle,), _ = await resupply.cycles(TENANT, enrolment_id=enrolment.id)
        assert cycle.status == "open" and cycle.attempts == 0
        assert await messaging_service(session).for_record(TENANT, "resupply_cycle", cycle.id) == []
        attempts, total = await employee.attempts(TENANT, states=[])
        assert total == 1 and attempts[0].state == "shadow" and attempts[0].why
        due = await session.scalar(
            text("SELECT count(*) FROM messaging_outbox WHERE event_type = 'resupply.due'")
        )
        assert due == 1

        approved = await employee.approve_questionnaire(TENANT, starter.id, by=OWNER)
        assert approved.state == "approved"
        sets = await resupply.question_sets(TENANT)
        assert [s.questions[0].key for s in sets] == ["still_using"]

        answers = tuple(
            (sets[0].id, key, value)
            for key, value in (
                ("still_using", "yes"),
                ("usage", "Every day or night"),
                ("need_items", "yes"),
                ("address_changed", "no"),
            )
        )
        done = await resupply.confirm(
            TENANT,
            cycle.id,
            Confirmation("person", (("A7032", 2),), answers=answers),
            by=OWNER,
        )
        assert done.status == "ordered" and done.order_id is not None
        store = SqlEmployeeStore(session)
        kept = await session.scalar(text("SELECT count(*) FROM resupply_employee_order_keys"))
        assert kept == 1
        key = await session.scalar(text("SELECT key FROM resupply_employee_order_keys"))
        holder = await store.claim(
            OrderClaim(
                tenant_id=TENANT,
                key=str(key),
                cycle_id=uuid4(),
                contact_id=contact_id,
                period="2026-11",
                codes=("A7032",),
                created_at=NOW,
            )
        )
        assert holder == cycle.id
        kinds = {a.kind for a in (await employee.activity(TENANT))[0]}
        assert {"due", "confirmed", "ordered"} <= kinds
        await session.commit()

    async with tenant_dbs.session(TENANT) as session:
        with pytest.raises(DBAPIError, match="cannot be changed"):
            await session.execute(text("UPDATE resupply_employee_activity SET code = 'x'"))
