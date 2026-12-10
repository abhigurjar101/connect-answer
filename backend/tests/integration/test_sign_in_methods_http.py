# pyright: reportPrivateUsage=false
"""Single sign-on, sign-in codes and the digital PIN over HTTP and real databases. The
identity provider is a local fake (a throwaway key made in the tests), Hydra is a fake that
records what it was told, and codes go to a fake sender. Nothing leaves the machine."""

import base64
import zlib
from datetime import UTC, datetime
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, pool, text
from test_mfa_http import (
    EMAIL,
    HEADERS,
    PASSWORD,
    PERSON,
    TENANT,
    FakeHydra,
    _settings,
    code,  # noqa: F401  # pyright: ignore[reportUnusedImport]  # the fixture
)

from connect.hosts.api.app import create_app as create_api
from connect.hosts.bff.app import create_app as create_bff
from connect.modules.identity.domain.sign_in_codes import CodeChannel
from connect.modules.identity.infrastructure.saml import sp_addresses
from connect.modules.identity.tests.test_saml import CERT, _assertion_xml, _response, _sign
from connect.platform.persistence.databases import set_databases
from connect.platform.persistence.engine import dispose_engine
from testsupport import DatabaseUrls, TenantDatabases

pytestmark = [pytest.mark.integration]

BFF_URL = "https://bff.example.test"


class FakeSender:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str, str]] = []

    def send(self, *, channel: CodeChannel, to: str, text: str, reference: str) -> None:
        del reference
        self.sent.append((channel, to, text))

    def code(self) -> str:
        return next(word.rstrip(".") for word in self.sent[-1][2].split() if word[:6].isdigit())


def _bff(database_urls: DatabaseUrls, sender: FakeSender) -> tuple[TestClient, FakeHydra]:
    app = create_bff(
        _settings(
            database_urls,
            hydra_public_url="https://hydra.example.test",
            hydra_admin_url="https://hydra-admin.example.test",
            bff_client_secret="test-client-secret",
            bff_public_url=BFF_URL,
        )
    )
    hydra = FakeHydra()
    app.state.bff.hydra = hydra
    app.state.sign_in_code_sender = sender
    return TestClient(app), hydra


def _api(database_urls: DatabaseUrls, sender: FakeSender) -> TestClient:
    app = create_api(_settings(database_urls, bff_public_url=BFF_URL))
    app.state.sign_in_code_sender = sender
    return TestClient(app)


def _age_codes(tenant_dbs: TenantDatabases) -> None:
    """Moves the person's codes a minute into the past, past the 30-second gap."""
    engine = create_engine(tenant_dbs.url(TENANT, admin=True), poolclass=pool.NullPool)
    with engine.begin() as connection:
        connection.execute(
            text("UPDATE user_one_time_code SET created_at = created_at - interval '1 minute'")
        )
    engine.dispose()


async def test_a_texted_code_as_the_second_step(
    code: str,  # noqa: F811
    database_urls: DatabaseUrls,
    tenant_dbs: TenantDatabases,
) -> None:
    sender = FakeSender()
    api = _api(database_urls, sender)
    base = f"/api/v1/tenants/{TENANT}"
    assert api.get(f"{base}/sign-in-options", headers=HEADERS).json()["sms_codes"] is False
    refused = api.post(
        "/api/v1/auth/sign-in-codes/start",
        json={"channel": "sms", "phone": "5551234567"},
        headers=HEADERS,
    )
    assert refused.status_code == 400  # not allowed until the organization says so
    saved = api.put(
        f"{base}/sign-in-options",
        json={"sms_codes": True, "email_codes": False, "digital_pin": False, "pin_lockout": 5},
        headers=HEADERS,
    )
    assert saved.status_code == 200, saved.text
    started = api.post(
        "/api/v1/auth/sign-in-codes/start",
        json={"channel": "sms", "phone": "5551234567"},
        headers=HEADERS,
    )
    assert started.json() == {"sent_to": "***-***-4567"}
    assert sender.sent[-1][:2] == ("sms", "+15551234567")
    on = api.post(
        "/api/v1/auth/sign-in-codes/confirm", json={"code": sender.code()}, headers=HEADERS
    )
    assert on.status_code == 200, on.text
    assert on.json()["channel"] == "sms"
    _age_codes(tenant_dbs)

    await set_databases(None)
    bff, hydra = _bff(database_urls, sender)
    login = {"login_challenge": "challenge-1", "organization": code, "email": EMAIL}
    first = bff.post("/bff/hydra/login", json={**login, "password": PASSWORD}).json()
    assert first["mfa_required"] is True and first["methods"] == ["sms"]
    step = {"login_challenge": "challenge-1", "mfa_ticket": first["mfa_ticket"]}
    sent = bff.post("/bff/hydra/login/mfa/send", json=step)
    assert sent.status_code == 200, sent.text
    assert sent.json() == {"sent_to": "***-***-4567"}
    assert bff.post("/bff/hydra/login/mfa/send", json=step).status_code == 429  # 30 seconds
    assert bff.post("/bff/hydra/login/mfa", json={**step, "code": "000000"}).status_code == 401
    done = bff.post("/bff/hydra/login/mfa", json={**step, "code": sender.code()})
    assert done.status_code == 200, done.text
    assert hydra.accepted[-1]["amr"] == ["pwd", "otp"]
    await set_databases(None)
    dispose_engine()


