"""The work queue over HTTP, with the records in memory: the routes, the permission each
needs, a tenant in the path the person does not belong to, an id that is not the
organization's, `legacy_id` never returned, nothing deleted; and Intake's note lists still
show where they were. All names are invented."""

from __future__ import annotations

import asyncio
from typing import Any
from uuid import UUID, uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from connect.hosts.api.app import create_app
from connect.modules.intake.domain.lists import DEFAULT_LISTS as INTAKE_LISTS
from connect.modules.workqueue.api.dependencies import WorkQueueClient, get_workqueue
from connect.modules.workqueue.api.permissions import CHANGE, SEE
from connect.modules.workqueue.application.service import WorkQueueService
from connect.modules.workqueue.domain.lists import DEFAULT_LISTS
from connect.modules.workqueue.domain.work import Item
from connect.modules.workqueue.tests.fakes import FixedLists, FixedMembers, MemoryWorkStore
from connect.platform.common.errors import PermissionDeniedError
from connect.platform.common.time import utcnow
from connect.platform.config.settings import Settings

TENANT = UUID("11111111-1111-4111-8111-111111111111")
OTHER = UUID("22222222-2222-4222-8222-222222222222")
USER = UUID("33333333-3333-4333-8333-333333333333")
RECORD = UUID("77777777-7777-4777-8777-777777777771")
BASE = f"/api/v1/tenants/{TENANT}/workqueue"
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
        self.store = MemoryWorkStore()
        self.allowed = {"see": True, "change": True}
        self.client = TestClient(self.app)
        self.service = WorkQueueService(
            self.store,
            FixedLists(DEFAULT_LISTS),
            FixedMembers({USER: "member"}),
            self_settling=("intake",),
        )

        async def work() -> WorkQueueClient:
            return WorkQueueClient(tenant_id=TENANT, user_id=USER, work=self.service)

        def gate(name: str) -> Any:
            async def check() -> None:
                if not self.allowed[name]:
                    raise PermissionDeniedError(DENIED)

            return check

        self.app.dependency_overrides[get_workqueue] = work
        self.app.dependency_overrides[SEE["dependencies"][0].dependency] = gate("see")
        self.app.dependency_overrides[CHANGE["dependencies"][0].dependency] = gate("change")

    def call(self, method: str, path: str, body: Any = None, **headers: str) -> Any:
        return self.client.request(method, BASE + path, json=body, headers=_headers(**headers))


def test_notes_tasks_and_items_over_http() -> None:
    rig = Rig()
    note = rig.call(
        "POST",
        "/notes",
        {"record_type": "order", "record_id": str(RECORD), "text": "Called", "kind": "GEN"},
    )
    assert note.status_code == 200, note.text
    note_id = note.json()["id"]
    assert "legacy_id" not in note.json()
    assert rig.call("PUT", f"/notes/{note_id}", {"text": "Called twice"}).json()["text"] == (
        "Called twice"
    )
    assert rig.call("POST", f"/notes/{note_id}/pin").json()["pinned"] is True
    listed = rig.call("GET", f"/notes?record_type=order&record_id={RECORD}").json()
    assert listed["total"] == 1
    assert rig.call("DELETE", f"/notes/{note_id}").status_code == 405

    task = rig.call(
        "POST",
        "/tasks",
        {
            "title": "Call the doctor",
            "record_type": "order",
            "record_id": str(RECORD),
            "due_on": "2020-01-02",
        },
    ).json()
    assert task["overdue"] is True and task["status"] == "open"
    assert rig.call("POST", f"/tasks/{task['id']}/assign", {"assigned_to": str(USER)}).json()[
        "assigned_to"
    ] == str(USER)
    assert rig.call("GET", "/tasks?view=mine").json()["total"] == 1
    assert rig.call("GET", "/tasks?view=overdue").json()["total"] == 1
    done = rig.call("POST", f"/tasks/{task['id']}/complete").json()
    assert done["status"] == "done" and done["overdue"] is False
    assert rig.call("POST", f"/tasks/{task['id']}/cancel", {"reason": "x"}).status_code == 409
    assert (
        rig.call("POST", f"/tasks/{task['id']}/reopen", {"reason": "Not reached"}).json()["status"]
        == "open"
    )
    history = rig.call("GET", f"/tasks/{task['id']}/history").json()["events"]
    assert [e["action"] for e in history] == ["added", "assigned", "done", "reopened"]

    intake = Item(
        id=uuid4(),
        tenant_id=TENANT,
        kind="which_order",
        record_type="intake_case",
        record_id=RECORD,
        summary="Which order is this fax for?",
        raised_by="order_processor",
        raised_by_module="intake",
        opened_at=utcnow(),
        details=[],
    )
    asyncio.run(rig.service.raise_item(intake))
    items = rig.call("GET", "/items").json()
    assert items["total"] == 1 and items["counts"]["by_kind"] == {"which_order": 1}
    assert items["items"][0]["seen"] is False
    assert rig.call("POST", f"/items/{intake.id}/seen").json()["seen"] is True
    assert rig.call("GET", "/items").json()["items"][0]["seen"] is True
    refused = rig.call("POST", f"/items/{intake.id}/close", {"resolution": "Done"})
    assert refused.status_code == 409
    assert rig.call("POST", f"/items/{uuid4()}/seen").status_code == 404


