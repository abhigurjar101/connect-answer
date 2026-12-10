"""Messaging in memory: templates a client changes and resets, the one send path with its
consent gate, the quiet hours, the history of attempts, sending again, and replies that
turn text consent off and on. A fake provider takes every message and sends none. All data
is invented."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from connect.integrations.ports import OutsideSystemError
from connect.modules.messaging.application.merges import FollowContactMerges
from connect.modules.messaging.application.service import MessagingService
from connect.modules.messaging.domain.messages import (
    Message,
    Outgoing,
    QuietHours,
    Reach,
    keyword,
    quiet_until,
    refusal,
)
from connect.modules.messaging.domain.templates import TemplateDef, clean_body, render
from connect.modules.messaging.tests.fakes import FakeProvider, FixedReach, MemoryMessagingStore
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError
from connect.platform.messaging.business_events import OutboxBusinessEvents

TENANT = UUID("11111111-1111-4111-8111-111111111111")
OTHER = UUID("22222222-2222-4222-8222-222222222222")
USER = UUID("33333333-3333-4333-8333-333333333333")
PERSON = UUID("44444444-4444-4444-8444-444444444441")
SECOND = UUID("44444444-4444-4444-8444-444444444442")
RECORD = UUID("55555555-5555-4555-8555-555555555551")
# 15:00 UTC: 10:00 in New York, 07:00 in Los Angeles.
NOW = datetime(2026, 11, 23, 15, 0, tzinfo=UTC)
PHONE = "5550100142"

REMINDER = TemplateDef(
    owner="testing",
    key="reminder",
    channel="text",
    label="A reminder",
    audience="patient",
    built_in="{client_name}: see you soon. Reply STOP to stop.",
    fields=("client_name", "first_name"),
    known={"client_name": "Business", "first_name": "First name", "secret": "Secret"},
    refusal="{field} cannot go in a reminder",
    owner_name="Testing",
    fallback={"first_name": "there"},
    needs_stop=True,
)


class KeptOutbox:
    """The tenant's outbox: what Connect Intelligence would be told."""

    def __init__(self) -> None:
        self.rows: list[tuple[str, dict[str, object]]] = []

    def append(
        self,
        *,
        tenant_id: UUID | None,
        event_type: str,
        payload: Mapping[str, object],
        occurred_at: datetime,
    ) -> UUID:
        self.rows.append((event_type, dict(payload)))
        return uuid4()


class Rig:
    def __init__(self, *, reach: Reach | None = None) -> None:
        self.outbox = KeptOutbox()
        self.clock = NOW
        self.store = MemoryMessagingStore()
        self.people = FixedReach(
            {
                PERSON: reach
                or Reach(found=True, text=True, email=True, phone=PHONE, email_address="p@x.test")
            }
        )
        self.provider = FakeProvider()
        self.service = MessagingService(
            self.store,
            self.people,
            provider=self.provider,
            delivery=self.provider,
            templates=(REMINDER,),
            self_retrying=("intake",),
            now=lambda: self.clock,
            events=OutboxBusinessEvents(self.outbox),
        )

    def out(self, **changes: object) -> Outgoing:
        base = Outgoing(
            tenant_id=TENANT,
            channel="text",
            contact_id=PERSON,
            address=PHONE,
            body="Your order is ready. Reply STOP to stop.",
            purpose="care",
            module="testing",
            idempotency_key="k1",
            record_type="test_record",
            record_id=RECORD,
            template_key="reminder",
        )
        return replace(base, **changes)  # pyright: ignore[reportArgumentType]


# ---- templates ---------------------------------------------------------------------------


async def test_a_template_is_changed_with_versions_and_reset_to_the_built_in_wording() -> None:
    rig = Rig()
    [view] = await rig.service.templates(TENANT, "testing")
    assert (view.body, view.version, view.definition.owner) == ("", 0, "testing")
    saved = await rig.service.save_template(
        TENANT, "testing", "reminder", "text", "Hi {first_name}. Reply STOP to stop.", by=USER
    )
    assert (saved.version, saved.body) == (1, "Hi {first_name}. Reply STOP to stop.")
    same = await rig.service.save_template(
        TENANT, "testing", "reminder", "text", "Hi {first_name}. Reply STOP to stop.", by=USER
    )
    assert same.version == 1
    reset = await rig.service.reset_template(TENANT, "testing", "reminder", "text", by=USER)
    assert (reset.version, reset.body) == (2, "")
    # Another organization sees only the built-in wording.
    [theirs] = await rig.service.templates(OTHER, "testing")
    assert theirs.version == 0
    with pytest.raises(NotFoundError):
        await rig.service.template(TENANT, "testing", "reminder", "email")


