"""The Google mailbox and sending against PostgreSQL: the client id, secret and refresh
token are sealed with the organization's own data key (the secret and token also with the
app key), one
organization's database holds nothing of another's mailbox or sends, and the database itself
refuses a second real first email to the same lead."""

from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.ext.asyncio import AsyncSession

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
from connect.platform.security.field_crypto import FieldCryptoError
from connect.platform.security.secrets import SecretBox, SecretError, generate_key
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration, pytest.mark.isolation]

NOW = datetime(2026, 11, 17, 15, 0, tzinfo=UTC)
TENANT = UUID("11111111-1111-4111-8111-111111111111")
OTHER = UUID("22222222-2222-4222-8222-222222222222")
USER = UUID("33333333-3333-4333-8333-333333333333")
OWNER = Actor(user_id=USER, administrator=True)
API = "https://api.example.test"


def _tenants(admin_engine: Engine, tenant_dbs: TenantDatabases) -> None:
    """Two organizations in the registry, each with its own database."""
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
    tenant_dbs.provision_all()


def _sales(session: AsyncSession) -> SalesDesk:
    return SalesDesk(
        agents=SqlAgentStore(session),
        leads=SqlLeadStore(session),
        templates=SqlTemplateStore(session),
        mailboxes=SqlMailboxStore(session),
        follow_ups=SqlFollowUpStore(session),
        groups=SqlGroupStore(session),
        clock=lambda: NOW,
    )


def _mailbox(session: AsyncSession, google: FakeGoogle, secrets: SecretBox) -> MailboxDesk:
    return MailboxDesk(
        mailboxes=SqlMailboxStore(session),
        google=google,
        secrets=secrets,
        api_public_url=API,
        clock=lambda: NOW,
    )


def _sender(session: AsyncSession, google: FakeGoogle, secrets: SecretBox) -> SendDesk:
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
        clock=lambda: NOW,
    )


