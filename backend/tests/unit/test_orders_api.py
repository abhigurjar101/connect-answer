"""Orders over HTTP, with the records in memory: the routes, the permission each needs (the
medical part has its own), a tenant in the path the person does not belong to, an order id
that is not the organization's, and that `legacy_id` and the medical part are never on the
plain order; and Intake's order type list still shows where it was. All names and numbers
are invented."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import FastAPI
from fastapi.testclient import TestClient

from connect.hosts.api.app import create_app
from connect.modules.intake.domain.lists import DEFAULT_LISTS as INTAKE_LISTS
from connect.modules.orders.api.dependencies import OrderExtras, OrdersClient, get_orders
from connect.modules.orders.api.permissions import (
    APPROVE,
    CHANGE,
    MEDICAL_CHANGE,
    MEDICAL_SEE,
    SEE,
)
from connect.modules.orders.application.actions import OrderActions
from connect.modules.orders.application.forms import OrderFormService
from connect.modules.orders.application.insurance import InsuranceService
from connect.modules.orders.application.paperwork import PaperworkService
from connect.modules.orders.application.ports import CheckSources
from connect.modules.orders.application.service import OrderService
from connect.modules.orders.domain.checks import ContactState
from connect.modules.orders.domain.forms import Person
from connect.modules.orders.domain.lists import DEFAULT_LISTS
from connect.modules.orders.tests.fakes import (
    FakeContacts,
    FakeFormFacts,
    FakeFormFiles,
    FakeMembers,
    FakePolicies,
    FixedLists,
    MemoryFormStore,
    MemoryInsuranceStore,
    MemoryOrderStore,
    MemoryPaperworkStore,
    MemoryTypeSettings,
    TextPrinter,
)
from connect.platform.common.errors import PermissionDeniedError
from connect.platform.config.settings import Settings

TENANT = UUID("11111111-1111-4111-8111-111111111111")
OTHER = UUID("22222222-2222-4222-8222-222222222222")
USER = UUID("33333333-3333-4333-8333-333333333333")
PERSON = UUID("66666666-6666-4666-8666-666666666661")
BASE = f"/api/v1/tenants/{TENANT}/orders"
DENIED = "your permissions in this organization do not allow this"


def _headers(tenant_ids: str = str(TENANT)) -> dict[str, str]:
    return {
        "x-connect-dev-kind": "client",
        "x-connect-dev-user-id": str(USER),
        "x-connect-dev-email": "person@example.test",
        "x-connect-dev-tenant-ids": tenant_ids,
    }


class Rig:
    def __init__(self) -> None:
        self.app: FastAPI = create_app(
            Settings(env="local", auth_dev_bypass=True, anthropic_api_key="")
        )
        self.store = MemoryOrderStore()
        self.allowed = {"see": True, "change": True, "medical_see": True, "medical_change": True}
        self.client = TestClient(self.app)
        contacts = FakeContacts({PERSON: ContactState(active=True, complete=False)})
        service = OrderService(
            self.store, FixedLists(DEFAULT_LISTS), sources=CheckSources(contacts=contacts)
        )
        paperwork = PaperworkService(
            MemoryPaperworkStore(self.store), self.store, FixedLists(DEFAULT_LISTS)
        )

        async def orders() -> OrdersClient:
            return OrdersClient(tenant_id=TENANT, user_id=USER, orders=service, paperwork=paperwork)

        def gate(name: str) -> Any:
            async def check() -> None:
                if not self.allowed[name]:
                    raise PermissionDeniedError(DENIED)

            return check

        self.app.dependency_overrides[get_orders] = orders
        for name, needs in (
            ("see", SEE),
            ("change", CHANGE),
            ("medical_see", MEDICAL_SEE),
            ("medical_change", MEDICAL_CHANGE),
        ):
            self.app.dependency_overrides[needs["dependencies"][0].dependency] = gate(name)

    def call(self, method: str, path: str, body: Any = None, **headers: str) -> Any:
        return self.client.request(method, BASE + path, json=body, headers=_headers(**headers))


def test_an_order_is_added_changed_moved_and_its_medical_part_kept_behind_its_own_grant() -> None:
    rig = Rig()
    added = rig.call(
        "POST", "", {"contact_id": str(PERSON), "order_type": "CP", "items": [{"code": "E0601"}]}
    )
    assert added.status_code == 200, added.text
    order = added.json()
    assert "legacy_id" not in order and "medical" not in order
    path = f"/{order['id']}"
    item = order["items"][0]["id"]
    assert rig.call("POST", f"{path}/items", {"code": "A7030", "quantity": 2}).status_code == 200
    changed = rig.call("PUT", f"{path}/items/{item}", {"code": "E0601", "quantity": 3})
    assert changed.json()["items"][0]["quantity"] == 3
    moved = rig.call("PUT", path, {"contact_id": str(PERSON), "needed_date": "2026-12-03"})
    assert moved.json()["needed_date"] == "2026-12-03"
    put = rig.call(
        "PUT", f"{path}/medical", {"lines": [{"item_id": item, "diagnoses": ["G47.33"]}]}
    )
    assert put.status_code == 200, put.text
    assert "G47.33" not in rig.call("GET", path).text

    rig.allowed["medical_see"] = False
    assert rig.call("GET", f"{path}/medical").status_code == 403
    rig.allowed["medical_change"] = False
    assert rig.call("PUT", f"{path}/medical", {"lines": []}).status_code == 403

    done = rig.call("POST", f"{path}/status", {"to": "done"})
    assert done.status_code == 200 and done.json()["order"]["status"] == "done"
    assert rig.call("POST", f"{path}/items", {"code": "A7034"}).status_code == 409
    assert rig.call("POST", f"{path}/status", {"to": "nowhere"}).status_code == 400
    history = rig.call("GET", f"{path}/history").json()["moves"]
    assert [m["to_status"] for m in history] == ["open", "done"]
    assert rig.call("GET", f"{path}/checks").json()["frozen"] is True
    listed = rig.call("GET", "?status=done").json()
    assert listed["total"] == 1 and "legacy_id" not in listed["orders"][0]
    settings = rig.call("GET", "/check-settings").json()
    assert any(c["key"] == "order_forms_present" and c["available"] for c in settings["checks"])


def test_each_route_needs_its_permission_and_the_persons_organization() -> None:
    rig = Rig()
    rig.allowed["see"] = False
    assert rig.call("GET", "").status_code == 403
    rig.allowed["see"] = True
    rig.allowed["change"] = False
    assert rig.call("POST", "", {"contact_id": str(PERSON)}).status_code == 403
    assert rig.call("PUT", "/check-settings/done", {"checks": []}).status_code == 403
    # An order id that is not this organization's is not found.
    assert rig.call("GET", f"/{UUID(int=7)}").status_code == 404
    # Without the override the tenant in the path must be one the person belongs to.
    rig.app.dependency_overrides.pop(get_orders)
    assert rig.call("GET", "", tenant_ids=str(OTHER)).status_code == 403


def _extras_rig() -> tuple[Rig, dict[str, bool]]:
    """The plain rig with forms, insurance and actions, and the approve permission."""
    rig = Rig()
    forms_store = MemoryFormStore()
    insurance = InsuranceService(MemoryInsuranceStore(), rig.store, FakePolicies())
    settings = MemoryTypeSettings()
    lists = FixedLists(DEFAULT_LISTS)
    forms = OrderFormService(
        forms_store,
        rig.store,
        lists,
        printer=TextPrinter(),
        files=FakeFormFiles(),
        facts=FakeFormFacts({PERSON: Person(name="Pat Example")}),
    )
    service = OrderService(
        rig.store,
        lists,
        sources=CheckSources(
            contacts=FakeContacts({PERSON: ContactState(active=True, complete=True)}), forms=forms
        ),
        watchers=(insurance,),
        approvals=settings,
        members=FakeMembers({USER}),
        new_orders=(insurance,),
    )
    extras = OrderExtras(
        forms=forms,
        insurance=insurance,
        actions=OrderActions(service, rig.store),
        approvals=settings,
    )
    paperwork = PaperworkService(MemoryPaperworkStore(rig.store), rig.store, lists)

    async def orders() -> OrdersClient:
        return OrdersClient(
            tenant_id=TENANT,
            user_id=USER,
            orders=service,
            paperwork=paperwork,
            extras=extras,
            user_email="person@example.test",
        )

    approve = {"approve": True}

    async def gate() -> None:
        if not approve["approve"]:
            raise PermissionDeniedError(DENIED)

    rig.app.dependency_overrides[get_orders] = orders
    rig.app.dependency_overrides[APPROVE["dependencies"][0].dependency] = gate
    return rig, approve


def test_forms_actions_and_approval_over_http() -> None:
    rig, approve = _extras_rig()
    assert rig.call(
        "PUT", "/type-settings", {"order_type": "CP", "approval_required": True}
    ).json() == {"approval_types": ["CP"]}
    assert rig.call("PUT", "/type-settings", {"order_type": "ZZ"}).status_code == 400
    added = rig.call(
        "POST",
        "",
        {
            "contact_id": str(PERSON),
            "order_type": "CP",
            "items": [{"code": "E0601"}, {"code": "A7030"}],
        },
    ).json()
    path = f"/{added['id']}"
    assert added["approval"] == "pending" and added["purpose"] == "delivery"

    # The fixed paths are not read as an order id.
    bulk = rig.call("POST", "/bulk/assign", {"order_ids": [added["id"]], "assignee_id": str(USER)})
    assert bulk.status_code == 200 and bulk.json()["done"] == 1
    assert rig.call("GET", f"?assignee_id={USER}").json()["total"] == 1
    assert rig.call("GET", "?unassigned=true").json()["total"] == 0
    assert rig.call("GET", "?approval=pending").json()["total"] == 1
    assert rig.call("GET", "?approval=maybe").status_code == 400
    refused = rig.call("POST", "/bulk/status", {"order_ids": [added["id"]], "to": "done"}).json()
    assert refused["refused"] == 1 and "approval" in refused["results"][0]["message"]

    # The person who added the order cannot approve it; without the permission, nobody can.
    assert rig.call("POST", f"{path}/approval", {"decision": "approve"}).status_code == 403
    approve["approve"] = False
    assert rig.call("POST", f"{path}/approval", {"decision": "approve"}).status_code == 403

    templates = rig.call("GET", "/form-templates").json()
    assert {k["kind"] for k in templates["kinds"]} >= {
        "abn",
        "aob",
        "delivery_ticket",
        "barcode_label",
    }
    saved = rig.call("PUT", "/form-templates/consent", {"order_type": "CP", "required": True})
    assert saved.status_code == 200 and saved.json()["required"] is True
    printed = rig.call("POST", f"{path}/forms", {"kind": "consent"})
    assert printed.status_code == 200, printed.text
    form = printed.json()
    assert form["status"] == "printed"
    bad = rig.call(
        "POST", f"{path}/forms/{form['id']}/sign", {"name": "Pat Example", "drawing": "%%%"}
    )
    assert bad.status_code == 400
    signed = rig.call("POST", f"{path}/forms/{form['id']}/sign", {"name": "Pat Example"}).json()
    assert (
        signed["status"] == "signed"
        and signed["current_document_id"] == signed["signed_document_id"]
    )
    needs = rig.call("GET", f"{path}/forms").json()["needs"]
    assert next(n for n in needs if n["kind"] == "consent")["done"] is True

    assert rig.call("GET", f"{path}/insurance").json()["policies"] == []
    split = rig.call("POST", f"{path}/split", {"item_ids": [added["items"][1]["id"]]}).json()
    assert split["child"]["number"] == f"{added['number']}-1"
    assert split["child"]["from_order_id"] == added["id"]
    copied = rig.call("POST", f"{path}/copy", {"with_items": False}).json()
    assert copied["made_from"] == "copy" and copied["items"] == []
    assert rig.call("POST", f"{path}/pickup", {"kind": "pickup"}).status_code == 409


def test_intake_still_shows_the_order_type_where_it_was() -> None:
    keys = [item.key for item in INTAKE_LISTS]
    # Right after the facility lists, as before.
    last_facility = max(i for i, key in enumerate(keys) if key.startswith("facility_"))
    assert last_facility + 1 == keys.index("order_type")
    assert next(item for item in INTAKE_LISTS if item.key == "order_type").owner == "orders"
