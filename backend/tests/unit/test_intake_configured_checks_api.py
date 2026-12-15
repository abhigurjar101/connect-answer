"""GF11: the Configured checks stage over HTTP, with the intake desk in memory: the switch
(off by default, on only after the preview), the preview that writes nothing, the run on the
case page and the seventh clean-order line. All data is invented."""

import asyncio

import pytest
from fastapi.testclient import TestClient

from connect.hosts.api.app import create_app
from connect.modules.intake.api.dependencies import (
    ClientIntake,
    get_client_intake,
    get_paid_intake,
)
from connect.modules.intake.application.configured_checks import ConfiguredChecksDesk
from connect.modules.intake.application.desk import Actor, IntakeDesk
from connect.modules.intake.application.pages import PageTools
from connect.modules.intake.application.ready import ReadyDesk
from connect.modules.intake.tests.fakes import TENANT, USER, World
from connect.modules.intake.tests.test_configured_checks import ADVISORY, GR10, QUIET, FakeChecks
from connect.platform.auth.dependencies import get_principal
from connect.platform.auth.principal import Principal
from connect.platform.config.settings import Settings

# The caller holds every permission: these tests are about the routes, not the catalog.
pytestmark = pytest.mark.usefixtures("every_permission")

BASE = f"/api/v1/tenants/{TENANT}/intake"


def _client(*, administrator: bool = True) -> tuple[TestClient, World]:
    world = World()
    world.set_settings(off=QUIET)
    world.engine.configured_checks = FakeChecks(GR10, ADVISORY)
    app = create_app(Settings(env="local", anthropic_api_key=""))
    principal = Principal(
        user_id=USER, email="member@example.test", kind="client", tenant_ids=frozenset({TENANT})
    )
    client = ClientIntake(
        tenant_id=TENANT,
        actor=Actor(USER, administrator=administrator),
        desk=IntakeDesk(world.store, world.engine, files=world.files, now=lambda: world.clock),
        paid=True,
        pages=PageTools(world.store, world.engine, world.outside),
        messages=world.messages,
        ready=ReadyDesk(world.store, world.engine, now=lambda: world.clock),
        configured=ConfiguredChecksDesk(world.store, world.engine, now=lambda: world.clock),
    )
    app.dependency_overrides[get_principal] = lambda: principal
    app.dependency_overrides[get_client_intake] = lambda: client
    app.dependency_overrides[get_paid_intake] = lambda: client
    return TestClient(app), world


def test_off_by_default_preview_first_then_on_and_the_case_shows_the_run() -> None:
    http, world = _client()
    seen = http.get(f"{BASE}/configured-checks")
    assert seen.status_code == 200, seen.text
    assert seen.json()["on"] is False and seen.json()["stage_label"] == "Configured checks"

    case = asyncio.run(world.one())
    assert case.configured_checks is None  # off: the stage never ran

    preview = http.get(f"{BASE}/configured-checks/preview", params={"last": 5})
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["would_stop"] == 1 and body["orders"][0]["case_number"] == case.number
    assert "Golden Rule 10" in body["orders"][0]["blocking"][0]["reference"]
    assert [f["key"] for f in body["fired"]] == [GR10.key, ADVISORY.key]
    assert world.case(case).configured_checks is None  # the preview wrote nothing
    assert http.get(f"{BASE}/configured-checks/preview", params={"last": 51}).status_code == 400

    refused = http.put(f"{BASE}/configured-checks", json={"on": True})
    assert refused.status_code == 400, refused.text
    on = http.put(f"{BASE}/configured-checks", json={"on": True, "previewed": True})
    assert on.status_code == 200 and on.json()["on"] is True

    stopped = asyncio.run(world.one(_another()))
    detail = http.get(f"{BASE}/cases/{stopped.id}")
    assert detail.status_code == 200, detail.text
    run = detail.json()["checks"]["configured"]
    assert run["act"] == "stop" and run["blocking"] == 1 and run["warnings"] == 1
    assert run["findings"][0]["key"] == GR10.key
    lines = http.get(f"{BASE}/cases/{stopped.id}/clean-order").json()["lines"]
    assert lines[-1]["key"] == "configured" and lines[-1]["state"] == "problem"
    plain = http.get(f"{BASE}/cases/{case.id}/clean-order").json()["lines"]
    assert "configured" not in [line["key"] for line in plain]


def test_a_member_who_is_not_an_administrator_cannot_switch_it() -> None:
    http, _world = _client(administrator=False)
    answer = http.put(f"{BASE}/configured-checks", json={"on": True, "previewed": True})
    assert answer.status_code == 403, answer.text


def test_without_the_port_the_preview_says_it_is_not_set_up() -> None:
    http, world = _client()
    world.engine.configured_checks = None
    answer = http.get(f"{BASE}/configured-checks/preview")
    assert answer.status_code == 503, answer.text


def _another() -> str:
    from connect.modules.intake.tests.fakes import CPAP_FAX

    return (
        CPAP_FAX.replace("Testa Sampleton", "Avery Fixture")
        .replace("03/04/1957", "05/06/1961")
        .replace("010-0142", "010-0177")
        .replace("12 Example Street", "40 Sample Road")
        .replace("ZZT0001234", "ZZT0005678")
    )
