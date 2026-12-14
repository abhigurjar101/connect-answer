# pyright: reportPrivateUsage=false
"""Texting against PostgreSQL (t_0073): the resupply ask carries what it asks; a reply
of 1 is routed back to resupply, which texts its question; the answer by text makes the
order once; a reply the provider sends again changes nothing; answers are kept sealed; a
broadcast is approved by a second person only (the database refuses the same person too);
and over HTTP the provider's signed webhook is taken while an unsigned or wrongly signed
one is refused. A fake provider sends nothing. All names, numbers and tokens are invented."""

from collections.abc import Iterator
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from test_outreach_send_db import TENANT, _tenants

from connect.composition.contacts.wiring import contact_service
from connect.composition.messaging.replies import reply_routers
from connect.composition.messaging.wiring import messaging_service
from connect.composition.orders.wiring import delivery_service, order_service
from connect.composition.resupply.wiring import resupply_with
from connect.hosts.api.app import create_app
from connect.integrations.messaging.fake import LocalWebhooks
from connect.modules.contacts.domain.people import ChannelConsent, Person
from connect.modules.messaging.application.service import MessagingService
from connect.modules.messaging.tests.fakes import FakeProvider
from connect.modules.orders.application.service import ItemDraft, OrderDraft
from connect.modules.resupply.application.service import ProgramDraft
from connect.modules.resupply.domain.programs import ProgramItem
from connect.modules.resupply.domain.questions import Question, QuestionSet
from connect.platform.common.errors import PermissionDeniedError
from connect.platform.persistence.engine import dispose_engine
from testsupport import DatabaseUrls, TenantDatabases

pytestmark = [pytest.mark.integration]

OWNER = UUID("33333333-3333-4333-8333-333333333333")
SECOND = UUID("33333333-3333-4333-8333-333333333334")
# 15:00 UTC: 10:00 in New York, outside the quiet hours.
NOW = datetime(2026, 11, 26, 15, 0, tzinfo=UTC)
PHONE = "5550100142"
CUSHION = ProgramItem(code="A7032", label="Mask cushion", every_days=1, quantity=2, max_quantity=2)
FITS = Question(key="mask_fits", text="Does your mask still fit?", kind="yes_no")


async def _contact(session: AsyncSession) -> UUID:
    added = await contact_service(session).add(
        TENANT, OWNER, Person(uuid4(), TENANT, "Riley", "Fixture", NOW, NOW, dob="1960-01-02")
    )
    assert added.contact is not None
    await contact_service(session).save_consent(
        TENANT, added.contact.id, ChannelConsent(text=True, phone=PHONE)
    )
    return added.contact.id


def _replying(session: AsyncSession, provider: FakeProvider) -> MessagingService:
    plain = messaging_service(session, (provider, provider), now=lambda: NOW)
    return messaging_service(
        session,
        (provider, provider),
        now=lambda: NOW,
        routers=reply_routers(session, plain),
    )


