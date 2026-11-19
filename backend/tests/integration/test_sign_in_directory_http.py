"""Signing in without an organization code (D41), over HTTP and real databases.

Pat has an account in two organizations; Sam in one. The BFF finds the organizations from
the email, checks the password in each, and either signs in, or asks which organization when
the password is right in more than one. Passkeys and forgot password need no code either."""

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from connect.hosts.api.app import create_app as create_api
from connect.hosts.bff.app import create_app as create_bff
from connect.modules.identity.domain.user import User
from connect.modules.identity.infrastructure.passwords import Argon2PasswordHasher
from connect.modules.identity.infrastructure.repository import (
    SqlCredentialStore,
    SqlUserRepository,
)
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import get_databases, set_databases
from connect.platform.persistence.engine import dispose_engine
from connect.platform.persistence.sign_in_directory import (
    email_hash,
    organizations_for_email,
)
from connect.platform.security.secrets import generate_key
from integration.test_mfa_http import FakeHydra
from soft_passkey import SoftPasskey
from testsupport import DatabaseUrls, TenantDatabases

pytestmark = [pytest.mark.integration]

NOW = datetime(2026, 11, 23, tzinfo=UTC)
NORTH = UUID("11111111-1111-4111-8111-1111111111aa")
SOUTH = UUID("11111111-1111-4111-8111-1111111111bb")
PAT_NORTH = UUID("33333333-3333-4333-8333-3333333333aa")
PAT_SOUTH = UUID("33333333-3333-4333-8333-3333333333bb")
SAM = UUID("33333333-3333-4333-8333-3333333333cc")
PAT = "pat@example.test"
PASSWORD = "correct horse battery staple 42"
ORIGIN = "http://localhost:4174"


def _settings(database_urls: DatabaseUrls, **extra: Any) -> Settings:
    dispose_engine()
    return database_urls.settings(
        auth_dev_bypass=True,
        secret_key=generate_key(),
        login_page_url=f"{ORIGIN}/login",
        cors_origins=ORIGIN,
        hydra_public_url="https://hydra.example.test",
        hydra_admin_url="https://hydra-admin.example.test",
        bff_client_secret="test-client-secret",
        **extra,
    )


async def _person(settings: Settings, tenant: UUID, user: UUID, email: str, password: str) -> None:
    # Through Databases.tenant, as the app does, so the directory hears of the account.
    async with get_databases(settings).tenant(tenant) as session:
        await SqlUserRepository(session).add(
            User(
                id=user,
                email=email,
                full_name="Pat Lee",
                phone="",
                status="active",
                email_verified_at=NOW,
                created_at=NOW,
                updated_at=NOW,
                terms_version="2026-11",
                terms_accepted_at=NOW,
            )
        )
        await SqlCredentialStore(session).set_hash(
            user, Argon2PasswordHasher().hash(password), now=NOW
        )
        await session.commit()


@pytest.fixture
async def world(
    database_urls: DatabaseUrls,
    admin_engine: Engine,
    tenant_dbs: TenantDatabases,
    clean_database: None,
) -> dict[str, str]:
    codes: dict[str, str] = {}
    for tenant, name in ((NORTH, "North Clinic"), (SOUTH, "South Supply")):
        with admin_engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO tenants (id, name, slug, healthcare_enabled, created_at,"
                    " updated_at, organization_type, lifecycle_status)"
                    " VALUES (:id, :name, :slug, false, :now, :now, 'business', 'active')"
                ),
                {"id": tenant, "name": name, "slug": name.lower().replace(" ", "-"), "now": NOW},
            )
            codes[name] = str(
                connection.execute(
                    text("SELECT code FROM tenants WHERE id = :id"), {"id": tenant}
                ).scalar_one()
            )
        tenant_dbs.provision(tenant)
    settings = _settings(database_urls)
    await _person(settings, NORTH, PAT_NORTH, PAT, PASSWORD)
    await _person(settings, SOUTH, PAT_SOUTH, PAT, PASSWORD)
    await _person(settings, SOUTH, SAM, "sam@example.test", "another long password 9")
    for tenant, user in ((NORTH, PAT_NORTH), (SOUTH, PAT_SOUTH), (SOUTH, SAM)):
        tenant_dbs.set_role(tenant, user, "owner" if user != SAM else "member")
    await set_databases(None)
    return codes


def _bff(database_urls: DatabaseUrls) -> tuple[TestClient, FakeHydra]:
    app = create_bff(_settings(database_urls))
    hydra = FakeHydra()
    app.state.bff.hydra = hydra
    return TestClient(app), hydra


