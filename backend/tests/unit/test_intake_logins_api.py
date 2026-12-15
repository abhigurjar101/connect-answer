"""Connections → Logins over HTTP, kept in memory: looking, switching, entering and removing
a login, the sign-in test, who may do it, and that no answer ever holds the password or the
authenticator key. The secret store is the in-memory one; no website is reached. All data
is invented."""

from __future__ import annotations

from collections.abc import AsyncIterator
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from connect.hosts.api.app import create_app
from connect.integrations.dme.logins import SecretStorePortalLogins
from connect.modules.intake.api.connection_routes import LoginsDesks, get_logins_desk
from connect.modules.intake.api.dependencies import ClientIntake, get_client_intake
from connect.modules.intake.application.browser_agents import AgentResult, BrowserAgentDesk
from connect.modules.intake.application.desk import Actor, IntakeDesk
from connect.modules.intake.application.logins import LoginsDesk, SiteSwitches
from connect.modules.intake.application.pages import PageTools
from connect.modules.intake.tests.browser_agent_fakes import MemoryAgents, MemoryFiles, StubRunner
from connect.modules.intake.tests.fakes import TENANT, USER, World
from connect.modules.intake.tests.test_logins import MemoryAudit, MemoryConnections, recorded_body
from connect.platform.auth.dependencies import get_principal
from connect.platform.auth.principal import Principal
from connect.platform.config.settings import Settings
from connect.platform.secrets.store import MemorySecretStore

# The caller holds every permission: these tests are about the routes, not the catalog.
pytestmark = pytest.mark.usefixtures("every_permission")

BASE = f"/api/v1/tenants/{TENANT}/intake/connections/logins"
PASSWORD = "Fixture-Pass-9921"
KEY = "JBSWY3DPEHPK3PXPJBSWY3DP"
MEMBER = UUID("55555555-5555-4555-8555-555555555555")


class Kept:
    """What the desks share between requests."""

    def __init__(self) -> None:
        self.secrets = MemorySecretStore()
        self.connections = MemoryConnections()
        self.agents = MemoryAgents()
        self.runner = StubRunner(AgentResult("done"))
        self.audit = MemoryAudit()


def _client(kept: Kept, *, administrator: bool = True, me: UUID = USER) -> TestClient:
    world = World()
    app = create_app(Settings(env="local", anthropic_api_key=""))
    principal = Principal(
        user_id=me, email="member@example.test", kind="client", tenant_ids=frozenset({TENANT})
    )
    client = ClientIntake(
        tenant_id=TENANT,
        actor=Actor(me, administrator=administrator),
        desk=IntakeDesk(world.store, world.engine, files=world.files, now=lambda: world.clock),
        paid=True,
        pages=PageTools(world.store, world.engine, world.outside),
        messages=world.messages,
    )
    logins = SecretStorePortalLogins(kept.secrets)
    switches = SiteSwitches(kept.connections, logins=logins, agents=kept.agents)
    agents = BrowserAgentDesk(
        kept.agents, logins=logins, runner=kept.runner, files=MemoryFiles(), sites=switches
    )

    async def desks() -> AsyncIterator[LoginsDesks]:
        yield LoginsDesks(
            client,
            LoginsDesk(
                kept.connections,
                logins=logins,
                switches=switches,
                agents=agents,
                audit=kept.audit,
            ),
        )

    app.dependency_overrides[get_principal] = lambda: principal
    app.dependency_overrides[get_client_intake] = lambda: client
    app.dependency_overrides[get_logins_desk] = desks
    return TestClient(app)


def _site(body: dict[str, object], key: str) -> dict[str, object]:
    sites = body["sites"]
    assert isinstance(sites, list)
    return next(s for s in sites if isinstance(s, dict) and s["key"] == key)  # type: ignore[return-value]


