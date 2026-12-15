"""The prior authorization screen's added parts over HTTP (coverage and equipment lines,
the payer's phone, the documents checklist, a timeline per authorization) and the "What was
done in your order system" facts on the case. The intake desk runs in memory with
simulated outside systems; synthetic data only."""

import asyncio
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from connect.hosts.api.app import create_app
from connect.integrations.ports import DmeEntry, DmeOrder
from connect.modules.intake.api.dependencies import (
    ClientIntake,
    get_client_intake,
    get_paid_intake,
)
from connect.modules.intake.application.authorizations import AuthorizationDesk
from connect.modules.intake.application.desk import Actor
from connect.modules.intake.application.pages import PageTools
from connect.modules.intake.domain.case import Case, Resolution
from connect.modules.intake.domain.rules import Payer
from connect.modules.intake.tests.fakes import CPAP_FAX, TENANT, USER, World
from connect.platform.auth.dependencies import get_principal
from connect.platform.auth.principal import Principal
from connect.platform.config.settings import Settings

# The caller holds every permission: these tests are about the routes, not the catalog.
pytestmark = pytest.mark.usefixtures("every_permission")

BASE = f"/api/v1/tenants/{TENANT}/intake"


def _client(world: World) -> TestClient:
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
    return TestClient(app)


def _payers(world: World) -> None:
    world.payer_list = [
        Payer(
            "SHP01",
            "Sample Health Plan",
            ("Sample Health",),
            route="availity",
            phone="5550100300",
            auth_fax="5550100301",
            appeal_days=30,
        ),
    ]


def test_the_summary_payer_contact_checklist_and_timelines() -> None:
    world = World()
    _payers(world)
    http = _client(world)
    case = asyncio.run(world.one(CPAP_FAX.replace("ZZT0001234", "PEND000001")))
    body = http.get(f"{BASE}/cases/{case.id}/authorizations").json()

    assert (body["payer_phone"], body["payer_fax"], body["appeal_days"]) == (
        "5550100300",
        "5550100301",
        30,
    )
    summary = body["summary"]
    assert summary["payer_name"] == "Sample Health Plan"
    assert summary["member_id"] == "ending in 0001"
    assert "PEND000001" not in str(summary)
    assert [item["hcpcs"] for item in summary["items"]] == ["E0601", "E0562"]
    assert summary["diagnoses"] == ["G4733"]  # Kept as the order keeps codes.
    assert (summary["physician_name"], summary["physician_npi"]) != ("", "")

    checklist = body["checklist"]
    # The CPAP rules ask for the prescription and the sleep study; both are on the fax.
    assert [d["kind"] for d in checklist["documents"]] == ["prescription", "study"]
    assert (checklist["have"], checklist["need"], checklist["words"]) == (
        2,
        2,
        "2 of 2 on the order",
    )
    assert checklist["from_rules"] is True
    prescription = checklist["documents"][0]
    assert prescription["on_order"] and prescription["dated"] == "2026-11-02"
    assert prescription["received_at"]

    [timeline] = body["timelines"]
    assert timeline["current"] is True and timeline["authorization_id"] == body["current_id"]
    assert [(s["label"], s["state"]) for s in timeline["steps"]] == [
        ("Documents collected", "done"),
        ("Submitted", "done"),
        ("Under review", "current"),
        ("Decision", "to_come"),
    ]
    assert timeline["steps"][1]["at"]  # The submission's own time.

    # The payer denies on a call: the decision step has the payer's reason.
    called = http.post(
        f"{BASE}/cases/{case.id}/authorizations/calls",
        json={
            "called_at": world.clock.isoformat(),
            "contact": "Rep Example",
            "outcome": "denied",
            "reason": "Not enough notes.",
        },
    ).json()
    [timeline] = called["timelines"]
    assert (timeline["result"], timeline["steps"][3]["state"]) == ("denied", "done")
    assert timeline["result_words"] == "Denied. Payer's reason: Not enough notes."

    # A resubmission is its own authorization with its own timeline, shown first.
    world.later(hours=1)
    item = world.open_item(world.case(case))
    asyncio.run(world.engine.resolve(TENANT, item.id, Resolution("resubmit", {}, ""), by=USER))
    body = http.get(f"{BASE}/cases/{case.id}/authorizations").json()
    assert len(body["timelines"]) == 2
    first, older = body["timelines"]
    assert (first["current"], first["kind_label"]) == (True, "Resubmission")
    assert (older["current"], older["result"]) == (False, "denied")


