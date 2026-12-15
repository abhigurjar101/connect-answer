"""GF15: where the AI stops, over HTTP, with the intake desk in memory: off by default, set
then switched on only after the preview, by an owner or administrator; the preview writes
nothing; the case page and the work list show "Stopped at: ...; waiting on: ...". GF14's
categories on the Needs you list. All data is invented."""

import asyncio

import pytest
from fastapi.testclient import TestClient

from connect.hosts.api.app import create_app
from connect.modules.intake.api.dependencies import (
    ClientIntake,
    get_client_intake,
    get_paid_intake,
)
from connect.modules.intake.application.desk import Actor, IntakeDesk
from connect.modules.intake.application.endpoint import EndpointDesk
from connect.modules.intake.application.pages import PageTools
from connect.modules.intake.application.ready import ReadyDesk
from connect.modules.intake.tests.fakes import TENANT, USER, World
from connect.modules.intake.tests.test_endpoint import RMS_OFF
from connect.platform.auth.dependencies import get_principal
from connect.platform.auth.principal import Principal
from connect.platform.config.settings import Settings

# The caller holds every permission: these tests are about the routes, not the catalog.
pytestmark = pytest.mark.usefixtures("every_permission")

BASE = f"/api/v1/tenants/{TENANT}/intake"
AFTER_REVIEW = {
    "stop_after": "review",
    "scope": "order",
    "task": {"label": "Create the sales order", "role": "intake", "due_hours": 24},
}


def _client(*, administrator: bool = True, endpoint: bool = True) -> tuple[TestClient, World]:
    world = World()
    world.set_settings(off=RMS_OFF)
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
        endpoint=EndpointDesk(world.store, now=lambda: world.clock) if endpoint else None,
    )
    app.dependency_overrides[get_principal] = lambda: principal
    app.dependency_overrides[get_client_intake] = lambda: client
    app.dependency_overrides[get_paid_intake] = lambda: client
    return TestClient(app), world


def test_off_by_default_set_preview_switch_on_and_the_case_shows_the_stop() -> None:
    http, world = _client()
    seen = http.get(f"{BASE}/endpoint")
    assert seen.status_code == 200, seen.text
    body = seen.json()
    assert body["on"] is False and body["endpoint"] is None
    assert body["steps"][-1] == {"key": "handover", "label": "Hand over"}
    assert {s["key"] for s in body["scopes"]} == {"order", "patient", "patient_and_documents"}

    before = asyncio.run(world.one())
    assert before.endpoint is None and len(world.dme.orders) == 1

    saved = http.put(f"{BASE}/endpoint", json={"endpoint": AFTER_REVIEW})
    assert saved.status_code == 200, saved.text
    assert saved.json()["on"] is False
    assert saved.json()["endpoint"]["stop_after_label"] == "Review"

    preview = http.post(f"{BASE}/endpoint/preview", params={"last": 5}, json={})
    assert preview.status_code == 200, preview.text
    assert preview.json()["finished"] == 1 and preview.json()["cases"][0]["act"] == "finished"
    assert world.case(before).endpoint is None  # the preview wrote nothing
    assert http.post(f"{BASE}/endpoint/preview", params={"last": 51}, json={}).status_code == 400

    refused = http.put(f"{BASE}/endpoint/switch", json={"on": True})
    assert refused.status_code == 400, refused.text
    on = http.put(f"{BASE}/endpoint/switch", json={"on": True, "previewed": True})
    assert on.status_code == 200 and on.json()["on"] is True

    stopped = asyncio.run(world.one(world_fax()))
    detail = http.get(f"{BASE}/cases/{stopped.id}")
    assert detail.status_code == 200, detail.text
    run = detail.json()["endpoint"]
    assert run["stopped_at"] == "review" and run["task_state"] == "open"
    assert run["words"] == "Stopped at: Review; waiting on: Create the sales order (intake role)"
    assert detail.json()["card"]["endpoint_words"] == run["words"]

    needs = http.get(f"{BASE}/needs", params={"category": "human_approval"})
    assert needs.status_code == 200, needs.text
    tasks = [i for i in needs.json()["items"] if i["reason"] == "endpoint_task"]
    assert len(tasks) == 1 and tasks[0]["category"] == "human_approval"
    assert tasks[0]["cause"] == "real_exception"


def world_fax() -> str:
    from connect.modules.intake.tests.fakes import CPAP_FAX

    return CPAP_FAX.replace("Doe", "Roe")


def test_a_member_who_is_not_an_administrator_cannot_set_or_switch_it() -> None:
    http, _ = _client(administrator=False)
    assert http.put(f"{BASE}/endpoint", json={"endpoint": AFTER_REVIEW}).status_code == 403
    switch = http.put(f"{BASE}/endpoint/switch", json={"on": True, "previewed": True})
    assert switch.status_code == 403


def test_an_endpoint_that_cannot_be_kept_is_refused() -> None:
    http, _ = _client()
    partial_early = {"stop_after": "review", "scope": "patient"}
    assert http.put(f"{BASE}/endpoint", json={"endpoint": partial_early}).status_code == 400
    unknown = {"stop_after": "sort", "scope": "order"}
    assert http.put(f"{BASE}/endpoint", json={"endpoint": unknown}).status_code == 400


def test_without_the_desk_it_says_it_is_not_set_up() -> None:
    http, _ = _client(endpoint=False)
    assert http.get(f"{BASE}/endpoint").status_code == 503
