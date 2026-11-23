# pyright: reportPrivateUsage=false
"""Follow-ups, replies and Hot leads against PostgreSQL: the real queries, the one-row-per-
message rule, and that one organization's database holds none of another's replies."""

from dataclasses import replace
from datetime import datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.ext.asyncio import AsyncSession
from test_outreach_send_db import (
    API,
    NOW,
    OTHER,
    TENANT,
    _sales,
    _set_up,
    _tenants,
)

from connect.integrations.ports import InboxMessage
from connect.modules.outreach.application.replies import ReplyDesk
from connect.modules.outreach.application.sender import SendDesk
from connect.modules.outreach.domain.template import clean_template
from connect.modules.outreach.infrastructure.repository import (
    SqlAgentStore,
    SqlFollowUpStore,
    SqlGroupStore,
    SqlHandoffStore,
    SqlLeadStore,
    SqlMailboxStore,
    SqlReplyStore,
    SqlSendStore,
    SqlTemplateStore,
)
from connect.modules.outreach.tests.fakes import FakeGoogle
from connect.platform.common.ids import new_id
from connect.platform.security.secrets import SecretBox, generate_key
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration, pytest.mark.isolation]


def _sender(
    session: AsyncSession, google: FakeGoogle, secrets: SecretBox, now: datetime
) -> SendDesk:
    return SendDesk(
        agents=SqlAgentStore(session),
        sends=SqlSendStore(session),
        templates=SqlTemplateStore(session),
        mailboxes=SqlMailboxStore(session),
        follow_ups=SqlFollowUpStore(session),
        groups=SqlGroupStore(session),
        google=google,
        secrets=secrets,
        api_public_url=API,
        checkpoint=session.commit,
        clock=lambda: now,
    )


def _reader(
    session: AsyncSession, google: FakeGoogle, secrets: SecretBox, now: datetime
) -> ReplyDesk:
    return ReplyDesk(
        agents=SqlAgentStore(session),
        leads=SqlLeadStore(session),
        sends=SqlSendStore(session),
        mailboxes=SqlMailboxStore(session),
        replies=SqlReplyStore(session),
        handoffs=SqlHandoffStore(session),
        google=google,
        secrets=secrets,
        checkpoint=session.commit,
        clock=lambda: now,
    )


async def test_follow_ups_replies_and_hot_leads_work_against_the_real_database(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    google = FakeGoogle()
    secrets = SecretBox(generate_key())
    async with tenant_dbs.session(TENANT) as session:
        await _set_up(session, google, secrets, leads=2)
        await _sales(session).save_follow_up(
            TENANT, 2, clean_template(subject="Following up", body="Hi {{firstName}}.")
        )
        await session.commit()

        first = await _sender(session, google, secrets, NOW).run(TENANT, administrator=True)
        assert first.sent == 2
        # The conversation id is stored, which is how a reply is matched.
        sends = SqlSendStore(session)
        assert await sends.by_thread(TENANT, "thread-1") is not None
        assert await sends.by_thread(OTHER, "thread-1") is None

        # Not due until the gap has passed.
        later = NOW + timedelta(days=3, minutes=1)
        assert (
            await _sender(session, google, secrets, NOW + timedelta(days=1)).run(
                TENANT, administrator=True
            )
        ).sent == 0

        reader = _reader(session, google, secrets, later)
        google.inbox.append(
            InboxMessage(
                message_id="in-1",
                thread_id="thread-1",
                from_address="lead0@example.com",
                subject="Re: Hi Lead0",
                snippet="Yes, interested. Can we talk tomorrow?",
                received_at=NOW + timedelta(hours=2),
                automatic=False,
            )
        )
        result = await reader.check(TENANT)
        assert (result.found, result.stopped, result.hot) == (1, 1, 1)
        assert (await reader.check(TENANT)).found == 0

        [hot] = await reader.handoffs(TENANT, include_returned=False)
        assert hot.lead_email == "lead0@example.com"
        assert hot.lead_name == "Lead0"
        assert hot.what_they_said.startswith("Yes, interested")
        [reply] = await reader.replies(TENANT, kind=None)
        assert reply.lead_email == "lead0@example.com"
        assert reply.kind == "interested"
        assert reply.is_test is False

        # A reply to a test email is stored marked, and listed with that mark.
        replies = SqlReplyStore(session)
        assert await replies.add(replace(reply, id=new_id(), message_id="in-test", is_test=True))
        listed = await replies.list(TENANT, kind=None, limit=10)
        assert sorted(item.is_test for item in listed) == [False, True]
        await session.rollback()

        # The lead who answered gets no follow-up. The other one does.
        follow = await _sender(session, google, secrets, later).run(TENANT, administrator=True)
        assert follow.sent == 1
        assert [item.to_address for item in await sends.recent(TENANT, limit=1)] == [
            "lead1@example.com"
        ]
        await session.commit()

    # Another organization's database holds none of it.
    async with tenant_dbs.session(OTHER) as other:
        assert await SqlReplyStore(other).list(OTHER, kind=None, limit=10) == []
        assert await SqlHandoffStore(other).list(OTHER, include_returned=True, limit=10) == []
        assert await SqlReplyStore(other).list(TENANT, kind=None, limit=10) == []
        for table in ("sales_replies", "sales_handoffs", "sales_sends"):
            assert await other.scalar(text(f"SELECT count(*) FROM {table}")) == 0
