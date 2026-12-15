"""The client's wireframes W6 to W10 over HTTP, with the intake desk in memory: the work
list's filters and assignee, the authorization log's details and call back day, the
doctor request's own schedule and text tick, the compliance queue, the member ID from the
eligibility panel, and the permission each new route asks for. All data is invented."""

import asyncio
from dataclasses import replace
from datetime import timedelta
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from connect.hosts.api.app import create_app
from connect.modules.intake.api.dependencies import (
    ClientIntake,
    get_client_intake,
    get_paid_intake,
)
from connect.modules.intake.application.authorizations import AuthorizationDesk
from connect.modules.intake.application.board import OrderBoard
from connect.modules.intake.application.desk import Actor, IntakeDesk
from connect.modules.intake.application.doctor_requests import RequestDesk
from connect.modules.intake.application.pages import PageTools
from connect.modules.intake.application.ports import Worker
from connect.modules.intake.domain.rules import FeeLine
from connect.modules.intake.tests.fakes import CPAP_FAX, TENANT, USER, World
from connect.platform.auth.dependencies import get_principal
from connect.platform.auth.principal import Principal
from connect.platform.config.settings import Settings

# The caller holds every permission: these tests are about the routes, not the catalog.
pytestmark = pytest.mark.usefixtures("every_permission")

BASE = f"/api/v1/tenants/{TENANT}/intake"
FIRST_PAGE = CPAP_FAX.split("\f")[0]
OTHER = UUID("55555555-5555-4555-8555-555555555555")


class ListedWorkers:
    async def who(self, tenant_id: UUID) -> list[Worker]:
        return [Worker(USER, "Sample Manager"), Worker(OTHER, "Jo Sample")]


def _client() -> tuple[TestClient, World]:
    world = World()
    app = create_app(Settings(env="local", anthropic_api_key=""))
    principal = Principal(
        user_id=USER, email="member@example.test", kind="client", tenant_ids=frozenset({TENANT})
    )
    workers = ListedWorkers()
    client = ClientIntake(
        tenant_id=TENANT,
        actor=Actor(USER, administrator=True),
        desk=IntakeDesk(
            world.store, world.engine, files=world.files, now=lambda: world.clock, workers=workers
        ),
        paid=True,
        pages=PageTools(world.store, world.engine, world.outside),
        messages=world.messages,
        board=OrderBoard(world.store, world.engine, workers=workers, now=lambda: world.clock),
        auths=AuthorizationDesk(world.store, world.engine, now=lambda: world.clock),
        requests=RequestDesk(world.store, world.engine),
        compliance=world.compliance(),
    )
    app.dependency_overrides[get_principal] = lambda: principal
    app.dependency_overrides[get_client_intake] = lambda: client
    app.dependency_overrides[get_paid_intake] = lambda: client
    return TestClient(app), world


def test_the_work_list_filters_on_the_server_and_names_the_assignee() -> None:
    http, world = _client()
    one = asyncio.run(world.one(FIRST_PAGE))
    two = asyncio.run(world.one(FIRST_PAGE.replace("Testa Sampleton", "Rowan Exampleton")))
    asyncio.run(world.store.save_case(replace(world.case(two), assigned_to=OTHER)))

    everything = http.get(f"{BASE}/work")
    assert everything.status_code == 200, everything.text
    body = everything.json()
    assert body["filtered"] is False and body["me"] == str(USER)
    assert [p["key"] for p in body["payers"]] == ["SHP01"]
    by_id = {row["card"]["id"]: row for row in body["rows"]}
    assert by_id[str(two.id)]["assigned_name"] == "Jo Sample"
    assert by_id[str(two.id)]["owner"]  # the AI team member stays on the row
    assert by_id[str(one.id)]["assigned_name"] == ""
    assert by_id[str(one.id)]["card"]["patient"] == "T.S."  # initials, no date of birth
    assert "order_type_label" in by_id[str(one.id)]

    theirs = http.get(f"{BASE}/work", params={"assignee": str(OTHER)})
    assert [r["card"]["id"] for r in theirs.json()["rows"]] == [str(two.id)]
    assert theirs.json()["filter"]["assignee"] == str(OTHER)
    nobody = http.get(f"{BASE}/work", params={"assignee": "unassigned"})
    assert [r["card"]["id"] for r in nobody.json()["rows"]] == [str(one.id)]
    payer = http.get(f"{BASE}/work", params=[("payer", "NOPE1")])
    assert payer.json()["rows"] == [] and payer.json()["filtered"] is True
    day = world.clock.date().isoformat()
    on_day = http.get(f"{BASE}/work", params={"received_from": day, "received_to": day})
    assert len(on_day.json()["rows"]) == 2

    assert http.get(f"{BASE}/work", params={"assignee": "someone"}).status_code == 400
    assert http.get(f"{BASE}/work", params={"received_from": "11/29/2026"}).status_code == 400
    backwards = http.get(f"{BASE}/work", params={"received_from": day, "received_to": "2020-01-01"})
    assert backwards.status_code == 400


