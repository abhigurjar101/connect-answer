"""The Google mailbox and sending against PostgreSQL: secrets are stored encrypted, one
organization cannot touch another's mailbox or sends, and the database itself refuses a
second real first email to the same lead."""

from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from connect.modules.outreach.application.desk import Actor, SalesDesk
from connect.modules.outreach.application.mailbox import MailboxDesk
from connect.modules.outreach.application.sender import SendDesk
from connect.modules.outreach.application.unsubscribe import UnsubscribeDesk
from connect.modules.outreach.domain.agent import clean_settings
from connect.modules.outreach.domain.lead import clean_lead
from connect.modules.outreach.domain.sending import Send
from connect.modules.outreach.domain.template import clean_template
from connect.modules.outreach.infrastructure.repository import (
    SqlAgentStore,
    SqlFollowUpStore,
    SqlGroupStore,
    SqlLeadStore,
    SqlMailboxStore,
    SqlSendStore,
    SqlTemplateStore,
)
from connect.modules.outreach.tests.fakes import CLIENT_ID, CLIENT_SECRET, FakeGoogle, state_of
from connect.platform.security.secrets import SecretBox, generate_key
from connect.platform.tenancy.context import apply_session_context

pytestmark = [pytest.mark.integration, pytest.mark.isolation]

NOW = datetime(2026, 11, 17, 15, 0, tzinfo=UTC)
TENANT = UUID("11111111-1111-4111-8111-111111111111")
OTHER = UUID("22222222-2222-4222-8222-222222222222")
USER = UUID("33333333-3333-4333-8333-333333333333")
OWNER = Actor(user_id=USER, administrator=True)
API = "https://api.example.test"


def _tenants(admin_engine: Engine) -> None:
    with admin_engine.begin() as connection:
        for tenant_id, slug in ((TENANT, "example"), (OTHER, "other")):
            connection.execute(
                text(
                    "INSERT INTO tenants (id, name, slug, healthcare_enabled, created_at,"
                    " updated_at, organization_type, lifecycle_status)"
                    " VALUES (:id, :name, :slug, false, :now, :now, 'business', 'onboarding')"
                ),
                {"id": tenant_id, "name": f"{slug.title()} Co", "slug": slug, "now": NOW},
            )


def _as_client(session: Session, tenant_id: UUID = TENANT) -> None:
    apply_session_context(
        session, principal_kind="client", tenant_id=tenant_id, tenant_ids=frozenset({tenant_id})
    )


def _sales(session: Session) -> SalesDesk:
    return SalesDesk(
        agents=SqlAgentStore(session),
        leads=SqlLeadStore(session),
        templates=SqlTemplateStore(session),
        mailboxes=SqlMailboxStore(session),
        follow_ups=SqlFollowUpStore(session),
        groups=SqlGroupStore(session),
        clock=lambda: NOW,
    )


def _mailbox(session: Session, google: FakeGoogle, secrets: SecretBox) -> MailboxDesk:
    return MailboxDesk(
        mailboxes=SqlMailboxStore(session),
        google=google,
        secrets=secrets,
        api_public_url=API,
        clock=lambda: NOW,
    )


def _sender(session: Session, google: FakeGoogle, secrets: SecretBox) -> SendDesk:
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
        clock=lambda: NOW,
    )


def _set_up(session: Session, google: FakeGoogle, secrets: SecretBox, *, leads: int = 2) -> None:
    """Sam set up, a mailbox connected through the real stores, an email, and leads."""
    sales = _sales(session)
    sales.hire(OWNER, TENANT, business_name="Example Co")
    sales.update_settings(
        OWNER,
        TENANT,
        clean_settings(
            agent_name="Sam",
            business_name="Example Co",
            from_name="Pat",
            reply_to="",
            mailing_address="1 Main St\nLaurel, MD 20707",
            time_zone="America/New_York",
            mode="manual",
            test_mode=False,
            test_address="",
            follow_up_gap_days=3,
            max_touches=5,
            daily_cap=25,
            window_start="08:00",
            window_end="17:00",
        ),
    )
    sales.save_template(
        OWNER, TENANT, clean_template(subject="Hi {{firstName}}", body="Hello {{firstName}}.")
    )
    for number in range(leads):
        sales.add_lead(
            TENANT,
            clean_lead(
                email=f"lead{number}@example.com",
                first_name=f"Lead{number}",
                last_name="",
                company="Acme",
            ),
        )
    desk = _mailbox(session, google, secrets)
    desk.save_app(TENANT, administrator=True, client_id=CLIENT_ID, client_secret=CLIENT_SECRET)
    url = desk.start(TENANT, administrator=True, user_id=USER)
    desk.finish(state_of(url), "code")
    session.commit()
    _as_client(session)


def test_the_secret_and_refresh_token_are_encrypted_in_the_database(
    admin_engine: Engine, app_session: Session
) -> None:
    _tenants(admin_engine)
    secrets = SecretBox(generate_key())
    _as_client(app_session)
    _set_up(app_session, FakeGoogle(), secrets)

    with admin_engine.connect() as connection:
        row = connection.execute(
            text(
                "SELECT client_id, client_secret_sealed, refresh_token_sealed, address, state"
                " FROM sales_mailboxes WHERE tenant_id = :t"
            ),
            {"t": TENANT},
        ).one()
    assert row.client_id == CLIENT_ID
    assert (row.address, row.state) == ("pat@mailbox.example.test", "connected")
    # Nothing readable is stored: not the secret, not the token.
    assert CLIENT_SECRET not in row.client_secret_sealed
    assert "1//refresh" not in row.refresh_token_sealed
    assert secrets.decrypt(row.client_secret_sealed) == CLIENT_SECRET
    assert secrets.decrypt(row.refresh_token_sealed) == "1//refresh"


