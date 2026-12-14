"""Workflows over HTTP and through the hosts, with the records in memory: every module's
record kinds, the order workflow is exactly the table orders kept, every orders test passes
with its moves made by the runtime, an order's instance over HTTP (moved only by orders,
frozen, unfrozen), a draft changed, approved and retired, the permission each route needs,
a tenant in the path the person does not belong to, `legacy_id` never returned, and the
role defaults. All names and codes are invented."""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, cast
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import connect.modules.orders.tests.test_orders as order_tests
from connect.composition.workflows.wiring import (
    INTAKE_CASE,
    KINDS,
    MIRRORED_STAGES,
    ORDER_RECORD,
    OrderStatusFlow,
)
from connect.hosts.api.app import create_app
from connect.modules.intake.domain.workflow import CHECKS_STAGE, STAGES
from connect.modules.orders.application.ports import CHECK_NAMES, CheckSources
from connect.modules.orders.application.service import ItemDraft, OrderDraft, OrderService
from connect.modules.orders.domain.checks import ContactState
from connect.modules.orders.domain.lists import DEFAULT_LISTS
from connect.modules.orders.domain.orders import MOVES, REASON_NEEDED, STATUSES, is_reopen
from connect.modules.orders.tests.fakes import FakeContacts, FixedLists, MemoryOrderStore, Refuse
from connect.modules.workflows.api.dependencies import WorkflowsClient, get_workflows
from connect.modules.workflows.api.permissions import APPROVE, CHANGE, MOVE, SEE
from connect.modules.workflows.application.service import WorkflowService
from connect.modules.workflows.tests.fakes import MemoryWorkflowStore
from connect.platform.common.errors import ConflictError, PermissionDeniedError
from connect.platform.config.settings import Settings
from connect.platform.security.catalog import (
    ROLE_DEFAULTS,
    WORKFLOWS_APPROVE,
    WORKFLOWS_CHANGE,
    WORKFLOWS_MOVE,
    WORKFLOWS_SEE,
    Level,
)

TENANT = UUID("11111111-1111-4111-8111-111111111111")
OTHER = UUID("22222222-2222-4222-8222-222222222222")
USER = UUID("33333333-3333-4333-8333-333333333333")
PERSON = UUID("66666666-6666-4666-8666-666666666661")
NOW = datetime(2026, 11, 26, 15, 0, tzinfo=UTC)
BASE = f"/api/v1/tenants/{TENANT}/workflows"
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
        self.store = MemoryWorkflowStore()
        self.allowed = {"see": True, "change": True, "approve": True, "move": True}
        self.client = TestClient(self.app)
        self.service = WorkflowService(self.store, KINDS, now=lambda: NOW)
        self.orders = OrderService(
            MemoryOrderStore(),
            FixedLists(DEFAULT_LISTS),
            sources=CheckSources(
                contacts=FakeContacts({PERSON: ContactState(active=True, complete=True)})
            ),
            flow=OrderStatusFlow(self.service),
            now=lambda: NOW,
        )

        async def workflows() -> WorkflowsClient:
            return WorkflowsClient(tenant_id=TENANT, user_id=USER, workflows=self.service)

        def gate(name: str) -> Any:
            async def check() -> None:
                if not self.allowed[name]:
                    raise PermissionDeniedError(DENIED)

            return check

        self.app.dependency_overrides[get_workflows] = workflows
        for name, needs in (("see", SEE), ("change", CHANGE), ("approve", APPROVE), ("move", MOVE)):
            self.app.dependency_overrides[needs["dependencies"][0].dependency] = gate(name)

    def call(self, method: str, path: str, body: Any = None, **headers: str) -> Any:
        return self.client.request(method, BASE + path, json=body, headers=_headers(**headers))


def test_every_module_s_record_kinds_are_listed() -> None:
    rig = Rig()
    kinds = {k["record_type"]: k for k in rig.call("GET", "/kinds").json()["kinds"]}
    assert set(kinds) == {ORDER_RECORD, INTAKE_CASE}
    order = kinds[ORDER_RECORD]
    assert (order["owner"], order["fixed_stages"], order["owner_moves"]) == ("orders", True, True)
    assert order["checks"] == sorted(CHECK_NAMES)
    # GF11: the Configured checks stage is not mirrored, so installed definitions keep theirs.
    assert [s["key"] for s in kinds[INTAKE_CASE]["default_stages"]] == list(MIRRORED_STAGES)
    assert list(MIRRORED_STAGES) == [s for s in STAGES if s != CHECKS_STAGE]


