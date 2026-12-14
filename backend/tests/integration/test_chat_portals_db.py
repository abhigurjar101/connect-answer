"""The old UI's chat and portal screens against PostgreSQL (t_0086): a patient's team and
external conversations stay out of the team chat list; a person's marks on texting
conversations (a number's by fingerprint only) are their own; a number with no contact is
answered only after it texted in; the orders list filters by doctor, date needed and payer;
and a named zip is listed for the person who asked for it. A fake provider sends nothing;
all names and numbers are invented."""

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from test_outreach_send_db import OTHER, TENANT, _tenants  # pyright: ignore[reportPrivateUsage]

from connect.composition.chat.wiring import TenantPeople
from connect.composition.contacts.wiring import contact_service
from connect.composition.messaging.wiring import messaging_service
from connect.composition.orders.wiring import order_service
from connect.modules.chat.application.service import ChatService
from connect.modules.chat.infrastructure.repository import SqlChatStore
from connect.modules.contacts.domain.people import Person
from connect.modules.documents.domain.manage import Bundle
from connect.modules.documents.infrastructure.manage_repository import SqlManageStore
from connect.modules.messaging.tests.fakes import FakeProvider
from connect.modules.orders.application.ports import OrderFilter
from connect.modules.orders.application.service import OrderDraft
from connect.platform.common.errors import ValidationError
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration]

NOW = datetime(2026, 12, 5, 15, 0, tzinfo=UTC)
ANNA = UUID("a1444444-4444-4444-8444-444444444441")
BEN = UUID("b2444444-4444-4444-8444-444444444442")
STRANGER = "5550100177"


async def _contact(session: object) -> UUID:
    person = Person(
        id=uuid4(),
        tenant_id=TENANT,
        first_name="Testa",
        last_name="Sampleton",
        created_at=NOW,
        updated_at=NOW,
    )
    await contact_service(session).record(person)  # type: ignore[arg-type]
    return person.id


async def test_chat_and_portal_extras_on_real_storage(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    tenant_dbs.set_role(TENANT, ANNA, "admin")
    tenant_dbs.set_role(TENANT, BEN, "member")
    provider = FakeProvider()

    async with tenant_dbs.session(TENANT) as session:
        patient = await _contact(session)
        times = [NOW]
        chat = ChatService(SqlChatStore(session), TenantPeople(session), clock=lambda: times[0])
        team = await chat.patient_channel(TENANT, ANNA, patient, "team")
        assert (await chat.patient_channel(TENANT, BEN, patient, "team")).channel.id == (
            team.channel.id
        )
        assert (await chat.record_channel(TENANT, BEN, "contact", patient)).channel.id == (
            team.channel.id
        )
        await chat.patient_channel(TENANT, ANNA, patient, "external")
        assert await chat.channels(TENANT, ANNA) == []
        # The database keeps it to one conversation per patient and audience.
        with pytest.raises(IntegrityError):
            async with session.begin_nested():
                await session.execute(
                    text(
                        "INSERT INTO chat_channels (id, tenant_id, kind, name, topic, private,"
                        " created_at, created_by, record_type, record_id, audience) VALUES"
                        " (:id, :tenant, 'channel', 'second team', '', true, now(), :by,"
                        " 'contact', :patient, 'team')"
                    ),
                    {"id": uuid4(), "tenant": TENANT, "by": ANNA, "patient": patient},
                )
        times[0] = NOW + timedelta(minutes=1)
        await chat.post(TENANT, BEN, team.channel.id, body="Card is in.")
        assert (await chat.patient_unread(TENANT, ANNA, [patient]))[patient]["team"] == 1

        messaging = messaging_service(session, (provider, provider), now=lambda: NOW)
        await messaging.mark(TENANT, ANNA, contact_id=patient, number="", unread=True)
        await messaging.mark(TENANT, ANNA, contact_id=None, number=STRANGER, archived=True)
        await messaging.mark(TENANT, ANNA, contact_id=None, number=STRANGER, favourite=True)
        marks = await messaging.marks(TENANT, ANNA, [patient], [f"({STRANGER[:3]}) x"])
        assert [m.unread for m in marks] == [True]
        marks = await messaging.marks(TENANT, ANNA, [], [f"+1{STRANGER}"])
        assert len(marks) == 1 and marks[0].archived and marks[0].favourite
        assert marks[0].number == f"+1{STRANGER}"
        assert await messaging.marks(TENANT, BEN, [patient], [STRANGER]) == []
        with pytest.raises(ValidationError):
            await messaging.send_to_number(TENANT, by=ANNA, number=STRANGER, body="Hello")
        await messaging.receive(
            TENANT, channel="text", address=f"+1{STRANGER}", body="Is my order ready?"
        )
        sent = await messaging.send_to_number(TENANT, by=ANNA, number=STRANGER, body="Yes!")
        assert sent.contact_id is None and provider.taken[-1].to == f"+1{STRANGER}"

        orders = order_service(session)
        early = await orders.add(
            TENANT,
            ANNA,
            OrderDraft(contact_id=patient, needed_date="2026-12-01", prescriber_name="Dr Able"),
        )
        late = await orders.add(
            TENANT,
            ANNA,
            OrderDraft(
                contact_id=patient,
                needed_date="2026-12-20",
                prescriber_name="Dr Baker",
                prescriber_npi="1234567893",
            ),
        )
        await session.execute(
            text(
                "INSERT INTO orders_policies (order_id, rank, tenant_id, policy_id, payer_id,"
                " payer_name, plan_name, defaulted, chosen_at) VALUES (:order, 1, :tenant,"
                " :policy, 'PAYER-1', 'Sample Health', '', false, now())"
            ),
            {"order": late.id, "tenant": TENANT, "policy": uuid4()},
        )

        async def ids(where: OrderFilter) -> set[UUID]:
            found, _ = await orders.page(TENANT, where, limit=50)
            return {o.id for o in found}

        assert await ids(OrderFilter(prescriber="able")) == {early.id}
        assert await ids(OrderFilter(prescriber="1234567893")) == {late.id}
        assert await ids(OrderFilter(needed_from="2026-12-10")) == {late.id}
        assert await ids(OrderFilter(needed_to="2026-12-10")) == {early.id}
        assert await ids(OrderFilter(payer_id="PAYER-1")) == {late.id}

        manage = SqlManageStore(session)
        for minutes, name in ((0, "First"), (5, "Second")):
            await manage.add_bundle(
                Bundle(
                    id=uuid4(),
                    tenant_id=TENANT,
                    created_by=ANNA,
                    storage_key="documents/x.zip",
                    file_count=1,
                    size_bytes=10,
                    created_at=NOW + timedelta(minutes=minutes),
                    expires_at=NOW + timedelta(days=1),
                    name=name,
                )
            )
        assert [b.name for b in await manage.bundles(TENANT, ANNA, limit=10)] == [
            "Second",
            "First",
        ]
        assert await manage.bundles(TENANT, BEN, limit=10) == []
        await session.commit()

    async with tenant_dbs.session(OTHER) as session:
        for table in ("chat_channels", "messaging_conversation_marks"):
            count = await session.execute(text(f"SELECT count(*) FROM {table}"))
            assert count.scalar_one() == 0