def test_the_authorization_log_details_and_the_fee_schedule_name() -> None:
    http, world = _client()
    world.engine._outside = replace(world.outside, authorization=None)  # pyright: ignore[reportPrivateUsage]
    world.store.fees = [
        FeeLine("SHP01", "E0601", 90000, True, begins="2026-01-01"),
        FeeLine("", "E0562", 3000, False),
    ]
    case = asyncio.run(world.one())
    logged = http.post(
        f"{BASE}/cases/{case.id}/authorizations/submissions",
        json={
            "channel": "portal",
            "submitted_at": world.clock.isoformat(),
            "reference": "AV-1",
            "portal": "Availity",
            "units_requested": "1 unit, 13 months",
            "documents": ["prescription", "study"],
        },
    )
    assert logged.status_code == 200, logged.text
    body = logged.json()
    line = body["log"][0]
    assert (line["portal"], line["units_requested"], line["documents"]) == (
        "Availity",
        "1 unit, 13 months",
        ["prescription", "study"],
    )
    assert line["by_name"] == "Sample Manager" and line["by_you"] is True
    assert line["document_labels"][0]
    items = {i["hcpcs"]: i for i in body["summary"]["items"]}
    assert items["E0601"]["fee_schedule"] == "Sample Health Plan fee schedule, from 2026-01-01"
    assert items["E0601"]["authorization_required"] is True
    assert items["E0562"]["fee_schedule"] == "Default fee schedule"

    refused = http.post(
        f"{BASE}/cases/{case.id}/authorizations/submissions",
        json={
            "channel": "portal",
            "submitted_at": world.clock.isoformat(),
            "documents": ["payslip"],
        },
    )
    assert refused.status_code == 400, refused.text

    callback = (world.clock + timedelta(days=3)).date().isoformat()
    called = http.post(
        f"{BASE}/cases/{case.id}/authorizations/calls",
        json={
            "called_at": world.clock.isoformat(),
            "contact": "Rep Example",
            "outcome": "pending",
            "callback_on": callback,
        },
    )
    assert called.status_code == 200, called.text
    call = called.json()["log"][0]
    assert (call["action"], call["callback_on"]) == ("call", callback)
    assert called.json()["next_check"].startswith(callback)


def test_the_doctor_request_schedule_and_text_tick() -> None:
    http, world = _client()
    case = asyncio.run(world.one(FIRST_PAGE))
    shown = http.get(f"{BASE}/cases/{case.id}/doctor-request")
    assert shown.status_code == 200, shown.text
    body = shown.json()
    assert (body["reminders"], body["reminder_days"], body["own_schedule"]) == (2, 3, False)
    assert [s["kind"] for s in body["upcoming"]] == ["reminder", "final", "escalate"]
    assert body["text_patient"] is True and body["text_patient_own"] is False

    saved = http.put(
        f"{BASE}/cases/{case.id}/doctor-request/follow-up",
        json={"reminders": 1, "reminder_days": 5, "text_patient": "off"},
    )
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert (body["reminders"], body["reminder_days"], body["own_schedule"]) == (1, 5, True)
    assert [s["kind"] for s in body["upcoming"]] == ["final", "escalate"]
    assert (body["text_patient"], body["text_patient_own"]) == (False, True)
    wrong = http.put(f"{BASE}/cases/{case.id}/doctor-request/follow-up", json={"reminders": 11})
    assert wrong.status_code == 400, wrong.text
    back = http.put(
        f"{BASE}/cases/{case.id}/doctor-request/follow-up",
        json={"reminders": None, "reminder_days": None, "text_patient": "default"},
    )
    assert back.json()["own_schedule"] is False and back.json()["text_patient_own"] is False


def test_the_compliance_queue_and_its_statuses() -> None:
    from connect.modules.intake.tests.test_compliance import (
        _finished,  # pyright: ignore[reportPrivateUsage]
    )

    http, world = _client()
    asyncio.run(_finished(world))
    monitor = http.get(f"{BASE}/compliance").json()
    rows = {row["kind"]: row for lst in monitor["lists"] for row in lst["rows"]}
    auth, rx = rows["authorization"], rows["prescription"]
    assert (auth["action"], auth["action_label"]) == ("renew", "Start renewal")
    assert (rx["action"], rx["action_label"]) == ("request_rx", "Request new Rx")
    assert auth["status"] in ("renewal_due", "upcoming", "overdue") and auth["status_label"]

    queued = http.post(f"{BASE}/compliance/queue", json={"keys": [auth["key"], rx["key"]]})
    assert queued.status_code == 200, queued.text
    assert queued.json()["queued"] == 2
    sent = http.post(f"{BASE}/compliance/queue/send")
    assert sent.status_code == 200, sent.text
    assert sent.json()["sent"] == 1 and sent.json()["monitor"]["queued"] == 0
    assert http.post(f"{BASE}/compliance/queue/send").status_code == 400  # empty now


def test_the_member_id_from_the_eligibility_panel() -> None:
    http, world = _client()
    case = asyncio.run(world.one())
    saved = http.put(
        f"{BASE}/cases/{case.id}/member", json={"member_id": "ZZT0005555", "group_number": "G7"}
    )
    assert saved.status_code == 200, saved.text
    assert world.case(case).value("member_id") == "ZZT0005555"
    assert http.put(f"{BASE}/cases/{case.id}/member", json={"member_id": " "}).status_code == 400


def test_each_new_route_asks_for_its_permission() -> None:
    app = create_app(Settings(env="local", anthropic_api_key=""))
    paths = app.openapi()["paths"]
    prefix = "/api/v1/tenants/{tenant_id}/intake"
    # The work list also declares intake.patient_identity (W6): test_intake_identity_api.
    wanted = {
        ("put", "/cases/{case_id}/member"): ("intake.orders", "write"),
        ("post", "/compliance/queue"): ("intake.orders", "write"),
        ("post", "/compliance/queue/send"): ("intake.orders", "write"),
    }
    for (method, path), (code, level) in wanted.items():
        declared = paths[prefix + path][method]["x-required-permission"]
        assert declared == {"code": code, "level": level}, path
    follow = paths[prefix + "/cases/{case_id}/doctor-request/follow-up"]["put"]
    note = paths[prefix + "/cases/{case_id}/doctor-request/note"]["put"]
    assert follow["x-required-permission"] == note["x-required-permission"]