async def _set_up(
    session: AsyncSession, google: FakeGoogle, secrets: SecretBox, *, leads: int = 2
) -> None:
    """Sam set up, a mailbox connected through the real stores, an email, and leads, in
    the session's (the first organization's) database."""
    sales = _sales(session)
    await sales.hire(OWNER, TENANT, business_name="Example Co")
    await sales.update_settings(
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
    await sales.save_template(
        OWNER, TENANT, clean_template(subject="Hi {{firstName}}", body="Hello {{firstName}}.")
    )
    for number in range(leads):
        await sales.add_lead(
            TENANT,
            clean_lead(
                email=f"lead{number}@example.com",
                first_name=f"Lead{number}",
                last_name="",
                company="Acme",
            ),
        )
    desk = _mailbox(session, google, secrets)
    await desk.save_app(
        TENANT, administrator=True, client_id=CLIENT_ID, client_secret=CLIENT_SECRET
    )
    url = await desk.start(TENANT, administrator=True, user_id=USER)
    await desk.finish(state_of(url), "code")
    await session.commit()


async def test_the_secret_and_refresh_token_are_encrypted_in_the_database(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    secrets = SecretBox(generate_key())
    async with tenant_dbs.session(TENANT) as session:
        await _set_up(session, FakeGoogle(), secrets)

    async with tenant_dbs.session(TENANT, admin=True) as session:
        row = (
            await session.execute(
                text(
                    "SELECT client_id, client_secret_sealed, refresh_token_sealed, address, state"
                    " FROM sales_mailboxes WHERE tenant_id = :t"
                ),
                {"t": TENANT},
            )
        ).one()
    assert (row.address, row.state) == ("pat@mailbox.example.test", "connected")
    # Nothing readable is stored: not the client id, not the secret, not the token. Each is
    # sealed with the organization's own data key, and the app key alone opens none of them.
    for value, plain in (
        (row.client_id, CLIENT_ID),
        (row.client_secret_sealed, CLIENT_SECRET),
        (row.refresh_token_sealed, "1//refresh"),
    ):
        assert value.startswith("fk1:")
        assert plain not in value
    with pytest.raises(SecretError):
        secrets.decrypt(row.client_secret_sealed)

    async with tenant_dbs.session(TENANT) as session:
        stored = await SqlMailboxStore(session).get(TENANT)
    assert stored is not None
    assert stored.client_id == CLIENT_ID
    # Under the organization's key the secret and token still carry the app-key layer.
    assert secrets.decrypt(stored.client_secret_sealed) == CLIENT_SECRET
    assert secrets.decrypt(stored.refresh_token_sealed) == "1//refresh"


async def test_a_sealed_mailbox_value_does_not_open_in_another_column_or_organization(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    secrets = SecretBox(generate_key())
    async with tenant_dbs.session(TENANT) as session:
        await _set_up(session, FakeGoogle(), secrets)
    async with tenant_dbs.session(TENANT, admin=True) as session:
        sealed = await session.scalar(
            text("SELECT client_secret_sealed FROM sales_mailboxes WHERE tenant_id = :t"),
            {"t": TENANT},
        )
        # Moved into the refresh token column, it no longer opens.
        await session.execute(
            text("UPDATE sales_mailboxes SET refresh_token_sealed = :s WHERE tenant_id = :t"),
            {"s": sealed, "t": TENANT},
        )
        await session.commit()
    async with tenant_dbs.session(TENANT) as session:
        with pytest.raises(FieldCryptoError):
            await SqlMailboxStore(session).get(TENANT)

    # Copied into another organization's database, it does not open there either.
    async with tenant_dbs.session(OTHER) as other:
        await other.execute(
            text(
                "INSERT INTO sales_mailboxes (tenant_id, client_id, client_secret_sealed, state,"
                " updated_at) VALUES (:t, '', :s, 'app_saved', now())"
            ),
            {"t": TENANT, "s": sealed},
        )
        with pytest.raises(FieldCryptoError):
            await SqlMailboxStore(other).get(TENANT)


async def test_a_mailbox_saved_before_field_encryption_is_resealed_on_read(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    secrets = SecretBox(generate_key())
    async with tenant_dbs.session(TENANT) as session:
        await session.execute(
            text(
                "INSERT INTO sales_mailboxes (tenant_id, client_id, client_secret_sealed,"
                " refresh_token_sealed, state, updated_at)"
                " VALUES (:t, :id, :secret, :token, 'connected', now())"
            ),
            {
                "t": TENANT,
                "id": CLIENT_ID,
                "secret": secrets.encrypt(CLIENT_SECRET),
                "token": secrets.encrypt("1//refresh"),
            },
        )
        await session.commit()
        stored = await SqlMailboxStore(session).get(TENANT)
        await session.commit()
    assert stored is not None
    assert stored.client_id == CLIENT_ID
    assert secrets.decrypt(stored.client_secret_sealed) == CLIENT_SECRET

    async with tenant_dbs.session(TENANT, admin=True) as session:
        row = (
            await session.execute(
                text(
                    "SELECT client_id, client_secret_sealed, refresh_token_sealed"
                    " FROM sales_mailboxes WHERE tenant_id = :t"
                ),
                {"t": TENANT},
            )
        ).one()
    assert all(value.startswith("fk1:") for value in row)


async def test_one_organizations_database_holds_nothing_of_anothers_mailbox_or_sends(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    secrets = SecretBox(generate_key())
    async with tenant_dbs.session(TENANT) as session:
        await _set_up(session, FakeGoogle(), secrets)
        await _sender(session, FakeGoogle(), secrets).send_test(TENANT)
        await session.commit()
        assert await SqlMailboxStore(session).get(TENANT) is not None
        assert await SqlSendStore(session).recent(TENANT, limit=10) != []

    # The other organization's database has none of it, even asked by the first's id.
    async with tenant_dbs.session(OTHER) as other:
        assert await SqlMailboxStore(other).get(TENANT) is None
        assert await SqlSendStore(other).recent(TENANT, limit=10) == []
        assert (await _mailbox(other, FakeGoogle(), secrets).status(TENANT)).state == "none"
        for table in ("sales_mailboxes", "sales_sends"):
            assert await other.scalar(text(f"SELECT count(*) FROM {table}")) == 0

        # A row written through the other organization's session stays in its database.
        await other.execute(
            text(
                "INSERT INTO sales_mailboxes (tenant_id, client_id, client_secret_sealed, state,"
                " updated_at) VALUES (:t, 'x', 'x', 'app_saved', now())"
            ),
            {"t": OTHER},
        )
        await other.commit()

    async with tenant_dbs.session(TENANT) as session:
        assert await session.scalar(text("SELECT count(*) FROM sales_mailboxes")) == 1
        assert await SqlMailboxStore(session).get(OTHER) is None


async def test_a_real_run_records_each_send_and_a_second_run_sends_nothing(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    secrets = SecretBox(generate_key())
    google = FakeGoogle()
    async with tenant_dbs.session(TENANT) as session:
        await _set_up(session, google, secrets, leads=3)

        first = await _sender(session, google, secrets).run(TENANT, administrator=True)
        await session.commit()
        assert (first.sent, first.failed) == (3, 0)
        second = await _sender(session, google, secrets).run(TENANT, administrator=True)
        await session.commit()
        assert second.sent == 0
        assert len(google.sent) == 3

        overview = await _sender(session, google, secrets).overview(TENANT)
        assert (overview.waiting, overview.sent_today) == (0, 3)
        assert {item.status for item in overview.recent} == {"sent"}


async def test_the_database_refuses_a_second_real_first_email_to_one_lead(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    secrets = SecretBox(generate_key())
    async with tenant_dbs.session(TENANT) as session:
        await _set_up(session, FakeGoogle(), secrets, leads=1)
        sends = SqlSendStore(session)
        lead = (await SqlLeadStore(session).list(TENANT, query="", status=None, limit=5, offset=0))[
            0
        ]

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
        assert await sends.begin(first) is True
        # A second real one is refused, whether the first is still `sending` or has been sent.
        assert await sends.begin(attempt()) is False
        await sends.finish(first.id, status="sent", message_id="m1", error="", now=NOW)
        assert await sends.begin(attempt()) is False
        # Test emails are not limited.
        assert await sends.begin(attempt(test=True)) is True
        assert await sends.begin(attempt(test=True)) is True
        assert await sends.unsent_leads(TENANT, limit=5) == []

        # A failed one does not count: the lead can be tried again.
        await session.execute(
            text("UPDATE sales_sends SET status = 'failed' WHERE id = :i"), {"i": first.id}
        )
        assert len(await sends.unsent_leads(TENANT, limit=5)) == 1
        assert await sends.begin(attempt()) is True


async def test_unsubscribing_through_the_stores_stops_the_lead_and_the_run_skips_them(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    secrets = SecretBox(generate_key())
    google = FakeGoogle()
    async with tenant_dbs.session(TENANT) as session:
        await _set_up(session, google, secrets, leads=2)
        leads = await SqlLeadStore(session).list(TENANT, query="", status=None, limit=5, offset=0)
        stopped = next(lead for lead in leads if lead.email == "lead0@example.com")

        desk = UnsubscribeDesk(
            agents=SqlAgentStore(session), leads=SqlLeadStore(session), clock=lambda: NOW
        )
        assert await desk.confirm(TENANT, stopped.id) is True
        await session.commit()
        result = await _sender(session, google, secrets).run(TENANT, administrator=True)
        assert result.sent == 1
        assert b"lead0@example.com" not in google.sent[0]
        assert await desk.confirm(OTHER, stopped.id) is False