async def test_the_directory_hears_of_new_accounts(
    world: dict[str, str], database_urls: DatabaseUrls, admin_engine: Engine
) -> None:
    databases = get_databases(_settings(database_urls))
    assert sorted(await organizations_for_email(databases.control_plane, " PAT@example.test ")) == [
        NORTH,
        SOUTH,
    ]
    assert await organizations_for_email(databases.control_plane, "nobody@example.test") == []
    with admin_engine.begin() as connection:
        stored = connection.execute(text("SELECT email_hash FROM sign_in_directory")).scalars()
        assert email_hash(PAT) in set(stored)
        # Only hashes are kept.
        assert not connection.execute(
            text("SELECT 1 FROM sign_in_directory WHERE email_hash LIKE '%@%'")
        ).first()
    await set_databases(None)


async def test_signing_in_with_only_an_email_and_password(
    world: dict[str, str], database_urls: DatabaseUrls
) -> None:
    bff, hydra = _bff(database_urls)
    login = {"login_challenge": "challenge-1"}

    # Sam has one organization: straight in.
    sam = bff.post(
        "/bff/hydra/login",
        json={**login, "email": "sam@example.test", "password": "another long password 9"},
    )
    assert sam.status_code == 200, sam.text
    assert hydra.accepted[-1]["subject"] == str(SAM)

    # Pat's password is right in two: Pat chooses, then sends the same password with a code.
    both = bff.post("/bff/hydra/login", json={**login, "email": PAT, "password": PASSWORD})
    assert both.status_code == 200, both.text
    body = both.json()
    assert body["choose_organization"] is True and "redirect_to" not in body
    assert [item["name"] for item in body["organizations"]] == ["North Clinic", "South Supply"]
    assert len(hydra.accepted) == 1  # nobody signed in yet
    chosen = bff.post(
        "/bff/hydra/login",
        json={**login, "email": PAT, "password": PASSWORD, "organization": world["South Supply"]},
    )
    assert chosen.status_code == 200, chosen.text
    assert hydra.accepted[-1]["subject"] == str(PAT_SOUTH)

    # A wrong password and an unknown email get the same answer, and say nothing more.
    wrong = bff.post("/bff/hydra/login", json={**login, "email": PAT, "password": "nope nope"})
    unknown = bff.post(
        "/bff/hydra/login", json={**login, "email": "nobody@example.test", "password": "x"}
    )
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()
    await set_databases(None)
    dispose_engine()


async def test_passkeys_and_forgot_password_need_no_code(
    world: dict[str, str], database_urls: DatabaseUrls, tenant_dbs: TenantDatabases
) -> None:
    api = TestClient(create_api(_settings(database_urls)))
    headers = {
        "x-connect-dev-kind": "client",
        "x-connect-dev-user-id": str(SAM),
        "x-connect-dev-email": "sam@example.test",
        "x-connect-dev-tenant-ids": str(SOUTH),
    }
    device = SoftPasskey(rp_id="localhost", origin=ORIGIN, counter=1)
    options = api.post("/api/v1/auth/passkeys/options", headers=headers).json()["options"]
    added = api.post(
        "/api/v1/auth/passkeys",
        json={"name": "Laptop", "credential": device.create(options)},
        headers=headers,
    )
    assert added.status_code == 201, added.text
    await set_databases(None)

    bff, hydra = _bff(database_urls)
    asked = bff.post("/bff/hydra/login/passkey/options", json={"login_challenge": "c1"}).json()
    done = bff.post(
        "/bff/hydra/login/passkey",
        json={
            "login_challenge": "c1",
            "passkey_ticket": asked["passkey_ticket"],
            "credential": device.get(asked["options"]),
        },
    )
    assert done.status_code == 200, done.text
    assert hydra.accepted[-1]["subject"] == str(SAM)
    stranger = SoftPasskey(rp_id="localhost", origin=ORIGIN)
    stranger.user_handle = SAM.bytes
    refused = bff.post(
        "/bff/hydra/login/passkey",
        json={
            "login_challenge": "c1",
            "passkey_ticket": asked["passkey_ticket"],
            "credential": stranger.get(asked["options"]),
        },
    )
    assert refused.status_code == 401
    await set_databases(None)

    # Forgot password: one reset email per organization Pat belongs to.
    api = TestClient(create_api(_settings(database_urls)))
    sent = api.post("/api/v1/auth/forgot-password", json={"email": PAT}, headers={"origin": ORIGIN})
    assert sent.status_code == 202, sent.text
    nobody = api.post(
        "/api/v1/auth/forgot-password",
        json={"email": "nobody@example.test"},
        headers={"origin": ORIGIN},
    )
    assert nobody.status_code == 202
    for tenant in (NORTH, SOUTH):
        async with tenant_dbs.session(tenant, admin=True) as session:
            queued = (
                await session.execute(
                    text(
                        "SELECT count(*) FROM messaging_outbox"
                        " WHERE event_type = 'identity.password_reset_requested'"
                    )
                )
            ).scalar_one()
        assert queued == 1
    await set_databases(None)
    dispose_engine()
