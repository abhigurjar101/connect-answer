"""Passkeys over HTTP and real databases (D40): a person adds a passkey through the API,
then signs in through the BFF with the organization code and the passkey alone. The
passkey is a software one that signs like a real device; Hydra is a fake."""

from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from connect.hosts.api.app import create_app as create_api
from connect.hosts.bff.app import create_app as create_bff
from connect.platform.persistence.databases import set_databases
from connect.platform.persistence.engine import dispose_engine
from connect.platform.security.secrets import generate_key
from integration.test_mfa_http import HEADERS, PERSON, TENANT, FakeHydra
from integration.test_mfa_http import code as code  # the organization fixture
from soft_passkey import SoftPasskey
from testsupport import DatabaseUrls, TenantDatabases

pytestmark = [pytest.mark.integration]

ORIGIN = "http://localhost:4174"
PASSKEY_SETTINGS = {"login_page_url": f"{ORIGIN}/login", "cors_origins": ORIGIN}


def _settings(database_urls: DatabaseUrls, **extra: Any) -> Any:
    dispose_engine()
    return database_urls.settings(
        auth_dev_bypass=True, secret_key=generate_key(), **PASSKEY_SETTINGS, **extra
    )


def _add(api: TestClient, device: SoftPasskey, name: str = "Work laptop") -> dict[str, Any]:
    started = api.post("/api/v1/auth/passkeys/options", headers=HEADERS)
    assert started.status_code == 200, started.text
    assert started.headers["cache-control"] == "no-store"
    added = api.post(
        "/api/v1/auth/passkeys",
        json={"name": name, "credential": device.create(started.json()["options"])},
        headers=HEADERS,
    )
    assert added.status_code == 201, added.text
    return added.json()


async def test_adding_and_removing_a_passkey(
    code: str, database_urls: DatabaseUrls, tenant_dbs: TenantDatabases
) -> None:
    api = TestClient(create_api(_settings(database_urls)))
    assert api.get("/api/v1/auth/passkeys", headers=HEADERS).json() == {"passkeys": []}
    added = _add(api, SoftPasskey(rp_id="localhost", origin=ORIGIN))
    assert added["name"] == "Work laptop" and added["synced"] is True
    listed = api.get("/api/v1/auth/passkeys", headers=HEADERS).json()["passkeys"]
    assert [item["id"] for item in listed] == [added["id"]]

    # A page on another site cannot add one.
    elsewhere = SoftPasskey(rp_id="localhost", origin="http://localhost:9999")
    started = api.post("/api/v1/auth/passkeys/options", headers=HEADERS).json()["options"]
    refused = api.post(
        "/api/v1/auth/passkeys",
        json={"name": "x", "credential": elsewhere.create(started)},
        headers=HEADERS,
    )
    assert refused.status_code == 400

    assert api.delete(f"/api/v1/auth/passkeys/{added['id']}", headers=HEADERS).status_code == 204
    assert api.delete(f"/api/v1/auth/passkeys/{added['id']}", headers=HEADERS).status_code == 404
    async with tenant_dbs.session(TENANT, admin=True) as session:
        actions = (
            (await session.execute(text("SELECT action FROM audit_entry ORDER BY chain_seq")))
            .scalars()
            .all()
        )
    assert actions == ["passkey.added", "passkey.removed"]
    dispose_engine()


async def test_signing_in_with_a_passkey_alone(code: str, database_urls: DatabaseUrls) -> None:
    api = TestClient(create_api(_settings(database_urls)))
    device = SoftPasskey(rp_id="localhost", origin=ORIGIN, counter=1)
    _add(api, device)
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

    unknown = bff.post(
        "/bff/hydra/login/passkey/options",
        json={"login_challenge": "challenge-1", "organization": "CA-XXXXXXXX"},
    )
    assert unknown.status_code == 404
    asked = bff.post(
        "/bff/hydra/login/passkey/options",
        json={"login_challenge": "challenge-1", "organization": code},
    )
    assert asked.status_code == 200, asked.text
    options, ticket = asked.json()["options"], asked.json()["passkey_ticket"]
    assert options["rpId"] == "localhost" and options["userVerification"] == "required"
    answer = device.get(options)

    moved = {"login_challenge": "challenge-2", "passkey_ticket": ticket, "credential": answer}
    assert bff.post("/bff/hydra/login/passkey", json=moved).status_code == 401
    stranger = SoftPasskey(rp_id="localhost", origin=ORIGIN)
    stranger.user_handle = PERSON.bytes
    wrong = {"login_challenge": "challenge-1", "passkey_ticket": ticket}
    refused = bff.post(
        "/bff/hydra/login/passkey", json={**wrong, "credential": stranger.get(options)}
    )
    assert refused.status_code == 401
    assert hydra.accepted == []

    done = bff.post("/bff/hydra/login/passkey", json={**wrong, "credential": answer})
    assert done.status_code == 200, done.text
    assert done.json() == {"redirect_to": "https://hydra.example.test/next"}
    assert hydra.accepted == [
        {"challenge": "challenge-1", "subject": str(PERSON), "amr": ["hwk", "user"]}
    ]
    # The same signed answer again: the device's counter did not move, so it is refused.
    again = bff.post("/bff/hydra/login/passkey", json={**wrong, "credential": answer})
    assert again.status_code == 401
    await set_databases(None)
    dispose_engine()
