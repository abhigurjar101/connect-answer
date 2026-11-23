"""The two public pages of the sending feature, over real HTTP and a real database (each
organization's own): Google's return address, and the unsubscribe link in every email."""

from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import UTC, datetime
from urllib.parse import parse_qs, urlparse
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from connect.hosts.api.app import create_app
from connect.modules.outreach.application.desk import Actor, SalesDesk
from connect.modules.outreach.application.mailbox import MailboxDesk
from connect.modules.outreach.application.unsubscribe import make_token
from connect.modules.outreach.domain.lead import clean_lead
from connect.modules.outreach.infrastructure.repository import (
    SqlAgentStore,
    SqlFollowUpStore,
    SqlGroupStore,
    SqlLeadStore,
    SqlMailboxStore,
    SqlTemplateStore,
)
from connect.modules.outreach.tests.fakes import CLIENT_ID, CLIENT_SECRET, FakeGoogle, state_of
from connect.platform.persistence.databases import set_databases, shared_engine
from connect.platform.persistence.engine import dispose_engine
from connect.platform.security.secrets import SecretBox, generate_key
from testsupport import DatabaseUrls, TenantDatabases

pytestmark = [pytest.mark.integration, pytest.mark.isolation]

NOW = datetime(2026, 11, 17, 15, 0, tzinfo=UTC)
TENANT = UUID("11111111-1111-4111-8111-111111111111")
OTHER = UUID("22222222-2222-4222-8222-222222222222")
USER = UUID("33333333-3333-4333-8333-333333333333")
OWNER = Actor(user_id=USER, administrator=True)
API = "https://api.example.test"
WEB = "https://app.example.test"
CALLBACK = "/api/v1/outreach/google/callback"
UNSUB = "/api/v1/outreach/unsubscribe"


class Rig:
    def __init__(
        self, client: TestClient, tenant_dbs: TenantDatabases, key: str, google: FakeGoogle
    ) -> None:
        self.client = client
        self.tenant_dbs = tenant_dbs
        self.secrets = SecretBox(key)
        self.google = google
        self.tenant = TENANT
        self._engines: list[AsyncEngine] = []
        self._sessions: dict[UUID, AsyncSession] = {}

    def use(self, tenant_id: UUID = TENANT) -> None:
        """Point `session` at this organization's database."""
        self.tenant = tenant_id

    @property
    def session(self) -> AsyncSession:
        """A session on the current organization's own database, kept for the test."""
        if self.tenant not in self._sessions:
            engine = shared_engine(self.tenant_dbs.url(self.tenant), null_pool=True)
            self._engines.append(engine)
            self._sessions[self.tenant] = AsyncSession(engine, expire_on_commit=False)
        return self._sessions[self.tenant]

    async def close(self) -> None:
        for session in self._sessions.values():
            await session.close()
        for engine in self._engines:
            await engine.dispose()

    async def save_and_start(self) -> str:
        """A mailbox with credentials saved and a sign-in link out. Returns its state."""
        self.use()
        desk = MailboxDesk(
            mailboxes=SqlMailboxStore(self.session),
            google=self.google,
            secrets=self.secrets,
            api_public_url=API,
            clock=lambda: NOW.replace(year=2099),
        )
        await desk.save_app(
            TENANT, administrator=True, client_id=CLIENT_ID, client_secret=CLIENT_SECRET
        )
        # Dated far ahead so the link is still good when the real clock reads it.
        url = await desk.start(TENANT, administrator=True, user_id=USER)
        await self.session.commit()
        return state_of(url)

    async def hire(self, business: str) -> UUID:
        """Sam hired with one lead. Returns the lead's id."""
        self.use()
        desk = SalesDesk(
            agents=SqlAgentStore(self.session),
            leads=SqlLeadStore(self.session),
            templates=SqlTemplateStore(self.session),
            mailboxes=SqlMailboxStore(self.session),
            follow_ups=SqlFollowUpStore(self.session),
            groups=SqlGroupStore(self.session),
            clock=lambda: NOW,
        )
        await desk.hire(OWNER, TENANT, business_name=business)
        lead = await desk.add_lead(
            TENANT,
            clean_lead(email="pat@example.com", first_name="Pat", last_name="", company="Acme"),
        )
        await self.session.commit()
        return lead.id

    async def lead_status(self, lead_id: UUID) -> str:
        self.use()
        status = await self.session.scalar(
            text("SELECT status FROM sales_leads WHERE id = :i"), {"i": lead_id}
        )
        await self.session.rollback()
        return str(status)

    async def mailbox_state(self) -> str:
        self.use()
        found = (
            await self.session.execute(
                text("SELECT state, pending_hash FROM sales_mailboxes WHERE tenant_id = :t"),
                {"t": TENANT},
            )
        ).one()
        await self.session.rollback()
        assert found.pending_hash == "" or found.state == "app_saved"
        return str(found.state)


