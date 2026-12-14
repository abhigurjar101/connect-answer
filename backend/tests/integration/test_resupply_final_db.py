# pyright: reportPrivateUsage=false
"""Resupply's final parity round against PostgreSQL: the primary mask kept with its history
(a history line cannot be changed), an audience from a filter, contacts to enrol from their
orders, the ask's secure link opening the contact's page and confirming the cycle once,
question sets per order type, and a contact's preferred times in messaging. All names are
invented."""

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
from connect.modules.orders.application.service import ItemDraft, OrderDraft
from connect.modules.resupply.application.ports import CandidateFilter, EnrolmentFilter
from connect.modules.resupply.application.service import ProgramDraft
from connect.modules.resupply.domain.programs import ProgramItem
from connect.modules.resupply.domain.questions import Question, QuestionSet
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration]

OWNER = UUID("33333333-3333-4333-8333-333333333333")
NOW = datetime(2026, 11, 26, 15, 0, tzinfo=UTC)
CUSHION = ProgramItem(code="A7032", label="Mask cushion", every_days=1, quantity=2, max_quantity=2)
NASAL = ProgramItem(code="A7034", label="Nasal mask", every_days=1, role="mask")
FULL = ProgramItem(code="A7030", label="Full face mask", every_days=1, role="mask")


async def _contact(session: AsyncSession, first: str) -> UUID:
    added = await contact_service(session).add(
        TENANT, OWNER, Person(uuid4(), TENANT, first, "Fixture", NOW, NOW, dob="1960-01-02")
    )
    assert added.contact is not None
    return added.contact.id


@pytest.mark.isolation
async def test_the_final_resupply_round_in_the_database(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    async with tenant_dbs.session(TENANT) as session:
        contact_id = await _contact(session, "Riley")
        original = await order_service(session).add(
            TENANT,
            OWNER,
            OrderDraft(contact_id=contact_id, self_pay=True, order_type=""),
            [ItemDraft("E0601"), ItemDraft("A7032", 2), ItemDraft("A7034"), ItemDraft("A7030")],
        )
        await delivery_service(session).deliver(TENANT, original.id, by=OWNER, method="pickup")
        resupply = resupply_with(
            session, messaging_service(session), web_base="https://example.test"
        )
        program = await resupply.add_program(
            TENANT, OWNER, ProgramDraft(name="Sleep supplies", items=(CUSHION, NASAL, FULL))
        )

        # Contacts to enrol come from their orders.
        seen = await resupply.enrol_audience(TENANT, program.id, CandidateFilter(code="E0601"))
        assert seen.count == 1
        (made,) = await resupply.enrol_matching(
            TENANT, OWNER, program.id, CandidateFilter(code="E0601"), expected=1
        )
        assert made.done is not None
        enrolment_id = made.done
        assert (await resupply.enrolment(TENANT, enrolment_id)).order_id == original.id

        # The primary mask, with its history.
        await resupply.set_primary(
            TENANT, OWNER, enrolment_id, "mask", code="A7034", product="Nasal N1", size="S"
        )
        kept = await resupply.enrolment(TENANT, enrolment_id)
        assert kept.primary_of("mask") is not None
        (change,) = await resupply.primary_history(TENANT, enrolment_id)
        assert change.after is not None and change.after.size == "S"
        with pytest.raises(DBAPIError):
            async with session.begin_nested():
                await session.execute(
                    text("UPDATE resupply_enrolment_primary_history SET reason = 'x'")
                )

        # An audience from a filter.
        found = await resupply.audience(TENANT, EnrolmentFilter(code="A7034"))
        assert found.count == 1
        assert (await resupply.audience(TENANT, EnrolmentFilter(code="A9999"))).count == 0

        # A question set for another order type is not asked.
        await resupply.save_question_set(
            TENANT,
            OWNER,
            QuestionSet(
                id=uuid4(),
                tenant_id=TENANT,
                name="Rentals only",
                questions=(Question(key="fits", text="Does it fit?"),),
                created_at=NOW,
                updated_at=NOW,
                order_types=("RENTAL",),
            ),
        )

        # The ask carries a link; the page confirms the cycle once.
        assert await resupply.run(TENANT) >= 1
        (cycle,), _ = await resupply.cycles(TENANT, enrolment_id=enrolment_id)
        assert {i.code for i in cycle.items} == {"A7032", "A7034"}
        assert next(i for i in cycle.items if i.code == "A7034").product == "Nasal N1, S"
        (message,) = await messaging_service(session).for_record(TENANT, "resupply_cycle", cycle.id)
        assert "/p/resupply/" in message.body
        token = message.body.split("#t=", 1)[1].split()[0]
        page = await resupply.link_page(TENANT, token)
        assert page.state == "open" and page.questions is not None and page.questions.next is None
        outcome = await resupply.link_confirm(
            TENANT, token, quantities=(("A7032", 2), ("A7034", 1))
        )
        assert outcome in ("confirmed", "held")
        assert (await resupply.link_page(TENANT, token)).state == "used"

        # A contact's preferred times.
        messaging = messaging_service(session)
        await messaging.save_contact_times(
            TENANT, by=OWNER, contact_id=contact_id, starts="09:00", ends="12:00", days=(1, 3)
        )
        await messaging.save_contact_times(
            TENANT, by=OWNER, contact_id=contact_id, starts="13:00", ends="15:00"
        )
        times = await messaging.contact_times(TENANT, contact_id)
        assert times is not None and times.starts == "13:00" and times.days == ()
        await messaging.clear_contact_times(TENANT, contact_id)
        assert await messaging.contact_times(TENANT, contact_id) is None