async def test_the_digital_pin_set_and_cleared(
    code: str,  # noqa: F811
    database_urls: DatabaseUrls,
) -> None:
    del code
    api = _api(database_urls, FakeSender())
    base = f"/api/v1/tenants/{TENANT}"
    assert api.get("/api/v1/auth/pin", headers=HEADERS).json()["required"] is False
    api.put(
        f"{base}/sign-in-options",
        json={"sms_codes": False, "email_codes": False, "digital_pin": True, "pin_lockout": 3},
        headers=HEADERS,
    )
    assert api.put("/api/v1/auth/pin", json={"pin": "1234"}, headers=HEADERS).status_code == 400
    assert api.put("/api/v1/auth/pin", json={"pin": "4826"}, headers=HEADERS).status_code == 200
    wrong = api.put("/api/v1/auth/pin", json={"pin": "5937", "current": "0000"}, headers=HEADERS)
    assert wrong.status_code == 400
    status = api.get("/api/v1/auth/pin", headers=HEADERS).json()
    assert status["required"] and status["is_set"] and not status["locked"]
    pins = api.get(f"{base}/people-pins", headers=HEADERS).json()
    assert pins == [{"user_id": str(PERSON), "locked": False}]
    cleared = api.delete(f"{base}/people/{PERSON}/pin", headers=HEADERS)
    assert cleared.status_code == 204
    assert api.get("/api/v1/auth/pin", headers=HEADERS).json()["is_set"] is False
    dispose_engine()


async def test_saml_single_sign_on_end_to_end(
    code: str,  # noqa: F811
    database_urls: DatabaseUrls,
    tenant_dbs: TenantDatabases,
) -> None:
    api = _api(database_urls, FakeSender())
    base = f"/api/v1/tenants/{TENANT}"
    idp = "https://idp.example.test/entity"
    saved = api.put(
        f"{base}/single-sign-on",
        json={
            "enabled": True,
            "idp_entity_id": idp,
            "idp_sso_url": "https://idp.example.test/sso",
            "idp_certificate": CERT,
            "require_saml": True,
        },
        headers=HEADERS,
    )
    assert saved.status_code == 200, saved.text
    entity, acs, metadata = sp_addresses(BFF_URL, code)
    assert saved.json()["sp_entity_id"] == entity and saved.json()["acs_url"] == acs
    assert "fake-idp" in saved.json()["certificate_subject"]

    await set_databases(None)
    bff, hydra = _bff(database_urls, FakeSender())
    assert bff.get("/bff/organization", params={"code": code}).json()["single_sign_on"] is True
    assert bff.get(urlsplit(metadata).path).text.count(acs) == 1
    started = bff.post(
        "/bff/hydra/login/saml", json={"login_challenge": "challenge-9", "organization": code}
    )
    assert started.status_code == 200, started.text
    query = parse_qs(urlsplit(started.json()["redirect_to"]).query)
    relay = query["RelayState"][0]
    request_xml = zlib.decompress(base64.b64decode(query["SAMLRequest"][0]), -15).decode()
    request_id = request_xml.split(' ID="')[1].split('"')[0]

    def answer(assertion_id: str, name_id: str = EMAIL, relay_state: str = relay) -> Any:
        signed = _sign(
            _assertion_xml(
                assertion_id=assertion_id,
                name_id=name_id,
                issuer=idp,
                audience=entity,
                recipient=acs,
                in_response_to=request_id,
                issued=datetime.now(UTC),
            )
        )
        return bff.post(
            urlsplit(acs).path,
            content=urlencode({"SAMLResponse": _response(signed), "RelayState": relay_state}),
            headers={"content-type": "application/x-www-form-urlencoded"},
            follow_redirects=False,
        )

    done = answer("_ok-1")
    assert done.status_code == 303
    assert done.headers["location"] == "https://hydra.example.test/next"
    assert hydra.accepted[-1] == {
        "challenge": "challenge-9",
        "subject": str(PERSON),
        "amr": ["fed"],
    }
    # The request works once.
    again = answer("_ok-2")
    assert "error=sso_failed" in again.headers["location"]

    # Single sign-on is required, but the owner keeps their password.
    login = {"login_challenge": "c", "organization": code, "email": EMAIL, "password": PASSWORD}
    assert "redirect_to" in bff.post("/bff/hydra/login", json=login).json()
    tenant_dbs.set_role(TENANT, PERSON, "admin")
    blocked = bff.post("/bff/hydra/login", json=login)
    assert blocked.status_code == 403
    assert "single sign-on" in blocked.json()["error"]["message"]

    # An email with no account here is never created.
    fresh = bff.post(
        "/bff/hydra/login/saml", json={"login_challenge": "challenge-10", "organization": code}
    ).json()
    query = parse_qs(urlsplit(fresh["redirect_to"]).query)
    relay = query["RelayState"][0]
    request_xml = zlib.decompress(base64.b64decode(query["SAMLRequest"][0]), -15).decode()
    request_id = request_xml.split(' ID="')[1].split('"')[0]
    nobody = answer("_nobody", name_id="stranger@example.test", relay_state=relay)
    assert "error=sso_no_account" in nobody.headers["location"]
    await set_databases(None)
    dispose_engine()