@pytest.mark.isolation
async def test_a_text_reply_answers_resupply_and_makes_the_order_once(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    provider = FakeProvider()
    async with tenant_dbs.session(TENANT) as session:
        contact_id = await _contact(session)
        orders = order_service(session)
        original = await orders.add(
            TENANT,
            OWNER,
            OrderDraft(contact_id=contact_id, self_pay=True, prescriber_npi="1234567893"),
            [ItemDraft("E0601"), ItemDraft("A7032", 2)],
        )
        await delivery_service(session).deliver(TENANT, original.id, by=OWNER, method="pickup")
        messaging = messaging_service(session, (provider, provider), now=lambda: NOW)
        resupply = resupply_with(session, messaging)
        program = await resupply.add_program(
            TENANT, OWNER, ProgramDraft(name="Sleep supplies", items=(CUSHION,))
        )
        asked = await resupply.save_question_set(
            TENANT,
            OWNER,
            QuestionSet(
                id=uuid4(),
                tenant_id=TENANT,
                name="Before we send",
                questions=(FITS,),
                created_at=NOW,
                updated_at=NOW,
            ),
        )
        enrolment = await resupply.enrol(
            TENANT, OWNER, program_id=program.id, contact_id=contact_id, order_id=original.id
        )
        assert await resupply.run(TENANT) == 1
        (cycle,), _ = await resupply.cycles(TENANT, enrolment_id=enrolment.id)
        (ask,) = await messaging.for_record(TENANT, "resupply_cycle", cycle.id)
        assert ask.asks == "ask" and ask.status == "queued"
        assert "Reply 1" in provider.taken[-1].body
        await session.commit()
    async with tenant_dbs.session(TENANT) as session:
        replying = _replying(session, provider)
        first = await replying.receive(
            TENANT, channel="text", address="+15550100142", body="1", provider_ref="SM-IN-1"
        )
        assert first.answer is not None and first.answer.handled
        assert provider.taken[-1].body == "Does your mask still fit? Reply YES or NO."
        again = await replying.receive(
            TENANT, channel="text", address="+15550100142", body="1", provider_ref="SM-IN-1"
        )
        assert again.duplicate
        await session.commit()
    async with tenant_dbs.session(TENANT) as session:
        replying = _replying(session, provider)
        second = await replying.receive(
            TENANT, channel="text", address=PHONE, body="Yes", provider_ref="SM-IN-2"
        )
        assert second.answer is not None and second.answer.handled
        resupply = resupply_with(session, None)
        done = await resupply.cycle(TENANT, cycle.id)
        assert done.status == "ordered" and done.order_id is not None
        assert "Thank you" in provider.taken[-1].body
        questions = await resupply.cycle_questions(TENANT, cycle.id)
        (answer,) = questions.answers
        assert (answer.question_set_id, answer.answer, answer.answered_by) == (
            asked.id,
            "yes",
            "contact",
        )
        await session.commit()
    async with tenant_dbs.session(TENANT, admin=True) as session:
        sealed = (await session.execute(text("SELECT answer_sealed FROM resupply_answers"))).one()
        assert sealed.answer_sealed is not None and b"yes" not in bytes(sealed.answer_sealed)
        answered = (
            await session.execute(
                text(
                    "SELECT count(*) FROM messaging_messages"
                    " WHERE answered_by IS NOT NULL AND asks <> ''"
                )
            )
        ).scalar_one()
        assert answered == 2


@pytest.mark.isolation
async def test_a_broadcast_is_approved_by_a_second_person_only(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    provider = FakeProvider()
    async with tenant_dbs.session(TENANT) as session:
        contact_id = await _contact(session)
        messaging = messaging_service(session, (provider, provider), now=lambda: NOW)
        draft = await messaging.write_broadcast(
            TENANT,
            by=OWNER,
            name="Holiday hours",
            body="We are closed Thursday. Reply STOP to opt out.",
            purpose="care",
            contact_ids=[contact_id],
        )
        with pytest.raises(PermissionDeniedError):
            await messaging.approve_broadcast(TENANT, draft.broadcast.id, by=OWNER)
        approved = await messaging.approve_broadcast(TENANT, draft.broadcast.id, by=SECOND)
        assert approved.counts == {"scheduled": 1}
        assert await messaging.send_due(TENANT) == 1
        assert provider.taken[-1].body.startswith("We are closed Thursday")
        await session.commit()
    async with tenant_dbs.session(TENANT, admin=True) as session:
        with pytest.raises(IntegrityError):
            await session.execute(text("UPDATE messaging_broadcasts SET approved_by = created_by"))
        await session.rollback()


class Rig:
    def __init__(self, client: TestClient, hooks: LocalWebhooks, url: str) -> None:
        self.client = client
        self.hooks = hooks
        self.url = url


@pytest.fixture
def rig(
    database_urls: DatabaseUrls,
    admin_engine: Engine,
    tenant_dbs: TenantDatabases,
    clean_database: None,
) -> Iterator[Rig]:
    _tenants(admin_engine, tenant_dbs)
    dispose_engine()
    app = create_app(database_urls.settings(auth_dev_bypass=True))
    runtime = app.state.messaging
    try:
        yield Rig(TestClient(app), LocalWebhooks(), runtime.webhook_url(TENANT, "inbound"))
    finally:
        dispose_engine()


@pytest.mark.isolation
def test_the_providers_webhook_is_taken_only_when_signed(rig: Rig) -> None:
    params = {"From": "+15550100199", "Body": "HELP", "MessageSid": "SM-MADE-UP-1"}
    path = rig.url[rig.url.index("/api/v1") :]
    assert rig.client.post(path, data=params).status_code == 403
    wrong = rig.client.post(path, data=params, headers={"X-Twilio-Signature": "bm90IGl0"})
    assert wrong.status_code == 403
    signed = rig.client.post(
        path, data=params, headers={"X-Twilio-Signature": rig.hooks.sign(rig.url, params)}
    )
    assert signed.status_code == 200, signed.text
    assert "<Response>" in signed.text
    other = path.replace(str(TENANT), str(uuid4()))
    elsewhere = rig.client.post(
        other, data=params, headers={"X-Twilio-Signature": rig.hooks.sign(rig.url, params)}
    )
    assert elsewhere.status_code == 403
