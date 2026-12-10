# pyright: reportPrivateUsage=false
"""Sam at scale against PostgreSQL (t_0066): an extra mailbox's sign-in is sealed and
belongs to one organization, each mailbox's limit counts only its own sends, the rates
behind the auto-pause, a booking event recorded once, experiment numbers per version, and
meetings in a campaign's results."""

from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.ext.asyncio import AsyncSession
from test_outreach_campaigns_db import API, Clock, _campaigns, _plan_and_launch
from test_outreach_send_db import OTHER, TENANT, USER, _set_up, _tenants

from connect.modules.outreach.application.mailbox import MailboxDesk
from connect.modules.outreach.application.mailboxes import MailboxesDesk
from connect.modules.outreach.application.sender import SendDesk
from connect.modules.outreach.domain.booking import Meeting
from connect.modules.outreach.domain.campaign import Campaign
from connect.modules.outreach.domain.experiments import Variant
from connect.modules.outreach.domain.replies import Reply
from connect.modules.outreach.infrastructure.campaign_repository import SqlCampaignStore
from connect.modules.outreach.infrastructure.conversation_repository import (
    SqlConversationStore,
)
from connect.modules.outreach.infrastructure.mailboxes import SqlMailboxDirectory
from connect.modules.outreach.infrastructure.repository import (
    SqlAgentStore,
    SqlFollowUpStore,
    SqlGroupStore,
    SqlLeadStore,
    SqlMailboxStore,
    SqlReplyStore,
    SqlSendStore,
    SqlTemplateStore,
)
from connect.modules.outreach.infrastructure.scale_repository import SqlScaleStore
from connect.modules.outreach.tests.fakes import FakeGoogle, FakeMicrosoft, state_of
from connect.platform.persistence.audit_log import SqlAuditLog
from connect.platform.security.secrets import SecretBox, generate_key
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration, pytest.mark.isolation]


def _sender(
    session: AsyncSession,
    google: FakeGoogle,
    microsoft: FakeMicrosoft,
    secrets: SecretBox,
    clock: Clock,
) -> SendDesk:
    return SendDesk(
        agents=SqlAgentStore(session),
        sends=SqlSendStore(session),
        templates=SqlTemplateStore(session),
        mailboxes=SqlMailboxStore(session),
        follow_ups=SqlFollowUpStore(session),
        groups=SqlGroupStore(session),
        google=google,
        microsoft=microsoft,
        secrets=secrets,
        api_public_url=API,
        checkpoint=session.commit,
        clock=clock,
        audit=SqlAuditLog(session),
        campaigns=SqlCampaignStore(session),
        leads=SqlLeadStore(session),
        directory=SqlMailboxDirectory(session),
        scale=SqlScaleStore(session),
    )


