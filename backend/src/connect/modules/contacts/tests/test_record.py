"""The record around a contact with storage in memory: the allowed-channels rule, branch on
a contact and branch scoping, search by phone, member id and order number, recent contacts,
header alerts and the allergy and disease lists, the history of changes, the inactivate
guard, the identity lock, the quick add with a first order, the face sheet, equipment and
birthday greetings. All names and numbers are invented."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from datetime import UTC, date, datetime
from uuid import UUID, uuid4

import pytest

from connect.modules.contacts.application.contacts import ContactService
from connect.modules.contacts.application.record import HIDDEN, ContactRecordService
from connect.modules.contacts.application.record_ports import (
    FirstOrder,
    FirstOrderLine,
    MadeOrder,
    RecordPorts,
)
from connect.modules.contacts.domain.lists import DEFAULT_LISTS
from connect.modules.contacts.domain.people import ChannelConsent, Person
from connect.modules.contacts.domain.record import (
    ClinicalEntry,
    EquipmentLine,
    FaceSheet,
    MessageChannel,
    PolicyLine,
    allowed_channels,
    birthday_dates,
    channel_refusal,
    greeting_channel,
)
from connect.modules.contacts.infrastructure.face_sheet_pdf import PillowFaceSheetPrinter
from connect.modules.contacts.tests.fakes import (
    FixedLists,
    MemoryContactStore,
    MemoryProfileStore,
    MemoryRecordStore,
)
from connect.modules.contacts.tests.test_contacts import PATIENT_LISTS
from connect.platform.common.errors import ConflictError, ValidationError

TENANT = UUID("11111111-1111-4111-8111-111111111111")
USER = UUID("33333333-3333-4333-8333-333333333333")
OTHER_USER = UUID("44444444-4444-4444-8444-444444444444")
NORTH = UUID("55555555-5555-4555-8555-555555555551")
SOUTH = UUID("55555555-5555-4555-8555-555555555552")
NOW = datetime(2026, 12, 3, 15, tzinfo=UTC)
MOBILE = "5550100142"


class Orders:
    def __init__(self) -> None:
        self.open: dict[UUID, int] = {}
        self.numbers: dict[str, UUID] = {}
        self.external: dict[str, UUID] = {}
        self.tracking: dict[str, UUID] = {}
        self.made: list[tuple[UUID, FirstOrder]] = []

    async def open_orders(self, tenant_id: UUID, contact_id: UUID) -> int:
        return self.open.get(contact_id, 0)

    async def contact_of(self, tenant_id: UUID, number: str) -> UUID | None:
        return self.numbers.get(number)

    async def contacts_of_external(self, tenant_id: UUID, external_id: str) -> list[UUID]:
        found = self.external.get(external_id)
        return [found] if found else []

    async def contacts_of_tracking(self, tenant_id: UUID, tracking: str) -> list[UUID]:
        found = self.tracking.get(tracking)
        return [found] if found else []

    async def add(
        self, tenant_id: UUID, by: UUID, contact_id: UUID, order: FirstOrder
    ) -> MadeOrder:
        self.made.append((contact_id, order))
        return MadeOrder(uuid4(), "O-1001")


class Equipment:
    def __init__(self) -> None:
        self.lines: dict[UUID, list[EquipmentLine]] = {}

    async def on_file(self, tenant_id: UUID, contact_id: UUID) -> list[EquipmentLine]:
        return self.lines.get(contact_id, [])


class Policies:
    def __init__(self) -> None:
        self.members: dict[str, list[UUID]] = {}

    async def with_member(self, tenant_id: UUID, member_id: str) -> list[UUID]:
        return self.members.get(member_id, [])

    async def of_contact(self, tenant_id: UUID, contact_id: UUID) -> list[PolicyLine]:
        return [PolicyLine("P", "Sample Health Plan", "X123", "G1", "2026-01-01", "")]


class Branches:
    async def names(self, tenant_id: UUID) -> Mapping[UUID, str]:
        return {NORTH: "North", SOUTH: "South"}

    async def organization(self, tenant_id: UUID, branch_id: UUID | None) -> str:
        return "Sample Medical Supply"


class Greeter:
    def __init__(self) -> None:
        self.sent: list[tuple[UUID, str, str]] = []

    async def greet(
        self, tenant_id: UUID, person: Person, channel: MessageChannel, address: str, key: str
    ) -> UUID | None:
        self.sent.append((person.id, channel, address))
        return uuid4()


class Filer:
    def __init__(self) -> None:
        self.filed: list[bytes] = []

    async def file(
        self, tenant_id: UUID, by: UUID, contact_id: UUID, title: str, pdf: bytes
    ) -> UUID:
        self.filed.append(pdf)
        return uuid4()


class Rig:
    def __init__(self) -> None:
        self.people = MemoryContactStore()
        self.profiles = MemoryProfileStore()
        self.store = MemoryRecordStore()
        self.orders = Orders()
        self.equipment = Equipment()
        self.policies = Policies()
        self.greeter = Greeter()
        self.filer = Filer()
        ports = RecordPorts(
            store=self.store,
            open_orders=self.orders,
            equipment=self.equipment,
            order_numbers=self.orders,
            policies=self.policies,
            branches=Branches(),
            first_orders=self.orders,
            filer=self.filer,
            printer=PillowFaceSheetPrinter(),
            greeter=self.greeter,
        )
        self.contacts = ContactService(
            self.people,
            FixedLists((*DEFAULT_LISTS, *PATIENT_LISTS)),
            profiles=self.profiles,
            now=lambda: NOW,
            ports=ports,
        )
        self.record = ContactRecordService(
            self.contacts, self.people, ports, profiles=self.profiles, now=lambda: NOW
        )

    async def add(self, **changes: object) -> Person:
        added = await self.contacts.add(TENANT, USER, _person(**changes), allow_duplicate=True)
        assert added.contact is not None
        return added.contact


def _person(**changes: object) -> Person:
    person = Person(UUID(int=0), TENANT, "Testa", "Sampleton", NOW, NOW, dob="1950-12-03")
    return replace(person, **changes)  # pyright: ignore[reportArgumentType]


# ---- the allowed-channels rule ---------------------------------------------------------


def test_the_allowed_channels_rule_asks_consent_and_do_not_contact_per_channel() -> None:
    person = _person(mobile=MOBILE, email="t@example.test")
    consent = ChannelConsent(text=True, phone=MOBILE)
    assert channel_refusal(person, consent, purpose="care", channel="text", address=MOBILE) == ""
    assert "no consent" in channel_refusal(
        person, consent, purpose="care", channel="email", address="t@example.test"
    )
    assert "at this address" in channel_refusal(
        person, consent, purpose="care", channel="text", address="5550100199"
    )
    blocked = replace(person, do_not_text=True)
    assert "asked not to be reached by text" in channel_refusal(
        blocked, consent, purpose="transactional", channel="text", address=MOBILE
    )
    assert (
        channel_refusal(blocked, consent, purpose="transactional", channel="email", address="x@y")
        == ""
    )
    assert "do not contact" in channel_refusal(
        replace(person, do_not_contact=True), consent, purpose="transactional", channel="email"
    )
    assert "inactive" in channel_refusal(
        replace(person, active=False), consent, purpose="care", channel="text"
    )
    assert "not on file" in channel_refusal(None, consent, purpose="care", channel="text")
    answers = {a.channel: a for a in allowed_channels(person, consent, "care")}
    assert answers["text"].allowed and answers["text"].address == MOBILE
    assert not answers["email"].allowed and not answers["voice"].allowed


# ---- branch, search and recent ---------------------------------------------------------


async def test_a_contact_has_a_branch_and_search_is_scoped_by_branch_access() -> None:
    rig = Rig()
    north = await rig.add(branch_id=NORTH, first_name="Northa")
    south = await rig.add(branch_id=SOUTH, first_name="Southa")
    none = await rig.add(first_name="Nowhere")
    with pytest.raises(ValidationError, match="branch"):
        await rig.contacts.add(TENANT, USER, _person(branch_id=uuid4()))
    found, total = await rig.contacts.search(TENANT, user_id=USER)
    assert total == 3
    await rig.record.set_branch_access(TENANT, USER, OTHER_USER, frozenset({NORTH}))
    found, total = await rig.contacts.search(TENANT, user_id=OTHER_USER)
    assert {p.id for p in found} == {north.id, none.id}
    found, _ = await rig.contacts.search(TENANT, branch_id=SOUTH)
    assert [p.id for p in found] == [south.id]
    with pytest.raises(ValidationError):
        await rig.record.set_branch_access(TENANT, USER, OTHER_USER, frozenset({uuid4()}))
    await rig.record.opened(TENANT, OTHER_USER, south.id)
    await rig.record.opened(TENANT, OTHER_USER, north.id)
    assert [p.id for p in await rig.record.recent(TENANT, OTHER_USER)] == [north.id]


async def test_search_by_phone_member_id_and_order_number() -> None:
    rig = Rig()
    one = await rig.add(mobile=MOBILE)
    two = await rig.add(first_name="Other")
    found, _ = await rig.contacts.search(TENANT, phone="(555) 010-0142")
    assert [p.id for p in found] == [one.id]
    with pytest.raises(ValidationError):
        await rig.contacts.search(TENANT, phone="12")
    rig.policies.members["X123"] = [two.id]
    found, _ = await rig.contacts.search(TENANT, member_id="X123")
    assert [p.id for p in found] == [two.id]
    rig.orders.numbers["O-77"] = one.id
    found, _ = await rig.contacts.search(TENANT, order_number="O-77")
    assert [p.id for p in found] == [one.id]
    found, _ = await rig.contacts.search(TENANT, order_number="O-404")
    assert found == []
    picks = await rig.record.autocomplete(TENANT, USER, "testa sampleton 12/03/1950")
    assert {p.id for p in picks} == {one.id}
    assert [p.id for p in await rig.record.autocomplete(TENANT, USER, str(two.id))] == [two.id]


# ---- guard, lock and history -----------------------------------------------------------


async def test_a_patient_with_open_orders_is_not_made_inactive() -> None:
    rig = Rig()
    person = await rig.add()
    rig.orders.open[person.id] = 2
    with pytest.raises(ConflictError, match="2 open orders"):
        await rig.contacts.set_active(TENANT, USER, person.id, False)
    rig.orders.open[person.id] = 0
    assert not (await rig.contacts.set_active(TENANT, USER, person.id, False)).active
    history = await rig.record.history(TENANT, person.id, medical=False)
    assert history[0].changes[0].name == "active"


async def test_identity_fields_lock_once_a_device_is_registered() -> None:
    rig = Rig()
    person = await rig.add()
    rig.equipment.lines[person.id] = [
        EquipmentLine(
            uuid4(), "O-1", "E0601", 1, "2026-11-01", serial="SN1", serial_status="delivered"
        )
    ]
    assert await rig.contacts.identity_locked(TENANT, person.id)
    with pytest.raises(ConflictError, match="first name"):
        await rig.contacts.change(TENANT, USER, person.id, replace(person, first_name="Tessa"))
    changed = await rig.contacts.change(TENANT, USER, person.id, replace(person, mobile=MOBILE))
    assert changed.mobile == MOBILE
    unlocked = await rig.contacts.change(
        TENANT, USER, person.id, replace(changed, first_name="Tessa"), override_lock=True
    )
    assert unlocked.first_name == "Tessa"
    await rig.record.save_settings(
        TENANT, USER, birthday_greetings=False, channel="text", lock_identity=False
    )
    assert not await rig.contacts.identity_locked(TENANT, person.id)
    history = await rig.record.history(TENANT, person.id, medical=False)
    named = [e for e in history if [c.name for c in e.changes] == ["first_name"]]
    assert (named[0].changes[0].before, named[0].changes[0].after) == ("Testa", "Tessa")


# ---- alerts and clinical lists ---------------------------------------------------------


async def test_alerts_and_the_allergy_list_show_in_the_header_by_permission() -> None:
    rig = Rig()
    person = await rig.add()
    vip = await rig.record.add_alert(TENANT, USER, person.id, "vip", "")
    await rig.record.add_alert(TENANT, USER, person.id, "insurance", "Secondary ends in March")
    with pytest.raises(ValidationError):
        await rig.record.add_alert(TENANT, USER, person.id, "other", "  ")
    entry = ClinicalEntry(
        UUID(int=0), TENANT, person.id, "allergy", "Latex", NOW, NOW, reaction="Rash", alert=True
    )
    added = await rig.record.add_clinical(TENANT, USER, person.id, entry)
    with pytest.raises(ValidationError):
        await rig.record.add_clinical(TENANT, USER, person.id, replace(entry, onset="2099-01-01"))
    medical = await rig.record.header_alerts(TENANT, person.id, medical=True)
    assert [a.kind for a in medical] == ["vip", "insurance", "allergy"]
    assert medical[2].text == "Latex (Rash)"
    plain = await rig.record.header_alerts(TENANT, person.id, medical=False)
    assert [a.kind for a in plain] == ["vip", "insurance"]
    await rig.record.change_alert(
        TENANT, USER, person.id, vip.id, kind="vip", text="", active=False
    )
    ended = await rig.record.change_clinical(
        TENANT, USER, person.id, added.id, replace(added, active=False)
    )
    assert not ended.active
    assert [a.kind for a in await rig.record.header_alerts(TENANT, person.id, medical=True)] == [
        "insurance"
    ]
    hidden = await rig.record.history(TENANT, person.id, medical=False)
    clinical = [e for e in hidden if e.part == "clinical"]
    assert clinical and all(c.before == HIDDEN for e in clinical for c in e.changes)


# ---- quick add, face sheet and equipment -----------------------------------------------


async def test_a_quick_add_makes_the_patient_and_the_first_order_together() -> None:
    rig = Rig()
    done = await rig.record.quick_add(
        TENANT,
        USER,
        _person(),
        order=FirstOrder(order_type="CPAP", lines=(FirstOrderLine("E0601"),)),
    )
    assert done.added.contact is not None and done.order is not None
    assert rig.orders.made[0][0] == done.added.contact.id
    again = await rig.record.quick_add(TENANT, USER, _person(), order=FirstOrder())
    assert again.added.contact is None and again.order is None and len(rig.orders.made) == 1


async def test_the_face_sheet_is_a_pdf_and_can_be_filed() -> None:
    rig = Rig()
    person = await rig.add(mobile=MOBILE, branch_id=NORTH)
    pdf = await rig.record.face_sheet(TENANT, person.id, medical=True)
    assert pdf.startswith(b"%PDF")
    await rig.record.file_face_sheet(TENANT, USER, person.id, medical=False)
    assert rig.filer.filed[0].startswith(b"%PDF")


def test_the_face_sheet_drawer_takes_many_lines() -> None:
    person = _person(mobile=MOBILE)
    lines = tuple(
        EquipmentLine(uuid4(), f"O-{n}", "A7030", 1, "2026-01-01", serial=f"S{n}")
        for n in range(80)
    )
    sheet = FaceSheet("Sample", NOW, person, equipment=lines, alerts=(("VIP", "VIP"),))
    assert PillowFaceSheetPrinter().face_sheet(sheet).count(b"/Type /Page") >= 2


# ---- birthdays -------------------------------------------------------------------------


def test_birthday_dates_cover_every_year_and_the_leap_day() -> None:
    dates = birthday_dates(date(2026, 12, 3))
    assert "1950-12-03" in dates and "1911-12-03" in dates and "2026-12-03" in dates
    feb = birthday_dates(date(2027, 2, 28))
    assert "2000-02-29" in feb and "1999-02-28" in feb
    person = _person(mobile=MOBILE, email="t@example.test")
    assert greeting_channel(person, ChannelConsent(), "text_then_email") is None
    assert greeting_channel(person, ChannelConsent(email=True), "text_then_email") == "email"
    assert greeting_channel(person, ChannelConsent(text=True), "email") is None


async def test_birthday_greetings_go_once_with_consent_when_turned_on() -> None:
    rig = Rig()
    person = await rig.add(mobile=MOBILE)
    other = await rig.add(first_name="Nocon", mobile="5550100143")
    await rig.add(first_name="Notday", dob="1950-12-04", mobile="5550100144")
    await rig.people.save_consent(TENANT, person.id, ChannelConsent(text=True, phone=MOBILE))
    assert await rig.record.send_birthdays(TENANT, date(2026, 12, 3)) == 0
    await rig.record.save_settings(
        TENANT, USER, birthday_greetings=True, channel="text", lock_identity=True
    )
    assert await rig.record.send_birthdays(TENANT, date(2026, 12, 3)) == 1
    assert rig.greeter.sent == [(person.id, "text", MOBILE)]
    assert other.id not in {sent[0] for sent in rig.greeter.sent}
    assert await rig.record.send_birthdays(TENANT, date(2026, 12, 3)) == 0
