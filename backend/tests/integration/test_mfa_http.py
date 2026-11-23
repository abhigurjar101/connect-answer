"""Second factors over HTTP and real databases (D39): a person turns an authenticator on
through the API, then signing in through the BFF asks for a code after the password, and
only a right code finishes the sign-in. Hydra is a fake that records what it was told."""

import base64
from datetime import UTC, datetime
from typing import Any
from urllib.parse import parse_qs, urlparse
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from connect.hosts.api.app import create_app as create_api
from connect.hosts.bff.app import create_app as create_bff
from connect.modules.identity.domain.mfa import code_for, step_at
from connect.modules.identity.domain.user import User
from connect.modules.identity.infrastructure.passwords import Argon2PasswordHasher
from connect.modules.identity.infrastructure.repository import (
    SqlCredentialStore,
    SqlUserRepository,
)
from connect.platform.common.time import utcnow
from connect.platform.persistence.databases import set_databases
from connect.platform.persistence.engine import dispose_engine
from connect.platform.security.secrets import generate_key
from testsupport import DatabaseUrls, TenantDatabases

pytestmark = [pytest.mark.integration]

NOW = datetime(2026, 11, 21, tzinfo=UTC)
TENANT = UUID("11111111-1111-4111-8111-111111111111")
PERSON = UUID("33333333-3333-4333-8333-333333333333")
EMAIL = "pat@example.test"
PASSWORD = "correct horse battery staple 42"


class FakeHydra:
    def __init__(self) -> None:
        self.accepted: list[dict[str, Any]] = []

    def login_request(self, challenge: str) -> dict[str, Any]:
        return {"skip": False}

    def accept_login(
        self,
        challenge: str,
        *,
        subject: str,
        tenant_key: str,
        amr: list[str],
        remember: bool = False,
    ) -> str:
        self.accepted.append({"challenge": challenge, "subject": subject, "amr": amr})
        return "https://hydra.example.test/next"