async def test_an_extra_mailbox_is_sealed_counted_on_its_own_and_measured(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    secrets = SecretBox(generate_key())
    google = FakeGoogle()
    microsoft = FakeMicrosoft()
    clock = Clock()
    async with tenant_dbs.session(TENANT) as session:
        await _set_up(session, google, secrets, leads=0)
        directory = SqlMailboxDirectory(session)
        desk = MailboxDesk(
            mailboxes=SqlMailboxStore(session),
            google=google,
            microsoft=microsoft,
            secrets=secrets,
            api_public_url=API,
            clock=clock,
            directory=directory,
        )
        extras = MailboxesDesk(
            agents=SqlAgentStore(session),
            directory=directory,
            campaigns=SqlCampaignStore(session),
            desk=desk,
            clock=clock,
            audit=SqlAuditLog(session),
        )
        added = await extras.add(
            TENANT,
            administrator=True,
            by=USER,
            label="Sales team",
            from_name="Sales",
            signature="",
            daily_cap=3,
        )
        assert added.mailbox_id is not None
        url = await desk.start_microsoft(
            TENANT,
            administrator=True,
            user_id=USER,
            mailbox_type="own",
            mailbox_id=added.mailbox_id,
        )
        await desk.finish_microsoft(state_of(url), "code")
        await session.commit()
        stored = await directory.store(added.mailbox_id).get(TENANT)
        assert stored is not None and stored.state == "connected"
        assert stored.mailbox_id == added.mailbox_id and stored.daily_cap == 3
        # Only this organization reaches it.
        assert await directory.store(added.mailbox_id).get(OTHER) is None

        dme: Campaign = await _plan_and_launch(session, clock)
        campaign_desk = _campaigns(session, clock)
        campaign_desk._directory = directory
        await campaign_desk.set_mailbox(
            TENANT, dme.id, added.mailbox_id, by=USER, administrator=True
        )
        await session.commit()
        sender = _sender(session, google, microsoft, secrets, clock)
        for _ in range(3):
            await sender.run_campaigns(TENANT)
            clock.now += timedelta(minutes=5)
        await session.commit()
        sends = SqlSendStore(session)
        start, end = clock.now - timedelta(hours=1), clock.now + timedelta(hours=1)
        assert await sends.real_from(TENANT, start, end, added.mailbox_id) == 3
        assert await sends.real_from(TENANT, start, end, None) == 0
        assert len(microsoft.sent) == 3 and google.sent == []

        # Rates: sends, bounces read from this mailbox, and unsubscribes after them.
        scale = SqlScaleStore(session)
        recent = await sends.recent(TENANT, limit=10)
        lead = recent[0].lead_id
        assert lead is not None
        await SqlReplyStore(session).add(
            Reply(
                id=uuid4(),
                tenant_id=TENANT,
                lead_id=lead,
                thread_id="t",
                message_id="<b1@example.test>",
                from_address="mailer-daemon@example.test",
                subject="Undeliverable",
                snippet="",
                kind="bounce",
                received_at=clock.now,
                created_at=clock.now,
                mailbox_id=added.mailbox_id,
            )
        )
        stopped = recent[1].lead_id
        assert stopped is not None
        await SqlLeadStore(session).set_status(TENANT, stopped, "unsubscribed", now=clock.now)
        await session.commit()
        rates = await scale.rates(TENANT, added.mailbox_id, since=clock.now - timedelta(days=7))
        assert (rates.sends, rates.bounces, rates.complaints) == (3, 1, 0)
        assert rates.unsubscribes == 1
        main = await scale.rates(TENANT, None, since=clock.now - timedelta(days=7))
        assert (main.sends, main.bounces) == (0, 0)

        # Health: paused and cleared.
        await scale.pause_mailbox(TENANT, str(added.mailbox_id), reason="r", now=clock.now)
        assert (await scale.health(TENANT))[str(added.mailbox_id)].paused
        await scale.clear_mailbox(
            TENANT, str(added.mailbox_id), by=USER, now=clock.now + timedelta(minutes=1)
        )
        assert not (await scale.health(TENANT))[str(added.mailbox_id)].paused

        # A booking tool event is recorded once; a second with the same id is refused.
        meeting = Meeting(
            id=uuid4(),
            tenant_id=TENANT,
            lead_id=recent[2].lead_id,  # type: ignore[arg-type]
            source="webhook",
            event_id="evt-1",
            starts_at=None,
            created_at=clock.now + timedelta(minutes=2),
        )
        assert await scale.add_meeting(meeting)
        assert not await scale.add_meeting(replace(meeting, id=uuid4()))
        # Manual meetings have no event id and are not deduplicated by it.
        assert await scale.add_meeting(replace(meeting, id=uuid4(), source="manual", event_id=""))
        await session.commit()
        stats = await SqlConversationStore(session).campaign_steps(TENANT, dme.id, booking_url="")
        assert stats[0].meetings == 2

        # Experiments: a variant per version and step, and numbers per version.
        await scale.set_variant(
            Variant(
                tenant_id=TENANT,
                campaign_id=dme.id,
                campaign_version=dme.version,
                position=1,
                kind="subject",
                template_key=uuid4(),
                template_version=2,
                created_at=clock.now,
            )
        )
        await session.execute(
            text("UPDATE sales_sends SET variant = 'B' WHERE id = :id"), {"id": recent[2].id}
        )
        await session.execute(
            text("UPDATE sales_sends SET variant = 'A' WHERE id <> :id"), {"id": recent[2].id}
        )
        await session.commit()
        assert set(await scale.variants(TENANT, dme.id, dme.version)) == {1}
        arms = {item.arm: item for item in await scale.arm_stats(TENANT, dme.id)}
        assert arms["A"].sends == 2 and arms["B"].sends == 1 and arms["B"].meetings == 2
        await scale.delete_variant(TENANT, dme.id, dme.version, 1)
        assert await scale.variants(TENANT, dme.id, dme.version) == {}
        assert await scale.needs_person(TENANT) == 0

    async with tenant_dbs.session(TENANT, admin=True) as session:
        row = (
            await session.execute(
                text("SELECT refresh_token_sealed, daily_cap FROM sales_extra_mailboxes")
            )
        ).one()
        # Sealed with the organization's field key, never stored as given.
        assert row.refresh_token_sealed.startswith("fk1:") and row.daily_cap == 3

    async with tenant_dbs.session(OTHER, admin=True) as session:
        # The other organization's database has none of it.
        for table in ("sales_extra_mailboxes", "sales_meetings", "sales_step_variants"):
            count = (await session.execute(text(f"SELECT count(*) FROM {table}"))).scalar()
            assert count == 0
