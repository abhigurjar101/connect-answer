"""The patient match and the own pages over HTTP: a two-patient fax on the fax list and on the
split review, with the permission each route asks for unchanged. All data is invented."""

import asyncio
from dataclasses import replace

import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from connect.hosts.api.app import create_app
from connect.modules.intake.api import match_routes, routes
from connect.modules.intake.api.dependencies import (
    ClientIntake,
    get_client_intake,
    get_paid_intake,
)
from connect.modules.intake.api.permissions import SEE_ORDERS
from connect.modules.intake.application.desk import Actor, IntakeDesk
from connect.modules.intake.application.pages import PageTools
from connect.modules.intake.application.splits import SplitDesk
from connect.modules.intake.domain.board import EXISTING, NEW
from connect.modules.intake.tests.fakes import CPAP_FAX, TENANT, USER, World
from connect.platform.auth.dependencies import get_principal
from connect.platform.auth.principal import Principal
from connect.platform.config.settings import Settings

# The caller holds every permission: these tests are about the routes, not the catalog.
pytestmark = pytest.mark.usefixtures("every_permission")


BASE = f"/api/v1/tenants/{TENANT}/intake"
FIRST_PAGE = CPAP_FAX.split("\f")[0]
OTHER_PATIENT = (
    FIRST_PAGE.replace("Testa Sampleton", "Riley Fixture")
    .replace("ZZT0001234", "TEST555000")
    .replace("03/04/1957", "07/21/1962")
)


class _Audit:
    async def record(self, entry: object) -> None:
        return None


def _client() -> tuple[TestClient, World, FastAPI]:
    world = World()
    app = create_app(Settings(env="local", anthropic_api_key=""))
    principal = Principal(
        user_id=USER, email="member@example.test", kind="client", tenant_ids=frozenset({TENANT})
    )
    client = ClientIntake(
        tenant_id=TENANT,
        actor=Actor(USER, administrator=True),
        desk=IntakeDesk(world.store, world.engine, files=world.files, now=lambda: world.clock),
        paid=True,
        pages=PageTools(world.store, world.engine, world.outside),
        messages=world.messages,
        splits=SplitDesk(world.store, world.engine, audit=_Audit(), now=lambda: world.clock),
    )
    app.dependency_overrides[get_principal] = lambda: principal
    app.dependency_overrides[get_client_intake] = lambda: client
    app.dependency_overrides[get_paid_intake] = lambda: client
    return TestClient(app), world, app


def test_a_two_patient_fax_gives_each_card_its_pages_and_match() -> None:
    http, world, _ = _client()
    cases = asyncio.run(world.fax(FIRST_PAGE + "\f" + OTHER_PATIENT))
    assert len(cases) == 2
    first, second = sorted(cases, key=lambda case: case.part)
    world.store.cases[first.id] = replace(world.case(first), marks=frozenset({NEW}))
    world.store.cases[second.id] = replace(
        world.case(second), marks=frozenset({EXISTING}), filed_on=None
    )

    faxes = http.get(f"{BASE}/faxes")
    assert faxes.status_code == 200, faxes.text
    cards = {card["id"]: card for fax in faxes.json()["faxes"] for card in fax["cases"]}
    assert cards[str(first.id)]["patient_match"] == "new"
    assert cards[str(second.id)]["patient_match"] == "existing"
    assert cards[str(first.id)]["own_pages"] == [1]
    assert cards[str(second.id)]["own_pages"] == [2]

    split = http.get(f"{BASE}/cases/{first.id}/split")
    assert split.status_code == 200, split.text
    matches = {p["case_id"]: p["patient_match"] for p in split.json()["patients"]}
    assert matches == {str(first.id): "new", str(second.id): "existing"}


def test_the_new_fields_default_to_nothing() -> None:
    http, world, _ = _client()
    case = asyncio.run(world.one(FIRST_PAGE))
    world.store.cases[case.id] = replace(world.case(case), marks=frozenset(), filed_on=None)
    shown = http.get(f"{BASE}/cases/{case.id}")
    assert shown.status_code == 200, shown.text
    card = shown.json()["card"]
    assert card["patient_match"] == ""
    assert card["own_pages"] == [1]


def test_the_routes_ask_for_the_same_permission_as_before() -> None:
    prefix = "/tenants/{tenant_id}/intake"
    wanted = {("GET", f"{prefix}/faxes"), ("GET", f"{prefix}/cases/{{case_id}}/split")}
    found: dict[tuple[str, str], list[object]] = {}
    for router in (routes.router, match_routes.router):
        for route in router.routes:
            if not isinstance(route, APIRoute):
                continue
            for method in route.methods or ():
                if (method, route.path) in wanted:
                    found[(method, route.path)] = list(route.dependencies or [])
    assert set(found) == wanted, found
    for dependencies in found.values():
        assert dependencies == list(SEE_ORDERS["dependencies"])
