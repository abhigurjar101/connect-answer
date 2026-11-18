# pyright: reportPrivateUsage=false
"""Follow-ups, replies and Hot leads against PostgreSQL: the real queries, the one-row-per-
message rule, and that one organization cannot see another's replies."""

from datetime import datetime, timedelta

import pytest
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session
from test_outreach_send_db import (
    API,
    NOW,
    OTHER,
    TENANT,
    _as_client,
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
from connect.platform.security.secrets import SecretBox, generate_key

pytestmark = [pytest.mark.integration, pytest.mark.isolation]


def _sender(session: Session, google: FakeGoogle, secrets: SecretBox, now: datetime) -> SendDesk:
    def checkpoint() -> None:
        session.commit()
        _as_client(session)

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
        checkpoint=checkpoint,
        clock=lambda: now,
    )


def _reader(session: Session, google: FakeGoogle, secrets: SecretBox, now: datetime) -> ReplyDesk:
    def checkpoint() -> None:
        session.commit()
        _as_client(session)

    return ReplyDesk(
        agents=SqlAgentStore(session),
        leads=SqlLeadStore(session),
        sends=SqlSendStore(session),
        mailboxes=SqlMailboxStore(session),
        replies=SqlReplyStore(session),
        handoffs=SqlHandoffStore(session),
        google=google,
        secrets=secrets,
        checkpoint=checkpoint,
        clock=lambda: now,
    )


def test_follow_ups_replies_and_hot_leads_work_against_the_real_database(
    admin_engine: Engine, app_session: Session
) -> None:
    _tenants(admin_engine)
    session = app_session
    google = FakeGoogle()
    secrets = SecretBox(generate_key())
    _as_client(session)
    _set_up(session, google, secrets, leads=2)
    _sales(session).save_follow_up(
        TENANT, 2, clean_template(subject="Following up", body="Hi {{firstName}}.")
    )
    session.commit()
    _as_client(session)

    first = _sender(session, google, secrets, NOW).run(TENANT, administrator=True)
    assert first.sent == 2
    # The conversation id is stored, which is how a reply is matched.
    sends = SqlSendStore(session)
    assert sends.by_thread(TENANT, "thread-1") is not None
    assert sends.by_thread(OTHER, "thread-1") is None

    # Not due until the gap has passed.
    later = NOW + timedelta(days=3, minutes=1)
    assert (
        _sender(session, google, secrets, NOW + timedelta(days=1))
        .run(TENANT, administrator=True)
        .sent
        == 0
    )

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
    result = reader.check(TENANT)
    assert (result.found, result.stopped, result.hot) == (1, 1, 1)
    assert reader.check(TENANT).found == 0

    [hot] = reader.handoffs(TENANT, include_returned=False)
    assert hot.lead_email == "lead0@example.com"
    assert hot.lead_name == "Lead0"
    assert hot.what_they_said.startswith("Yes, interested")
    [reply] = reader.replies(TENANT, kind=None)
    assert reply.lead_email == "lead0@example.com"
    assert reply.kind == "interested"

    # The lead who answered gets no follow-up. The other one does.
    follow = _sender(session, google, secrets, later).run(TENANT, administrator=True)
    assert follow.sent == 1
    assert [item.to_address for item in sends.recent(TENANT, limit=1)] == ["lead1@example.com"]

    # Another organization sees none of it.
    _as_client(session, OTHER)
    assert SqlReplyStore(session).list(OTHER, kind=None, limit=10) == []
    assert SqlHandoffStore(session).list(OTHER, include_returned=True, limit=10) == []
    assert SqlReplyStore(session).list(TENANT, kind=None, limit=10) == []
