"""The patient's steps over HTTP: the signed link, the date of birth, signing, the card
photo, the setup time and payment. Then the staff view and the compliance monitor. The
intake desk is in memory; all data is invented."""

import asyncio
import base64
import io
from datetime import timedelta
from typing import Annotated, Any

import pytest
from fastapi import Depends
from fastapi.testclient import TestClient
from PIL import Image

from connect.hosts.api.app import create_app
from connect.modules.intake.api.dependencies import (
    ClientIntake,
    IntakeRuntime,
    get_client_intake,
    get_intake_runtime,
    get_paid_intake,
    get_patient_desk,
    verify_patient_link,
)
from connect.modules.intake.application.desk import Actor
from connect.modules.intake.application.pages import PageTools
from connect.modules.intake.application.patient import LinkTerms, PatientDesk, link_message
from connect.modules.intake.domain.case import Case, Resolution
from connect.modules.intake.domain.messages import Consent
from connect.modules.intake.domain.rules import RULE_KINDS as INTAKE_RULE_KINDS
from connect.modules.intake.tests.fakes import TENANT, USER, World
from connect.modules.orders.application.service import OrderService
from connect.modules.orders.tests.fakes import FixedLists, MemoryOrderStore
from connect.modules.rules.application.service import RuleService
from connect.modules.rules.tests.fakes import MemoryRuleStore
from connect.modules.workqueue.application.service import WorkQueueService
from connect.modules.workqueue.tests.fakes import FixedMembers, MemoryWorkStore
from connect.platform.auth.dependencies import get_principal
from connect.platform.auth.principal import Principal
from connect.platform.config.settings import Settings

# The caller holds every permission: these tests are about the routes, not the catalog.
pytestmark = pytest.mark.usefixtures("every_permission")

DOB = "03/04/1957"
# Intake's desk here is in memory with its own orders; the runtime only needs the port.
_orders = OrderService(MemoryOrderStore(), FixedLists(()))
_work = WorkQueueService(MemoryWorkStore(), FixedLists(()), FixedMembers({}))
_rules = RuleService(MemoryRuleStore(), INTAKE_RULE_KINDS)


def _sign(message: str) -> str:
    return f"sig-{len(message)}-{message[-6:]}"


async def _no_role(*_args: object) -> str | None:
    return None


async def _no_employee(*_args: object) -> bool:
    return False


def _client() -> tuple[TestClient, World]:
    world = World()
    app = create_app(Settings(env="local", anthropic_api_key=""))
    runtime = IntakeRuntime(
        member_role=_no_role,
        has_employee=_no_employee,
        outside=world.outside,
        lists=lambda _session: world.lists,
        directory=lambda _session: world.directory,
        payers=lambda _session: world.payers,
        contacts=lambda _session: world.contacts,
        profiles=lambda _session: world.profiles,
        policies=lambda _session: world.policies,
        eligibility=lambda _session: world.results,
        authorizations=lambda _session: world.authorizations,
        documents=lambda _session: world.documents,
        orders=lambda _session: _orders,
        workqueue=lambda _session: _work,
        messaging=lambda _session: world.messaging,
        rules=lambda _session: _rules,
        verify_link=lambda message, signature: signature == _sign(message),
    )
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
        steps=world.desk_steps(),
        compliance=world.compliance(),
    )
    app.dependency_overrides[get_intake_runtime] = lambda: runtime
    app.dependency_overrides[get_patient_desk] = lambda: PatientDesk(
        world.store, world.engine, now=lambda: world.clock, outside=world.outside
    )
    app.dependency_overrides[get_principal] = lambda: principal
    app.dependency_overrides[get_client_intake] = lambda: client
    app.dependency_overrides[get_paid_intake] = lambda: client
    return TestClient(app), world


async def _registered(world: World) -> Case:
    case = await world.one()
    world.later(hours=25)
    await world.engine.run_due(TENANT)
    case = world.case(case)
    assert case.patient_id is not None
    await world.patients.save_consent(
        TENANT, case.patient_id, Consent(text=True, phone="5550100142")
    )
    item = world.open_item(case)
    await world.engine.resolve(TENANT, item.id, Resolution("retry", {}), by=USER)
    return world.case(case)