def test_the_rules_of_a_template_refuse_what_it_may_not_use() -> None:
    with pytest.raises(ValidationError, match="cannot go in a reminder"):
        clean_body(REMINDER, "{secret} Reply STOP")
    with pytest.raises(ValidationError, match="not a merge field Testing knows"):
        clean_body(REMINDER, "{nothing} Reply STOP")
    with pytest.raises(ValidationError, match="must say how to stop"):
        clean_body(REMINDER, "Hi {first_name}")
    with pytest.raises(ValidationError, match="under 1600"):
        clean_body(REMINDER, "x" * 1601 + " STOP")
    with pytest.raises(ValidationError, match="both braces"):
        clean_body(REMINDER, "Hi {first_name STOP")
    assert render(REMINDER, "Hi {first_name}, {secret}.", {}) == "Hi there, ."


# ---- the consent gate --------------------------------------------------------------------


def test_the_gate_says_why_a_message_may_not_go() -> None:
    ok = Reach(found=True, text=True, phone=PHONE)
    assert refusal("care", "text", PHONE, ok) == ""
    assert refusal("care", "text", "+1 (555) 010-0142", ok) == ""
    assert "not on file" in refusal("care", "text", PHONE, Reach(found=False))
    assert "merged" in refusal("transactional", "text", PHONE, replace(ok, merged=True))
    assert "inactive" in refusal("transactional", "text", PHONE, replace(ok, active=False))
    dnc = replace(ok, do_not_contact=True)
    assert "do not contact" in refusal("transactional", "text", PHONE, dnc)
    none = Reach(found=True)
    assert refusal("transactional", "text", PHONE, none) == ""
    assert "no consent on file to text" in refusal("care", "text", PHONE, none)
    assert "no consent on file to email" in refusal("marketing", "email", "a@x.test", none)
    assert "at this address" in refusal("care", "text", "5550100999", ok)
    assert "no consent on file to call" in refusal("care", "voice", PHONE, ok)
    assert "not sent to a contact" in refusal("care", "fax", PHONE, ok)


async def test_a_refused_message_is_kept_as_blocked_and_nothing_is_sent() -> None:
    rig = Rig(reach=Reach(found=True, text=True, phone=PHONE, do_not_contact=True))
    sent = await rig.service.send(rig.out(purpose="transactional"))
    assert sent.status == "blocked" and "do not contact" in sent.problem
    assert rig.provider.taken == []
    assert (await rig.service.get(TENANT, sent.id)) == sent
    no_contact = await rig.service.send(rig.out(contact_id=None))
    assert no_contact.status == "blocked" and "names no contact" in no_contact.problem
    with pytest.raises(ValidationError, match="fax is not sent through messaging"):
        await rig.service.send(rig.out(channel="fax"))


async def test_a_transactional_reply_goes_without_channel_consent_a_care_one_does_not() -> None:
    rig = Rig(reach=Reach(found=True))
    care = await rig.service.send(rig.out())
    assert care.status == "blocked" and "no consent" in care.problem
    reply = await rig.service.send(rig.out(purpose="transactional", idempotency_key="k2"))
    assert (reply.status, reply.provider_ref) == ("queued", "FAKE-1")
    assert rig.provider.taken[0].to == PHONE and reply.sent_at == NOW


async def test_a_sent_message_keeps_its_words_address_and_history() -> None:
    rig = Rig()
    sent = await rig.service.send(rig.out(sent_by=USER, employee="tester"))
    assert (sent.status, sent.address, sent.body, sent.employee) == (
        "queued",
        PHONE,
        "Your order is ready. Reply STOP to stop.",
        "tester",
    )
    assert sent.source == "person" and sent.direction == "out"
    [attempt] = await rig.service.attempts(TENANT, sent.id)
    assert (attempt.status, attempt.provider_ref, attempt.by) == ("queued", "FAKE-1", USER)
    page, total = await rig.service.page(TENANT, contact_id=PERSON)
    assert total == 1 and page[0].id == sent.id
    page, total = await rig.service.page(TENANT, record_type="test_record", record_id=RECORD)
    assert total == 1
    with pytest.raises(ValidationError, match="name a contact"):
        await rig.service.page(TENANT)
    with pytest.raises(NotFoundError):
        await rig.service.attempts(OTHER, sent.id)
    # Words are not kept when the sender writes them again itself.
    bare = await rig.service.send(rig.out(idempotency_key="k2", keep_words=False))
    assert bare.body == "" and bare.address == PHONE


