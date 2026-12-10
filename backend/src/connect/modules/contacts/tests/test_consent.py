"""Contact permission in memory: consent events, revocation, the outbound switch, call
terms and the one answer `may_contact`. All data is invented."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from connect.modules.contacts.application.consent import ConsentEventsFollow, ConsentService
from connect.modules.contacts.domain.consent_events import (
    OUTBOUND_WORDING_VERSION,
    ConsentEvent,
    NewConsent,
    OutboundSetting,
)
from connect.modules.contacts.domain.people import ChannelConsent, Person
from connect.modules.contacts.domain.record import channel_refusal
from connect.modules.contacts.tests.fakes import MemoryContactStore
from connect.platform.audit import AuditRecord
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError

TENANT = UUID("11111111-1111-4111-8111-111111111111")
USER = UUID("33333333-3333-4333-8333-333333333333")
PERSON = UUID("44444444-4444-4444-8444-444444444441")
OTHER = UUID("44444444-4444-4444-8444-444444444442")
NOW = datetime(2026, 12, 6, 15, 0, tzinfo=UTC)
PHONE = "5550100142"


class MemoryConsentStore:
    def __init__(self) -> None:
        self.rows: dict[UUID, ConsentEvent] = {}
        self.setting: OutboundSetting | None = None

    async def events(self, tenant_id: UUID, contact_id: UUID) -> list[ConsentEvent]:
        return sorted(
            (
                one
                for one in self.rows.values()
                if one.tenant_id == tenant_id and one.contact_id == contact_id
            ),
            key=lambda one: one.given_at,
            reverse=True,
        )

    async def get_event(self, tenant_id: UUID, event_id: UUID) -> ConsentEvent | None:
        found = self.rows.get(event_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def add_event(self, event: ConsentEvent) -> None:
        assert event.id not in self.rows
        self.rows[event.id] = event

    async def save_revocation(self, event: ConsentEvent) -> None:
        before = self.rows[event.id]
        assert before.revoked_at is None, "the database revokes an event once"
        self.rows[event.id] = replace(
            before,
            revoked_at=event.revoked_at,
            revoked_how=event.revoked_how,
            revoked_by=event.revoked_by,
        )

    async def repoint(self, tenant_id: UUID, from_id: UUID, to_id: UUID) -> None:
        for key, one in list(self.rows.items()):
            if one.tenant_id == tenant_id and one.contact_id == from_id:
                self.rows[key] = replace(one, contact_id=to_id)

    async def outbound(self, tenant_id: UUID) -> OutboundSetting | None:
        return self.setting

    async def save_outbound(self, tenant_id: UUID, setting: OutboundSetting) -> None:
        self.setting = setting


class Audit:
    def __init__(self) -> None:
        self.entries: list[AuditRecord] = []

    async def record(self, entry: AuditRecord) -> None:
        self.entries.append(entry)


class Rig:
    def __init__(self, consent: ChannelConsent | None = None) -> None:
        self.clock = NOW
        self.people = MemoryContactStore()
        self.people.rows[PERSON] = Person(PERSON, TENANT, "Testa", "Sampleton", NOW, NOW)
        if consent is not None:
            self.people.consents[PERSON] = consent
        self.store = MemoryConsentStore()
        self.audit = Audit()
        self.service = ConsentService(
            self.store, self.people, audit=self.audit, now=lambda: self.clock, make_id=uuid4
        )

    def later(self, minutes: int = 1) -> datetime:
        self.clock = self.clock + timedelta(minutes=minutes)
        return self.clock

    async def give(self, channel: str, purpose: str, **extra: object) -> ConsentEvent:
        values: dict[str, object] = {
            "source": "web_form",
            "wording_text": "I agree to be contacted.",
            "wording_version": "v3",
        }
        values.update(extra)
        new = NewConsent(
            channel=channel,
            purpose=purpose,
            given_at=self.later(),
            **values,  # type: ignore[arg-type]
        )
        return await self.service.record(TENANT, PERSON, new, by=USER)


# ---- what today's sends see stays the same ------------------------------------------------


@pytest.mark.parametrize("purpose", ["transactional", "care", "marketing"])
@pytest.mark.parametrize("channel", ["text", "email", "voice"])
@pytest.mark.parametrize("agreed", [True, False])
async def test_without_events_the_answer_is_the_channel_rule(
    purpose: str, channel: str, agreed: bool
) -> None:
    consent = ChannelConsent(text=agreed, email=agreed, call=agreed, phone=PHONE)
    rig = Rig(consent)
    verdict = await rig.service.may_contact(TENANT, PERSON, channel, purpose)
    person = rig.people.rows[PERSON]
    expected = channel_refusal(person, consent, purpose=purpose, channel=channel)
    assert verdict.allowed is (expected == "")
    if expected:
        assert verdict.reason == expected
    else:
        assert verdict.reason


async def test_do_not_contact_wins_over_every_consent() -> None:
    rig = Rig(ChannelConsent(text=True, phone=PHONE))
    await rig.give("text", "acquisition")
    rig.people.rows[PERSON] = replace(rig.people.rows[PERSON], do_not_contact=True)
    for purpose in ("care", "acquisition", "transactional"):
        verdict = await rig.service.may_contact(TENANT, PERSON, "text", purpose)
        assert not verdict.allowed
        assert verdict.reason == "the contact is marked do not contact"


async def test_a_contact_not_on_file_is_refused() -> None:
    rig = Rig()
    verdict = await rig.service.may_contact(TENANT, OTHER, "text", "care")
    assert not verdict.allowed and verdict.reason == "the contact is not on file"


# ---- consent events -----------------------------------------------------------------------


async def test_a_consent_event_is_the_reason_and_turns_the_channel_on() -> None:
    rig = Rig()
    event = await rig.give("text", "care_coordination", address="(555) 010-0142")
    assert event.address == PHONE
    assert rig.people.consents[PERSON].text is True
    assert rig.people.consents[PERSON].phone == PHONE
    verdict = await rig.service.may_contact(TENANT, PERSON, "text", "care")
    assert verdict.allowed and verdict.rule == "consent_event"
    assert verdict.consent_event_id == event.id
    assert "web form" in verdict.reason and "v3" in verdict.reason


async def test_acquisition_consent_does_not_turn_on_care_or_marketing() -> None:
    rig = Rig()
    await rig.give("text", "acquisition", source="meta_lead_form")
    assert rig.people.consents.get(PERSON, ChannelConsent()).text is False
    care = await rig.service.may_contact(TENANT, PERSON, "text", "care")
    assert not care.allowed
    acquisition = await rig.service.may_contact(TENANT, PERSON, "text", "acquisition")
    assert acquisition.allowed and acquisition.rule == "consent_event"
    assert "meta lead form" in acquisition.reason


async def test_a_lead_form_without_its_wording_is_refused() -> None:
    rig = Rig()
    with pytest.raises(ValidationError):
        await rig.give("text", "acquisition", wording_text="", wording_version="")


async def test_call_terms_apply_to_calls_only() -> None:
    rig = Rig()
    with pytest.raises(ValidationError):
        await rig.give("text", "care_coordination", ai_disclosure=True)


async def test_consent_cannot_be_given_for_every_purpose_or_in_the_future() -> None:
    rig = Rig()
    with pytest.raises(ValidationError):
        await rig.give("email", "all")
    with pytest.raises(ValidationError):
        await rig.service.record(
            TENANT,
            PERSON,
            NewConsent(
                channel="email",
                purpose="marketing",
                source="staff",
                given_at=NOW + timedelta(days=1),
            ),
            by=USER,
        )


async def test_revoking_a_purpose_stops_it_and_stays_on_file() -> None:
    rig = Rig(ChannelConsent(email=True, email_address="testa@example.test"))
    event = await rig.give("email", "marketing")
    rig.later()
    revoked = await rig.service.revoke(TENANT, PERSON, event.id, how="phone", by=USER)
    assert revoked.revoked_at == rig.clock and revoked.revoked_how == "phone"
    assert len(await rig.service.events(TENANT, PERSON)) == 1
    marketing = await rig.service.may_contact(TENANT, PERSON, "email", "marketing")
    assert not marketing.allowed and marketing.rule == "revoked"
    assert "by phone" in marketing.reason
    # Care still goes on the channel consent: only marketing was withdrawn.
    care = await rig.service.may_contact(TENANT, PERSON, "email", "care")
    assert care.allowed and care.rule == "channel_consent"
    with pytest.raises(ConflictError):
        await rig.service.revoke(TENANT, PERSON, event.id, how="phone", by=USER)


async def test_a_new_consent_after_a_revocation_counts_again() -> None:
    rig = Rig(ChannelConsent(email=True))
    first = await rig.give("email", "marketing")
    await rig.service.revoke(TENANT, PERSON, first.id, how="email", by=USER)
    second = await rig.give("email", "marketing")
    verdict = await rig.service.may_contact(TENANT, PERSON, "email", "marketing")
    assert verdict.allowed and verdict.consent_event_id == second.id


async def test_revoking_every_purpose_turns_the_channel_off() -> None:
    rig = Rig()
    active = await rig.give("voice", "care_coordination")
    assert rig.people.consents[PERSON].call is True
    await rig.service.record(
        TENANT,
        PERSON,
        NewConsent(
            channel="voice", purpose="all", action="revoked", source="phone", given_at=rig.later()
        ),
        by=USER,
    )
    assert rig.people.consents[PERSON].call is False
    assert rig.store.rows[active.id].revoked_at is not None
    verdict = await rig.service.may_contact(TENANT, PERSON, "voice", "care")
    assert not verdict.allowed


async def test_revoking_another_contacts_event_is_not_found() -> None:
    rig = Rig()
    event = await rig.give("text", "care_coordination")
    rig.people.rows[OTHER] = Person(OTHER, TENANT, "Other", "Person", NOW, NOW)
    with pytest.raises(NotFoundError):
        await rig.service.revoke(TENANT, OTHER, event.id, how="phone", by=USER)


# ---- STOP and START -------------------------------------------------------------------------


async def test_stop_revokes_text_consents_and_stops_acquisition_for_good() -> None:
    rig = Rig()
    lead = await rig.give("text", "acquisition", source="meta_lead_form")
    care = await rig.give("text", "care_coordination")
    rig.later()
    stop = await rig.service.text_reply(TENANT, PERSON, agreed=False, address=PHONE)
    assert stop is not None and stop.action == "revoked" and stop.purpose == "all"
    assert stop.source == "text_reply" and stop.module == "messaging"
    assert rig.store.rows[lead.id].revoked_how == "text_reply"
    assert rig.store.rows[care.id].revoked_how == "text_reply"
    rig.later()
    start = await rig.service.text_reply(TENANT, PERSON, agreed=True, address=PHONE)
    assert start is not None and start.purpose == "care_coordination"
    acquisition = await rig.service.may_contact(TENANT, PERSON, "text", "acquisition")
    assert not acquisition.allowed and acquisition.rule == "revoked"


async def test_after_stop_and_start_marketing_follows_the_channel_consent() -> None:
    # Messaging turns the text consent off at STOP and on at START, as it did before; the
    # events never stop a care or marketing text the channel consent allows.
    rig = Rig(ChannelConsent(text=True, phone=PHONE))
    await rig.give("text", "marketing")
    await rig.service.text_reply(TENANT, PERSON, agreed=False, address=PHONE)
    await rig.service.text_reply(TENANT, PERSON, agreed=True, address=PHONE)
    verdict = await rig.service.may_contact(TENANT, PERSON, "text", "marketing")
    assert verdict.allowed and verdict.rule == "channel_consent"


# ---- the outbound switch --------------------------------------------------------------------


async def test_acquisition_without_consent_waits_for_the_outbound_switch() -> None:
    rig = Rig()
    refused = await rig.service.may_contact(TENANT, PERSON, "text", "acquisition")
    assert not refused.allowed and refused.rule == "no_consent"
    assert "outbound to people who did not ask is off" in refused.reason
    with pytest.raises(ValidationError):
        await rig.service.switch_outbound(
            TENANT,
            on=True,
            confirmed=False,
            wording_version=OUTBOUND_WORDING_VERSION,
            by=USER,
            email="admin@example.test",
        )
    with pytest.raises(ConflictError):
        await rig.service.switch_outbound(
            TENANT, on=True, confirmed=True, wording_version="old", by=USER, email=""
        )
    assert rig.audit.entries == []
    setting = await rig.service.switch_outbound(
        TENANT,
        on=True,
        confirmed=True,
        wording_version=OUTBOUND_WORDING_VERSION,
        by=USER,
        email="admin@example.test",
    )
    assert setting.unasked_outbound and setting.confirmed_by == USER
    assert setting.confirmed_at == NOW
    entry = rig.audit.entries[-1]
    assert entry.action == "contacts.outbound_unasked.on" and entry.actor_id == USER
    allowed = await rig.service.may_contact(TENANT, PERSON, "text", "acquisition")
    assert allowed.allowed and allowed.rule == "unasked_outbound"
    assert "admin@example.test" in allowed.reason
    # The switch never reaches care or marketing.
    assert not (await rig.service.may_contact(TENANT, PERSON, "text", "care")).allowed
    off = await rig.service.switch_outbound(
        TENANT, on=False, confirmed=False, wording_version="", by=USER, email=""
    )
    assert not off.unasked_outbound and off.confirmed_by == USER
    assert rig.audit.entries[-1].action == "contacts.outbound_unasked.off"
    assert not (await rig.service.may_contact(TENANT, PERSON, "text", "acquisition")).allowed


async def test_the_switch_never_overrides_a_stop() -> None:
    rig = Rig()
    await rig.service.switch_outbound(
        TENANT,
        on=True,
        confirmed=True,
        wording_version=OUTBOUND_WORDING_VERSION,
        by=USER,
        email="admin@example.test",
    )
    await rig.service.text_reply(TENANT, PERSON, agreed=False, address=PHONE)
    verdict = await rig.service.may_contact(TENANT, PERSON, "text", "acquisition")
    assert not verdict.allowed and verdict.rule == "revoked"


# ---- calls ----------------------------------------------------------------------------------


async def test_an_ai_voice_or_a_recording_needs_the_persons_agreement() -> None:
    rig = Rig(ChannelConsent(call=True, phone=PHONE))
    plain = await rig.service.may_contact(TENANT, PERSON, "voice", "care", ai_voice=True)
    assert not plain.allowed and plain.rule == "call_terms"
    assert "AI voice" in plain.reason
    await rig.give("voice", "care_coordination", source="phone", ai_disclosure=True)
    ai = await rig.service.may_contact(TENANT, PERSON, "voice", "care", ai_voice=True)
    assert ai.allowed and ai.ai_disclosure and not ai.recording_consent
    recorded = await rig.service.may_contact(
        TENANT, PERSON, "voice", "care", ai_voice=True, recorded=True
    )
    assert not recorded.allowed and "recorded" in recorded.reason
    # A call that is neither still goes as before.
    assert (await rig.service.may_contact(TENANT, PERSON, "voice", "care")).allowed


async def test_an_outbound_ai_call_to_a_lead_needs_more_than_the_switch() -> None:
    rig = Rig()
    await rig.service.switch_outbound(
        TENANT,
        on=True,
        confirmed=True,
        wording_version=OUTBOUND_WORDING_VERSION,
        by=USER,
        email="admin@example.test",
    )
    verdict = await rig.service.may_contact(TENANT, PERSON, "voice", "acquisition", ai_voice=True)
    assert not verdict.allowed and verdict.rule == "call_terms"


async def test_call_consent_on_the_record_is_kept_as_an_event() -> None:
    rig = Rig()
    given = await rig.service.call_consent_recorded(
        TENANT,
        PERSON,
        call=True,
        written=True,
        source="signed_form",
        wording_version="2026-1",
        by=USER,
    )
    assert given.source == "paper" and given.wording_version == "2026-1"
    withdrawn = await rig.service.call_consent_recorded(
        TENANT, PERSON, call=False, written=False, source="", wording_version="", by=USER
    )
    assert withdrawn.action == "revoked" and withdrawn.purpose == "all"
    assert rig.store.rows[given.id].revoked_at is not None


async def test_the_matrix_answers_every_channel_and_purpose() -> None:
    rig = Rig(ChannelConsent(text=True, phone=PHONE))
    verdicts = await rig.service.permissions(TENANT, PERSON)
    assert len(verdicts) == 12
    by = {(one.channel, one.purpose): one for one in verdicts}
    assert by["text", "care_coordination"].allowed
    assert not by["text", "acquisition"].allowed
    assert not by["email", "marketing"].allowed


async def test_events_follow_a_merge() -> None:
    rig = Rig()
    event = await rig.give("text", "care_coordination")
    await ConsentEventsFollow(rig.store).contact_merged(TENANT, OTHER, PERSON)
    assert rig.store.rows[event.id].contact_id == OTHER
