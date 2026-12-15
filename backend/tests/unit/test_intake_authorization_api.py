"""Prior authorizations over HTTP, with the intake desk in memory: the order's
authorizations and log, a call, a submission by hand, checking now, the packet, the payer
details and the settings."""

import asyncio
import base64
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from connect.hosts.api.app import create_app
from connect.modules.intake.api.dependencies import (
    ClientIntake,
    get_client_intake,
    get_paid_intake,
)
from connect.modules.intake.application.authorizations import AuthorizationDesk
from connect.modules.intake.application.desk import Actor
from connect.modules.intake.application.pages import PageTools
from connect.modules.intake.tests.fakes import CPAP_FAX, TENANT, USER, World
from connect.platform.auth.dependencies import get_principal
from connect.platform.auth.principal import Principal
from connect.platform.config.settings import Settings

# The caller holds every permission: these tests are about the routes, not the catalog.
pytestmark = pytest.mark.usefixtures("every_permission")

BASE = f"/api/v1/tenants/{TENANT}/intake"


def _client() -> tuple[TestClient, World]:
    world = World()
    app = create_app(Settings(env="local", anthropic_api_key=""))
    principal = Principal(
        user_id=USER, email="member@example.test", kind="client", tenant_ids=frozenset({TENANT})
    )
    client = ClientIntake(
        tenant_id=TENANT,
        actor=Actor(USER, administrator=True),
        desk=world.desk,
        paid=True,
        pages=PageTools(world.store, world.engine, world.outside),
        messages=world.messages,
        auths=AuthorizationDesk(world.store, world.engine, now=lambda: world.clock),
    )
    app.dependency_overrides[get_principal] = lambda: principal
    app.dependency_overrides[get_client_intake] = lambda: client
    app.dependency_overrides[get_paid_intake] = lambda: client
    return TestClient(app), world


def test_the_authorizations_a_call_and_the_packet() -> None:
    http, world = _client()
    case = asyncio.run(world.one(CPAP_FAX.replace("ZZT0001234", "PEND000001")))
    listed = http.get(f"{BASE}/cases/{case.id}/authorizations")
    assert listed.status_code == 200, listed.text
    body = listed.json()
    assert (body["method"], body["payer_name"], body["can_check"]) == (
        "portal",
        "Sample Health Plan",
        True,
    )
    [auth] = body["authorizations"]
    assert (auth["status"], auth["status_label"], auth["kind_label"]) == (
        "pending",
        "Pending",
        "First request",
    )
    assert body["checks_left"] == 10 and body["next_check"]
    assert [line["action"] for line in body["log"]] == ["submitted"]

    checked = http.post(f"{BASE}/cases/{case.id}/authorizations/check")
    assert checked.status_code == 200, checked.text
    assert checked.json()["authorizations"][0]["checks"] == 1

    refused = http.post(
        f"{BASE}/cases/{case.id}/authorizations/calls",
        json={"called_at": world.clock.isoformat(), "contact": "Rep", "outcome": "denied"},
    )
    assert refused.status_code == 400, refused.text
    called = http.post(
        f"{BASE}/cases/{case.id}/authorizations/calls",
        json={
            "called_at": world.clock.isoformat(),
            "contact": "Rep Example",
            "reference": "CALL-1",
            "outcome": "denied",
            "reason": "Not enough notes.",
            "note": "Call back in a week.",
        },
    )
    assert called.status_code == 200, called.text
    body = called.json()
    [auth] = body["authorizations"]
    assert (auth["status"], auth["denial_reason"]) == ("denied", "Not enough notes.")
    assert auth["appeal_days_left"] == 60 and auth["appeal_words"] == "60 days left to appeal"
    call = body["log"][0]
    assert (call["action"], call["contact"], call["by_you"], call["note"]) == (
        "call",
        "Rep Example",
        True,
        "Call back in a week.",
    )
    assert body["item"]["reason"] == "denial"
    assert [c["key"] for c in body["item"]["choices"]] == ["resubmit", "appeal", "close"]

    packet = http.get(f"{BASE}/cases/{case.id}/authorizations/packet")
    assert packet.status_code == 200, packet.text
    assert base64.b64decode(packet.json()["data"]).startswith(b"%PDF")


def test_a_submission_by_hand_and_the_payer_and_settings_fields() -> None:
    http, world = _client()
    world.engine._outside = replace(world.outside, authorization=None)  # pyright: ignore[reportPrivateUsage]
    case = asyncio.run(world.one())
    saved = http.post(
        f"{BASE}/cases/{case.id}/authorizations/submissions",
        json={"channel": "portal", "submitted_at": world.clock.isoformat(), "reference": "AV-1"},
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["authorizations"][0]["status"] == "submitted"
    bad = http.post(
        f"{BASE}/cases/{case.id}/authorizations/submissions",
        json={"channel": "post", "submitted_at": world.clock.isoformat()},
    )
    assert bad.status_code == 400, bad.text

    # The payer's authorization fax and appeal days are saved through coverage's routes
    # (`test_coverage_api.py`).
    settings = http.get(BASE).json()["settings"]
    assert (settings["auth_check_hours"], settings["auth_check_limit"]) == (24, 10)
    assert settings["self_pay_allowed"] is False
    changed = http.put(
        f"{BASE}/settings",
        json={**settings, "auth_check_hours": 3},
    )
    assert changed.status_code == 400, changed.text
    changed = http.put(
        f"{BASE}/settings",
        json={**settings, "auth_check_hours": 48, "auth_check_limit": 5, "self_pay_allowed": True},
    )
    assert changed.status_code == 200, changed.text
    assert world.store.agents[TENANT].settings.auth_check_limit == 5