def _url(case: Case, purpose: str = "register", *, signature: str | None = None) -> str:
    good = _sign(link_message(TENANT, case.id, purpose))
    return f"/api/v1/public/intake/{TENANT}/{case.id}/{purpose}?s={signature or good}"


def _with_query(url: str, step: str) -> str:
    base, query = url.split("?")
    return f"{base}/{step}?{query}"


def _jpeg() -> str:
    out = io.BytesIO()
    Image.new("RGB", (30, 20), (180, 180, 180)).save(out, format="JPEG")
    return base64.b64encode(out.getvalue()).decode("ascii")


def test_a_wrong_or_missing_signature_is_the_same_as_no_link() -> None:
    http, world = _client()
    case = asyncio.run(_registered(world))
    for url in (
        _url(case, signature="forged"),
        # A link signed for one purpose does not open another.
        _url(case, "schedule", signature=_sign(link_message(TENANT, case.id, "register"))),
    ):
        assert http.get(url).status_code == 404
        refused = http.post(_with_query(url, "verify"), json={"birth_date": DOB})
        assert refused.status_code == 404
    missing = http.get(f"/api/v1/public/intake/{TENANT}/{case.id}/register")
    assert missing.status_code == 400  # no signature at all is refused as a bad request
    assert (TENANT, case.id) not in world.store.guards


def test_the_page_shows_steps_and_no_clinical_detail_until_the_date_of_birth() -> None:
    http, world = _client()
    case = asyncio.run(_registered(world))
    page = http.get(_url(case))
    assert page.status_code == 200, page.text
    body = page.json()
    assert body["progress"] == "ready" and body["open"] is True
    assert [s["key"] for s in body["steps"]] == ["confirm", "paperwork", "card", "setup", "payment"]
    for secret in ("E0601", "Sample Health", "Exampleson", "Testa"):
        assert secret not in page.text

    wrong = http.post(_with_query(_url(case), "verify"), json={"birth_date": "01/01/1960"})
    assert wrong.status_code == 403
    assert world.store.guards[(TENANT, case.id)].wrong == 1

    detail = http.post(_with_query(_url(case), "verify"), json={"birth_date": DOB})
    assert detail.status_code == 200, detail.text
    data: dict[str, Any] = detail.json()
    assert data["codes"] == ["E0601", "E0562"] and data["first_name"] == "Testa"
    assert data["estimate"]["patient_cents"] == 24000
    assert data["payment"]["available"] is False
    assert len(data["papers"]) == 3 and data["papers"][0]["sample"] is True
    assert data["slots"][0]["day"] and data["slots"][0]["time"]


