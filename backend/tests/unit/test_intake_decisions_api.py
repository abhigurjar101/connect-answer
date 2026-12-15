"""The owner's decisions of 1 December 2026 over HTTP, with the intake desk in memory: the
queue filter on the work list and the board (W3), reopening a closed order (W2), and the
length of need as a warning (W1). All data is invented."""

import asyncio
from dataclasses import replace
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from connect.hosts.api.app import create_app
from connect.modules.intake.api.dependencies import (
    ClientIntake,
    get_client_intake,
    get_paid_intake,
)
from connect.modules.intake.application.board import OrderBoard
from connect.modules.intake.application.desk import Actor, IntakeDesk
from connect.modules.intake.application.pages import PageTools
from connect.modules.intake.application.queues import QueueDesk
from connect.modules.intake.tests.fakes import CPAP_FAX, NOW, TENANT, USER, World
from connect.platform.auth.dependencies import get_principal
from connect.platform.auth.principal import Principal
from connect.platform.config.settings import Settings

# The caller holds every permission: these tests are about the routes, not the catalog.
pytestmark = pytest.mark.usefixtures("every_permission")

BASE = f"/api/v1/tenants/{TENANT}/intake"
FIRST_PAGE = CPAP_FAX.split("\f")[0]


def _client(*, administrator: bool = True) -> tuple[TestClient, World]:
    world = World()
    app = create_app(Settings(env="local", anthropic_api_key=""))
    principal = Principal(
        user_id=USER, email="member@example.test", kind="client", tenant_ids=frozenset({TENANT})
    )
    desk = IntakeDesk(world.store, world.engine, files=world.files, now=lambda: world.clock)
    client = ClientIntake(
        tenant_id=TENANT,
        actor=Actor(USER, administrator=administrator),
        desk=desk,
        paid=True,
        pages=PageTools(world.store, world.engine, world.outside),
        messages=world.messages,
        board=OrderBoard(world.store, world.engine, now=lambda: world.clock),
        queues=QueueDesk(world.store, world.engine, desk, now=lambda: world.clock),
    )
    app.dependency_overrides[get_principal] = lambda: principal
    app.dependency_overrides[get_client_intake] = lambda: client
    app.dependency_overrides[get_paid_intake] = lambda: client
    return TestClient(app), world


def test_the_queue_filter_narrows_the_work_list_and_the_board_on_the_server() -> None:
    http, world = _client()
    asyncio.run(world.one(FIRST_PAGE))
    asyncio.run(world.one(CPAP_FAX.replace("Testa Sampleton", "Rowan Exampleton")))

    every = http.get(f"{BASE}/work").json()
    assert len(every["rows"]) == 2
    narrowed = http.get(f"{BASE}/work", params={"queue": "doc_follow_up"})
    assert narrowed.status_code == 200, narrowed.text
    body = narrowed.json()
    assert [row["status"] for row in body["rows"]] == ["docs_missing"]
    assert body["rows"][0]["queue_name"] == "Doc follow-up"
    assert body["filter"]["queue"] == "doc_follow_up" and body["filtered"] is True
    assert sum(status["count"] for status in body["statuses"]) == 1
    assert http.get(f"{BASE}/work", params={"queue": "nowhere"}).status_code == 400

    board = http.get(f"{BASE}/board", params={"queue": "doc_follow_up"}).json()
    cards = [card for column in board["columns"] for card in column["cases"]]
    assert board["filter"]["queue"] == "doc_follow_up" and board["shown"] == 1
    assert [card["queue_name"] for card in cards] == ["Doc follow-up"]


def _finish(world: World, days_ago: int) -> tuple[str, str]:
    case = asyncio.run(world.one(CPAP_FAX))
    assert case.order_id is not None
    closed = NOW - timedelta(days=days_ago)
    order = world.store.orders[case.order_id]
    world.store.orders[order.id] = replace(order, state="done", closed_at=closed)
    world.store.cases[case.id] = replace(
        world.case(case), stage="done", state="done", step_since=closed, updated_at=closed
    )
    return str(case.id), str(case.order_id)


def test_a_manager_reopens_a_closed_order_over_http() -> None:
    http, world = _client()
    case_id, order_id = _finish(world, 5)
    rule = http.get(f"{BASE}/cases/{case_id}/reopen").json()
    assert rule["closed"] and rule["allowed"] and rule["days"] == 90
    missing = http.post(f"{BASE}/orders/{order_id}/reopen", json={"reason": ""})
    assert missing.status_code == 400
    done = http.post(f"{BASE}/orders/{order_id}/reopen", json={"reason": "Late chart notes"})
    assert done.status_code == 200, done.text
    assert done.json()["state"] == "open" and done.json()["status"] == "reopened"


def test_reopening_is_refused_for_a_member_and_after_90_days() -> None:
    http, world = _client(administrator=False)
    case_id, order_id = _finish(world, 5)
    assert not http.get(f"{BASE}/cases/{case_id}/reopen").json()["allowed"]
    refused = http.post(f"{BASE}/orders/{order_id}/reopen", json={"reason": "Late notes"})
    assert refused.status_code == 403
    http, world = _client()
    _case_id, order_id = _finish(world, 91)
    late = http.post(f"{BASE}/orders/{order_id}/reopen", json={"reason": "Late notes"})
    assert late.status_code == 409 and "90 days" in late.text


def test_the_length_of_need_is_a_warning_in_the_case_checks() -> None:
    http, world = _client()
    case = asyncio.run(world.one(CPAP_FAX.replace("   Length of need: 99", "")))
    checks = http.get(f"{BASE}/cases/{case.id}").json()["checks"]
    assert checks["complete"] is True and checks["problems"] == []
    assert checks["warnings"] == ["Warning: length of need not given"]
    need = next(item for item in checks["run"]["rx"] if item["key"] == "length_of_need")
    assert need["warning"] is True


def test_the_new_routes_ask_for_their_permission() -> None:
    app = create_app(Settings(env="local", anthropic_api_key=""))
    paths = app.openapi()["paths"]
    prefix = "/api/v1/tenants/{tenant_id}/intake"
    reopen = paths[prefix + "/orders/{order_id}/reopen"]["post"]["x-required-permission"]
    assert reopen == {"code": "intake.orders", "level": "write"}
    rule = paths[prefix + "/cases/{case_id}/reopen"]["get"]["x-required-permission"]
    assert rule == {"code": "intake.orders", "level": "read"}
