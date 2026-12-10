# pyright: reportPrivateUsage=false
"""Sam's conversations against PostgreSQL (t_0065): a reply's reading is kept once with
its evidence, the database refuses Automatic for any kind but the three routine ones, an
out-of-office pauses the enrolment (and the paused-for reply no longer ends it), follow-ups
carry the first email's Message-ID, the per-step results query counts replies and booking
clicks, and the strategy and threading switch are kept on the campaign."""

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from email import message_from_bytes
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from test_outreach_campaigns_db import Clock, _plan_and_launch, _sender
from test_outreach_send_db import OWNER, TENANT, _set_up, _tenants

from connect.integrations.ports import InboxMessage
from connect.modules.outreach.application.conversations import (
    ConversationDesk,
    WriterClassifier,
)
from connect.modules.outreach.application.replies import ReplyDesk
from connect.modules.outreach.domain.replies import Reply
from connect.modules.outreach.domain.sending import reply_subject
from connect.modules.outreach.infrastructure.campaign_repository import SqlCampaignStore
from connect.modules.outreach.infrastructure.conversation_repository import (
    SqlConversationStore,
)
from connect.modules.outreach.infrastructure.repository import (
    SqlAgentStore,
    SqlBrainStore,
    SqlHandoffStore,
    SqlLeadStore,
    SqlMailboxStore,
    SqlReplyStore,
    SqlSendStore,
    SqlUsageStore,
)
from connect.modules.outreach.tests.fakes import FakeGoogle, FakeWriter
from connect.platform.persistence.audit_log import SqlAuditLog
from connect.platform.security.secrets import SecretBox, generate_key
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration, pytest.mark.isolation]


def _reader(
    session: AsyncSession,
    google: FakeGoogle,
    secrets: SecretBox,
    clock: Clock,
    writer: FakeWriter,
) -> ReplyDesk:
    usage = SqlUsageStore(session)
    conversations = ConversationDesk(
        agents=SqlAgentStore(session),
        leads=SqlLeadStore(session),
        sends=SqlSendStore(session),
        campaigns=SqlCampaignStore(session),
        store=SqlConversationStore(session),
        handoffs=SqlHandoffStore(session),
        classifier=WriterClassifier(writer=writer, usage=usage, clock=clock),
        sender=_sender(session, google, secrets, clock, campaigns=True),
        brain=SqlBrainStore(session),
        usage=usage,
        writer=writer,
        clock=clock,
        audit=SqlAuditLog(session),
    )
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
        clock=clock,
        audit=SqlAuditLog(session),
        conversations=conversations,
    )


def _said(kind: str, **changes: object) -> str:
    values: dict[str, object] = {
        "kind": kind,
        "confidence": 0.93,
        "evidence": [],
        "summary": "",
        "next_step": "",
        "return_on": None,
        "referral": None,
    }
    values.update(changes)
    return json.dumps(values)


