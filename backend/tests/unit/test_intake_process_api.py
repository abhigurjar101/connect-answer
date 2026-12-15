"""A client's own intake process over HTTP, with the records in memory: what a process may
name, the templates, the list and one version with plain words and warnings, checking a
body without saving, and trying a version on past orders (which writes nothing). Nothing
outside Connect Answer is called. All data is invented."""

from __future__ import annotations

import asyncio
import copy
from typing import Any, cast
from uuid import UUID

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from connect.hosts.api.app import create_app
from connect.modules.intake.api.dependencies import (
    ClientIntake,
    get_client_intake,
    get_paid_intake,
)
from connect.modules.intake.api.permissions import CHANGE_SETTINGS
from connect.modules.intake.application.desk import Actor
from connect.modules.intake.application.pages import PageTools
from connect.modules.intake.application.process_desk import ProcessDesk
from connect.modules.intake.domain.case import Case
from connect.modules.intake.domain.process import TEMPLATE_BY_KEY
from connect.modules.intake.tests.fakes import TENANT, USER, World
from connect.platform.auth.dependencies import get_principal
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import PermissionDeniedError
from connect.platform.config.settings import Settings

# The caller holds every permission: these tests are about the routes, not the catalog.
pytestmark = pytest.mark.usefixtures("every_permission")

BASE = f"/api/v1/tenants/{TENANT}/intake/process"
SKIP_SS: dict[str, Any] = {
    "key": "no_ss",
    "name": "No Same or Similar",
    "at": "entering",
    "step": "same_similar",
    "then": [{"kind": "skip_step"}],
}


def _standard() -> dict[str, Any]:
    return copy.deepcopy(dict(TEMPLATE_BY_KEY["standard"].body))


def _client(*, administrator: bool = True) -> tuple[TestClient, World]:
    world = World()
    app = create_app(Settings(env="local", anthropic_api_key=""))
    principal = Principal(
        user_id=USER, email="member@example.test", kind="client", tenant_ids=frozenset({TENANT})
    )
    client = ClientIntake(
        tenant_id=TENANT,
        actor=Actor(USER, administrator=administrator),
        desk=world.desk,
        paid=True,
        pages=PageTools(world.store, world.engine, world.outside),
        messages=world.messages,
        processes=ProcessDesk(world.store, world.engine),
    )
    app.dependency_overrides[get_principal] = lambda: principal
    app.dependency_overrides[get_client_intake] = lambda: client
    app.dependency_overrides[get_paid_intake] = lambda: client
    return TestClient(app), world


def _one(world: World) -> Case:
    return asyncio.run(world.one())


def test_the_vocabulary_names_every_fact_action_and_step() -> None:
    http, _world = _client()
    found = http.get(f"{BASE}/vocabulary")
    assert found.status_code == 200, found.text
    body = found.json()
    facts = {fact["key"]: fact for fact in body["facts"]}
    assert "eligibility.covered" in facts and "order.new_setup" in facts
    assert "contains" not in facts["order.new_setup"]["operators"]
    assert {a["kind"] for a in body["actions"]} >= {"skip_step", "stop_for_person", "hold_order"}
    review = next(step for step in body["steps"] if step["stage"] == "review")
    assert review["can_switch_off"] is False
    assert body["ceiling"] == "suggest"
    assert [t["key"] for t in http.get(f"{BASE}/templates").json()["templates"]] == [
        "standard",
        "resupply_fast_track",
        "self_pay",
    ]


def test_a_body_is_checked_without_saving() -> None:
    http, world = _client()
    bad = _standard()
    for step in bad["steps"]:
        if step["stage"] == "review":
            step["on"] = False
    refused = http.post(f"{BASE}/validate", json={"body": bad}).json()
    assert refused["ok"] is False and "Review is always on" in refused["error"]
    good = _standard()
    for step in good["steps"]:
        if step["stage"] == "eligibility":
            step["on"] = False
    checked = http.post(f"{BASE}/validate", json={"body": good}).json()
    assert checked["ok"] is True
    assert any(w.startswith("Eligibility is off") for w in checked["warnings"])
    assert checked["words"][0].startswith("1. ")
    assert world.store.process_sets == []


def test_the_list_and_one_version_carry_plain_words() -> None:
    http, world = _client()
    found = world.approve_process(_standard(), {"payer_id": "SHP01"}, name="Sample payer")
    listed = http.get(BASE).json()["processes"]
    assert [p["id"] for p in listed] == [str(found.id)]
    one = http.get(f"{BASE}/{found.id}").json()
    assert one["scope"] == {"payer_id": "SHP01"} and one["state"] == "approved"
    assert one["ok"] is True and one["words"]
    missing = http.get(f"{BASE}/{UUID(int=12345)}")
    assert missing.status_code == 404


def test_trying_a_version_shows_what_would_differ_and_writes_nothing() -> None:
    http, world = _client()
    case = _one(world)
    before = (dict(world.store.cases), len(world.store.log), len(world.store.needs))
    draft = world.approve_process({**_standard(), "rules": [SKIP_SS]}, name="Try me")
    world.store.process_sets[-1] = draft  # kept as a version to try
    tried = http.post(f"{BASE}/{draft.id}/try?limit=10")
    assert tried.status_code == 200, tried.text
    body = tried.json()
    assert body["totals"]["tried"] == 1 and body["totals"]["differ"] == 1
    [difference] = body["differences"]
    assert difference["case_id"] == str(case.id)
    assert difference["steps_skipped"] == ["Same or Similar"]
    assert (dict(world.store.cases), len(world.store.log), len(world.store.needs)) == before
    assert http.post(f"{BASE}/{draft.id}/try?limit=500").status_code in (400, 422)


def test_only_an_owner_or_administrator_tries_a_process() -> None:
    http, world = _client(administrator=False)
    draft = world.approve_process(_standard())
    assert http.post(f"{BASE}/{draft.id}/try").status_code == 403

    http, world = _client()
    draft = world.approve_process(_standard())

    async def refuse() -> None:
        raise PermissionDeniedError("your permissions in this organization do not allow this")

    app = cast(FastAPI, http.app)
    app.dependency_overrides[CHANGE_SETTINGS["dependencies"][0].dependency] = refuse
    assert http.post(f"{BASE}/{draft.id}/try").status_code == 403
    assert http.get(BASE).status_code == 200


def test_the_case_page_names_the_process_and_the_rule_lines() -> None:
    http, world = _client()
    found = world.approve_process({**_standard(), "rules": [SKIP_SS]}, name="Sample", version=2)
    case = _one(world)
    page = http.get(f"/api/v1/tenants/{TENANT}/intake/cases/{case.id}")
    assert page.status_code == 200, page.text
    body = page.json()
    assert body["process"]["id"] == str(found.id) and body["process"]["version"] == 2
    lines = [a for a in body["activity"] if a["kind"] == "process"]
    assert any("Skipped Same or Similar" in a["text"] for a in lines)