@pytest.fixture
async def code(
    database_urls: DatabaseUrls,
    admin_engine: Engine,
    tenant_dbs: TenantDatabases,
    clean_database: None,
) -> str:
    with admin_engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO tenants (id, name, slug, healthcare_enabled, created_at,"
                " updated_at, organization_type, lifecycle_status)"
                " VALUES (:id, 'Example', 'example', false, :now, :now, 'business', 'active')"
            ),
            {"id": TENANT, "now": NOW},
        )
        found = connection.execute(
            text("SELECT code FROM tenants WHERE id = :id"), {"id": TENANT}
        ).scalar_one()
    tenant_dbs.provision(TENANT)
    async with tenant_dbs.session(TENANT) as session:
        await SqlUserRepository(session).add(
            User(
                id=PERSON,
                email=EMAIL,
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
            PERSON, Argon2PasswordHasher().hash(PASSWORD), now=NOW
        )
        await session.commit()
    tenant_dbs.set_role(TENANT, PERSON, "owner")
    return str(found)


def _settings(database_urls: DatabaseUrls, **extra: Any) -> Any:
    dispose_engine()
    return database_urls.settings(auth_dev_bypass=True, secret_key=generate_key(), **extra)


def _api(database_urls: DatabaseUrls) -> TestClient:
    return TestClient(create_api(_settings(database_urls)))


HEADERS = {
    "x-connect-dev-kind": "client",
    "x-connect-dev-user-id": str(PERSON),
    "x-connect-dev-email": EMAIL,
    "x-connect-dev-tenant-ids": str(TENANT),
}


def _secret(uri: str) -> bytes:
    key = parse_qs(urlparse(uri).query)["secret"][0]
    return base64.b32decode(key + "=" * (-len(key) % 8))


def _turn_on(api: TestClient) -> tuple[bytes, list[str]]:
    started = api.post("/api/v1/auth/mfa/authenticator", headers=HEADERS)
    assert started.status_code == 200, started.text
    assert started.headers["cache-control"] == "no-store"
    secret = _secret(started.json()["uri"])
    wrong = api.post(
        "/api/v1/auth/mfa/authenticator/confirm", json={"code": "000000"}, headers=HEADERS
    )
    assert wrong.status_code == 400
    confirmed = api.post(
        "/api/v1/auth/mfa/authenticator/confirm",
        json={"code": code_for(secret, step_at(utcnow()) - 1)},
        headers=HEADERS,
    )
    assert confirmed.status_code == 200, confirmed.text
    return secret, confirmed.json()["recovery_codes"]


async def test_turning_an_authenticator_on_and_off(
    code: str, database_urls: DatabaseUrls, tenant_dbs: TenantDatabases
) -> None:
    api = _api(database_urls)
    assert api.get("/api/v1/auth/mfa", headers=HEADERS).json() == {
        "authenticator": False,
        "recovery_codes_left": 0,
    }
    secret, codes = _turn_on(api)
    assert len(codes) == 10
    assert api.get("/api/v1/auth/mfa", headers=HEADERS).json() == {
        "authenticator": True,
        "recovery_codes_left": 10,
    }
    async with tenant_dbs.session(TENANT, admin=True) as session:
        sealed = (
            await session.execute(text("SELECT secret_sealed FROM user_mfa_factor"))
        ).scalar_one()
        actions = (
            (await session.execute(text("SELECT action FROM audit_entry ORDER BY chain_seq")))
            .scalars()
            .all()
        )
    assert secret.hex().encode() not in bytes(sealed)
    assert actions == ["mfa.authenticator_on"]
    refused = api.post(
        "/api/v1/auth/mfa/authenticator/off", json={"code": "000000"}, headers=HEADERS
    )
    assert refused.status_code == 400
    off = api.post(
        "/api/v1/auth/mfa/authenticator/off",
        json={"code": code_for(secret, step_at(utcnow()))},
        headers=HEADERS,
    )
    assert off.json() == {"authenticator": False, "recovery_codes_left": 0}
    dispose_engine()


async def test_signing_in_asks_for_a_code_after_the_password(
    code: str, database_urls: DatabaseUrls
) -> None:
    api = _api(database_urls)
    secret, recovery = _turn_on(api)
    await set_databases(None)
    bff_app = create_bff(
        _settings(
            database_urls,
            hydra_public_url="https://hydra.example.test",
            hydra_admin_url="https://hydra-admin.example.test",
            bff_client_secret="test-client-secret",
        )
    )
    hydra = FakeHydra()
    bff_app.state.bff.hydra = hydra
    bff = TestClient(bff_app)
    login = {"login_challenge": "challenge-1", "organization": code, "email": EMAIL}

    wrong_password = bff.post("/bff/hydra/login", json={**login, "password": "nope"})
    assert wrong_password.status_code == 401
    first = bff.post("/bff/hydra/login", json={**login, "password": PASSWORD})
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["mfa_required"] is True and "redirect_to" not in body
    assert hydra.accepted == []  # the password alone signs nobody in

    step = {"login_challenge": "challenge-1", "mfa_ticket": body["mfa_ticket"]}
    assert bff.post("/bff/hydra/login/mfa", json={**step, "code": "000000"}).status_code == 401
    moved = {**step, "login_challenge": "challenge-2", "code": code_for(secret, step_at(utcnow()))}
    assert bff.post("/bff/hydra/login/mfa", json=moved).status_code == 401
    done = bff.post(
        "/bff/hydra/login/mfa", json={**step, "code": code_for(secret, step_at(utcnow()))}
    )
    assert done.status_code == 200, done.text
    assert done.json() == {"redirect_to": "https://hydra.example.test/next"}
    assert hydra.accepted == [
        {"challenge": "challenge-1", "subject": str(PERSON), "amr": ["pwd", "otp"]}
    ]

    # A recovery code works once, in place of the app.
    again = bff.post("/bff/hydra/login", json={**login, "password": PASSWORD}).json()
    step = {"login_challenge": "challenge-1", "mfa_ticket": again["mfa_ticket"]}
    assert bff.post("/bff/hydra/login/mfa", json={**step, "code": recovery[0]}).status_code == 200
    assert bff.post("/bff/hydra/login/mfa", json={**step, "code": recovery[0]}).status_code == 401
    await set_databases(None)
    dispose_engine()
