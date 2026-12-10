# pyright: reportPrivateUsage=false
"""Sam's campaigns against PostgreSQL (t_0063): the default campaign sends exactly as
before, a campaign email is sent at most once per enrolment and step, one person is in one
active campaign, the intake desk's plan runs through the real stores and the real send
path, and audit entries hold no lead details."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from test_outreach_send_db import OWNER, TENANT, _set_up, _tenants

from connect.modules.outreach.application.campaign_intake import IntakeDesk, Material
from connect.modules.outreach.application.campaigns import CampaignDesk
from connect.modules.outreach.application.sender import SendDesk
from connect.modules.outreach.domain.campaign import Campaign
from connect.modules.outreach.domain.sending import Send
from connect.modules.outreach.domain.template import clean_template
from connect.modules.outreach.infrastructure.campaign_repository import SqlCampaignStore
from connect.modules.outreach.infrastructure.files import read_table, read_text
from connect.modules.outreach.infrastructure.repository import (
    SqlAgentStore,
    SqlFollowUpStore,
    SqlGroupStore,
    SqlLeadStore,
    SqlMailboxStore,
    SqlSendStore,
    SqlTemplateStore,
)
from connect.modules.outreach.tests.campaign_fixture import (
    DME,
    FOUR_EMAILS,
    ONE_EMAIL,
    contacts_csv,
    four_email_doc,
    one_email_doc,
)
from connect.modules.outreach.tests.fakes import FakeGoogle
from connect.platform.persistence.audit_log import SqlAuditLog
from connect.platform.security.secrets import SecretBox, generate_key
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration, pytest.mark.isolation]

API = "https://api.example.test"
# Monday 7 December 2026, 9:00 in New York.
MONDAY = datetime(2026, 12, 7, 14, 0, tzinfo=UTC)


class Clock:
    def __init__(self) -> None:
        self.now = MONDAY

    def __call__(self) -> datetime:
        return self.now


def _sender(
    session: AsyncSession, google: FakeGoogle, secrets: SecretBox, clock: Clock, *, campaigns: bool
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
        campaigns=SqlCampaignStore(session) if campaigns else None,
        leads=SqlLeadStore(session) if campaigns else None,
    )


def _campaigns(session: AsyncSession, clock: Clock) -> CampaignDesk:
    return CampaignDesk(
        agents=SqlAgentStore(session),
        campaigns=SqlCampaignStore(session),
        leads=SqlLeadStore(session),
        templates=SqlTemplateStore(session),
        follow_ups=SqlFollowUpStore(session),
        mailboxes=SqlMailboxStore(session),
        clock=clock,
        audit=SqlAuditLog(session),
    )


def _intake(session: AsyncSession, clock: Clock) -> IntakeDesk:
    return IntakeDesk(
        agents=SqlAgentStore(session),
        campaigns=SqlCampaignStore(session),
        leads=SqlLeadStore(session),
        desk=_campaigns(session, clock),
        tables=read_table,
        texts=read_text,
        clock=clock,
        audit=SqlAuditLog(session),
    )


async def _legacy(
    session: AsyncSession, google: FakeGoogle, secrets: SecretBox, *, campaigns: bool
) -> list[tuple[str, int, str]]:
    clock = Clock()
    sales_follow = SqlFollowUpStore(session)
    await sales_follow.save(
        TENANT, 2, clean_template(subject="Step 2", body="Again, {{firstName}}."), now=clock.now
    )
    await session.commit()
    desk = _sender(session, google, secrets, clock, campaigns=campaigns)
    sent: list[tuple[str, int, str]] = []
    for _ in range(2):
        await desk.run(TENANT, administrator=True)
        clock.now += timedelta(days=3)
    for item in await SqlSendStore(session).recent(TENANT, limit=50):
        sent.append((item.to_address, item.touch, item.status))
    return sorted(sent)


async def test_golden_the_default_campaign_sends_exactly_as_before(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    secrets = SecretBox(generate_key())
    google = FakeGoogle()
    async with tenant_dbs.session(TENANT) as session:
        await _set_up(session, google, secrets, leads=3)
        found = await _legacy(session, google, secrets, campaigns=True)
        assert found == [
            ("lead0@example.com", 1, "sent"),
            ("lead0@example.com", 2, "sent"),
            ("lead1@example.com", 1, "sent"),
            ("lead1@example.com", 2, "sent"),
            ("lead2@example.com", 1, "sent"),
            ("lead2@example.com", 2, "sent"),
        ]
        desk = _sender(session, google, secrets, Clock(), campaigns=True)
        assert await desk.run_campaigns(TENANT) is None
        listed = await _campaigns(session, Clock()).list(TENANT)
        assert [item.is_default for item, _ in listed] == [True]

    async with tenant_dbs.session(TENANT, admin=True) as session:
        assert (await session.execute(text("SELECT count(*) FROM sales_campaigns"))).scalar() == 0
        assert (
            await session.execute(
                text(
                    "SELECT count(*) FROM sales_sends"
                    " WHERE campaign_id IS NOT NULL OR step IS NOT NULL"
                )
            )
        ).scalar() == 0


async def _plan_and_launch(session: AsyncSession, clock: Clock) -> Campaign:
    applied = await _intake(session, clock).apply(
        TENANT,
        [
            Material(filename="contacts.csv", data=contacts_csv()),
            Material(filename=FOUR_EMAILS, data=four_email_doc()),
            Material(filename=ONE_EMAIL, data=one_email_doc()),
        ],
        by=OWNER.user_id,
        administrator=True,
        answers={"new_per_day": "5", "delay": "5"},
    )
    await session.commit()
    store = SqlCampaignStore(session)
    dme = next(
        found
        for found in [await store.get(TENANT, item) for item in applied.campaign_ids]
        if found is not None and found.name == DME
    )
    desk = _campaigns(session, clock)
    for position in (1, 2, 3, 4):
        await desk.use_merge_fields(TENANT, dme.id, position=position, by=OWNER.user_id)
    for checkpoint in ("audience", "message", "schedule"):
        await desk.approve(TENANT, dme.id, checkpoint, by=OWNER.user_id)
    await desk.launch(TENANT, dme.id, by=OWNER.user_id, administrator=True)
    await session.commit()
    return dme


async def test_a_campaign_runs_on_the_real_send_path_and_sends_each_step_once(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    secrets = SecretBox(generate_key())
    google = FakeGoogle()
    clock = Clock()
    async with tenant_dbs.session(TENANT) as session:
        await _set_up(session, google, secrets, leads=0)
        dme = await _plan_and_launch(session, clock)
        desk = _sender(session, google, secrets, clock, campaigns=True)
        first = await desk.run_campaigns(TENANT)
        assert first is not None and first.sent == 5
        # The first emails of the day: five new contacts, under the campaign's cap.
        assert (await desk.run_campaigns(TENANT)) is not None
        assert len(google.sent) == 5
        sends = await SqlSendStore(session).recent(TENANT, limit=10)
        assert {item.step for item in sends} == {1}
        assert all(item.campaign_id == dme.id for item in sends)
        one = sends[0]
        # The database refuses a second email for the same enrolment and step.
        again = Send(
            id=uuid4(),
            tenant_id=TENANT,
            lead_id=None,
            touch=1,
            to_address=one.to_address,
            subject=one.subject,
            status="sending",
            is_test=False,
            provider_message_id="",
            error="",
            created_at=clock.now,
            finished_at=None,
            campaign_id=one.campaign_id,
            enrolment_id=one.enrolment_id,
            step=1,
        )
        assert not await SqlSendStore(session).begin(again)
        await session.rollback()
        # A failed one leaves room for the next try.
        await session.execute(
            text("UPDATE sales_sends SET status = 'failed' WHERE id = :id"), {"id": one.id}
        )
        assert await SqlSendStore(session).begin(again)
        await session.rollback()
        enrolments = await SqlCampaignStore(session).enrolments(
            TENANT, dme.id, states=("in_sequence",)
        )
        assert len(enrolments) == 5
        assert all(item.current_step == 1 and item.next_due is not None for item in enrolments)
        assert str(enrolments[0].next_due) == "2026-12-14"
        # Nobody in a campaign is picked by the default sequence.
        assert await SqlSendStore(session).count_unsent(TENANT) == 0


async def test_one_person_is_in_one_active_campaign(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    secrets = SecretBox(generate_key())
    google = FakeGoogle()
    clock = Clock()
    async with tenant_dbs.session(TENANT) as session:
        await _set_up(session, google, secrets, leads=0)
        dme = await _plan_and_launch(session, clock)
        other = await _campaigns(session, clock).create(
            TENANT, name="Other", purpose="sales", by=OWNER.user_id
        )
        await session.commit()
        lead_id = (
            await session.execute(
                text(
                    "SELECT lead_id FROM sales_enrolments WHERE campaign_id = :c"
                    " AND state = 'scheduled' LIMIT 1"
                ),
                {"c": dme.id},
            )
        ).scalar_one()
        with pytest.raises(IntegrityError):
            await session.execute(
                text(
                    "INSERT INTO sales_enrolments (id, tenant_id, campaign_id, lead_id, state,"
                    " campaign_version, created_at, updated_at) VALUES (:id, :t, :c, :l,"
                    " 'approved', 1, now(), now())"
                ),
                {"id": uuid4(), "t": TENANT, "c": other.id, "l": lead_id},
            )
        await session.rollback()


async def test_campaign_audit_entries_hold_no_lead_details(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    secrets = SecretBox(generate_key())
    google = FakeGoogle()
    clock = Clock()
    async with tenant_dbs.session(TENANT) as session:
        await _set_up(session, google, secrets, leads=0)
        dme = await _plan_and_launch(session, clock)
        await _campaigns(session, clock).pause(TENANT, dme.id, by=OWNER.user_id)
        await session.commit()

    async with tenant_dbs.session(TENANT, admin=True) as session:
        rows = (
            await session.execute(
                text(
                    "SELECT action, detail::text AS detail FROM audit_entry"
                    " WHERE action LIKE 'outreach.campaign.%' ORDER BY chain_seq"
                )
            )
        ).all()
    actions = [row.action for row in rows]
    for wanted in (
        "outreach.campaign.import",
        "outreach.campaign.approve",
        "outreach.campaign.launch",
        "outreach.campaign.pause",
    ):
        assert wanted in actions
    joined = " ".join(row.detail for row in rows).lower()
    assert "@" not in joined and "example.org" not in joined