def test_one_organization_cannot_read_or_write_anothers_mailbox_or_sends(
    admin_engine: Engine, app_session: Session
) -> None:
    _tenants(admin_engine)
    secrets = SecretBox(generate_key())
    _as_client(app_session)
    _set_up(app_session, FakeGoogle(), secrets)
    _sender(app_session, FakeGoogle(), secrets).send_test(TENANT)
    app_session.commit()

    _as_client(app_session, OTHER)
    assert SqlMailboxStore(app_session).get(TENANT) is None
    assert SqlSendStore(app_session).recent(TENANT, limit=10) == []
    assert _mailbox(app_session, FakeGoogle(), secrets).status(TENANT).state == "none"
    app_session.rollback()

    _as_client(app_session, OTHER)
    with pytest.raises(DBAPIError):
        app_session.execute(
            text(
                "INSERT INTO sales_mailboxes (tenant_id, client_id, client_secret_sealed, state,"
                " updated_at) VALUES (:t, 'x', 'x', 'app_saved', now())"
            ),
            {"t": TENANT},
        )
    app_session.rollback()

    # No signed-in principal sees nothing at all.
    for table in ("sales_mailboxes", "sales_sends"):
        assert app_session.scalar(text(f"SELECT count(*) FROM {table}")) == 0


def test_a_real_run_records_each_send_and_a_second_run_sends_nothing(
    admin_engine: Engine, app_session: Session
) -> None:
    _tenants(admin_engine)
    secrets = SecretBox(generate_key())
    google = FakeGoogle()
    _as_client(app_session)
    _set_up(app_session, google, secrets, leads=3)

    first = _sender(app_session, google, secrets).run(TENANT, administrator=True)
    app_session.commit()
    assert (first.sent, first.failed) == (3, 0)
    _as_client(app_session)
    second = _sender(app_session, google, secrets).run(TENANT, administrator=True)
    app_session.commit()
    assert second.sent == 0
    assert len(google.sent) == 3

    _as_client(app_session)
    overview = _sender(app_session, google, secrets).overview(TENANT)
    assert (overview.waiting, overview.sent_today) == (0, 3)
    assert {item.status for item in overview.recent} == {"sent"}


def test_the_database_refuses_a_second_real_first_email_to_one_lead(
    admin_engine: Engine, app_session: Session
) -> None:
    _tenants(admin_engine)
    secrets = SecretBox(generate_key())
    _as_client(app_session)
    _set_up(app_session, FakeGoogle(), secrets, leads=1)
    sends = SqlSendStore(app_session)
    lead = SqlLeadStore(app_session).list(TENANT, query="", status=None, limit=5, offset=0)[0]

    def attempt(*, test: bool = False) -> Send:
        return Send(
            id=uuid4(),
            tenant_id=TENANT,
            lead_id=lead.id,
            touch=1,
            to_address=lead.email,
            subject="Hi",
            status="sending",
            is_test=test,
            provider_message_id="",
            error="",
            created_at=NOW,
            finished_at=None,
        )

    first = attempt()
    assert sends.begin(first) is True
    # A second real one is refused, whether the first is still `sending` or has been sent.
    assert sends.begin(attempt()) is False
    sends.finish(first.id, status="sent", message_id="m1", error="", now=NOW)
    assert sends.begin(attempt()) is False
    # Test emails are not limited.
    assert sends.begin(attempt(test=True)) is True
    assert sends.begin(attempt(test=True)) is True
    assert sends.unsent_leads(TENANT, limit=5) == []

    # A failed one does not count: the lead can be tried again.
    app_session.execute(
        text("UPDATE sales_sends SET status = 'failed' WHERE id = :i"), {"i": first.id}
    )
    assert len(sends.unsent_leads(TENANT, limit=5)) == 1
    assert sends.begin(attempt()) is True


def test_unsubscribing_through_the_stores_stops_the_lead_and_the_run_skips_them(
    admin_engine: Engine, app_session: Session
) -> None:
    _tenants(admin_engine)
    secrets = SecretBox(generate_key())
    google = FakeGoogle()
    _as_client(app_session)
    _set_up(app_session, google, secrets, leads=2)
    leads = SqlLeadStore(app_session).list(TENANT, query="", status=None, limit=5, offset=0)
    stopped = next(lead for lead in leads if lead.email == "lead0@example.com")

    desk = UnsubscribeDesk(
        agents=SqlAgentStore(app_session), leads=SqlLeadStore(app_session), clock=lambda: NOW
    )
    assert desk.confirm(TENANT, stopped.id) is True
    app_session.commit()
    _as_client(app_session)
    result = _sender(app_session, google, secrets).run(TENANT, administrator=True)
    assert result.sent == 1
    assert b"lead0@example.com" not in google.sent[0]
    assert desk.confirm(OTHER, stopped.id) is False
