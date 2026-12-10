"""Team chat: channels, direct conversations, read marks, tags, outside members, the one
email notice per message and person, and the bell. Made-up people; no email leaves."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from connect.modules.chat.application.ports import Person
from connect.modules.chat.application.service import ChatService
from connect.modules.chat.tests.fakes import FixedPeople, MemoryChat, MemoryLinks, SentMail
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    ValidationError,
)

TENANT = UUID(int=1)
ANNA = UUID(int=11)
BEN = UUID(int=12)
CARA = UUID(int=13)
START = datetime(2026, 12, 3, 9, 0, tzinfo=UTC)


class Clock:
    def __init__(self) -> None:
        self.now = START

    def __call__(self) -> datetime:
        return self.now

    def wait(self, minutes: int) -> None:
        self.now += timedelta(minutes=minutes)


def _chat(
    *, mail: SentMail | None = None
) -> tuple[ChatService, MemoryChat, Clock, MemoryLinks, SentMail]:
    store, clock, links = MemoryChat(), Clock(), MemoryLinks()
    sent = mail or SentMail()
    people = FixedPeople(
        [
            Person(ANNA, "Anna Sample", "anna@example.test"),
            Person(BEN, "Ben Example", "ben@example.test"),
            Person(CARA, "Cara Test", "cara@example.test"),
        ]
    )
    counter = iter(range(1000, 100000))
    service = ChatService(
        store,
        people,
        links=links,
        mailer=sent,
        app_url="https://app.example.test/",
        clock=clock,
        new_id=lambda: UUID(int=next(counter)),
    )
    return service, store, clock, links, sent


async def test_a_channel_its_admin_members_and_read_marks() -> None:
    chat, store, clock, _, _ = _chat()
    made = await chat.create_channel(TENANT, ANNA, name="  Front   desk ", members=[BEN])
    assert made.name == "Front desk"
    with pytest.raises(ConflictError):
        await chat.create_channel(TENANT, BEN, name="front DESK")
    with pytest.raises(ValidationError):
        await chat.create_channel(TENANT, ANNA, name="Elsewhere", members=[UUID(int=99)])

    clock.wait(1)
    await chat.post(TENANT, ANNA, made.id, body="Morning, all")
    [mine] = await chat.channels(TENANT, BEN)
    assert (mine.unread, mine.title) == (1, "Front desk")
    assert await chat.unread_total(TENANT, BEN) == 1
    await chat.mark_read(TENANT, BEN, made.id)
    assert await chat.unread_total(TENANT, BEN) == 0

    # Only an admin changes the channel; the last admin cannot step down or leave.
    with pytest.raises(PermissionDeniedError):
        await chat.add_members(TENANT, BEN, made.id, [CARA])
    with pytest.raises(ValidationError):
        await chat.leave(TENANT, ANNA, made.id)
    await chat.set_role(TENANT, ANNA, made.id, BEN, admin=True)
    await chat.leave(TENANT, ANNA, made.id)
    assert await store.member(made.id, ANNA) is None

    # Cara was added: her bell says so.
    assert await chat.add_members(TENANT, BEN, made.id, [CARA, CARA]) == 1
    notes, unread, _ = await chat.notifications(TENANT, CARA)
    assert unread == 1 and notes[0].link == f"/app/chat/{made.id}"
    assert await chat.read_notifications(TENANT, CARA, None) == 1


async def test_private_channels_join_and_archive() -> None:
    chat, _, _, _, _ = _chat()
    secret = await chat.create_channel(TENANT, ANNA, name="Managers", private=True)
    open_one = await chat.create_channel(TENANT, ANNA, name="General")
    assert [v.channel.id for v in await chat.browse(TENANT, BEN)] == [open_one.id]
    with pytest.raises(PermissionDeniedError):
        await chat.posts(TENANT, BEN, secret.id)
    with pytest.raises(PermissionDeniedError):
        await chat.join(TENANT, BEN, secret.id)
    await chat.join(TENANT, BEN, open_one.id)
    await chat.post(TENANT, BEN, open_one.id, body="Hello")
    await chat.archive(TENANT, ANNA, open_one.id, archived=True)
    with pytest.raises(ValidationError):
        await chat.post(TENANT, BEN, open_one.id, body="Still here?")
    await chat.archive(TENANT, ANNA, open_one.id, archived=False)
    await chat.post(TENANT, BEN, open_one.id, body="Back again")


async def test_a_direct_conversation_is_found_again_and_cannot_be_left() -> None:
    chat, _, _, _, _ = _chat()
    first = await chat.direct(TENANT, ANNA, [BEN])
    assert (await chat.direct(TENANT, BEN, [ANNA])).id == first.id
    assert (await chat.direct(TENANT, ANNA, [BEN, CARA])).id != first.id
    with pytest.raises(ValidationError):
        await chat.direct(TENANT, ANNA, [ANNA])
    with pytest.raises(ValidationError):
        await chat.leave(TENANT, ANNA, first.id)
    await chat.post(TENANT, ANNA, first.id, body="Got a minute?")
    [view] = [v for v in await chat.channels(TENANT, BEN) if v.channel.id == first.id]
    assert view.title == "Anna Sample" and view.unread == 1
    notes, _, _ = await chat.notifications(TENANT, BEN)
    assert [n.kind for n in notes] == ["direct"]
    with pytest.raises(PermissionDeniedError):
        await chat.posts(TENANT, CARA, first.id)


async def test_one_changes_only_their_own_messages_and_search_finds_mine() -> None:
    chat, _, _, _, _ = _chat()
    room = await chat.create_channel(TENANT, ANNA, name="Billing", members=[BEN])
    post = await chat.post(TENANT, BEN, room.id, body="The invoice is out")
    with pytest.raises(PermissionDeniedError):
        await chat.edit(TENANT, ANNA, post.id, body="changed")
    edited = await chat.edit(TENANT, BEN, post.id, body="The invoice went out today")
    assert edited.edited_at is not None
    assert [v.post.id for v in await chat.search(TENANT, ANNA, "invoice")] == [post.id]
    assert await chat.search(TENANT, CARA, "invoice") == []
    # An admin may remove a message; it keeps its place without its words.
    await chat.delete(TENANT, ANNA, post.id)
    [shown] = await chat.posts(TENANT, BEN, room.id)
    assert shown.post.deleted and shown.post.body == ""
    with pytest.raises(NotFoundError):
        await chat.edit(TENANT, BEN, post.id, body="again")


async def test_tags_only_name_members_and_ring_the_bell() -> None:
    chat, _, _, _, _ = _chat()
    room = await chat.create_channel(TENANT, ANNA, name="Delivery", members=[BEN])
    with pytest.raises(ValidationError):
        await chat.post(TENANT, ANNA, room.id, body="@Cara", mentions=[CARA])
    await chat.post(TENANT, ANNA, room.id, body="@Ben can you take this?", mentions=[BEN])
    notes, _, _ = await chat.notifications(TENANT, BEN, unread_only=True)
    assert sorted(n.kind for n in notes) == ["added", "tagged"]


async def test_one_email_notice_per_message_after_the_wait_without_its_words() -> None:
    chat, _, clock, _, sent = _chat()
    room = await chat.create_channel(TENANT, ANNA, name="Warehouse", members=[BEN, CARA])
    await chat.post(TENANT, ANNA, room.id, body="Private detail", mentions=[BEN])
    await chat.post(TENANT, ANNA, room.id, body="Nobody tagged")
    assert await chat.send_notices(TENANT) == 0  # not yet: the wait is 15 minutes
    clock.wait(16)
    assert await chat.send_notices(TENANT) == 1
    [(to, _, body)] = sent.sent
    assert to == "ben@example.test" and "Private detail" not in body
    assert f"/app/chat/{room.id}" in body
    clock.wait(5)
    assert await chat.send_notices(TENANT) == 0  # once per message and person

    # Read in time: no email. Email notices off: no email. Wait 0: off for everyone.
    await chat.post(TENANT, ANNA, room.id, body="All hands", everyone=True)
    await chat.mark_read(TENANT, BEN, room.id)
    await chat.mine(TENANT, CARA, room.id, email_notice=False)
    clock.wait(16)
    assert await chat.send_notices(TENANT) == 0
    await chat.save_settings(TENANT, ANNA, notice_minutes=0)
    await chat.post(TENANT, ANNA, room.id, body="Again", everyone=True)
    clock.wait(30)
    assert await chat.send_notices(TENANT) == 0
    with pytest.raises(ValidationError):
        await chat.save_settings(TENANT, ANNA, notice_minutes=2000)


async def test_an_outside_member_joins_one_channel_by_link_until_taken_out() -> None:
    chat, store, clock, links, sent = _chat()
    room = await chat.create_channel(TENANT, ANNA, name="Partner pharmacy")
    other = await chat.create_channel(TENANT, ANNA, name="Inside only")
    with pytest.raises(ValidationError):
        await chat.invite_guest(TENANT, ANNA, room.id, name="Ben", email="ben@example.test")
    invite = await chat.invite_guest(
        TENANT, ANNA, room.id, name="Pat Partner", email=" Pat@Partner.example.test "
    )
    assert invite.emailed and invite.link.startswith(f"https://app.example.test/p/chat/{TENANT}/")
    assert sent.sent[0][0] == "pat@partner.example.test"
    token = invite.link.rsplit("/", 1)[1]

    opened = await chat.open_guest(TENANT, token)
    assert opened.channel.id == room.id
    await chat.post(TENANT, ANNA, room.id, body="Welcome", everyone=True)
    assert len(await chat.guest_posts(opened)) == 1
    await chat.guest_post(opened, body="Thanks")
    names = {v.author_name for v in await chat.posts(TENANT, ANNA, room.id)}
    assert "Pat Partner (outside)" in names

    # An outside member is never an admin and sees nothing else.
    with pytest.raises(ValidationError):
        await chat.set_role(TENANT, ANNA, room.id, opened.guest.id, admin=True)
    assert all(c.id != other.id for c, _ in await store.channels_of(TENANT, opened.guest.id))

    # Taken out: the link stops.
    await chat.remove_member(TENANT, ANNA, room.id, opened.guest.id)
    with pytest.raises(NotFoundError):
        await chat.open_guest(TENANT, token)
    assert links.withdrawn

    # The guest's notice says to use the invitation link, never a link of its own.
    clock.wait(1)
    again = await chat.invite_guest(
        TENANT, ANNA, room.id, name="Pat Partner", email="pat@partner.example.test"
    )
    assert again.guest.id == opened.guest.id
    await chat.post(TENANT, ANNA, room.id, body="Order 12 is ready", everyone=True)
    clock.wait(20)
    sent.sent.clear()
    assert await chat.send_notices(TENANT) == 1
    assert "invitation" in sent.sent[0][2] and "Order 12" not in sent.sent[0][2]


async def test_the_bell_lists_reads_and_deletes_my_own_only() -> None:
    chat, _, _, _, _ = _chat()
    made = await chat.notify(TENANT, ANNA, kind="added", title="Hello", link="/app/chat/x")
    with pytest.raises(ValidationError):
        await chat.notify(TENANT, ANNA, kind="added", title="Away", link="https://elsewhere.test")
    with pytest.raises(NotFoundError):
        await chat.delete_notification(TENANT, BEN, made.id)
    await chat.delete_notification(TENANT, ANNA, made.id)
    notes, unread, chat_unread = await chat.notifications(TENANT, ANNA)
    assert (notes, unread, chat_unread) == ([], 0, 0)


async def test_a_patient_has_one_team_channel_that_whoever_opens_it_joins() -> None:
    chat, _, _, _, _ = _chat()
    patient = UUID(int=500)
    first = await chat.record_channel(TENANT, ANNA, "contact", patient)
    assert first.channel.record_id == patient and first.channel.audience == "team"
    assert first.channel.name == f"pt-{patient.hex}-team" and first.channel.private
    assert first.me is not None and first.me.role == "admin"
    again = await chat.record_channel(TENANT, BEN, "contact", patient)
    assert again.channel.id == first.channel.id
    assert again.me is not None and again.me.role == "member"
    # The patient's "My Team" conversation, whichever way it is opened.
    assert (await chat.patient_channel(TENANT, BEN, patient, "team")).channel.id == (
        first.channel.id
    )
    other = await chat.record_channel(TENANT, BEN, "order", patient)
    assert other.channel.id != first.channel.id and other.channel.name.startswith("or-")
    with pytest.raises(ValidationError):
        await chat.record_channel(TENANT, ANNA, "claim", patient)


async def test_a_channel_about_a_patient_is_found_by_the_patient() -> None:
    chat, *_ = _chat()
    patient = UUID(int=500)
    team = await chat.create_channel(
        TENANT,
        ANNA,
        name="Riley Fixture - My Team",
        private=True,
        members=[BEN],
        record_type="contact",
        record_id=patient,
        audience="team",
    )
    await chat.create_channel(TENANT, ANNA, name="general")
    found = await chat.about(TENANT, BEN, "contact", patient)
    assert [v.channel.id for v in found] == [team.id] and found[0].channel.audience == "team"
    # A private channel I am not in is not shown.
    assert await chat.about(TENANT, CARA, "contact", patient) == []
    with pytest.raises(ValidationError, match="names the record"):
        await chat.create_channel(TENANT, ANNA, name="half", record_type="contact")
    # Never a second team conversation for the same patient.
    with pytest.raises(ConflictError):
        await chat.create_channel(
            TENANT,
            ANNA,
            name="Another team",
            record_type="contact",
            record_id=patient,
            audience="team",
        )
    assert (await chat.patient_channel(TENANT, BEN, patient, "team")).channel.id == team.id


async def test_a_patients_team_and_external_conversations() -> None:
    chat, _, clock, _, _ = _chat()
    patient, other = UUID(int=501), UUID(int=502)
    team = await chat.patient_channel(TENANT, ANNA, patient, "team")
    assert team.title == "My Team"
    assert team.channel.private and patient.hex in team.channel.name
    assert team.me is not None and team.me.role == "admin"
    with pytest.raises(ValidationError):
        await chat.patient_channel(TENANT, ANNA, patient, "everyone")
    again = await chat.patient_channel(TENANT, BEN, patient, "team")
    assert again.channel.id == team.channel.id
    assert again.me is not None and again.me.role == "member"
    external = await chat.patient_channel(TENANT, ANNA, patient, "external")
    assert external.channel.id != team.channel.id
    await chat.patient_channel(TENANT, ANNA, other, "team")
    # They open from the patient, not from the team chat list.
    assert await chat.channels(TENANT, ANNA) == []
    clock.wait(1)
    await chat.post(TENANT, BEN, team.channel.id, body="Insurance card is in.")
    counts = await chat.patient_unread(TENANT, ANNA, [patient, other])
    assert counts[patient] == {"team": 1, "external": 0}
    assert counts[other] == {"team": 0}
    assert await chat.patient_unread(TENANT, CARA, [patient]) == {}
