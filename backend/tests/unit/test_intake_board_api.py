"""The order board over HTTP, with the intake desk in memory: filters and search in the
query, who an order can be assigned to, bulk assignment, and the permission each route
asks for. All data is invented."""

import asyncio
from dataclasses import replace
from uuid import UUID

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
from connect.modules.intake.application.ports import Worker
from connect.modules.intake.tests.fakes import CPAP_FAX, TENANT, USER, World
from connect.platform.auth.dependencies import get_principal
from connect.platform.auth.principal import Principal
from connect.platform.config.settings import Settings

# The caller holds every permission: these tests are about the routes, not the catalog.
pytestmark = pytest.mark.usefixtures("every_permission")

BASE = f"/api/v1/tenants/{TENANT}/intake"
FIRST_PAGE = CPAP_FAX.split("\f")[0]
OTHER = UUID("55555555-5555-4555-8555-555555555555")
OUTSIDER = UUID("66666666-6666-4666-8666-666666666666")


class ListedWorkers:
    async def who(self, tenant_id: UUID) -> list[Worker]:
        return [Worker(USER, "Sample manager"), Worker(OTHER, "Sample member")]


def _client(*, administrator: bool = True) -> tuple[TestClient, World]:
    world = World()
    app = create_app(Settings(env="local", anthropic_api_key=""))
    principal = Principal(
        user_id=USER, email="member@example.test", kind="client", tenant_ids=frozenset({TENANT})
    )
    workers = ListedWorkers()
    client = ClientIntake(
        tenant_id=TENANT,
        actor=Actor(USER, administrator=administrator),
        desk=IntakeDesk(
            world.store, world.engine, files=world.files, now=lambda: world.clock, workers=workers
        ),
        paid=True,
        pages=PageTools(world.store, world.engine, world.outside),
        messages=world.messages,
        board=OrderBoard(world.store, world.engine, workers=workers, now=lambda: world.clock),
    )
    app.dependency_overrides[get_principal] = lambda: principal
    app.dependency_overrides[get_client_intake] = lambda: client
    app.dependency_overrides[get_paid_intake] = lambda: client
    return TestClient(app), world


def _numbers(body: dict[str, object]) -> set[str]:
    columns = body["columns"]
    assert isinstance(columns, list)
    return {
        card["number"]
        for column in columns  # pyright: ignore[reportUnknownVariableType]
        for card in column["cases"]  # pyright: ignore[reportUnknownVariableType]
    }


def test_the_board_filters_and_searches_on_the_server() -> None:
    http, world = _client()
    testa = asyncio.run(world.one(FIRST_PAGE))
    rowan = asyncio.run(
        world.one(
            FIRST_PAGE.replace("Testa Sampleton", "Rowan Exampleton").replace(
                "03/04/1957", "05/06/1960"
            )
        )
    )
    asyncio.run(world.store.save_case(replace(world.case(rowan), assigned_to=OTHER)))

    everything = http.get(f"{BASE}/board")
    assert everything.status_code == 200, everything.text
    body = everything.json()
    assert _numbers(body) == {testa.number, rowan.number}
    assert body["shown"] == 2 and body["confidence_counts"]["all"] == 2
    assert body["can_assign_others"] is True and body["me"] == str(USER)
    assert "closed" not in body["filter"]["statuses"]
    assert {s["key"] for s in body["statuses"]} >= {"closed", "finished", "qualification"}
    card = next(c for col in body["columns"] for c in col["cases"])
    assert card["patient"] in ("T.S.", "R.E.")  # initials only, as before
    assert card["progress_total"] > card["progress_done"] > 0
    assert card["received_at"] and card["age"] == "0 min"

    searched = http.get(f"{BASE}/board", params={"q": "Exampleton"})
    assert _numbers(searched.json()) == {rowan.number}
    by_dob = http.get(f"{BASE}/board", params={"q": "03/04/1957"})
    assert _numbers(by_dob.json()) == {testa.number}
    assigned = http.get(f"{BASE}/board", params={"assignee": str(OTHER)})
    assert _numbers(assigned.json()) == {rowan.number}
    unassigned = http.get(f"{BASE}/board", params={"assignee": "unassigned"})
    assert _numbers(unassigned.json()) == {testa.number}
    statuses = http.get(f"{BASE}/board", params=[("status", "closed"), ("status", "finished")])
    assert statuses.status_code == 200 and _numbers(statuses.json()) == set()
    assert statuses.json()["filter"]["statuses"] == ["finished", "closed"]

    refused = http.get(f"{BASE}/board", params={"status": "nope"})
    assert refused.status_code == 400, refused.text
    assert http.get(f"{BASE}/board", params={"received_from": "11/29/2026"}).status_code == 400


def test_the_workers_and_a_bulk_assignment() -> None:
    http, world = _client()
    one = asyncio.run(world.one(FIRST_PAGE))
    two = asyncio.run(world.one(FIRST_PAGE.replace("Testa Sampleton", "Rowan Exampleton")))

    workers = http.get(f"{BASE}/workers")
    assert workers.status_code == 200, workers.text
    listed = workers.json()
    assert listed["can_assign_others"] is True
    assert [(w["name"], w["you"]) for w in listed["workers"]] == [
        ("Sample manager", True),
        ("Sample member", False),
    ]

    done = http.post(
        f"{BASE}/board/assign", json={"case_ids": [str(one.id), str(two.id)], "user_id": str(OTHER)}
    )
    assert done.status_code == 200, done.text
    assert {c["assigned_to"] for c in done.json()["cases"]} == {str(OTHER)}
    outsider = http.post(
        f"{BASE}/board/assign", json={"case_ids": [str(one.id)], "user_id": str(OUTSIDER)}
    )
    assert outsider.status_code == 400, outsider.text
    assert http.post(f"{BASE}/board/assign", json={"case_ids": []}).status_code == 400


def test_a_member_takes_orders_but_gives_none_to_someone_else() -> None:
    http, world = _client(administrator=False)
    case = asyncio.run(world.one(FIRST_PAGE))
    assert http.get(f"{BASE}/board").json()["can_assign_others"] is False
    given = http.post(
        f"{BASE}/board/assign", json={"case_ids": [str(case.id)], "user_id": str(OTHER)}
    )
    assert given.status_code == 403, given.text
    one = http.post(f"{BASE}/cases/{case.id}/assign", json={"user_id": str(OTHER)})
    assert one.status_code == 403, one.text
    taken = http.post(
        f"{BASE}/board/assign", json={"case_ids": [str(case.id)], "user_id": str(USER)}
    )
    assert taken.status_code == 200, taken.text
    assert world.case(case).assigned_to == USER


def test_each_board_route_asks_for_the_intake_orders_permission() -> None:
    app = create_app(Settings(env="local", anthropic_api_key=""))
    paths = app.openapi()["paths"]
    prefix = "/api/v1/tenants/{tenant_id}/intake"
    # The board also declares intake.patient_identity (W6): test_intake_identity_api.
    wanted = {
        ("get", "/workers"): "read",
        ("post", "/board/assign"): "write",
        ("post", "/cases/{case_id}/assign"): "write",
    }
    for (method, path), level in wanted.items():
        declared = paths[prefix + path][method]["x-required-permission"]
        assert declared == {"code": "intake.orders", "level": level}, path
