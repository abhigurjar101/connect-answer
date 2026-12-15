"""The work list, patient match, requirement marks, page classification and value places
over HTTP, with the intake desk in memory."""

import asyncio

import pytest
from fastapi.testclient import TestClient

from connect.hosts.api.app import create_app
from connect.modules.intake.api.dependencies import (
    ClientIntake,
    get_client_intake,
    get_paid_intake,
)
from connect.modules.intake.application.desk import Actor
from connect.modules.intake.application.pages import PageTools
from connect.modules.intake.tests.fakes import CPAP_FAX, TENANT, USER, World
from connect.platform.auth.dependencies import get_principal
from connect.platform.auth.principal import Principal
from connect.platform.config.settings import Settings

# The caller holds every permission: these tests are about the routes, not the catalog.
pytestmark = pytest.mark.usefixtures("every_permission")


BASE = f"/api/v1/tenants/{TENANT}/intake"
FIRST_PAGE = CPAP_FAX.split("\f")[0]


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
    )
    app.dependency_overrides[get_principal] = lambda: principal
    app.dependency_overrides[get_client_intake] = lambda: client
    app.dependency_overrides[get_paid_intake] = lambda: client
    return TestClient(app), world


def test_the_work_list_comes_in_one_call_with_status_age_and_owner() -> None:
    http, world = _client()
    case = asyncio.run(world.one(FIRST_PAGE))
    work = http.get(f"{BASE}/work")
    assert work.status_code == 200, work.text
    body = work.json()
    row = body["rows"][0]
    assert row["card"]["id"] == str(case.id)
    assert (row["status"], row["status_label"], row["owner"]) == (
        "docs_missing",
        "Docs missing, awaiting doctor",
        "Document Chaser",
    )
    assert (row["age"], row["over"], row["items"]) == ("0 min", False, ["E0601", "E0562"])
    assert row["card"]["patient"] == "T.S."
    counts = {status["key"]: status["count"] for status in body["statuses"]}
    assert counts["docs_missing"] == 1
    assert (body["open_count"], body["sla_hours"], body["faxes_today"]) == (1, 48, 1)


def test_a_requirement_is_marked_with_a_reason_and_shown_with_its_evidence() -> None:
    http, world = _client()
    case = asyncio.run(world.one(FIRST_PAGE))
    shown = http.get(f"{BASE}/cases/{case.id}").json()
    requirements = {item["id"]: item for item in shown["requirements"]}
    signature = requirements["signed_within_days:signature"]
    assert (signature["passed"], signature["evidence"]["page"]) == (True, 1)
    assert signature["evidence"]["quote"] == "Signed: 11/02/2026"
    assert requirements["document:study"]["passed"] is False

    no_reason = http.post(
        f"{BASE}/cases/{case.id}/requirements/mark",
        json={"requirement": "document:study", "result": "pass", "note": ""},
    )
    assert no_reason.status_code == 400
    wrong = http.post(
        f"{BASE}/cases/{case.id}/requirements/mark",
        json={"requirement": "document:study", "result": "maybe", "note": "x"},
    )
    assert wrong.status_code == 400

    marked = http.post(
        f"{BASE}/cases/{case.id}/requirements/mark",
        json={"requirement": "document:study", "result": "pass", "note": "Study on file"},
    )
    assert marked.status_code == 200, marked.text
    study = next(r for r in marked.json()["requirements"] if r["id"] == "document:study")
    assert (study["passed"], study["intake_passed"]) == (True, False)
    assert study["mark"]["note"] == "Study on file" and study["mark"]["by"] == str(USER)

    cleared = http.post(
        f"{BASE}/cases/{case.id}/requirements/mark",
        json={"requirement": "document:study", "result": "clear"},
    ).json()
    study = next(r for r in cleared["requirements"] if r["id"] == "document:study")
    assert study["mark"] is None and study["passed"] is False


def test_a_page_is_classified_and_each_value_has_its_place() -> None:
    http, world = _client()
    case = asyncio.run(world.one())
    shown = http.get(f"{BASE}/cases/{case.id}").json()
    assert shown["fax_id"] == str(case.fax_id) and shown["fax_pictures"] is False

    pages = http.get(f"{BASE}/cases/{case.id}/pages").json()
    assert pages["places"], pages
    first = pages["places"][0]
    assert first["page"] >= 1 and len(first["box"]) == 4

    classified = http.post(f"{BASE}/cases/{case.id}/pages/2/classify", json={"kind": "chart_notes"})
    assert classified.status_code == 200, classified.text
    body = classified.json()
    assert body["classified"][0]["page"] == 2
    assert body["classified"][0]["label"] == "Chart notes"
    assert [d["kind"] for d in body["documents"]] == ["prescription", "chart_notes"]
    bad = http.post(f"{BASE}/cases/{case.id}/pages/2/classify", json={"kind": "pizza"})
    assert bad.status_code == 400


def test_the_patient_match_compares_the_fax_with_each_patient_on_file() -> None:
    http, world = _client()
    asyncio.run(world.one())
    lookalike = (
        CPAP_FAX.replace("ZZT0001234", "OTHER777")
        .replace("(555) 010-0142", "(555) 010-0177")
        .replace("75001", "75999")
    )
    second = asyncio.run(world.one(lookalike))
    item = world.open_item(second)
    found = http.get(f"{BASE}/needs/{item.id}/match")
    assert found.status_code == 200, found.text
    body = found.json()
    assert body["fax"]["member_id"] == "OTHER777"
    candidate = body["candidates"][0]
    assert candidate["contact_differs"] is True
    assert {f["field"]: f["result"] for f in candidate["fields"]}["dob"] == "same"
    assert body["weights"]["dob"] == 30