def test_signing_the_card_and_the_setup_time_over_http() -> None:
    http, world = _client()
    case = asyncio.run(_registered(world))
    url = _url(case)
    detail = http.post(_with_query(url, "verify"), json={"birth_date": DOB}).json()
    paper = detail["papers"][0]
    signed = http.post(
        _with_query(url, "sign"),
        json={
            "birth_date": DOB,
            "document": paper["kind"],
            "name": "Testa Sampleton",
            "version": paper["version"],
        },
        headers={"user-agent": "Synthetic phone", "x-forwarded-for": "198.51.100.9"},
    )
    assert signed.status_code == 200, signed.text
    assert signed.json()["papers"][0]["signed_at"]
    stored = world.store.signature_rows[0]
    assert stored.user_agent == "Synthetic phone"
    # The test client is not a trusted proxy: its address is kept labelled as the one that
    # connected, and an X-Forwarded-For it sends is not believed.
    assert stored.ip == "testclient (connecting address)"
    again = http.post(
        _with_query(url, "sign"),
        json={"birth_date": DOB, "document": paper["kind"], "name": "X Y", "version": "v"},
    )
    assert again.status_code == 409

    card = http.post(
        _with_query(url, "card"), json={"birth_date": DOB, "side": "front", "data": _jpeg()}
    )
    assert card.status_code == 200, card.text
    assert card.json()["card"] == ["front"]
    not_a_photo = base64.b64encode(b"%PDF-1.4 card.jpg").decode("ascii")
    refused = http.post(
        _with_query(url, "card"), json={"birth_date": DOB, "side": "back", "data": not_a_photo}
    )
    assert refused.status_code == 400

    slot = detail["slots"][0]
    asked = http.post(
        _with_query(url, "setup"),
        json={
            "birth_date": DOB,
            "kind": "clinic",
            "starts_at": slot["starts_at"],
            "reminder": True,
        },
    )
    assert asked.status_code == 200, asked.text
    assert asked.json()["appointment"]["status"] == "requested"

    paying = http.post(_with_query(url, "pay"), json={"birth_date": DOB})
    assert paying.status_code == 400 and "take payment at setup" in paying.text

    base = f"/api/v1/tenants/{TENANT}/intake/cases/{case.id}"
    steps = http.get(f"{base}/patient-steps")
    assert steps.status_code == 200, steps.text
    staff = steps.json()
    assert staff["papers"][0]["signed_at"] and staff["card"] == ["front"]
    assert "Testa" not in steps.text
    record = http.get(f"{base}/signatures/{paper['kind']}")
    assert record.status_code == 200
    assert base64.b64decode(record.json()["data"]).startswith(b"%PDF")
    assert http.get(f"{base}/signatures/privacy_notice").status_code == 404
    photo = http.get(f"{base}/card/front")
    assert photo.status_code == 200 and photo.json()["content_type"] == "image/jpeg"


def test_the_compliance_monitor_over_http() -> None:
    http, _world = _client()
    listed = http.get(f"/api/v1/tenants/{TENANT}/intake/compliance")
    assert listed.status_code == 200, listed.text
    body = listed.json()
    assert [entry["key"] for entry in body["lists"]] == [
        "authorization",
        "prescription",
        "notes",
        "usage",
    ]
    assert body["lists"][3]["connected"] is False
    asked = http.post(f"/api/v1/tenants/{TENANT}/intake/compliance/ask", json={"keys": ["x"]})
    assert asked.status_code == 400


def test_the_expiry_is_signed_and_an_expired_link_shows_only_that_it_expired() -> None:
    http, world = _client()

    def desk(link: Annotated[LinkTerms, Depends(verify_patient_link)]) -> PatientDesk:
        return PatientDesk(
            world.store, world.engine, now=lambda: world.clock, outside=world.outside, link=link
        )

    app = http.app
    app.dependency_overrides[get_patient_desk] = desk  # type: ignore[attr-defined]
    case = asyncio.run(_registered(world))
    base = f"/api/v1/public/intake/{TENANT}/{case.id}/register"
    ends = int((world.clock + timedelta(days=30)).timestamp())
    good = _sign(link_message(TENANT, case.id, "register", ends))
    page = http.get(f"{base}?s={good}&e={ends}")
    assert page.status_code == 200, page.text
    assert page.json()["link_state"] == "" and page.json()["steps"]
    # The expiry cannot be moved: the signature covers it.
    assert http.get(f"{base}?s={good}&e={ends + 86400}").status_code == 404
    assert http.get(f"{base}?s={good}").status_code == 404
    # Past its time the page says so and shows nothing of the order.
    gone = int((world.clock - timedelta(minutes=1)).timestamp())
    late = _sign(link_message(TENANT, case.id, "register", gone))
    expired = http.get(f"{base}?s={late}&e={gone}")
    assert expired.status_code == 200
    assert expired.json()["link_state"] == "expired" and expired.json()["steps"] == []
    refused = http.post(f"{base}/verify?s={late}&e={gone}", json={"birth_date": DOB})
    assert refused.status_code == 403 and "expired" in refused.text
    # A link in the old format, with no expiry, still works inside 30 days of the order.
    old = http.get(_url(case))
    assert old.status_code == 200 and old.json()["link_state"] == ""