def test_an_owner_switches_enters_tests_and_removes_a_login_never_seeing_it_again() -> None:
    kept = Kept()
    http = _client(kept)
    first = http.get(BASE)
    assert first.status_code == 200, first.text
    assert first.json()["can_change"] is True
    assert [s["on"] for s in first.json()["sites"]] == [False, False, False, False]

    unconfirmed = http.put(f"{BASE}/mycgs/switch", json={"on": True})
    assert unconfirmed.status_code == 409, unconfirmed.text
    on = http.put(f"{BASE}/mycgs/switch", json={"on": True, "permission_confirmed": True})
    assert on.status_code == 200, on.text
    saved = http.put(
        f"{BASE}/mycgs",
        json={"username": "maria.lopez", "password": PASSWORD, "totp_secret": KEY},
    )
    assert saved.status_code == 200, saved.text
    row = _site(saved.json(), "mycgs")
    assert row["login_kept"] is True and row["sign_in_code"] is True
    assert row["username_masked"] == "ma\N{BULLET}\N{BULLET}\N{BULLET}"
    for answer in (saved.text, http.get(BASE).text):
        assert PASSWORD not in answer and KEY not in answer and "maria.lopez" not in answer

    # The sign-in test needs the website's approved robot.
    blocked = http.post(f"{BASE}/mycgs/test")
    assert blocked.status_code == 409 and "approved first" in blocked.text

    removed = http.delete(f"{BASE}/mycgs")
    assert removed.status_code == 200, removed.text
    assert _site(removed.json(), "mycgs")["login_kept"] is False
    assert kept.secrets.values == {}
    assert PASSWORD not in repr(kept.audit.records)


async def _approve(kept: Kept) -> None:
    desk = BrowserAgentDesk(kept.agents, logins=None, runner=None, files=None)
    made = await desk.create(TENANT, by=USER, body=recorded_body())
    done = await desk.approve(TENANT, made.id, by=USER, administrator=True)
    await desk.switch(TENANT, done.agent_id, True, administrator=True)


async def test_the_sign_in_test_signs_in_and_says_so() -> None:
    kept = Kept()
    await _approve(kept)
    http = _client(kept)
    http.put(f"{BASE}/mycgs/switch", json={"on": True, "permission_confirmed": True})
    http.put(f"{BASE}/mycgs", json={"username": "worker", "password": PASSWORD})
    tested = http.post(f"{BASE}/mycgs/test")
    assert tested.status_code == 200, tested.text
    last = _site(tested.json(), "mycgs")["last_test"]
    assert isinstance(last, dict) and last["words"] == "Signed in"
    assert kept.runner.asked[0][2] == []  # no task after the sign-in
    again = http.post(f"{BASE}/mycgs/test")
    assert again.status_code == 409 and "less than a minute" in again.text


def test_a_member_who_is_not_an_owner_or_admin_looks_only() -> None:
    kept = Kept()
    http = _client(kept, administrator=False, me=MEMBER)
    seen = http.get(BASE)
    assert seen.status_code == 200 and seen.json()["can_change"] is False
    for method, path, body in (
        ("put", "/mycgs/switch", {"on": True}),
        ("put", "/mycgs", {"username": "worker", "password": PASSWORD}),
        ("delete", "/mycgs", None),
        ("post", "/mycgs/test", None),
    ):
        refused = http.request(method, f"{BASE}{path}", json=body)
        assert refused.status_code == 403, (method, path)
        assert "Only an owner or admin" in refused.text and PASSWORD not in refused.text
    assert kept.secrets.values == {} and kept.audit.records == []


def test_a_refused_login_is_never_echoed_back() -> None:
    kept = Kept()
    http = _client(kept)
    http.put(f"{BASE}/bonafide/switch", json={"on": True, "permission_confirmed": True})
    long = "Fixture-" + "x" * 300
    refused = http.put(f"{BASE}/bonafide", json={"username": "worker", "password": long})
    assert refused.status_code == 400 and long not in refused.text
    bad_key = http.put(
        f"{BASE}/bonafide",
        json={"username": "worker", "password": PASSWORD, "totp_secret": "secret!!secret!!"},
    )
    assert bad_key.status_code == 400 and "secret!!" not in bad_key.text
    assert PASSWORD not in bad_key.text
    assert http.put(f"{BASE}/nowhere/switch", json={"on": True}).status_code == 400
    assert kept.secrets.values == {}


def test_each_logins_route_asks_for_intake_settings() -> None:
    app = create_app(Settings(env="local", anthropic_api_key=""))
    paths = app.openapi()["paths"]
    prefix = "/api/v1/tenants/{tenant_id}/intake/connections/logins"
    wanted = {
        ("get", "", "read"),
        ("put", "/{site}/switch", "write"),
        ("put", "/{site}", "write"),
        ("delete", "/{site}", "write"),
        ("post", "/{site}/test", "write"),
    }
    for method, path, level in wanted:
        declared = paths[prefix + path][method]["x-required-permission"]
        assert declared == {"code": "intake.settings", "level": level}, (method, path)
