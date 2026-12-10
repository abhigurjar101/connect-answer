# pyright: reportPrivateUsage=false
"""Sam's Phase 0 against PostgreSQL (t_0062): a stuck send turns `unknown` and is settled
from the Sent folder while the database still refuses a second copy, failed tries wait
and then stop, the sending days are kept, and audit entries hold no lead details."""

from dataclasses import replace
from datetime import datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from test_outreach_send_db import NOW, OWNER, TENANT, _sales, _set_up, _tenants

from connect.integrations.ports import InboxMessage, MailRejected
from connect.modules.outreach.application.sender import SendDesk
from connect.modules.outreach.domain.agent import clean_settings
from connect.modules.outreach.infrastructure.repository import (
    SqlAgentStore,
    SqlFollowUpStore,
    SqlGroupStore,
    SqlLeadStore,
    SqlMailboxStore,
    SqlSendStore,
    SqlTemplateStore,
)
from connect.modules.outreach.tests.fakes import FakeGoogle
from connect.platform.persistence.audit_log import SqlAuditLog
from connect.platform.security.secrets import SecretBox, generate_key
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration, pytest.mark.isolation]

API = "https://api.example.test"


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        return self.now


class Crash(Exception):
    pass


def _sender(
    session: AsyncSession, google: FakeGoogle, secrets: SecretBox, clock: Clock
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
        clock=clock,
        audit=SqlAuditLog(session),
    )


async def test_a_stuck_send_is_settled_from_the_sent_folder_and_never_sent_twice(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    secrets = SecretBox(generate_key())
    google = FakeGoogle()
    clock = Clock()
    async with tenant_dbs.session(TENANT) as session:
        await _set_up(session, google, secrets, leads=1)
        google.send_errors = [Crash()]
        with pytest.raises(Crash):
            await _sender(session, google, secrets, clock).run(TENANT, administrator=True)
        await session.rollback()

    async with tenant_dbs.session(TENANT) as session:
        stuck = (await SqlSendStore(session).recent(TENANT, limit=5))[0]
        assert stuck.status == "sending"
        clock.now = NOW + timedelta(minutes=16)
        google.sent_box = [
            InboxMessage(
                message_id="gmail-9",
                thread_id="thread-9",
                from_address="pat@mailbox.example.test",
                subject=stuck.subject,
                snippet="",
                received_at=stuck.created_at + timedelta(seconds=2),
                automatic=False,
            )
        ]
        desk = _sender(session, google, secrets, clock)
        # Made `unknown` first: the database rule still holds the lead's place.
        assert await SqlSendStore(session).mark_unknown(TENANT, started_before=clock.now) == 1
        await session.commit()
        sends = SqlSendStore(session)
        assert not await sends.begin(replace(stuck, id=uuid4(), status="sending"))
        await session.rollback()
        result = await desk.sweep(TENANT)
        assert result.sent == 1
        settled = await SqlSendStore(session).get(TENANT, stuck.id)
        assert settled is not None
        assert (settled.status, settled.provider_message_id) == ("sent", "gmail-9")
        assert settled.thread_id == "thread-9"
        assert google.sent == []


async def test_failed_tries_wait_then_stop_with_a_reason_on_the_lead(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    secrets = SecretBox(generate_key())
    google = FakeGoogle()
    clock = Clock()
    async with tenant_dbs.session(TENANT) as session:
        await _set_up(session, google, secrets, leads=1)
        google.send_errors = [MailRejected("Google would not send this message.")] * 3
        desk = _sender(session, google, secrets, clock)
        assert (await desk.run(TENANT, administrator=True)).failed == 1
        clock.now += timedelta(minutes=10)
        assert (await desk.run(TENANT, administrator=True)).failed == 0
        clock.now += timedelta(minutes=5)
        assert (await desk.run(TENANT, administrator=True)).failed == 1
        clock.now += timedelta(hours=1)
        assert (await desk.run(TENANT, administrator=True)).failed == 1
        clock.now += timedelta(days=1)
        assert (await desk.run(TENANT, administrator=True)).failed == 0
        lead = (await SqlLeadStore(session).list(TENANT, query="", status=None, limit=5, offset=0))[
            0
        ]
        reasons = await desk.stopped_reasons(TENANT, [lead.id])
        assert reasons[lead.id] == (
            "Stopped after 3 failed tries: Google would not send this message."
        )
        await session.commit()


async def test_the_sending_days_are_kept_and_never_empty(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    async with tenant_dbs.session(TENANT) as session:
        sales = _sales(session)
        await sales.hire(OWNER, TENANT, business_name="Example Co")
        agent = await SqlAgentStore(session).get(TENANT)
        assert agent is not None and agent.settings.send_days == (0, 1, 2, 3, 4)
        await sales.update_settings(
            OWNER,
            TENANT,
            clean_settings(
                agent_name="Sam",
                business_name="Example Co",
                from_name="Pat",
                reply_to="",
                mailing_address="1 Main St",
                time_zone="America/New_York",
                mode="manual",
                test_mode=False,
                test_address="",
                follow_up_gap_days=3,
                max_touches=5,
                daily_cap=25,
                window_start="08:00",
                window_end="17:00",
                send_days=[5, 0],
            ),
        )
        await session.commit()
        agent = await SqlAgentStore(session).get(TENANT)
        assert agent is not None and agent.settings.send_days == (0, 5)

    async with tenant_dbs.session(TENANT, admin=True) as session:
        with pytest.raises(IntegrityError):
            await session.execute(text("UPDATE sales_agents SET send_days = ''"))
            await session.commit()


async def test_audit_entries_are_kept_without_lead_details(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    secrets = SecretBox(generate_key())
    google = FakeGoogle()
    clock = Clock()
    async with tenant_dbs.session(TENANT) as session:
        await _set_up(session, google, secrets, leads=1)
        desk = _sender(session, google, secrets, clock)
        await desk.start(TENANT, administrator=True, by=OWNER.user_id)
        await desk.run(TENANT, administrator=True, by=OWNER.user_id)
        await desk.pause(TENANT, administrator=True, by=OWNER.user_id)
        await session.commit()

    async with tenant_dbs.session(TENANT, admin=True) as session:
        rows = (
            await session.execute(
                text(
                    "SELECT action, actor_id, detail::text AS detail FROM audit_entry"
                    " WHERE action LIKE 'outreach.%' ORDER BY chain_seq"
                )
            )
        ).all()
    assert [row.action for row in rows] == [
        "outreach.sending.start",
        "outreach.send.run",
        "outreach.sending.pause",
    ]
    assert all(row.actor_id == OWNER.user_id for row in rows)
    joined = " ".join(row.detail for row in rows).lower()
    assert "lead0" not in joined and "@example.com" not in joined