@pytest.fixture
async def rig(
    database_urls: DatabaseUrls,
    admin_engine: Engine,
    tenant_dbs: TenantDatabases,
    clean_database: None,
) -> AsyncIterator[Rig]:
    with admin_engine.begin() as connection:
        for tenant_id, slug in ((TENANT, "example"), (OTHER, "other")):
            connection.execute(
                text(
                    "INSERT INTO tenants (id, name, slug, healthcare_enabled, created_at,"
                    " updated_at, organization_type, lifecycle_status)"
                    " VALUES (:id, :name, :slug, false, :now, :now, 'business', 'onboarding')"
                ),
                {"id": tenant_id, "name": slug.title(), "slug": slug, "now": NOW},
            )
    tenant_dbs.provision_all()
    key = generate_key()
    # The process keeps its database engines. Make sure this app uses the test databases.
    dispose_engine()
    await set_databases(None)
    app = create_app(
        database_urls.settings(
            secret_key=key,
            api_public_url=API,
            web_base_url=WEB,
            cors_origins=WEB,
        )
    )
    google = FakeGoogle()
    app.state.outreach = replace(app.state.outreach, google=google)
    found = Rig(TestClient(app), tenant_dbs, key, google)
    try:
        yield found
    finally:
        await found.close()
        dispose_engine()


def _go(rig: Rig, state: str, **query: str) -> tuple[int, dict[str, list[str]]]:
    response = rig.client.get(CALLBACK, params={"state": state, **query}, follow_redirects=False)
    location = urlparse(response.headers.get("location", ""))
    assert response.headers.get("location", WEB).startswith(f"{WEB}/app/sam?")
    return response.status_code, parse_qs(location.query)


# Google's return


async def test_google_sending_the_person_back_connects_the_mailbox_and_sends_them_to_sam(
    rig: Rig,
) -> None:
    state = await rig.save_and_start()
    status, query = _go(rig, state, code="the-code")
    assert status == 303
    assert query == {"mailbox": ["connected"], "address": ["pat@mailbox.example.test"]}
    assert await rig.mailbox_state() == "connected"
    assert rig.google.connects[0]["code"] == "the-code"
    # Nothing landed in the other organization's database.
    rig.use(OTHER)
    assert await rig.session.scalar(text("SELECT count(*) FROM sales_mailboxes")) == 0
    await rig.session.rollback()


async def test_a_sign_in_link_cannot_be_used_twice_or_made_up(rig: Rig) -> None:
    state = await rig.save_and_start()
    _go(rig, state, code="the-code")
    status, query = _go(rig, state, code="another")
    assert (status, query["mailbox"]) == (303, ["error"])
    assert "already used" in query["message"][0]
    assert len(rig.google.connects) == 1
    _, forged = _go(rig, "x.y.z.a.b", code="c")
    assert forged["mailbox"] == ["error"] and "expired" in forged["message"][0]


async def test_a_person_who_cancels_at_google_is_told_and_the_link_is_used_up(rig: Rig) -> None:
    state = await rig.save_and_start()
    _, query = _go(rig, state, error="access_denied")
    assert query["mailbox"] == ["error"] and "cancelled" in query["message"][0]
    assert rig.google.connects == []
    # The link was used up by the cancel, so it cannot be tried afterwards.
    _, again = _go(rig, state, code="late")
    assert again["mailbox"] == ["error"]
    assert await rig.mailbox_state() == "app_saved"


async def test_a_refusal_from_google_is_explained_in_the_redirect(rig: Rig) -> None:
    from connect.integrations.ports import MailboxAuthError

    state = await rig.save_and_start()
    rig.google.connect_error = MailboxAuthError("Google did not accept the client secret.")
    _, query = _go(rig, state, code="c")
    assert query["mailbox"] == ["error"]
    assert query["message"] == ["Google did not accept the client secret."]
    assert await rig.mailbox_state() == "app_saved"


# The unsubscribe link


async def test_opening_the_link_changes_nothing_and_confirming_unsubscribes(rig: Rig) -> None:
    lead = await rig.hire("Example Supply Co")
    token = make_token(rig.secrets, tenant_id=TENANT, lead_id=lead)

    page = rig.client.get(f"{UNSUB}/{token}")
    assert page.status_code == 200
    assert "Stop emails from Example Supply Co?" in page.text
    assert "p**@example.com" in page.text and "pat@example.com" not in page.text
    assert page.headers["cache-control"] == "no-store"
    assert "default-src 'none'" in page.headers["content-security-policy"]
    # A mail scanner that opens the link has not unsubscribed anyone.
    assert await rig.lead_status(lead) == "active"

    done = rig.client.post(f"{UNSUB}/{token}")
    assert done.status_code == 200 and "You're unsubscribed" in done.text
    assert await rig.lead_status(lead) == "unsubscribed"
    # A mail app's one-click button posts the same way, and twice is harmless.
    again = rig.client.post(f"{UNSUB}/{token}", data={"List-Unsubscribe": "One-Click"})
    assert again.status_code == 200
    assert "You're not on the list" in rig.client.get(f"{UNSUB}/{token}").text


async def test_a_link_that_was_not_made_by_us_does_nothing(rig: Rig) -> None:
    lead = await rig.hire("Example Supply Co")
    token = make_token(rig.secrets, tenant_id=TENANT, lead_id=lead)
    other_key = make_token(SecretBox(generate_key()), tenant_id=TENANT, lead_id=lead)
    moved = token.replace(TENANT.hex, OTHER.hex, 1)
    for bad in (other_key, moved, "nonsense", token[:-2] + "xx"):
        assert rig.client.get(f"{UNSUB}/{bad}").status_code == 404
        assert rig.client.post(f"{UNSUB}/{bad}").status_code == 404
    assert await rig.lead_status(lead) == "active"


async def test_the_business_name_cannot_inject_markup_into_the_page(rig: Rig) -> None:
    lead = await rig.hire("Evil <script>alert(1)</script> Co")
    token = make_token(rig.secrets, tenant_id=TENANT, lead_id=lead)
    page = rig.client.get(f"{UNSUB}/{token}")
    assert "<script>" not in page.text
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in page.text
