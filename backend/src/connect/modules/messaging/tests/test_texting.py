"""Texting in memory: replies routed to the question they answer, STOP/START/HELP answers,
the provider's delivery reports, broadcasts a second person approves, documents by
secure link, the provider's signed webhooks and the phone-number lookup fake. A fake
provider takes every message and sends none; every person, number and token is made up."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from connect.integrations.messaging.fake import FakePhoneLookup, LocalWebhooks
from connect.integrations.messaging.twilio import TwilioWebhooks, twilio_signature
from connect.modules.messaging.application.ports import SharedDocument
from connect.modules.messaging.application.service import LinkSettings, MessagingService
from connect.modules.messaging.domain.broadcasts import clean_broadcast
from connect.modules.messaging.domain.links import read_link, sign_link
from connect.modules.messaging.domain.messages import Outgoing, Reach, clean_asks
from connect.modules.messaging.tests.fakes import (
    FakeDocuments,
    FakeProvider,
    FakeRouter,
    FixedReach,
    MemoryMessagingStore,
)
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    ServiceUnavailableError,
    ValidationError,
)

TENANT = UUID("11111111-1111-4111-8111-111111111111")
USER = UUID("33333333-3333-4333-8333-333333333333")
SECOND_USER = UUID("33333333-3333-4333-8333-333333333334")
PERSON = UUID("44444444-4444-4444-8444-444444444441")
NEIGHBOUR = UUID("44444444-4444-4444-8444-444444444442")
NO_PHONE = UUID("44444444-4444-4444-8444-444444444443")
RECORD = UUID("55555555-5555-4555-8555-555555555551")
DOCUMENT = UUID("66666666-6666-4666-8666-666666666661")
# 15:00 UTC: 10:00 in New York, inside the default sending hours.
NOW = datetime(2026, 11, 23, 15, 0, tzinfo=UTC)
PHONE = "5550100142"
OTHER_PHONE = "5550100143"
KEY = b"made-up-link-key-for-tests-only"


class Rig:
    def __init__(self, *, lookup: bool = False, shared: bool = False) -> None:
        self.shared = SharedFake() if shared else None
        self.clock = NOW
        self.store = MemoryMessagingStore()
        self.people = FixedReach(
            {
                PERSON: Reach(found=True, text=True, phone=PHONE),
                NEIGHBOUR: Reach(found=True, text=True, phone=OTHER_PHONE),
                NO_PHONE: Reach(found=True, text=True),
            }
        )
        self.provider = FakeProvider()
        self.router = FakeRouter(reply="Thank you, it is on its way.")
        self.documents = FakeDocuments(
            {
                DOCUMENT: SharedDocument(
                    id=DOCUMENT,
                    title="Delivery ticket",
                    content_type="application/pdf",
                    active=True,
                    contact_ids=frozenset({PERSON}),
                )
            }
        )
        self.service = MessagingService(
            self.store,
            self.people,
            provider=self.provider,
            delivery=self.provider,
            now=lambda: self.clock,
            routers={"testing": self.router},
            broadcasts=self.store,
            links=self.store,
            documents=self.documents,
            link_settings=LinkSettings(key=KEY, base_url="https://example.test/d"),
            lookup=FakePhoneLookup() if lookup else None,
            shared_links=self.shared,
        )

    async def ask(self, asks: str = "ask", key: str = "q1") -> UUID:
        sent = await self.service.send(
            Outgoing(
                tenant_id=TENANT,
                channel="text",
                contact_id=PERSON,
                address=PHONE,
                body="Reply 1 to send your supplies. Reply STOP to opt out.",
                purpose="care",
                module="testing",
                idempotency_key=key,
                record_type="test_record",
                record_id=RECORD,
                audience="contact",
                asks=asks,
            )
        )
        return sent.id

    def sent_bodies(self) -> list[str]:
        return [t.body for t in self.provider.taken]


# ---- replies routed to the question they answer -------------------------------------------


async def test_a_reply_answers_the_newest_open_question_and_its_answer_is_texted() -> None:
    rig = Rig()
    question_id = await rig.ask()
    inbound = await rig.service.receive(
        TENANT, channel="text", address="+1 555 010 0142", body="1", provider_ref="SM-IN-1"
    )
    assert inbound.answer is not None and inbound.answer.handled
    assert inbound.message.answer_of == question_id
    assert inbound.message.routed_to == "testing"
    assert inbound.message.record_id == RECORD
    [(question, reply)] = rig.router.seen
    assert (question.id, reply.body) == (question_id, "1")
    asked = rig.store.rows[question_id]
    assert asked.answered_by == inbound.message.id
    assert rig.sent_bodies()[-1] == "Thank you, it is on its way."


async def test_only_one_reply_answers_and_the_provider_sending_it_again_changes_nothing() -> None:
    rig = Rig()
    await rig.ask()
    await rig.service.receive(TENANT, channel="text", address=PHONE, body="1", provider_ref="A")
    again = await rig.service.receive(
        TENANT, channel="text", address=PHONE, body="1", provider_ref="A"
    )
    assert again.duplicate
    later = await rig.service.receive(
        TENANT, channel="text", address=PHONE, body="1", provider_ref="B"
    )
    # The question was answered: a second reply is only kept.
    assert later.answer is None
    assert len(rig.router.seen) == 1


async def test_a_reply_not_understood_keeps_the_question_open_through_the_re_ask() -> None:
    rig = Rig()
    await rig.ask()
    first = await rig.service.receive(
        TENANT, channel="text", address=PHONE, body="maybe", provider_ref="A"
    )
    assert first.answer is not None and not first.answer.handled
    assert rig.sent_bodies()[-1] == "Please reply 1."
    second = await rig.service.receive(
        TENANT, channel="text", address=PHONE, body="1", provider_ref="B"
    )
    assert second.answer is not None and second.answer.handled


async def test_a_question_past_its_reply_days_is_not_answered() -> None:
    rig = Rig()
    await rig.ask()
    rig.clock = NOW + timedelta(days=15)
    late = await rig.service.receive(
        TENANT, channel="text", address=PHONE, body="1", provider_ref="A"
    )
    assert late.answer is None and rig.router.seen == []


async def test_a_question_no_module_takes_is_kept_with_the_reason() -> None:
    rig = Rig()
    await rig.service.send(
        Outgoing(
            tenant_id=TENANT,
            channel="text",
            contact_id=PERSON,
            address=PHONE,
            body="Reply 1. Reply STOP to opt out.",
            purpose="care",
            module="elsewhere",
            idempotency_key="x",
            audience="contact",
            asks="ask",
        )
    )
    inbound = await rig.service.receive(TENANT, channel="text", address=PHONE, body="1")
    assert inbound.answer is None
    assert "nobody takes" in inbound.message.problem


def test_what_a_text_asks_is_a_short_plain_marker() -> None:
    assert clean_asks(" question:abc:mask_fits ") == "question:abc:mask_fits"
    with pytest.raises(ValidationError):
        clean_asks("not allowed!")


# ---- STOP, START and HELP ----------------------------------------------------------------


async def test_stop_is_answered_only_when_the_client_turned_keyword_answers_on() -> None:
    rig = Rig()
    await rig.ask()
    await rig.service.receive(TENANT, channel="text", address=PHONE, body="STOP")
    assert len(rig.provider.taken) == 1
    await rig.service.save_quiet_hours(TENANT, "21:00", "08:00", by=USER, keyword_replies=True)
    await rig.service.receive(TENANT, channel="text", address=PHONE, body="HELP")
    assert "Reply STOP" in rig.sent_bodies()[-1]
    stop = await rig.service.receive(TENANT, channel="text", address=PHONE, body="stop")
    assert stop.keyword == "stop"
    # The answer to STOP goes even though text consent is now off: it is the answer asked for.
    assert "no more texts" in rig.sent_bodies()[-1]
    assert rig.people.people[PERSON].text is False
    # A keyword never answers a question.
    assert rig.router.seen == []


# ---- the provider's delivery reports ------------------------------------------------------


async def test_a_delivery_report_moves_a_text_forward_never_back() -> None:
    rig = Rig()
    question_id = await rig.ask()
    ref = rig.store.rows[question_id].provider_ref
    moved = await rig.service.delivery_update(TENANT, ref, "delivered")
    assert moved is not None and moved.status == "delivered"
    back = await rig.service.delivery_update(TENANT, ref, "sent")
    assert back is not None and back.status == "delivered"
    assert await rig.service.delivery_update(TENANT, "UNKNOWN", "failed") is None


async def test_a_failure_report_keeps_the_providers_code_only() -> None:
    rig = Rig()
    question_id = await rig.ask()
    ref = rig.store.rows[question_id].provider_ref
    failed = await rig.service.delivery_update(
        TENANT, ref, "failed", "the provider could not deliver it (code 30003)"
    )
    assert failed is not None and failed.status == "failed"
    assert "30003" in failed.problem


# ---- broadcasts ----------------------------------------------------------------------------


async def test_a_broadcast_needs_a_second_person_and_then_waits_for_the_send_job() -> None:
    rig = Rig()
    draft = await rig.service.write_broadcast(
        TENANT,
        by=USER,
        name="Holiday hours",
        body="We are closed on Thursday. Reply STOP to opt out.",
        purpose="care",
        contact_ids=[PERSON, NEIGHBOUR, NO_PHONE, PERSON],
    )
    assert draft.broadcast.contact_ids == (PERSON, NEIGHBOUR, NO_PHONE)
    with pytest.raises(PermissionDeniedError):
        await rig.service.approve_broadcast(TENANT, draft.broadcast.id, by=USER)
    approved = await rig.service.approve_broadcast(TENANT, draft.broadcast.id, by=SECOND_USER)
    assert approved.broadcast.status == "approved"
    assert approved.counts == {"scheduled": 2, "blocked": 1}
    assert rig.provider.taken == []
    assert await rig.service.send_due(TENANT) == 2
    assert len(rig.provider.taken) == 2
    with pytest.raises(ConflictError):
        await rig.service.write_broadcast(
            TENANT,
            by=USER,
            name="Changed",
            body="Changed. Reply STOP to opt out.",
            purpose="care",
            contact_ids=[PERSON],
            broadcast_id=draft.broadcast.id,
        )


async def test_the_person_who_last_changed_a_draft_cannot_approve_it() -> None:
    rig = Rig()
    draft = await rig.service.write_broadcast(
        TENANT, by=USER, name="A", body="Hello. Reply STOP.", purpose="care", contact_ids=[PERSON]
    )
    await rig.service.write_broadcast(
        TENANT,
        by=SECOND_USER,
        name="A",
        body="Hello again. Reply STOP.",
        purpose="care",
        contact_ids=[PERSON],
        broadcast_id=draft.broadcast.id,
    )
    with pytest.raises(PermissionDeniedError):
        await rig.service.approve_broadcast(TENANT, draft.broadcast.id, by=SECOND_USER)


async def test_stopping_a_broadcast_cancels_the_texts_still_waiting() -> None:
    rig = Rig()
    draft = await rig.service.write_broadcast(
        TENANT, by=USER, name="A", body="Hello. Reply STOP.", purpose="care", contact_ids=[PERSON]
    )
    await rig.service.approve_broadcast(TENANT, draft.broadcast.id, by=SECOND_USER)
    with pytest.raises(ValidationError):
        await rig.service.cancel_broadcast(TENANT, draft.broadcast.id, by=USER, reason=" ")
    stopped = await rig.service.cancel_broadcast(
        TENANT, draft.broadcast.id, by=USER, reason="wrong day"
    )
    assert stopped.broadcast.status == "cancelled"
    assert stopped.counts == {"cancelled": 1}
    assert await rig.service.send_due(TENANT) == 0
    with pytest.raises(ConflictError):
        await rig.service.cancel_broadcast(TENANT, draft.broadcast.id, by=USER, reason="again")


def test_a_broadcast_says_how_to_stop_and_has_someone_to_send_to() -> None:
    with pytest.raises(ValidationError, match="STOP"):
        clean_broadcast("A", "Hello", "care", [PERSON])
    with pytest.raises(ValidationError):
        clean_broadcast("A", "Hello. Reply STOP.", "care", [])
    with pytest.raises(ValidationError):
        clean_broadcast("A", "Hello. Reply STOP.", "transactional", [PERSON])


# ---- a document by secure link -------------------------------------------------------------


class SharedFake:
    """The shared secure-link service, in memory: tokens kept by a made-up hash."""

    def __init__(self) -> None:
        self.links: dict[str, tuple[UUID, UUID, datetime]] = {}
        self.withdrawn: set[UUID] = set()

    async def issue(
        self, tenant_id: UUID, *, contact_id: UUID, link_id: UUID, days: int, by: UUID
    ) -> tuple[UUID, str, datetime]:
        shared = uuid4()
        token = f"tok{len(self.links)}xxxxxxxxxxxxxxxxxxxx"
        self.links[token] = (shared, link_id, NOW + timedelta(days=days))
        return shared, token, NOW + timedelta(days=days)

    async def open(self, tenant_id: UUID, token: str) -> UUID:
        found = self.links.get(token)
        if found is None or found[0] in self.withdrawn:
            raise NotFoundError("this link does not open")
        return found[1]

    async def withdraw(self, tenant_id: UUID, by: UUID, shared_link_id: UUID) -> None:
        self.withdrawn.add(shared_link_id)


async def test_a_document_link_goes_on_the_shared_secure_link_service() -> None:
    rig = Rig(shared=True)
    link, _message = await rig.service.send_document(
        TENANT, by=USER, contact_id=PERSON, document_id=DOCUMENT, days=3
    )
    assert link.shared_link_id is not None
    text = rig.sent_bodies()[-1]
    token = text.split(f"https://example.test/d/{TENANT}/")[1].split(" ")[0]
    data, _type, _name = await rig.service.open_shared(TENANT, token)
    assert data.startswith(b"%PDF")
    # The old signed token is not accepted for a shared link.
    claim = read_link(KEY, sign_link(KEY, link))
    assert claim is not None
    with pytest.raises(NotFoundError):
        await rig.service.open_link(claim)
    await rig.service.revoke_link(TENANT, link.id, by=USER)
    assert rig.shared is not None and link.shared_link_id in rig.shared.withdrawn
    with pytest.raises(NotFoundError):
        await rig.service.open_shared(TENANT, token)


async def test_a_document_goes_by_a_signed_link_that_opens_until_it_expires() -> None:
    rig = Rig()
    link, message = await rig.service.send_document(
        TENANT, by=USER, contact_id=PERSON, document_id=DOCUMENT, days=3
    )
    assert message.status == "queued"
    text = rig.sent_bodies()[-1]
    assert "https://example.test/d/" in text
    # The text names neither the document nor the contact.
    assert "Delivery ticket" not in text
    token = text.split("https://example.test/d/")[1].split(" ")[0]
    claim = read_link(KEY, token)
    assert claim is not None and claim.link_id == link.id
    data, content_type, _name = await rig.service.open_link(claim)
    assert data.startswith(b"%PDF") and content_type == "application/pdf"
    assert rig.store.link_rows[link.id].opened == 1
    rig.clock = NOW + timedelta(days=3)
    with pytest.raises(NotFoundError, match="expired"):
        await rig.service.open_link(claim)


async def test_a_link_taken_back_or_changed_does_not_open() -> None:
    rig = Rig()
    link, _message = await rig.service.send_document(
        TENANT, by=USER, contact_id=PERSON, document_id=DOCUMENT
    )
    token = sign_link(KEY, link)
    assert read_link(b"another-key", token) is None
    assert read_link(KEY, token[:-2] + "xx") is None
    assert read_link(KEY, "nonsense") is None
    later = replace(link, expires_at=link.expires_at + timedelta(days=30))
    forged = read_link(KEY, sign_link(KEY, later))
    assert forged is not None
    with pytest.raises(NotFoundError):
        await rig.service.open_link(forged)
    await rig.service.revoke_link(TENANT, link.id, by=USER)
    claim = read_link(KEY, token)
    assert claim is not None
    with pytest.raises(NotFoundError, match="taken back"):
        await rig.service.open_link(claim)


async def test_a_document_goes_only_to_a_contact_it_belongs_to() -> None:
    rig = Rig()
    with pytest.raises(ValidationError, match="not the contact's"):
        await rig.service.send_document(TENANT, by=USER, contact_id=NEIGHBOUR, document_id=DOCUMENT)
    with pytest.raises(ValidationError, match="days"):
        await rig.service.send_document(
            TENANT, by=USER, contact_id=PERSON, document_id=DOCUMENT, days=30
        )


# ---- a person's own text -------------------------------------------------------------------


async def test_a_person_texts_one_contact_through_the_consent_gate() -> None:
    rig = Rig()
    sent = await rig.service.send_text(
        TENANT, by=USER, contact_id=PERSON, body="Your order shipped.", purpose="transactional"
    )
    assert sent.status == "queued" and sent.sent_by == USER
    with pytest.raises(ValidationError, match="no number"):
        await rig.service.send_text(
            TENANT, by=USER, contact_id=NO_PHONE, body="Hello.", purpose="transactional"
        )


# ---- the provider's signed webhooks --------------------------------------------------------


def test_the_twilio_signature_is_checked_over_the_address_and_sorted_fields() -> None:
    token = "made-up-auth-token"
    url = "https://example.test/api/v1/messaging/provider/abc/inbound"
    params = {"From": "+15550100142", "Body": "1", "MessageSid": "SM-MADE-UP"}
    signature = twilio_signature(token, url, params)
    hooks = TwilioWebhooks(token)
    assert hooks.valid(url=url, params=params, signature=signature)
    assert not hooks.valid(url=url + "x", params=params, signature=signature)
    assert not hooks.valid(url=url, params={**params, "Body": "2"}, signature=signature)
    assert not hooks.valid(url=url, params=params, signature="")
    assert not TwilioWebhooks("").valid(url=url, params=params, signature=signature)
    text = hooks.inbound(params)
    assert (text.sender, text.body, text.reference) == ("+15550100142", "1", "SM-MADE-UP")
    report = hooks.report(
        {"MessageSid": "SM-1", "MessageStatus": "undelivered", "ErrorCode": "30003"}
    )
    assert (report.reference, report.state, report.error_code) == ("SM-1", "failed", "30003")


def test_the_local_webhooks_sign_like_the_provider() -> None:
    hooks = LocalWebhooks()
    url = "http://localhost/api/v1/messaging/provider/abc/status"
    params = {"MessageSid": "SM-1", "MessageStatus": "delivered"}
    assert hooks.valid(url=url, params=params, signature=hooks.sign(url, params))


# ---- phone-number lookup (a paid add-on) ---------------------------------------------------


async def test_the_lookup_is_refused_until_the_add_on_is_on() -> None:
    with pytest.raises(ServiceUnavailableError, match="paid add-on"):
        await Rig().service.lookup_number(PHONE)
    rig = Rig(lookup=True)
    mobile = await rig.service.lookup_number("(555) 010-0142")
    assert mobile.valid and mobile.line_type == "mobile"
    landline = await rig.service.lookup_number("5550100145")
    assert landline.line_type == "landline"
    with pytest.raises(ValidationError):
        await rig.service.lookup_number("12345")


# ---- a number with no contact, and a person's marks -----------------------------------------

STRANGER = "5550100199"


async def test_a_number_with_no_contact_is_answered_only_after_it_texted_in() -> None:
    rig = Rig()
    with pytest.raises(ValidationError, match="has not texted"):
        await rig.service.send_to_number(TENANT, by=USER, number=STRANGER, body="Hello")
    await rig.service.receive(TENANT, channel="text", address=f"+1{STRANGER}", body="Hi there")
    sent = await rig.service.send_to_number(
        TENANT, by=USER, number=f"({STRANGER[:3]}) {STRANGER[3:6]}-{STRANGER[6:]}", body="Hi!"
    )
    assert sent.contact_id is None and sent.purpose == "transactional"
    assert sent.address == f"+1{STRANGER}" and rig.sent_bodies()[-1] == "Hi!"
    rig.clock = NOW + timedelta(minutes=1)
    await rig.service.receive(TENANT, channel="text", address=f"+1{STRANGER}", body="STOP")
    with pytest.raises(ValidationError, match="STOP"):
        await rig.service.send_to_number(TENANT, by=USER, number=STRANGER, body="Again")
    rig.clock = NOW + timedelta(minutes=5)
    await rig.service.receive(TENANT, channel="text", address=f"+1{STRANGER}", body="START")
    await rig.service.send_to_number(TENANT, by=USER, number=STRANGER, body="Welcome back")
    rig.clock = NOW + timedelta(days=31)
    with pytest.raises(ValidationError, match="last 30 days"):
        await rig.service.send_to_number(TENANT, by=USER, number=STRANGER, body="Late")


async def test_a_patients_number_is_texted_as_the_patient() -> None:
    rig = Rig()
    await rig.service.send_text(TENANT, by=USER, contact_id=PERSON, body="Hello", purpose="care")
    await rig.service.receive(TENANT, channel="text", address=PHONE, body="Hi")
    with pytest.raises(ValidationError, match="belongs to a patient"):
        await rig.service.send_to_number(TENANT, by=USER, number=PHONE, body="Hello")


async def test_each_person_marks_conversations_for_themselves() -> None:
    rig = Rig()
    with pytest.raises(ValidationError):
        await rig.service.mark(TENANT, USER, contact_id=PERSON, number=STRANGER, unread=True)
    with pytest.raises(ValidationError):
        await rig.service.mark(TENANT, USER, contact_id=None, number="", unread=True)
    await rig.service.mark(TENANT, USER, contact_id=PERSON, number="", unread=True)
    await rig.service.mark(TENANT, USER, contact_id=PERSON, number="", favourite=True)
    await rig.service.mark(TENANT, USER, contact_id=None, number=STRANGER, archived=True)
    mine = await rig.service.marks(TENANT, USER, [PERSON, NEIGHBOUR], [f"+1{STRANGER}"])
    by_contact = {m.contact_id: m for m in mine}
    assert by_contact[PERSON].unread and by_contact[PERSON].favourite
    assert not by_contact[PERSON].archived
    assert by_contact[None].archived and by_contact[None].number == f"+1{STRANGER}"
    assert await rig.service.marks(TENANT, SECOND_USER, [PERSON], [STRANGER]) == []
