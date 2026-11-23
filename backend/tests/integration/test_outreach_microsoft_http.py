"""Connecting a Microsoft mailbox over real HTTP and real databases, one per organization:
the signed-in routes, Microsoft's return address, IT approval, a shared mailbox waiting for
"Send As", and that one organization never touches another's mailbox."""

from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any
from urllib.parse import parse_qs, urlparse
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from connect.hosts.api.app import create_app
from connect.integrations.ports import SendAsDenied
from connect.modules.outreach.application.desk import Actor, SalesDesk
from connect.modules.outreach.infrastructure.repository import (
    SqlAgentStore,
    SqlFollowUpStore,
    SqlGroupStore,
    SqlLeadStore,
    SqlMailboxStore,
    SqlTemplateStore,
)
from connect.modules.outreach.tests.fakes import FakeMicrosoft, state_of
from connect.platform.persistence.databases import set_databases
from connect.platform.persistence.engine import dispose_engine
from connect.platform.security.secrets import generate_key
from testsupport import DatabaseUrls, TenantDatabases

pytestmark = [pytest.mark.integration, pytest.mark.isolation]

NOW = datetime(2026, 11, 18, 15, 0, tzinfo=UTC)
A = UUID("11111111-1111-4111-8111-111111111111")
B = UUID("22222222-2222-4222-8222-222222222222")
USER = UUID("33333333-3333-4333-8333-333333333333")
WEB = "https://app.example.test"
CALLBACK = "/api/v1/outreach/microsoft/callback"


class Rig:
    def __init__(
        self, client: TestClient, tenant_dbs: TenantDatabases, microsoft: FakeMicrosoft
    ) -> None:
        self.client = client
        self.tenant_dbs = tenant_dbs
        self.microsoft = microsoft
        self.role = "owner"

    @property
    def role(self) -> str | None:
        return self._role

    @role.setter
    def role(self, value: str | None) -> None:
        """The person's role, in the control plane fake and in both organizations' own
        databases, where the route permission check reads it."""
        self._role = value
        for tenant in (A, B):
            self.tenant_dbs.set_role(tenant, USER, value)

    def call(self, method: str, path: str, body: Any = None, *, tenant: UUID = A) -> Any:
        headers = {
            "x-connect-dev-kind": "client",
            "x-connect-dev-user-id": str(USER),
            "x-connect-dev-email": "pat@example.com",
            "x-connect-dev-tenant-ids": str(tenant),
        }
        return self.client.request(
            method, f"/api/v1/tenants/{tenant}/sales-agent{path}", json=body, headers=headers
        )

    def start(self, body: dict[str, Any] | None = None, *, tenant: UUID = A) -> str:
        response = self.call("POST", "/mailbox/microsoft/connect", body or {}, tenant=tenant)
        assert response.status_code == 200, response.text
        return state_of(response.json()["url"])

    def back(self, **query: str) -> dict[str, list[str]]:
        response = self.client.get(CALLBACK, params=query, follow_redirects=False)
        assert response.status_code == 303
        location = response.headers["location"]
        assert location.startswith(f"{WEB}/app/sam?")
        assert response.headers["cache-control"] == "no-store"
        return parse_qs(urlparse(location).query)

    async def row(self, tenant: UUID = A) -> Any:
        """The mailbox row in the organization's own database. Each database holds at most
        its own organization's one row."""
        async with self.tenant_dbs.session(tenant) as session:
            rows = (
                await session.execute(
                    text(
                        "SELECT tenant_id, provider, state, address, connected_user, mailbox_type,"
                        " client_id, pending_hash, refresh_token_sealed, can_read"
                        " FROM sales_mailboxes"
                    )
                )
            ).all()
        assert all(found.tenant_id == tenant for found in rows)
        assert len(rows) <= 1
        return rows[0] if rows else None


async def _hire(tenant_dbs: TenantDatabases, tenant: UUID) -> None:
    async with tenant_dbs.session(tenant) as session:
        await SalesDesk(
            agents=SqlAgentStore(session),
            leads=SqlLeadStore(session),
            templates=SqlTemplateStore(session),
            mailboxes=SqlMailboxStore(session),
            follow_ups=SqlFollowUpStore(session),
            groups=SqlGroupStore(session),
            clock=lambda: NOW,
        ).hire(Actor(user_id=USER, administrator=True), tenant, business_name="Example Co")
        await session.commit()


@pytest.fixture
async def rig(
    database_urls: DatabaseUrls,
    admin_engine: Engine,
    tenant_dbs: TenantDatabases,
    clean_database: None,
) -> AsyncIterator[Rig]:
    with admin_engine.begin() as connection:
        for tenant, slug in ((A, "alpha"), (B, "beta")):
            connection.execute(
                text(
                    "INSERT INTO tenants (id, name, slug, healthcare_enabled, created_at,"
                    " updated_at, organization_type, lifecycle_status)"
                    " VALUES (:id, :name, :slug, false, :now, :now, 'business', 'onboarding')"
                ),
                {"id": tenant, "name": slug.title(), "slug": slug, "now": NOW},
            )
    tenant_dbs.provision_all()
    await _hire(tenant_dbs, A)
    await _hire(tenant_dbs, B)
    dispose_engine()
    await set_databases(None)
    app = create_app(
        database_urls.settings(
            auth_dev_bypass=True,
            secret_key=generate_key(),
            api_public_url="https://api.example.test",
            web_base_url=WEB,
            cors_origins=WEB,
        )
    )
    microsoft = FakeMicrosoft()
    state: dict[str, Rig] = {}

    async def role(_s: Any, _t: Any, _u: Any) -> str | None:
        return state["rig"].role

    async def paid(_s: Any, _t: Any, _k: Any) -> bool:
        return True

    app.state.outreach = replace(
        app.state.outreach,
        microsoft=microsoft,
        member_role=role,
        has_employee=paid,
    )
    state["rig"] = Rig(TestClient(app), tenant_dbs, microsoft)
    try:
        yield state["rig"]
    finally:
        dispose_engine()


