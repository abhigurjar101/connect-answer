"""Mail settings, chat's files, pictures, presence and website widget, and video visits
against PostgreSQL (t_0083), wired with the real stores. The mailbox, the CAPTCHA, the text
and the video rooms are the local fakes; files go to a stand-in. All people are invented;
nothing leaves the machine."""

from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.ext.asyncio import AsyncSession
from test_outreach_send_db import TENANT, _tenants  # pyright: ignore[reportPrivateUsage]

from connect.composition.chat.wiring import PortalGuestLinks, TenantPeople
from connect.integrations.email.fake_staff_mailbox import FakeStaffMailbox
from connect.integrations.video.fake import FakeVideoRooms
from connect.modules.chat.application.extras import ChatExtras, Upload
from connect.modules.chat.application.service import ChatService
from connect.modules.chat.infrastructure.extras_repository import SqlChatExtrasStore
from connect.modules.chat.infrastructure.repository import SqlChatStore
from connect.modules.chat.tests.extras_fakes import MemoryFiles, Texts, TickBox
from connect.modules.messaging.application.mailboxes import MailboxService
from connect.modules.messaging.infrastructure.mailbox_repository import SqlMailboxStore
from connect.modules.portal.application.links import SecureLinkService
from connect.modules.portal.application.ports import OnFile
from connect.modules.portal.application.video import VideoVisits
from connect.modules.portal.infrastructure.repository import SqlLinkStore
from connect.modules.portal.infrastructure.video_repository import SqlVideoVisitStore
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration]

ANNA = UUID("a1555555-5555-4555-8555-555555555551")
BEN = UUID("b2555555-5555-4555-8555-555555555552")
PATIENT = UUID("c3555555-5555-4555-8555-555555555553")
START = datetime(2026, 12, 3, 9, 0, tzinfo=UTC)
SITE = "https://www.example.test"


class Clock:
    def __init__(self) -> None:
        self.now = START

    def __call__(self) -> datetime:
        return self.now


class Patients:
    async def on_file(self, tenant_id: UUID, contact_id: UUID) -> OnFile:
        return OnFile(found=contact_id == PATIENT, text="5550100123")


async def test_mail_chat_extras_and_video_on_real_storage(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    tenant_dbs.set_role(TENANT, ANNA, "admin")
    tenant_dbs.set_role(TENANT, BEN, "member")
    clock, files, texts = Clock(), MemoryFiles(), Texts()

    # ---- mail -------------------------------------------------------------------------
    fake_mail = FakeStaffMailbox()
    async with tenant_dbs.session(TENANT) as session:
        mail = MailboxService(
            SqlMailboxStore(session), fake_mail, allowed=lambda _t, _a: True, clock=clock
        )
        box = await mail.add(
            TENANT,
            ANNA,
            address="Office@Example.test",
            display_name="Front office",
            kind="shared",
            owner_user_id=None,
            member_ids=[BEN],
        )
        await mail.send(
            TENANT, BEN, box.mailbox.id, to=["a@example.test"], subject="Hi", body="Made up"
        )
        await mail.change(TENANT, box.mailbox.id, member_ids=[ANNA, BEN])
        await session.commit()
    async with tenant_dbs.session(TENANT) as session:
        mail = MailboxService(SqlMailboxStore(session), fake_mail, allowed=lambda _t, _a: True)
        assert [v.mailbox.address for v in await mail.mine(TENANT, ANNA)] == ["office@example.test"]
        actions = (
            await session.execute(text("SELECT action FROM messaging_mailbox_actions"))
        ).scalars()
        assert list(actions) == ["send"]

    # ---- chat: files, picture, presence, website ------------------------------------
    def extras(session: AsyncSession) -> tuple[ChatService, ChatExtras]:
        chat = ChatService(
            SqlChatStore(session),
            TenantPeople(session),
            links=PortalGuestLinks(session),
            clock=clock,
        )
        more = ChatExtras(
            chat,
            SqlChatStore(session),
            SqlChatExtrasStore(session),
            files=files,
            links=PortalGuestLinks(session),
            captcha=TickBox(),
            texts=texts,
            key=b"db-test",
            clock=clock,
        )
        return chat, more

    async with tenant_dbs.session(TENANT) as session:
        chat, more = extras(session)
        room = await chat.create_channel(TENANT, ANNA, name="Desk", members=[BEN])
        post, shared = await more.share(
            TENANT, ANNA, room.id, [Upload("n.txt", "text/plain", b"made-up")]
        )
        await more.set_picture(
            TENANT, ANNA, room.id, Upload("p.png", "image/png", b"\x89PNG\r\n\x1a\n0000")
        )
        assert await more.here(TENANT, ANNA) == frozenset({ANNA})
        await more.save_website(
            TENANT,
            ANNA,
            enabled=True,
            origins=[SITE],
            answerer_ids=[ANNA],
            greeting="Hi",
            text_check=True,
        )
        checked = await more.widget_check(
            TENANT,
            origin=SITE,
            name="Vera Visitor",
            email="vera@example.test",
            phone="5550100199",
            captcha_token="ticked",
            caller="203.0.113.5",
        )
        await session.commit()
    assert checked.check_id is not None
    async with tenant_dbs.session(TENANT) as session:
        chat, more = extras(session)
        assert (await more.files_of([post]))[post.id][0].id == shared[0].id
        assert (await more.open_file(TENANT, BEN, shared[0].id)).data == b"made-up"
        assert await more.with_pictures([room.id]) == frozenset({room.id})
        clock.now += timedelta(minutes=1)
        assert await more.here(TENANT, BEN) == frozenset({ANNA, BEN})
        token, problem = await more.widget_verify(
            TENANT, origin=SITE, check_id=checked.check_id, code=texts.codes[-1][1]
        )
        assert token and not problem
        visitor = await chat.open_guest(TENANT, token)
        assert visitor.channel.private
        source = await session.scalar(
            text("SELECT source FROM chat_guests WHERE id = :id"), {"id": visitor.guest.id}
        )
        assert source == "website"
        await session.commit()

    # ---- video ------------------------------------------------------------------------
    rooms = FakeVideoRooms()
    async with tenant_dbs.session(TENANT) as session:
        video = VideoVisits(
            SqlVideoVisitStore(session),
            rooms,
            SecureLinkService(SqlLinkStore(session)),
            Patients(),
            None,
            join_url=lambda t: f"https://app.example.test/p/video/{t}",
            clock=clock,
        )
        started = await video.start(TENANT, ANNA, PATIENT)
        await session.commit()
    async with tenant_dbs.session(TENANT) as session:
        video = VideoVisits(
            SqlVideoVisitStore(session),
            rooms,
            SecureLinkService(SqlLinkStore(session)),
            Patients(),
            None,
            join_url=lambda t: f"https://app.example.test/p/video/{t}",
            clock=clock,
        )
        joined = await video.patient_join(TENANT, started.link.split("#t=")[1])
        assert joined.room == started.visit.room_name
        ended = await video.end(TENANT, ANNA, started.visit.id)
        assert ended.status == "ended"
        assert [v.status for v in await video.visits(TENANT, contact_id=PATIENT)] == ["ended"]
        await session.commit()
