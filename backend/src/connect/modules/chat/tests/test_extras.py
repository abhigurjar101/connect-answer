"""Team chat's files, a group's picture, who is online, and the website chat widget. Made-up
people; no outside call."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from connect.modules.chat.application.extras import ChatExtras, Upload
from connect.modules.chat.application.ports import Person
from connect.modules.chat.application.service import ChatService
from connect.modules.chat.domain.extras import clean_origin
from connect.modules.chat.tests.extras_fakes import MemoryExtras, MemoryFiles, Texts, TickBox
from connect.modules.chat.tests.fakes import FixedPeople, MemoryChat, MemoryLinks, SentMail
from connect.platform.common.errors import (
    NotFoundError,
    PermissionDeniedError,
    RateLimitedError,
    ValidationError,
)

TENANT = UUID(int=1)
ANNA = UUID(int=11)
BEN = UUID(int=12)
CARA = UUID(int=13)
SITE = "https://www.example.test"
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 20


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 3, 9, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


def _setup() -> tuple[ChatService, ChatExtras, MemoryExtras, MemoryLinks, Texts, Clock]:
    store, links, clock, extras, texts = (
        MemoryChat(),
        MemoryLinks(),
        Clock(),
        MemoryExtras(),
        Texts(),
    )
    people = FixedPeople(
        [
            Person(ANNA, "Anna Sample", "anna@example.test"),
            Person(BEN, "Ben Example", "ben@example.test"),
            Person(CARA, "Cara Test", "cara@example.test"),
        ]
    )
    counter = iter(range(1000, 100000))
    chat = ChatService(
        store,
        people,
        links=links,
        mailer=SentMail(),
        clock=clock,
        new_id=lambda: UUID(int=next(counter)),
    )

    async def organization(_: UUID) -> str:
        return "Sample Medical Supply"

    more = ChatExtras(
        chat,
        store,
        extras,
        files=MemoryFiles(),
        links=links,
        captcha=TickBox(),
        texts=texts,
        organization=organization,
        key=b"test-key",
        clock=clock,
        new_id=lambda: UUID(int=next(counter)),
    )
    return chat, more, extras, links, texts, clock


async def test_files_are_shared_and_opened_only_by_those_who_may_read() -> None:
    chat, more, _, _, _, _ = _setup()
    room = await chat.create_channel(
        TENANT, ANNA, name="Billing", topic="", private=True, members=[BEN]
    )
    post, files = await more.share(
        TENANT, ANNA, room.id, [Upload("Note.txt", "text/plain", b"made-up")]
    )
    assert post.body == "Shared Note.txt" and files[0].name == "Note.txt"
    assert (await more.files_of([post]))[post.id][0].id == files[0].id
    assert (await more.open_file(TENANT, BEN, files[0].id)).data == b"made-up"
    with pytest.raises(PermissionDeniedError):
        await more.open_file(TENANT, CARA, files[0].id)
    with pytest.raises(ValidationError):
        await more.share(TENANT, ANNA, room.id, [Upload("x.exe", "application/x-msdownload", b"1")])
    with pytest.raises(ValidationError):
        await more.share(TENANT, ANNA, room.id, [])
    with pytest.raises(PermissionDeniedError):
        await more.share(TENANT, CARA, room.id, [Upload("n.txt", "text/plain", b"x")])
    await chat.delete(TENANT, ANNA, post.id)
    deleted = (await chat.posts(TENANT, ANNA, room.id))[0].post
    assert await more.files_of([deleted]) == {}


async def test_a_group_picture_is_changed_by_its_admins() -> None:
    chat, more, _, _, _, _ = _setup()
    room = await chat.create_channel(
        TENANT, ANNA, name="Front desk", topic="", private=False, members=[BEN]
    )
    with pytest.raises(PermissionDeniedError):
        await more.set_picture(TENANT, BEN, room.id, Upload("p.png", "image/png", PNG))
    with pytest.raises(ValidationError):
        await more.set_picture(TENANT, ANNA, room.id, Upload("p.gif", "image/gif", b"GIF89a"))
    await more.set_picture(TENANT, ANNA, room.id, Upload("p.png", "image/png", PNG))
    assert await more.with_pictures([room.id]) == frozenset({room.id})
    picture = await more.picture(TENANT, CARA, room.id)  # an open channel: anyone may look
    assert picture.content_type == "image/png"
    await more.set_picture(TENANT, ANNA, room.id, None)
    with pytest.raises(NotFoundError):
        await more.picture(TENANT, ANNA, room.id)
    direct = await chat.direct(TENANT, ANNA, [BEN])
    with pytest.raises(ValidationError):
        await more.set_picture(TENANT, ANNA, direct.id, Upload("p.png", "image/png", PNG))


async def test_online_now_is_who_was_seen_in_the_last_two_minutes() -> None:
    _, more, _, _, _, clock = _setup()
    assert await more.here(TENANT, ANNA) == frozenset({ANNA})
    clock.now += timedelta(minutes=1)
    assert await more.here(TENANT, BEN) == frozenset({ANNA, BEN})
    clock.now += timedelta(minutes=3)
    assert await more.here(TENANT, CARA) == frozenset({CARA})


async def _switch_on(more: ChatExtras, *, text_check: bool = True) -> None:
    await more.save_website(
        TENANT,
        ANNA,
        enabled=True,
        origins=["https://WWW.example.test/"],
        answerer_ids=[ANNA, BEN],
        greeting="Hi there",
        text_check=text_check,
    )


async def test_the_widget_is_off_by_default_and_only_on_listed_sites() -> None:
    _, more, _, _, _, _ = _setup()
    assert (await more.website(TENANT)).enabled is False
    with pytest.raises(NotFoundError):
        await more.widget_start(TENANT, SITE)
    with pytest.raises(ValidationError):
        await more.save_website(
            TENANT,
            ANNA,
            enabled=True,
            origins=[],
            answerer_ids=[ANNA],
            greeting="",
            text_check=True,
        )
    with pytest.raises(ValidationError):
        await more.save_website(
            TENANT,
            ANNA,
            enabled=True,
            origins=["http://insecure.test"],
            answerer_ids=[ANNA],
            greeting="",
            text_check=True,
        )
    with pytest.raises(ValidationError):
        await more.save_website(
            TENANT,
            ANNA,
            enabled=True,
            origins=[SITE],
            answerer_ids=[UUID(int=99)],
            greeting="",
            text_check=True,
        )
    await _switch_on(more)
    started = await more.widget_start(TENANT, SITE)
    assert (started.organization, started.greeting, started.captcha_name) == (
        "Sample Medical Supply",
        "Hi there",
        "fake",
    )
    with pytest.raises(NotFoundError):
        await more.widget_start(TENANT, "https://other.test")
    assert clean_origin("http://localhost:5173") == "http://localhost:5173"


async def test_a_visitor_proves_their_number_then_gets_their_own_conversation() -> None:
    chat, more, extras, links, texts, _ = _setup()
    await _switch_on(more)
    with pytest.raises(ValidationError, match="robot"):
        await more.widget_check(
            TENANT,
            origin=SITE,
            name="Vera Visitor",
            email="vera@example.test",
            phone="(555) 010-0199",
            captcha_token="skipped",
            caller="203.0.113.5",
        )
    checked = await more.widget_check(
        TENANT,
        origin=SITE,
        name="Vera Visitor",
        email="vera@example.test",
        phone="(555) 010-0199",
        captcha_token="ticked",
        caller="203.0.113.5",
    )
    assert checked.sent and checked.check_id is not None and not checked.token
    phone, code = texts.codes[-1]
    assert phone == "5550100199"
    stored = extras.checks[checked.check_id]
    assert code.encode() not in stored.code_hash and b"5550100199" not in stored.phone_hash
    wrong = "000000" if code != "000000" else "111111"
    assert await more.widget_verify(TENANT, origin=SITE, check_id=checked.check_id, code=wrong) == (
        "",
        "That code is not right.",
    )
    assert extras.checks[checked.check_id].attempts == 1
    token, problem = await more.widget_verify(
        TENANT, origin=SITE, check_id=checked.check_id, code=code
    )
    assert token and not problem
    again = await more.widget_verify(TENANT, origin=SITE, check_id=checked.check_id, code=code)
    assert again[0] == ""  # a code works once
    room = await chat.open_guest(TENANT, token)
    assert room.channel.private and room.channel.name.startswith("Website chat: Vera Visitor")
    assert room.guest.id in extras.website_guests
    bell, _, _ = await chat.notifications(TENANT, ANNA)
    assert bell[0].kind == "website_chat"
    # The visitor and the people who answer talk; others do not see it.
    await chat.guest_post(room, body="Do you deliver on Saturdays?")
    assert len(await chat.posts(TENANT, BEN, room.channel.id)) == 1
    with pytest.raises(PermissionDeniedError):
        await chat.posts(TENANT, CARA, room.channel.id)
    assert links.issued[token][2] == room.channel.id


async def test_codes_are_limited_per_number_and_can_be_switched_off() -> None:
    _, more, _, _, _, _ = _setup()
    await _switch_on(more)
    for _ in range(3):
        await more.widget_check(
            TENANT,
            origin=SITE,
            name="Vera Visitor",
            email="vera@example.test",
            phone="5550100199",
            captcha_token="ticked",
            caller="",
        )
    with pytest.raises(RateLimitedError):
        await more.widget_check(
            TENANT,
            origin=SITE,
            name="Vera Visitor",
            email="vera@example.test",
            phone="5550100199",
            captcha_token="ticked",
            caller="",
        )
    await _switch_on(more, text_check=False)
    opened = await more.widget_check(
        TENANT,
        origin=SITE,
        name="Walt Visitor",
        email="walt@example.test",
        phone="",
        captcha_token="ticked",
        caller="",
    )
    assert opened.token and opened.check_id is None
    with pytest.raises(ValidationError):
        await more.widget_check(
            TENANT,
            origin=SITE,
            name="Anna Again",
            email="anna@example.test",
            phone="",
            captcha_token="ticked",
            caller="",
        )