async def test_a_reading_is_kept_once_and_an_out_of_office_pauses_the_enrolment(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    secrets = SecretBox(generate_key())
    google = FakeGoogle()
    clock = Clock()
    writer = FakeWriter()
    async with tenant_dbs.session(TENANT) as session:
        await _set_up(session, google, secrets, leads=0)
        dme = await _plan_and_launch(session, clock)
        # Locked copy: threading is off unless the client switches it on, as here.
        launched = await SqlCampaignStore(session).get(TENANT, dme.id)
        assert launched is not None and not launched.thread_follow_ups
        await SqlCampaignStore(session).save(replace(launched, thread_follow_ups=True))
        await session.commit()
        desk = _sender(session, google, secrets, clock, campaigns=True)
        assert await desk.run_campaigns(TENANT) is not None
        await session.commit()
        sends = sorted(
            await SqlSendStore(session).recent(TENANT, limit=10), key=lambda item: item.to_address
        )
        first = sends[0]
        assert first.rfc_id.startswith("<") and first.header_id == ""
        assert first.enrolment_id is not None and first.lead_id is not None
        found = await SqlCampaignStore(session).first_send(TENANT, first.enrolment_id)
        assert found is not None and found.rfc_id == first.rfc_id

        # Out of office handled by Sam itself (the level set straight in the store here;
        # the gate in front of it is tested in memory).
        store = SqlConversationStore(session)
        await store.set_level(TENANT, "out_of_office", "automatic", by=OWNER.user_id, now=clock.now)
        await session.commit()
        clock.now += timedelta(hours=2)
        google.inbox.append(
            InboxMessage(
                message_id="in-1",
                thread_id=first.thread_id,
                from_address=first.to_address,
                subject=reply_subject(first.subject),
                snippet="I am out of the office until December 21.",
                received_at=clock.now,
                automatic=True,
                header_id="<away-1@hospital.example.org>",
            )
        )
        writer.answers = [
            _said(
                "out_of_office",
                evidence=["out of the office until December 21"],
                return_on="2026-12-21",
            )
        ]
        reader = _reader(session, google, secrets, clock, writer)
        result = await reader.check(TENANT)
        await session.commit()
        assert result.found == 1
        reviews = await store.reviews(TENANT, states=None, limit=10)
        assert [(item.found.kind, item.state, item.found.evidence) for item in reviews] == [
            ("out_of_office", "done", ("out of the office until December 21",))
        ]
        assert reviews[0].subject.startswith("Re:")
        thread, header, _ = await store.reply_thread(TENANT, reviews[0].reply_id)
        assert (thread, header) == (first.thread_id, "<away-1@hospital.example.org>")
        enrolment = next(
            item
            for item in await SqlCampaignStore(session).enrolments_of(TENANT, [first.lead_id])
            if item.id == first.enrolment_id
        )
        assert str(enrolment.next_due) == "2026-12-22"
        assert enrolment.replies_after is not None
        # The same message again is never read twice.
        assert (await reader.check(TENANT)).found == 0
        assert not await store.add_review(replace(reviews[0], id=uuid4()))
        await session.rollback()

        # The paused-for reply no longer ends the sequence; the others' step 2 threads.
        clock.now = datetime(2026, 12, 14, 14, 0, tzinfo=UTC)
        assert await SqlCampaignStore(session).settle_replies(TENANT, dme.id, now=clock.now) == 0
        await desk.run_campaigns(TENANT)
        await session.commit()
        follow_up = next(
            item
            for item in await SqlSendStore(session).recent(TENANT, limit=20)
            if item.step == 2 and item.to_address == sends[1].to_address
        )
        assert follow_up.subject == reply_subject(sends[1].subject)
        raw = next(
            item
            for item in google.sent
            if message_from_bytes(item)["Subject"] == follow_up.subject
            and message_from_bytes(item)["To"] == follow_up.to_address
        )
        assert message_from_bytes(raw)["In-Reply-To"] == sends[1].rfc_id
        assert not [
            item
            for item in await SqlSendStore(session).recent(TENANT, limit=20)
            if item.step == 2 and item.to_address == first.to_address
        ]


async def test_the_database_refuses_automatic_for_other_kinds(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    clock = Clock()
    async with tenant_dbs.session(TENANT) as session:
        store = SqlConversationStore(session)
        await store.set_level(TENANT, "interested", "suggest", by=OWNER.user_id, now=clock.now)
        await session.commit()
        assert await store.levels(TENANT) == {"interested": "suggest"}
        with pytest.raises(IntegrityError):
            await session.execute(
                text(
                    "INSERT INTO sales_reply_autonomy (tenant_id, kind, level, updated_at)"
                    " VALUES (:t, 'interested', 'automatic', now())"
                    " ON CONFLICT (tenant_id, kind) DO UPDATE SET level = 'automatic'"
                ),
                {"t": TENANT},
            )
        await session.rollback()


async def test_results_strategy_and_threading_are_kept(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    secrets = SecretBox(generate_key())
    google = FakeGoogle()
    clock = Clock()
    async with tenant_dbs.session(TENANT) as session:
        await _set_up(session, google, secrets, leads=0)
        dme = await _plan_and_launch(session, clock)
        campaigns = SqlCampaignStore(session)
        saved = await campaigns.get(TENANT, dme.id)
        assert saved is not None and not saved.thread_follow_ups and saved.strategy == ""
        plan = json.dumps({"summary": "s", "audience": "A", "steps": 2})
        await campaigns.save(replace(saved, strategy=plan, thread_follow_ups=False))
        await session.commit()
        again = await campaigns.get(TENANT, dme.id)
        assert again is not None
        assert (json.loads(again.strategy), again.thread_follow_ups) == (json.loads(plan), False)
        await campaigns.save(replace(again, thread_follow_ups=True))
        await session.commit()

        desk = _sender(session, google, secrets, clock, campaigns=True)
        await desk.run_campaigns(TENANT)
        await session.commit()
        sends = await SqlSendStore(session).recent(TENANT, limit=10)
        lead_id = sends[0].lead_id
        assert lead_id is not None
        await SqlReplyStore(session).add(
            Reply(
                id=uuid4(),
                tenant_id=TENANT,
                lead_id=lead_id,
                thread_id=sends[0].thread_id,
                message_id="in-x",
                from_address=sends[0].to_address,
                subject="Re: x",
                snippet="Yes, tell me more",
                kind="interested",
                received_at=clock.now + timedelta(hours=1),
                created_at=clock.now + timedelta(hours=1),
                header_id="<x@example.org>",
            )
        )
        await session.execute(
            text(
                "INSERT INTO sales_events (id, tenant_id, send_id, lead_id, kind, url,"
                " likely_scanner, created_at, is_test) VALUES"
                " (:a, :t, :s, :l, 'click', 'https://book.example.org/pat/', false, now(), false),"
                " (:b, :t, :s, :l, 'open', '', false, now(), false),"
                " (:c, :t, :s, :l, 'click', 'https://book.example.org/pat', true, now(), false)"
            ),
            {"a": uuid4(), "b": uuid4(), "c": uuid4(), "t": TENANT, "s": sends[0].id, "l": lead_id},
        )
        await session.commit()
        steps = await SqlConversationStore(session).campaign_steps(
            TENANT, dme.id, booking_url="https://book.example.org/pat"
        )
        assert [
            (item.step, item.sent, item.replies, item.positive, item.booking_clicks, item.opens)
            for item in steps
        ] == [(1, 5, 1, 1, 1, 1)]
