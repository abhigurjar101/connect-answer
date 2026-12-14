"""The lists of values over HTTP, with the client's values in memory: the four routes, the
permission a change needs, and a tenant in the path the person does not belong to. The
real permission check against the organization's database is in
`integration/test_reference_db.py`. All lists and values are invented."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import FastAPI
from fastapi.testclient import TestClient

from connect.composition.reference.wiring import list_registry
from connect.hosts.api.app import create_app
from connect.modules.reference.api.dependencies import get_reference_lists
from connect.modules.reference.api.permissions import CHANGE_LISTS
from connect.modules.reference.application.lists import ReferenceLists
from connect.modules.reference.tests.fakes import MemoryListStore
from connect.platform.common.errors import PermissionDeniedError
from connect.platform.config.settings import Settings

TENANT = UUID("11111111-1111-4111-8111-111111111111")
OTHER = UUID("22222222-2222-4222-8222-222222222222")
USER = UUID("33333333-3333-4333-8333-333333333333")
BASE = f"/api/v1/tenants/{TENANT}/reference/lists"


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
        self.store = MemoryListStore()
        self.may_change = True
        self.client = TestClient(self.app)

    def in_memory(self) -> Rig:
        async def lists() -> ReferenceLists:
            return ReferenceLists(self.store, list_registry())

        async def change() -> None:
            if not self.may_change:
                raise PermissionDeniedError(
                    "your permissions in this organization do not allow this"
                )

        self.app.dependency_overrides[get_reference_lists] = lists
        self.app.dependency_overrides[CHANGE_LISTS["dependencies"][0].dependency] = change
        return self

    def call(self, method: str, path: str = "", body: Any = None, **headers: str) -> Any:
        return self.client.request(method, BASE + path, json=body, headers=_headers(**headers))


def test_any_member_sees_every_list_and_one_list() -> None:
    rig = Rig().in_memory()
    every = rig.call("GET")
    assert every.status_code == 200, every.text
    keys = [(item["owner"], item["key"]) for item in every.json()["lists"]]
    assert ("intake", "gender") in keys and len(keys) == len(set(keys))
    assert rig.call("GET", "?owner=nobody").json() == {"lists": []}
    gender = rig.call("GET", "/intake/gender").json()
    assert gender["changed"] is False and gender["editable"] is True
    assert [o["code"] for o in gender["options"]] == ["M", "F", "O"]
    assert gender["note"] == "Carried over from the existing Connect Answer."
    assert rig.call("GET", "/intake/no_such_list").status_code == 404


def test_a_list_is_changed_and_reset_with_the_permission() -> None:
    rig = Rig().in_memory()
    saved = rig.call("PUT", "/intake/gender", {"options": [{"code": " M ", "label": "Man"}]})
    assert saved.status_code == 200, saved.text
    assert saved.json()["changed"] is True
    assert saved.json()["options"] == [{"code": "M", "label": "Man", "active": True}]
    assert list(rig.store.rows) == [(TENANT, "intake", "gender")]
    twice = rig.call("PUT", "/intake/gender", {"options": [{"code": "M", "label": "a"}] * 2})
    assert twice.status_code == 400 and twice.json()["error"]["code"] == "validation_error"
    reset = rig.call("DELETE", "/intake/gender")
    assert reset.status_code == 200 and reset.json()["changed"] is False
    assert rig.store.rows == {}


def test_without_the_permission_a_list_is_not_changed() -> None:
    rig = Rig().in_memory()
    rig.may_change = False
    refused = rig.call("PUT", "/intake/gender", {"options": [{"code": "M", "label": "Man"}]})
    assert refused.status_code == 403
    assert refused.json()["error"]["code"] == "permission_denied"
    assert rig.call("DELETE", "/intake/gender").status_code == 403
    assert rig.store.rows == {}
    # Looking needs no permission.
    assert rig.call("GET", "/intake/gender").status_code == 200


def test_a_tenant_the_person_does_not_belong_to_is_refused() -> None:
    # The real dependencies: refused before any database is opened.
    rig = Rig()
    for method, path, body in (
        ("GET", "", None),
        ("GET", "/intake/gender", None),
        ("PUT", "/intake/gender", {"options": []}),
        ("DELETE", "/intake/gender", None),
    ):
        answer = rig.call(method, path, body, tenant_ids=str(OTHER))
        assert answer.status_code == 403, (method, path, answer.text)
        assert answer.json()["error"]["code"] == "permission_denied"


def test_the_intake_view_shows_every_list_intake_shows_in_its_order_and_groups() -> None:
    from connect.modules.intake.domain.lists import DEFAULT_LISTS as INTAKE_LISTS
    from connect.modules.intake.domain.lists import GROUPS

    rig = Rig().in_memory()
    view = rig.client.get(f"/api/v1/tenants/{TENANT}/reference/views/intake", headers=_headers())
    assert view.status_code == 200, view.text
    found = view.json()
    assert found["groups"] == list(GROUPS)
    assert [(item["owner"], item["key"]) for item in found["lists"]] == [
        (item.owner, item.key) for item in INTAKE_LISTS
    ]
    gender = next(item for item in found["lists"] if item["key"] == "gender")
    assert gender["changed"] is False and [o["code"] for o in gender["options"]] == ["M", "F", "O"]
    # A list of another owner is changed by its own owner and key, and the view shows it.
    owner = next(item["owner"] for item in found["lists"] if item["key"] == "note_type")
    saved = rig.call(
        "PUT", f"/{owner}/note_type", {"options": [{"code": "GEN", "label": "General"}]}
    )
    assert saved.status_code == 200, saved.text
    again = rig.client.get(f"/api/v1/tenants/{TENANT}/reference/views/intake", headers=_headers())
    note_type = next(item for item in again.json()["lists"] if item["key"] == "note_type")
    assert note_type["changed"] is True and note_type["owner"] == "workqueue"
    missing = rig.client.get(
        f"/api/v1/tenants/{TENANT}/reference/views/nothing", headers=_headers()
    )
    assert missing.status_code == 404
    other = Rig().client.get(
        f"/api/v1/tenants/{TENANT}/reference/views/intake", headers=_headers(str(OTHER))
    )
    assert other.status_code == 403


def test_the_calendar_cancel_and_event_reason_lists_are_offered() -> None:
    registry = list_registry()
    cancel = registry.get("scheduling", "cancel_reason")
    event = registry.get("scheduling", "event_reason")
    assert cancel is not None and any(o.code == "PATREQ" for o in cancel.options)
    assert event is not None and any(o.code == "VAC" for o in event.options)