def test_each_route_needs_its_permission_and_the_persons_organization() -> None:
    rig = Rig()
    rig.allowed["see"] = False
    assert rig.call("GET", "/items").status_code == 403
    assert rig.call("GET", "/tasks").status_code == 403
    rig.allowed["see"] = True
    rig.allowed["change"] = False
    body = {"title": "x", "record_type": "order", "record_id": str(RECORD)}
    assert rig.call("POST", "/tasks", body).status_code == 403
    rig.app.dependency_overrides.pop(get_workqueue)
    assert rig.call("GET", "/items", tenant_ids=str(OTHER)).status_code == 403


def test_intake_still_shows_the_note_lists_where_they_were() -> None:
    keys = [item.key for item in INTAKE_LISTS]
    assert keys.index("workflow_status") + 1 == keys.index("note_type")
    assert keys.index("note_severity") + 1 == keys.index("authorization_status")
    owners = {item.key: item.owner for item in INTAKE_LISTS}
    assert {owners[k] for k in ("note_type", "note_reason", "note_status", "note_severity")} == {
        "workqueue"
    }


def test_a_note_for_someone_by_a_date_is_closed_and_an_item_is_taken_over_http() -> None:
    rig = Rig()
    body = {
        "record_type": "intake_case",
        "record_id": str(RECORD),
        "text": "Ask for the chart notes",
        "assigned_to": str(USER),
        "needed_by": "2026-12-03",
    }
    note = rig.call("POST", "/notes", body).json()
    assert (note["assigned_to"], note["needed_by"], note["state"]) == (
        str(USER),
        "2026-12-03",
        "open",
    )
    # A member gives a note to nobody else.
    given = rig.call("POST", "/notes", {**body, "assigned_to": str(uuid4())})
    assert given.status_code == 403 and given.json()["error"]["code"] == "permission_denied"
    closed = rig.call("POST", f"/notes/{note['id']}/close").json()
    assert closed["state"] == "closed" and closed["closed_by"] == str(USER)
    assert rig.call("POST", f"/notes/{uuid4()}/close").status_code == 404

    item = Item(
        id=uuid4(),
        tenant_id=TENANT,
        kind="which_order",
        record_type="intake_case",
        record_id=RECORD,
        summary="Which order is this fax for?",
        raised_by="order_processor",
        raised_by_module="intake",
        opened_at=utcnow(),
        details=[],
    )
    asyncio.run(rig.service.raise_item(item))
    taken = rig.call("POST", f"/items/{item.id}/assign", {"assigned_to": str(USER)}).json()
    assert (taken["assigned_to"], taken["state"]) == (str(USER), "open")
    assert rig.call("POST", f"/items/{item.id}/assign", {}).json()["assigned_to"] is None

    rig.allowed["change"] = False
    assert rig.call("POST", f"/notes/{note['id']}/close").status_code == 403
    assert rig.call("POST", f"/items/{item.id}/assign", {}).status_code == 403
