# pyright: reportPrivateUsage=false
"""A resupply order's detail and a document's note against PostgreSQL (t_0084): a person
adds a product to a cycle and sets its owner, assignee and detail; they read back; the
confirmation makes the order in `orders` with the owner, the assignee, the ordering doctor
and the charge; a document's note is kept and changed. All names are invented."""

from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from sqlalchemy.engine import Engine
from sqlalchemy.ext.asyncio import AsyncSession
from test_outreach_send_db import TENANT, _tenants

from connect.composition.contacts.wiring import contact_service
from connect.composition.documents.wiring import document_service
from connect.composition.messaging.wiring import messaging_service
from connect.composition.orders.wiring import delivery_service, order_service
from connect.composition.resupply.wiring import resupply_with
from connect.modules.contacts.domain.people import Person
from connect.modules.documents.tests.fakes import MemoryFileStore
from connect.modules.orders.application.service import ItemDraft, OrderDraft
from connect.modules.resupply.application.service import ProgramDraft
from connect.modules.resupply.domain.cycles import Confirmation
from connect.modules.resupply.domain.detail import OrderDetail, PriceLine
from connect.modules.resupply.domain.programs import ProgramItem
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration]

OWNER = UUID("33333333-3333-4333-8333-333333333333")
HELPER = UUID("44444444-4444-4444-8444-444444444444")
DOCTOR = UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")
NOW = datetime(2026, 12, 5, 15, 0, tzinfo=UTC)
CUSHION = ProgramItem(code="A7032", label="Mask cushion", every_days=1, quantity=2, max_quantity=2)


async def _contact(session: AsyncSession) -> UUID:
    added = await contact_service(session).add(
        TENANT, OWNER, Person(uuid4(), TENANT, "Robin", "Fixture", NOW, NOW, dob="1961-02-03")
    )
    assert added.contact is not None
    return added.contact.id


@pytest.mark.isolation
async def test_the_detail_is_kept_and_the_order_is_made_with_it(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    async with tenant_dbs.session(TENANT) as session:
        contact_id = await _contact(session)
        orders = order_service(session)
        original = await orders.add(
            TENANT,
            OWNER,
            OrderDraft(contact_id=contact_id, prescriber_npi="1234567893"),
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
        (cycle,), _ = await resupply.cycles(TENANT, enrolment_id=enrolment.id)

        await resupply.add_item(TENANT, cycle.id, code="A7035", label="Headgear", quantity=1)
        await resupply.set_detail(
            TENANT,
            cycle.id,
            owner_id=OWNER,
            assignee_id=HELPER,
            detail=OrderDetail(
                stat=True,
                prescriber_id=DOCTOR,
                prescriber_name="Dr Ada Lane",
                prescriber_npi="1003000126",
                diagnoses=("G47.33",),
                place_of_service="12",
                lines=(PriceLine(code="A7035", charge_cents=4200, manufacturer="Invented Co"),),
            ),
        )
        await session.commit()

    async with tenant_dbs.session(TENANT) as session:
        resupply = resupply_with(session, messaging_service(session))
        kept = await resupply.cycle(TENANT, cycle.id)
        assert [i.code for i in kept.items] == ["A7032", "A7035"]
        assert kept.owner_id == OWNER and kept.assignee_id == HELPER
        assert kept.detail.diagnoses == ("G47.33",) and kept.detail.stat
        line = kept.detail.line("A7035")
        assert line is not None and line.manufacturer == "Invented Co"
        done = await resupply.confirm(
            TENANT, cycle.id, Confirmation("person", (("A7032", 2), ("A7035", 1))), by=OWNER
        )
        assert done.order_id is not None
        made = await order_service(session).existing(TENANT, done.order_id)
        assert made.owner_id == OWNER and made.assignee_id == HELPER
        assert made.prescriber_name == "Dr Ada Lane" and made.prescriber_npi == "1003000126"
        charges = {i.code: i.charge_cents for i in made.items}
        assert charges["A7035"] == 4200 and [i.code for i in made.items] == ["A7032", "A7035"]
        await session.commit()


@pytest.mark.isolation
async def test_a_document_keeps_a_note(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    files = MemoryFileStore()
    async with tenant_dbs.session(TENANT) as session:
        service = document_service(session, files)
        document = await service.upload(
            TENANT,
            OWNER,
            owner_type="resupply_cycle",
            owner_id=uuid4(),
            kind="OT",
            title="Invented page",
            data=b"%PDF-1.4 invented",
            content_type="application/pdf",
        )
        assert document.note == ""
        changed = await service.change(
            TENANT, document.id, kind="OT", title="Invented page", note="  Signed copy  "
        )
        assert changed.note == "Signed copy"
        await session.commit()
    async with tenant_dbs.session(TENANT) as session:
        service = document_service(session, files)
        kept = await service.existing(TENANT, document.id)
        assert kept.note == "Signed copy"
        again = await service.change(TENANT, document.id, kind="CN", title="Chart")
        assert again.note == "Signed copy" and again.kind == "CN"
