"""An order's paperwork over HTTP, with the records in memory: the settings, what an order
needs, a paper added, asked for, received, signed, rejected and recertified, its history
and its sealed content, the papers about to expire, the permission each route needs, a
tenant in the path the person does not belong to, a paper of another order, `legacy_id`
never returned and nothing deleted. All names and codes are invented."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from connect.hosts.api.app import create_app
from connect.modules.orders.api.dependencies import OrdersClient, get_orders
from connect.modules.orders.api.permissions import CHANGE, MEDICAL_CHANGE, MEDICAL_SEE, SEE
from connect.modules.orders.application.paperwork import PaperworkService
from connect.modules.orders.application.ports import CheckSources
from connect.modules.orders.application.service import ItemDraft, OrderDraft, OrderService
from connect.modules.orders.domain.checks import ContactState
from connect.modules.orders.domain.lists import DEFAULT_LISTS
from connect.modules.orders.tests.fakes import (
    FakeContacts,
    FakeDocumentsKnown,
    FixedLists,
    MemoryOrderStore,
    MemoryPaperworkStore,
)
from connect.platform.common.errors import PermissionDeniedError
from connect.platform.config.settings import Settings

TENANT = UUID("11111111-1111-4111-8111-111111111111")
OTHER = UUID("22222222-2222-4222-8222-222222222222")
USER = UUID("33333333-3333-4333-8333-333333333333")
PERSON = UUID("66666666-6666-4666-8666-666666666661")
DOCUMENT = UUID("77777777-7777-4777-8777-777777777771")
NOW = datetime(2026, 11, 26, 15, 0, tzinfo=UTC)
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
        self.paperwork = PaperworkService(
            MemoryPaperworkStore(self.store),
            self.store,
            FixedLists(DEFAULT_LISTS),
            documents=FakeDocumentsKnown({DOCUMENT}),
            now=lambda: NOW,
        )
        self.orders = OrderService(
            self.store,
            FixedLists(DEFAULT_LISTS),
            sources=CheckSources(
                FakeContacts({PERSON: ContactState(active=True, complete=True)}),
                paperwork=self.paperwork,
            ),
            now=lambda: NOW,
        )
        self.allowed = {"see": True, "change": True, "medical_see": True, "medical_change": True}
        # The digital PIN gate reads the organization's database; it has its own tests.
        self.app.state.digital_pin_gate = None
        self.client = TestClient(self.app)

        async def orders() -> OrdersClient:
            return OrdersClient(
                tenant_id=TENANT, user_id=USER, orders=self.orders, paperwork=self.paperwork
            )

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

    def order(self) -> UUID:
        import asyncio

        async def add() -> UUID:
            draft = OrderDraft(contact_id=PERSON, order_type="CP")
            return (await self.orders.add(TENANT, USER, draft, [ItemDraft("E0601")])).id

        return asyncio.run(add())


def test_settings_needs_and_a_paper_from_asked_to_recertified() -> None:
    rig = Rig()
    settings = {"by_type": {"CP": ["RX"]}, "by_item": {"e0601": ["CMN"]}}
    saved = rig.call("PUT", "/paperwork/settings", settings)
    assert saved.status_code == 200, saved.text
    assert (
        saved.json()["by_item"] == {"E0601": ["CMN"]} and saved.json()["signed_window_days"] == 90
    )
    assert rig.call("PUT", "/paperwork/settings", {"by_type": {"CP": ["ZZZ"]}}).status_code in (
        400,
        422,
    )
    order_id = rig.order()
    needs = rig.call("GET", f"/{order_id}/paperwork/required").json()["needs"]
    assert [(n["kind"], n["item_code"], n["valid"]) for n in needs] == [
        ("RX", "", False),
        ("CMN", "E0601", False),
    ]
    made = rig.call("POST", f"/{order_id}/paperwork/sync").json()["papers"]
    assert [p["kind"] for p in made] == ["RX", "CMN"] and "legacy_id" not in made[0]
    paper = made[0]["id"]
    path = f"/{order_id}/paperwork/{paper}"
    asked = rig.call("POST", f"{path}/request", {"how": "fax"})
    assert asked.status_code == 200 and asked.json()["state"] == "requested"
    assert rig.call("POST", f"{path}/request", {"how": "pigeon"}).status_code in (400, 422)
    got = rig.call("POST", f"{path}/receive", {"document_id": str(DOCUMENT)})
    assert got.json()["state"] == "received"
    future = (NOW.date() + timedelta(days=1)).isoformat()
    assert rig.call("POST", f"{path}/sign", {"signed_on": future}).status_code in (400, 422)
    signed = rig.call(
        "POST", f"{path}/sign", {"signed_on": NOW.date().isoformat(), "length_of_need_months": 1}
    )
    assert signed.status_code == 200, signed.text
    assert signed.json()["valid_today"] and signed.json()["valid_until"] == "2026-12-26"
    expiring = rig.call("GET", "/paperwork/expiring").json()
    assert expiring["total"] == 1 and expiring["papers"][0]["id"] == paper
    renewed = rig.call("POST", f"{path}/recertify")
    assert renewed.json()["purpose"] == "recertification"
    assert rig.call("GET", "/paperwork/expiring").json()["total"] == 0
    history = rig.call("GET", f"{path}/history").json()["moves"]
    assert [m["action"] for m in history] == [
        "added",
        "requested",
        "received",
        "signed",
        "replaced",
    ]
    listed = rig.call("GET", f"/{order_id}/paperwork").json()["papers"]
    assert len(listed) == 3
    cmn = made[1]["id"]
    medical = rig.call(
        "PUT",
        f"/{order_id}/paperwork/{cmn}/medical",
        {"diagnoses": ["g47.33"], "answers": {"Hours a night": "7"}},
    )
    assert medical.json() == {"diagnoses": ["G47.33"], "answers": {"Hours a night": "7"}}
    assert rig.call("GET", f"/{order_id}/paperwork/{cmn}/medical").json()["diagnoses"] == ["G47.33"]
    rejected = rig.call("POST", f"/{order_id}/paperwork/{cmn}/reject", {"reason": "No"})
    assert rejected.status_code == 409
    assert rig.call("GET", f"/{order_id}/paperwork/{uuid4()}").status_code == 404
    assert rig.call("GET", f"/{uuid4()}/paperwork/{paper}").status_code == 404
    assert rig.call("DELETE", path).status_code == 405


def test_each_paperwork_route_needs_its_permission_and_the_persons_organization() -> None:
    rig = Rig()
    order_id = rig.order()
    made = rig.call("POST", f"/{order_id}/paperwork", {"kind": "RX"}).json()
    path = f"/{order_id}/paperwork/{made['id']}"
    rig.allowed["see"] = False
    for route in ("/paperwork/expiring", "/paperwork/settings", f"/{order_id}/paperwork", path):
        assert rig.call("GET", route).status_code == 403
    rig.allowed["see"] = True
    rig.allowed["change"] = False
    assert rig.call("POST", f"/{order_id}/paperwork", {"kind": "CMN"}).status_code == 403
    assert rig.call("POST", f"{path}/request", {"how": "fax"}).status_code == 403
    assert rig.call("PUT", "/paperwork/settings", {}).status_code == 403
    rig.allowed["medical_see"] = False
    assert rig.call("GET", f"{path}/medical").status_code == 403
    rig.allowed["medical_change"] = False
    assert rig.call("PUT", f"{path}/medical", {"diagnoses": []}).status_code == 403
    rig.app.dependency_overrides.pop(get_orders)
    assert rig.call("GET", "/paperwork/expiring", tenant_ids=str(OTHER)).status_code == 403