async def test_intelligence_is_told_how_each_message_went_without_its_words() -> None:
    rig = Rig()
    sent = await rig.service.send(rig.out(sent_by=USER))
    [(kind, payload)] = rig.outbox.rows
    assert kind == "messaging.patient_contacted"
    assert payload["record_type"] == "test_record" and payload["record_id"] == str(RECORD)
    assert (payload["code"], payload["outcome"], payload["actor_kind"]) == (
        "text",
        "queued",
        "person",
    )
    attributes = payload["attributes"]
    assert isinstance(attributes, dict) and attributes["message_id"] == str(sent.id)
    assert PHONE not in str(rig.outbox.rows) and "ready" not in str(rig.outbox.rows)
    other = Rig(reach=Reach(found=True))
    await other.service.send(other.out())
    assert [kind for kind, _ in other.outbox.rows] == ["messaging.communication_failed"]


async def test_a_provider_failure_is_kept_then_raised_and_a_person_sends_it_again() -> None:
    rig = Rig()
    rig.provider.down = True
    with pytest.raises(OutsideSystemError):
        await rig.service.send(rig.out())
    [failed] = list(rig.store.rows.values())
    assert failed.status == "failed" and failed.problem == "the provider is down"
    rig.provider.down = False
    again = await rig.service.resend(TENANT, failed.id, by=USER)
    assert again.id == failed.id and again.status == "queued"
    assert [a.status for a in await rig.service.attempts(TENANT, failed.id)] == [
        "failed",
        "queued",
    ]
    assert rig.provider.taken[0].key == f"{failed.id}:resend:1"
    with pytest.raises(ConflictError, match="did not go"):
        await rig.service.resend(TENANT, failed.id, by=USER)


async def test_a_message_its_module_sends_again_or_without_words_is_not_resent_here() -> None:
    rig = Rig(reach=Reach(found=True))
    intake = await rig.service.send(rig.out(module="intake"))
    assert intake.status == "blocked"
    with pytest.raises(ConflictError, match="Intake sends this message again itself"):
        await rig.service.resend(TENANT, intake.id, by=USER)
    bare = await rig.service.send(rig.out(idempotency_key="k2", keep_words=False))
    with pytest.raises(ConflictError, match="were not kept"):
        await rig.service.resend(TENANT, bare.id, by=USER)
    with pytest.raises(NotFoundError):
        await rig.service.resend(OTHER, bare.id, by=USER)


# ---- quiet hours -------------------------------------------------------------------------


def test_the_quiet_hours_run_across_midnight_in_the_given_time_zone() -> None:
    hours = QuietHours()
    assert quiet_until(NOW, hours, "America/New_York") is None
    assert quiet_until(NOW, hours, "America/Los_Angeles") == datetime(
        2026, 11, 23, 16, 0, tzinfo=UTC
    )
    late = datetime(2026, 11, 24, 3, 0, tzinfo=UTC)  # 22:00 in New York
    assert quiet_until(late, hours, "America/New_York") == datetime(2026, 11, 24, 13, 0, tzinfo=UTC)
    lunch = QuietHours(start="12:00", end="13:00")
    noon = datetime(2026, 11, 23, 17, 30, tzinfo=UTC)
    assert quiet_until(noon, lunch, "America/New_York") == datetime(2026, 11, 23, 18, 0, tzinfo=UTC)
    assert quiet_until(NOW, hours, "Not/AZone") is None


async def test_a_care_text_waits_out_the_quiet_hours_and_goes_when_they_end() -> None:
    rig = Rig(reach=Reach(found=True, text=True, phone=PHONE, time_zone="America/Los_Angeles"))
    held = await rig.service.send(rig.out())
    assert (held.status, held.not_before) == (
        "scheduled",
        datetime(2026, 11, 23, 16, 0, tzinfo=UTC),
    )
    assert rig.provider.taken == []
    # A transactional reply and an email are not held.
    reply = await rig.service.send(rig.out(purpose="transactional", idempotency_key="k2"))
    assert reply.status == "queued"
    assert await rig.service.send_due(TENANT) == 0
    rig.clock = NOW + timedelta(hours=1, minutes=1)
    assert await rig.service.send_due(TENANT) == 1
    assert (await rig.service.existing(TENANT, held.id)).status == "queued"
    assert len(rig.provider.taken) == 2


