"""The doctor and facility portal against PostgreSQL (t_0083), wired to the real directory,
orders, paperwork, documents, messaging (the local outbox) and work queue: staff add a
doctor and a lab as members, the doctor signs in by code, sets a PIN, sees the paper staff
sent for signature and declines it with a reason, the lab sees only the order shared with it,
the other organization sees nothing, and the database keeps only sealed addresses, keyed
fingerprints and a PIN hash. All people and places are invented."""

from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.ext.asyncio import AsyncSession
from test_outreach_send_db import OTHER, TENANT, _tenants  # pyright: ignore[reportPrivateUsage]

from connect.composition.contacts.wiring import contact_service
from connect.composition.directory.wiring import directory_service
from connect.composition.documents.wiring import NoFiles, document_service
from connect.composition.orders.wiring import order_service, paperwork_service
from connect.composition.portal.pro import build_pro_runtime
from connect.integrations.captcha.fake import FAKE_PASS
from connect.modules.contacts.domain.people import Person as ContactPerson
from connect.modules.directory.domain.entries import Person, Place
from connect.modules.documents.domain.documents import Document
from connect.modules.orders.application.service import ItemDraft, OrderDraft
from connect.modules.portal.domain.pros import Member
from connect.platform.common.errors import NotFoundError
from connect.platform.config.settings import Settings
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration]

OWNER = UUID("33333333-3333-4333-8333-333333333333")
NOW = datetime(2026, 12, 3, 15, 0, tzinfo=UTC)
CALLER = "198.51.100.7"
NPI = "1999999984"
DOCTOR_EMAIL = "dr.sample@example.test"
LAB_EMAIL = "lab.desk@example.test"


async def _records(session: AsyncSession) -> tuple[UUID, UUID, UUID, UUID, UUID]:
    """A doctor and a lab in the directory, a patient, an order by the doctor with one
    paper needed, and a document on the order."""
    directory = directory_service(session)
    doctor = await directory.add_person(
        TENANT, OWNER, Person(UUID(int=0), TENANT, "Pat", "Exampleson", NOW, NOW, npi=NPI)
    )
    lab = await directory.add_place(
        TENANT, OWNER, Place(UUID(int=0), TENANT, "Sample Sleep Lab", NOW, NOW, kind="SLEEP")
    )
    patient = ContactPerson(uuid4(), TENANT, "Testa", "Sampleton", NOW, NOW)
    await contact_service(session).record(patient)
    order = await order_service(session).add(
        TENANT,
        OWNER,
        OrderDraft(contact_id=patient.id, order_type="CP", prescriber_npi=NPI),
        [ItemDraft("E0601")],
    )
    papers = paperwork_service(session)
    await papers.save_settings(
        TENANT,
        OWNER,
        by_type={"CP": ["RX"]},
        by_item={},
        signed_window_days=90,
        reask_limit=2,
        reask_days=3,
    )
    made = await papers.sync(TENANT, order.id, by=OWNER)
    document = Document(
        id=uuid4(),
        tenant_id=TENANT,
        kind="",
        title="Fixture prescription",
        owner_type="order",
        owner_id=order.id,
        content_type="application/pdf",
        storage_key=f"fixture/{order.id}.pdf",
        received_at=NOW,
        updated_at=NOW,
    )
    await document_service(session, NoFiles()).record(document)
    return doctor.id, lab.id, order.id, made[0].id, document.id


@pytest.mark.isolation
async def test_doctor_and_lab_portal_on_real_storage(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    runtime = build_pro_runtime(Settings(env="local", anthropic_api_key=""))
    async with tenant_dbs.session(TENANT) as session:
        doctor_id, lab_id, order_id, paper_id, document_id = await _records(session)
        staff = runtime.staff(session)
        doctor = await staff.add(
            TENANT,
            OWNER,
            kind="doctor",
            directory_id=doctor_id,
            name="Dr Exampleson",
            email=DOCTOR_EMAIL,
            mobile="",
        )
        assert doctor.member.npi == NPI
        await staff.add(
            TENANT,
            OWNER,
            kind="facility",
            directory_id=lab_id,
            name="Lab front desk",
            email=LAB_EMAIL,
            mobile="",
        )
        asked = await staff.send_for_signature(
            TENANT,
            OWNER,
            order_id=order_id,
            paper_id=paper_id,
            doctor_id=doctor_id,
            document_id=document_id,
            note="Please sign",
        )
        assert asked.status == "waiting"
        await staff.share(TENANT, OWNER, order_id=order_id, place_id=lab_id, note="")
        await session.commit()

    async def signed_in(address: str) -> Member:
        async with tenant_dbs.session(TENANT) as session:
            sign_in = runtime.sign_in(session)
            started = await sign_in.start(
                TENANT, kind="email", address=address, captcha=FAKE_PASS, caller=CALLER
            )
            assert started.local_code
            done = await sign_in.verify(
                TENANT, started.challenge_id, code=started.local_code, caller=CALLER
            )
            await session.commit()
            return done.member

    me = await signed_in(DOCTOR_EMAIL.upper())
    async with tenant_dbs.session(TENANT) as session:
        sign_in = runtime.sign_in(session)
        me = await sign_in.set_pin(me, "583920")
        portal = runtime.portal(session)
        waiting = await portal.to_sign(me)
        assert [item.request.id for item in waiting] == [asked.id]
        orders = await portal.orders(me)
        assert [o.id for o in orders] == [order_id]
        declined = await portal.decline(me, asked.id, "Wrong patient")
        assert declined.status == "declined"
        await session.commit()

    desk = await signed_in(LAB_EMAIL)
    async with tenant_dbs.session(TENANT) as session:
        portal = runtime.portal(session)
        shared = await portal.shared_orders(desk)
        assert [order.id for _, order in shared] == [order_id]
        with pytest.raises(NotFoundError):
            await portal.facility_documents(desk, uuid4())

    async with tenant_dbs.session(TENANT) as session:
        stored = (
            await session.execute(
                text("SELECT email_sealed, email_lookup, pin_hash FROM pro_members")
            )
        ).all()
        for sealed, lookup, pin in stored:
            assert DOCTOR_EMAIL.encode() not in bytes(sealed)
            assert LAB_EMAIL.encode() not in bytes(sealed)
            assert lookup is not None
            assert "583920" not in pin
        assert any(pin.startswith("scrypt$") for _, _, pin in stored)

    # The other organization's database holds none of it.
    async with tenant_dbs.session(OTHER) as session:
        count = (await session.execute(text("SELECT count(*) FROM pro_members"))).scalar_one()
        assert count == 0
