"""Team chat against PostgreSQL (t_0083), wired as the host wires it: the organization's
people from its own database, an outside member's link on the shared secure-link service.
Staff talk in a channel and a direct conversation, read marks and search work on real
storage, one email notice goes per message and person (to a stand-in sender), an outside
member opens their channel by link until taken out, and the other organization sees
nothing. All people are invented; no email leaves."""

from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.ext.asyncio import AsyncSession
from test_outreach_send_db import OTHER, TENANT, _tenants  # pyright: ignore[reportPrivateUsage]

from connect.composition.chat.wiring import PortalGuestLinks, TenantPeople
from connect.modules.chat.application.service import ChatService
from connect.modules.chat.infrastructure.repository import SqlChatStore
from connect.modules.chat.tests.fakes import SentMail
from connect.platform.common.errors import NotFoundError
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration]

ANNA = UUID("a1444444-4444-4444-8444-444444444441")
BEN = UUID("b2444444-4444-4444-8444-444444444442")
START = datetime(2026, 12, 3, 9, 0, tzinfo=UTC)


class Clock:
    def __init__(self) -> None:
        self.now = START

    def __call__(self) -> datetime:
        return self.now


async def test_team_chat_on_real_storage(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    tenant_dbs.set_role(TENANT, ANNA, "admin")
    tenant_dbs.set_role(TENANT, BEN, "member")
    clock, mail = Clock(), SentMail()

    def service(session: AsyncSession) -> ChatService:
        return ChatService(
            SqlChatStore(session),
            TenantPeople(session),
            links=PortalGuestLinks(session),
            mailer=mail,
            app_url="https://app.example.test",
            clock=clock,
        )

    async with tenant_dbs.session(TENANT) as session:
        chat = service(session)
        assert {p.user_id for p in await chat.people(TENANT)} == {ANNA, BEN}
        room = await chat.create_channel(TENANT, ANNA, name="Front desk", members=[BEN])
        direct = await chat.direct(TENANT, ANNA, [BEN])
        assert (await chat.direct(TENANT, BEN, [ANNA])).id == direct.id
        clock.now += timedelta(minutes=1)
        await chat.post(TENANT, ANNA, room.id, body="100% sure_about it", mentions=[BEN])
        await chat.post(TENANT, ANNA, direct.id, body="Coffee?")
        assert await chat.unread_total(TENANT, BEN) == 2
        assert len(await chat.search(TENANT, BEN, "100%")) == 1
        assert await chat.search(TENANT, BEN, "0%_") == []
        invite = await chat.invite_guest(
            TENANT, ANNA, room.id, name="Pat Partner", email="pat@partner.example.test"
        )
        await session.commit()

    token = invite.link.rsplit("/", 1)[1]
    async with tenant_dbs.session(TENANT) as session:
        chat = service(session)
        opened = await chat.open_guest(TENANT, token)
        await chat.guest_post(opened, body="Hello from outside")
        await chat.mark_read(TENANT, BEN, direct.id)
        clock.now += timedelta(minutes=20)
        mail.sent.clear()
        # Ben read the direct message; the tag in the channel still waits for him.
        assert await chat.send_notices(TENANT) == 1
        assert await chat.send_notices(TENANT) == 0
        notes, unread, chat_unread = await chat.notifications(TENANT, BEN)
        assert unread == 3 and chat_unread == 2
        assert sorted(n.kind for n in notes) == ["added", "direct", "tagged"]
        await chat.remove_member(TENANT, ANNA, room.id, opened.guest.id)
        await session.commit()

    async with tenant_dbs.session(TENANT) as session:
        with pytest.raises(NotFoundError):
            await service(session).open_guest(TENANT, token)
        rows = (await session.execute(text("SELECT count(*) FROM chat_notices"))).scalar_one()
        assert rows == 1

    async with tenant_dbs.session(OTHER) as session:
        assert (await session.execute(text("SELECT count(*) FROM chat_posts"))).scalar_one() == 0
        with pytest.raises(NotFoundError):
            await service(session).open_guest(OTHER, token)