async def test_a_message_whose_words_are_not_kept_is_left_to_its_module() -> None:
    rig = Rig(reach=Reach(found=True, text=True, phone=PHONE, time_zone="America/Chicago"))
    rig.clock = datetime(2026, 11, 24, 4, 0, tzinfo=UTC)  # 22:00 in Chicago
    held = await rig.service.send(rig.out(keep_words=False, module="intake"))
    assert held.status == "scheduled"
    rig.clock = datetime(2026, 11, 24, 15, 0, tzinfo=UTC)
    assert await rig.service.send_due(TENANT) == 0
    assert [m.id for m in await rig.service.module_due(TENANT, "intake", rig.clock)] == [held.id]


async def test_the_quiet_hours_are_the_clients_to_change() -> None:
    rig = Rig()
    assert (await rig.service.quiet_hours(TENANT)) == QuietHours()
    saved = await rig.service.save_quiet_hours(TENANT, "22:30", "07:00", by=USER)
    assert (saved.start, saved.end, saved.updated_by) == ("22:30", "07:00", USER)
    assert (await rig.service.quiet_hours(OTHER)) == QuietHours()
    with pytest.raises(ValidationError):
        await rig.service.save_quiet_hours(TENANT, "25:00", "07:00", by=USER)
    with pytest.raises(ValidationError, match="different times"):
        await rig.service.save_quiet_hours(TENANT, "07:00", "07:00", by=USER)


# ---- replies -----------------------------------------------------------------------------


def test_only_a_whole_reply_is_a_keyword() -> None:
    assert keyword(" Stop. ") == "stop"
    assert keyword("UNSUBSCRIBE") == "stop"
    assert keyword("start") == "start"
    assert keyword("help") == "help"
    assert keyword("please stop texting") is None


async def test_stop_turns_off_text_consent_for_every_contact_at_the_number() -> None:
    rig = Rig()
    rig.people.people[SECOND] = Reach(found=True, text=True, phone=PHONE)
    await rig.service.send(rig.out())
    await rig.service.send(rig.out(contact_id=SECOND, idempotency_key="k2"))
    stop = await rig.service.receive(TENANT, channel="text", address="+15550100142", body="STOP")
    assert stop.keyword == "stop" and set(stop.changed) == {PERSON, SECOND}
    assert stop.message.direction == "in" and stop.message.status == "received"
    assert stop.message.contact_id in (PERSON, SECOND)
    assert "STOP" in stop.message.problem
    assert not rig.people.people[PERSON].text and not rig.people.people[SECOND].text
    # Now a care text is refused.
    after = await rig.service.send(rig.out(idempotency_key="k3"))
    assert after.status == "blocked"
    start = await rig.service.receive(TENANT, channel="text", address=PHONE, body="start")
    assert start.keyword == "start" and rig.people.people[PERSON].text
    plain = await rig.service.receive(TENANT, channel="text", address=PHONE, body="Thanks!")
    assert plain.keyword is None and plain.changed == () and plain.message.body == "Thanks!"
    stranger = await rig.service.receive(TENANT, channel="text", address="5550100999", body="STOP")
    assert stranger.message.contact_id is None and stranger.changed == ()
    with pytest.raises(ValidationError):
        await rig.service.receive(TENANT, channel="fax", address=PHONE, body="STOP")


async def test_a_merged_contacts_messages_follow_the_one_kept() -> None:
    rig = Rig()
    sent = await rig.service.send(rig.out())
    await FollowContactMerges(rig.store).contact_merged(TENANT, SECOND, PERSON)
    moved = await rig.service.existing(TENANT, sent.id)
    assert moved.contact_id == SECOND


async def test_a_module_records_and_settles_its_own_messages() -> None:
    rig = Rig()
    planned = Message(
        id=UUID("66666666-6666-4666-8666-666666666661"),
        tenant_id=TENANT,
        channel="fax",
        status="scheduled",
        created_at=NOW,
        record_type="test_record",
        record_id=RECORD,
        module="testing",
        template_key="reminder",
        not_before=NOW,
    )
    await rig.service.record(planned)
    await rig.service.update(replace(planned, status="cancelled", problem="no longer needed"))
    assert [a.status for a in await rig.service.attempts(TENANT, planned.id)] == [
        "scheduled",
        "cancelled",
    ]
    assert [m.id for m in await rig.service.for_record(TENANT, "test_record", RECORD)] == [
        planned.id
    ]
    with pytest.raises(NotFoundError):
        await rig.service.update(replace(planned, id=SECOND))
    with pytest.raises(ValidationError, match="record type"):
        await rig.service.record(replace(planned, id=SECOND, record_type="Not A Type"))