class ReportingDme:
    """An order system that says what it did, for the "What was done" card."""

    def __init__(self, *, differ: bool = False) -> None:
        self.orders: dict[str, DmeOrder] = {}
        self.entries: dict[str, DmeEntry] = {}
        self.differ = differ

    def enter_order(
        self, order: DmeOrder, *, idempotency_key: str, tenant_id: object = None
    ) -> str:
        external = f"ORD-{len(self.orders) + 1}"
        self.orders[external] = order
        self.entries[idempotency_key] = DmeEntry(
            external_id=external,
            patient="found",
            documents_attached=len(order.documents),
            url=f"https://dme.example.test/orders/{external}",
        )
        return external

    def read_order(self, external_id: str, *, tenant_id: object = None) -> DmeOrder:
        order = self.orders[external_id]
        return replace(order, member_id="DIFFERENT1") if self.differ else order

    def entry(self, idempotency_key: str) -> DmeEntry | None:
        return self.entries.get(idempotency_key)


async def _to_handover(world: World) -> Case:
    """A clean order up to the hand-over, as the hand-over tests take it."""
    case = await world.one()
    world.later(hours=25)
    await world.engine.run_due(TENANT)
    case = world.case(case)
    item = world.open_item(case)
    case = await world.engine.resolve(TENANT, item.id, Resolution("registered", {}, ""), by=USER)
    return await world.engine.event(TENANT, case.id, "setup_done")


def test_what_was_done_in_the_order_system_is_on_the_case() -> None:
    system = ReportingDme()
    world = World(dme_system=system)
    http = _client(world)
    case = asyncio.run(_to_handover(world))
    assert (case.stage, case.state) == ("done", "done")

    body = http.get(f"{BASE}/cases/{case.id}").json()
    done = body["handover"]
    assert done["external_id"] == "ORD-1" == body["order"]["external_id"]
    assert done["url"] == "https://dme.example.test/orders/ORD-1" == body["order"]["order_url"]
    assert (done["patient"], done["matched"], done["differences"]) == ("found", True, [])
    assert done["documents_attached"] == len(system.orders["ORD-1"].documents)
    assert (done["by_hand"], done["member"], done["person"]) == (False, "Intake", None)
    assert done["at"]
    # The order's edit form does not carry it: it is Intake's record, not a field.
    record = http.get(f"{BASE}/cases/{case.id}/record").json()
    assert "handover" not in record["order"]
    # The activity line is still written, as before.
    assert any(line.startswith("Done in your order system") for line in world.said(case))


def test_a_read_back_that_differs_says_which_fields() -> None:
    world = World(dme_system=ReportingDme(differ=True))
    http = _client(world)
    case = asyncio.run(_to_handover(world))
    assert (case.stage, case.reason) == ("handover", "system_problem")

    body = http.get(f"{BASE}/cases/{case.id}").json()
    done = body["handover"]
    assert (done["matched"], done["differences"]) == (False, ["Member ID"])
    assert "DIFFERENT1" not in str(done)
    assert done["external_id"] == "ORD-1"
    assert body["order"]["state"] != "done" and body["order"]["external_id"] == ""

    # A person's save of the order keeps what the hand-over recorded.
    order = world.store.orders[case.order_id]  # pyright: ignore[reportArgumentType]
    saved = http.put(
        f"{BASE}/cases/{case.id}/order",
        json={"items": [{"hcpcs": item.hcpcs, "units": item.units} for item in order.items]},
    )
    assert saved.status_code == 200, saved.text
    kept = world.store.orders[case.order_id].extras.handover  # pyright: ignore[reportArgumentType]
    assert kept is not None and kept.differences == ("Member ID",)


def test_an_order_entered_by_hand_names_the_person() -> None:
    world = World()
    world.engine._outside = replace(world.outside, dme=None)  # pyright: ignore[reportPrivateUsage]
    http = _client(world)
    case = asyncio.run(_to_handover(world))
    assert (case.stage, case.reason) == ("handover", "not_connected")
    assert http.get(f"{BASE}/cases/{case.id}").json()["handover"] is None

    item = world.open_item(case)
    asyncio.run(world.engine.resolve(TENANT, item.id, Resolution("done_by_hand", {}, ""), by=USER))
    done = http.get(f"{BASE}/cases/{case.id}").json()["handover"]
    assert (done["by_hand"], done["person"]) == (True, str(USER))
    assert done["at"] and done["url"] == "" and done["patient"] == ""