def test_the_order_workflow_is_exactly_the_table_orders_kept() -> None:
    kind = next(k for k in KINDS if k.record_type == ORDER_RECORD)
    spec = kind.default
    assert [s.key for s in spec.stages] == list(STATUSES)
    assert {(m.from_stage, m.to_stage) for m in spec.moves} == {
        (start, end) for start in STATUSES for end in MOVES[start]
    }
    for move in spec.moves:
        start, end = cast(Any, move.from_stage), cast(Any, move.to_stage)
        assert move.reason_required == (end in REASON_NEEDED or is_reopen(start, end))
        assert move.by == frozenset({"person", "employee"}) and move.after is None
        assert move.checks == CHECK_NAMES
    intake = next(k for k in KINDS if k.record_type == INTAKE_CASE).default
    assert len(intake.moves) == len(MIRRORED_STAGES) * (len(MIRRORED_STAGES) - 1)


def _tests() -> list[Callable[[], Any]]:
    return [
        cast(Callable[[], Any], test)
        for name, test in vars(order_tests).items()
        if name.startswith("test_") and callable(test)
    ]


@pytest.mark.parametrize("test", _tests(), ids=lambda t: t.__name__)
async def test_every_orders_test_passes_with_the_runtime_making_the_moves(
    test: Callable[[], Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    made: list[tuple[order_tests.Rig, WorkflowService]] = []

    class RuntimeRig(order_tests.Rig):
        def __init__(self, *, reopen: Refuse | None = None) -> None:
            super().__init__(reopen=reopen)
            workflows = WorkflowService(MemoryWorkflowStore(), KINDS, now=lambda: order_tests.NOW)
            self.service = OrderService(
                self.store,
                FixedLists((*DEFAULT_LISTS, order_tests.PRICE_TYPES)),
                sources=CheckSources(self.contacts, self.coverage, self.documents, self.payers),
                reopen=reopen,
                flow=OrderStatusFlow(workflows),
                business=order_tests.OutboxBusinessEvents(self),
                now=lambda: order_tests.NOW,
            )
            made.append((self, workflows))

    monkeypatch.setattr(order_tests, "Rig", RuntimeRig)
    result = test()
    if inspect.isawaitable(result):
        await result
    # Every order the test made has its instance, at its status, with a line per move.
    for rig, workflows in made:
        for order in rig.store.orders.values():
            instance = await workflows.instance_of(order.tenant_id, ORDER_RECORD, order.id)
            assert instance.stage == order.status
            moves = await rig.service.history(order.tenant_id, order.id)
            lines = await workflows.moves(order.tenant_id, instance.id)
            assert [(m.from_status, m.to_status) for m in moves] == [
                (line.from_stage, line.to_stage) for line in lines
            ]


def test_an_order_is_moved_by_orders_frozen_and_unfrozen() -> None:
    rig = Rig()
    order = asyncio.run(
        rig.orders.add(
            TENANT, USER, OrderDraft(contact_id=PERSON, order_type="CP"), [ItemDraft("E0601")]
        )
    )
    found = rig.call("GET", f"/instances/by-record?record_type=order&record_id={order.id}")
    assert found.status_code == 200, found.text
    instance = found.json()
    assert (instance["stage"], instance["definition_version"], instance["source"]) == (
        "open",
        1,
        "owner",
    )
    assert "legacy_id" not in instance
    path = f"/instances/{instance['id']}"
    # An order moves on its own routes, never here.
    refused = rig.call("POST", f"{path}/move", {"to": "done"})
    assert refused.status_code == 409 and "moved by orders" in refused.text
    assert rig.call("POST", f"{path}/freeze", {"reason": ""}).status_code in (400, 422)
    assert rig.call("POST", f"{path}/freeze", {"reason": "Audit"}).json()["frozen"] is True
    with pytest.raises(ConflictError, match="frozen: Audit"):
        asyncio.run(rig.orders.move(TENANT, order.id, "done", by=USER))
    assert rig.call("POST", f"{path}/unfreeze", {"reason": "Done"}).json()["frozen"] is False
    moved = asyncio.run(rig.orders.move(TENANT, order.id, "on_hold", by=USER, reason="Wait"))
    assert moved.order.status == "on_hold"
    lines = rig.call("GET", f"{path}/history").json()["lines"]
    assert [(line["action"], line["to_stage"], line["origin"]) for line in lines] == [
        ("started", "open", "person"),
        ("frozen", "open", "person"),
        ("unfrozen", "open", "person"),
        ("moved", "on_hold", "person"),
    ]
    held = rig.call("GET", "/instances?record_type=order&stage=on_hold").json()
    assert held["total"] == 1 and held["instances"][0]["record_id"] == str(order.id)
    assert rig.call("GET", "/instances?record_type=order&stage=open").json()["total"] == 0
    assert rig.call("GET", f"/instances/{uuid4()}").status_code == 404


def test_a_draft_is_changed_approved_and_retired_with_its_history() -> None:
    rig = Rig()
    listed = rig.call("GET", "/definitions").json()
    assert listed["total"] == 2
    assert {d["record_type"]: d["source"] for d in listed["definitions"]} == {
        ORDER_RECORD: "default",
        INTAKE_CASE: "default",
    }
    assert all("legacy_id" not in d for d in listed["definitions"])
    current = rig.call("GET", "/definitions/current?record_type=order").json()
    made = rig.call("POST", "/definitions", {"record_type": "order", "name": "Orders"})
    assert made.status_code == 200, made.text
    draft = made.json()
    assert (draft["version"], draft["state"], draft["moves"]) == (2, "draft", current["moves"])
    path = f"/definitions/{draft['id']}"
    stages = [dict(s, label="Paused") if s["key"] == "on_hold" else s for s in draft["stages"]]
    moves = [m for m in draft["moves"] if (m["from_stage"], m["to_stage"]) != ("open", "on_hold")]
    changed = rig.call("PUT", path, {"stages": stages, "moves": moves})
    assert changed.status_code == 200, changed.text
    # The order statuses are fixed by orders.
    extra = [*stages, {"key": "shipped", "label": "Shipped", "order": 99, "kind": "working"}]
    assert rig.call("PUT", path, {"stages": extra, "moves": moves}).status_code in (400, 422)
    approved = rig.call("POST", f"{path}/approve", {"note": "Fewer moves"})
    assert approved.status_code == 200 and approved.json()["state"] == "approved"
    old = rig.call("GET", f"/definitions/{current['id']}").json()
    assert (old["state"], old["retire_reason"]) == ("retired", "replaced by version 2")
    versions = rig.call("GET", f"{path}/versions").json()["versions"]
    assert [v["version"] for v in versions] == [1, 2]
    history = rig.call("GET", f"{path}/history").json()["lines"]
    assert [line["action"] for line in history] == ["created", "changed", "approved"]
    # The approved version is never retired: approving another replaces it.
    refused = rig.call("POST", f"{path}/retire", {"reason": "Not wanted"})
    assert refused.status_code == 409
    order = asyncio.run(rig.orders.add(TENANT, USER, OrderDraft(contact_id=PERSON)))
    with pytest.raises(ConflictError, match="open cannot be made paused"):
        asyncio.run(rig.orders.move(TENANT, order.id, "on_hold", by=USER, reason="Wait"))
    refused = rig.call("POST", f"{path}/retire", {"reason": "Not wanted"})
    assert refused.status_code == 409 and "1 order still sits" in refused.text
    assert rig.call("GET", f"/definitions/{uuid4()}").status_code == 404
    assert rig.call("DELETE", path).status_code == 405


def test_each_route_needs_its_permission_and_the_persons_organization() -> None:
    rig = Rig()
    current = asyncio.run(rig.service.current(TENANT, "order"))
    rig.allowed["see"] = False
    assert rig.call("GET", "/kinds").status_code == 403
    assert rig.call("GET", "/definitions").status_code == 403
    assert rig.call("GET", f"/definitions/{current.id}").status_code == 403
    assert rig.call("GET", "/instances?record_type=order").status_code == 403
    rig.allowed["see"] = True
    rig.allowed["change"] = False
    assert rig.call("POST", "/definitions", {"record_type": "order"}).status_code == 403
    assert rig.call("PUT", f"/definitions/{current.id}", {}).status_code == 403
    rig.allowed["approve"] = False
    assert rig.call("POST", f"/definitions/{current.id}/approve", {}).status_code == 403
    assert rig.call("POST", f"/definitions/{current.id}/retire", {}).status_code == 403
    rig.allowed["move"] = False
    some = f"/instances/{uuid4()}"
    for action in ("move", "freeze", "unfreeze"):
        body = {"to": "done"} if action == "move" else {"reason": "x"}
        assert rig.call("POST", f"{some}/{action}", body).status_code == 403
    rig.app.dependency_overrides.pop(get_workflows)
    assert rig.call("GET", "/kinds", tenant_ids=str(OTHER)).status_code == 403


def test_members_see_and_move_and_administrators_change_and_approve() -> None:
    member = ROLE_DEFAULTS["member"]
    assert member[WORKFLOWS_SEE] == Level.READ and member[WORKFLOWS_MOVE] == Level.WRITE
    assert member[WORKFLOWS_CHANGE] == Level.DENY and member[WORKFLOWS_APPROVE] == Level.DENY
    for role in ("owner", "admin"):
        assert all(
            ROLE_DEFAULTS[role][code] == Level.WRITE
            for code in (WORKFLOWS_SEE, WORKFLOWS_CHANGE, WORKFLOWS_APPROVE, WORKFLOWS_MOVE)
        )