async def test_signing_in_with_microsoft_connects_the_mailbox(rig: Rig) -> None:
    before = rig.call("GET", "/mailbox").json()
    assert before["state"] == "none" and before["microsoft_available"] is True
    state = rig.start({"mailbox_type": "own", "read_replies": True})
    assert (await rig.row()).state == "app_saved" and (await rig.row()).pending_hash
    query = rig.back(state=state, code="the-code")
    assert query == {
        "mailbox": ["connected"],
        "address": ["pat@contoso.example.test"],
        "provider": ["microsoft"],
    }
    row = await rig.row()
    assert (row.provider, row.state, row.client_id, row.pending_hash) == (
        "microsoft",
        "connected",
        "",
        "",
    )
    # Stored encrypted, never as it came.
    assert row.refresh_token_sealed and "ms-refresh" not in row.refresh_token_sealed
    shown = rig.call("GET", "/mailbox").json()
    assert shown["provider"] == "microsoft" and shown["can_read"] is True
    assert "ms-refresh" not in str(shown)


def test_the_link_works_once_and_cannot_be_made_up(rig: Rig) -> None:
    state = rig.start()
    rig.back(state=state, code="the-code")
    again = rig.back(state=state, code="again")
    assert again["mailbox"] == ["error"] and "already used" in again["message"][0]
    forged = rig.back(state="a.b.c.d.e", code="x")
    assert forged["mailbox"] == ["error"]
    assert len(rig.microsoft.connects) == 1


async def test_an_organization_that_needs_it_approval_is_sent_to_ask_it(rig: Rig) -> None:
    state = rig.start()
    query = rig.back(
        state=state, error="access_denied", error_description="AADSTS65001: needs consent"
    )
    assert query["mailbox"] == ["admin_consent"]
    assert (await rig.row()).pending_hash == ""
    consent = rig.call("GET", "/mailbox/microsoft/admin-consent").json()
    assert consent["url"] in consent["body"]
    approved = rig.back(admin_consent="True", tenant="their-tenant", state=state_of(consent["url"]))
    assert approved == {"mailbox": ["admin_approved"]}
    refused = rig.back(admin_consent="False", error="access_denied", state=state_of(consent["url"]))
    assert refused["mailbox"] == ["error"]


async def test_a_shared_mailbox_without_send_as_waits_and_can_be_checked_again(rig: Rig) -> None:
    rig.microsoft.send_errors = [SendAsDenied('Ask IT for "Send As".')]
    state = rig.start({"mailbox_type": "shared", "shared_address": "sam@contoso.example.test"})
    query = rig.back(state=state, code="the-code")
    assert query["mailbox"] == ["needs_it_setup"] and "Send As" in query["message"][0]
    row = await rig.row()
    assert (row.state, row.address, row.connected_user, row.mailbox_type) == (
        "needs_it_setup",
        "sam@contoso.example.test",
        "pat@contoso.example.test",
        "shared",
    )
    checked = rig.call("POST", "/mailbox/microsoft/check")
    assert checked.status_code == 200 and checked.json()["state"] == "connected"


def test_bad_input_and_members_are_refused(rig: Rig) -> None:
    bad = rig.call("POST", "/mailbox/microsoft/connect", {"mailbox_type": "everyone"})
    assert bad.status_code == 400
    no_address = rig.call(
        "POST", "/mailbox/microsoft/connect", {"mailbox_type": "shared", "shared_address": "x"}
    )
    assert no_address.status_code == 400
    rig.role = "member"
    assert rig.call("POST", "/mailbox/microsoft/connect", {}).status_code == 403
    assert rig.call("GET", "/mailbox/microsoft/admin-consent").status_code == 403


async def test_one_organization_never_touches_anothers_mailbox(rig: Rig) -> None:
    rig.back(state=rig.start(tenant=A), code="code-a")
    assert await rig.row(B) is None
    # B's own link connects only B.
    rig.back(state=rig.start(tenant=B), code="code-b")
    assert (await rig.row(A)).state == "connected" and (await rig.row(B)).state == "connected"
    rig.call("DELETE", "/mailbox", tenant=B)
    assert await rig.row(B) is None and await rig.row(A) is not None


def test_switching_off_microsoft_shows_it_and_refuses_politely(rig: Rig) -> None:
    rig.microsoft.configured = False
    assert rig.call("GET", "/mailbox").json()["microsoft_available"] is False
    response = rig.call("POST", "/mailbox/microsoft/connect", {})
    assert response.status_code == 503
