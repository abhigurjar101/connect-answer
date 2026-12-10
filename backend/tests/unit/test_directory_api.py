"""The directory over HTTP, with the entries in memory: the people and places routes, the
permission each needs, a tenant in the path the person does not belong to, and Intake's
old routes using the same records. The real permission check against the organization's
database is in `integration/test_directory_db.py`. All names and numbers are invented."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import FastAPI
from fastapi.testclient import TestClient

from connect.hosts.api.app import create_app
from connect.modules.directory.api.dependencies import DirectoryClient, get_directory
from connect.modules.directory.api.permissions import CHANGE, SEE
from connect.modules.directory.api.routes import DirectoryPersonBody
from connect.modules.directory.application.groups import GroupService
from connect.modules.directory.application.registry import RegistryService
from connect.modules.directory.application.service import DirectoryService
from connect.modules.directory.domain.lists import DEFAULT_LISTS
from connect.modules.directory.tests.fakes import FixedLists, MemoryDirectoryStore, MemoryGroupStore
from connect.platform.common.errors import PermissionDeniedError
from connect.platform.config.settings import Settings

TENANT = UUID("11111111-1111-4111-8111-111111111111")
OTHER = UUID("22222222-2222-4222-8222-222222222222")
USER = UUID("33333333-3333-4333-8333-333333333333")
BASE = f"/api/v1/tenants/{TENANT}/directory"
PAT = {"first_name": "Pat", "last_name": "Exampleson", "credential": "MD", "npi": "1999999984"}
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
        self.store = MemoryDirectoryStore()
        self.may_see = True
        self.may_change = True
        self.client = TestClient(self.app)

    def in_memory(self) -> Rig:
        service = DirectoryService(self.store, FixedLists(DEFAULT_LISTS))

        async def directory() -> DirectoryClient:
            return DirectoryClient(
                tenant_id=TENANT,
                user_id=USER,
                service=service,
                groups=GroupService(service, MemoryGroupStore()),
                registry=RegistryService(service, search=None, enrollment=None),
            )

        async def see() -> None:
            if not self.may_see:
                raise PermissionDeniedError(DENIED)

        async def change() -> None:
            if not self.may_change:
                raise PermissionDeniedError(DENIED)

        self.app.dependency_overrides[get_directory] = directory
        self.app.dependency_overrides[SEE["dependencies"][0].dependency] = see
        self.app.dependency_overrides[CHANGE["dependencies"][0].dependency] = change
        return self

    def call(self, method: str, path: str, body: Any = None, **headers: str) -> Any:
        return self.client.request(method, BASE + path, json=body, headers=_headers(**headers))


def test_people_are_added_found_changed_deactivated_and_reactivated() -> None:
    rig = Rig().in_memory()
    created = rig.call("POST", "/people", {**PAT, "fax": "(555) 010-0199"})
    assert created.status_code == 200, created.text
    person = created.json()
    assert (person["fax"], person["source"], person["label"]) == (
        "5550100199",
        "person",
        "Pat Exampleson, MD (NPI 1999999984)",
    )
    # The old Doctor screen shows the loader's legacy id read-only; a person never sets it.
    assert person["legacy_id"] is None and "tenant_id" not in person
    assert "legacy_id" not in DirectoryPersonBody.model_fields
    again = rig.call("POST", "/people", {**PAT, "first_name": "Other"})
    assert again.status_code == 409 and "is already in your directory" in again.text
    bad = rig.call("POST", "/people", {**PAT, "npi": "1234567890"})
    assert bad.status_code == 400 and "check digit" in bad.text

    found = rig.call("GET", "/people?q=examp").json()
    assert found["total"] == 1 and found["people"][0]["id"] == person["id"]
    assert rig.call("GET", f"/people/{person['id']}").json()["npi"] == "1999999984"
    assert rig.call("GET", f"/people/{UUID(int=5)}").status_code == 404
    changed = rig.call("PUT", f"/people/{person['id']}", {**PAT, "city": "Faketown"})
    assert changed.json()["city"] == "Faketown"
    assert rig.call("POST", f"/people/{person['id']}/deactivate").json()["active"] is False
    assert rig.call("GET", "/people").json()["total"] == 0
    assert rig.call("GET", "/people?inactive=true").json()["total"] == 1
    assert rig.call("POST", f"/people/{person['id']}/reactivate").json()["active"] is True
    assert len(rig.store.people_rows) == 1


def test_places_have_the_same_routes() -> None:
    rig = Rig().in_memory()
    created = rig.call("POST", "/places", {"name": "Sample Sleep Center", "kind": "SLEEP"})
    assert created.status_code == 200, created.text
    place = created.json()
    assert place["label"] == "Sample Sleep Center"
    wrong = rig.call("POST", "/places", {"name": "Other", "kind": "NOPE"})
    assert wrong.status_code == 400
    assert rig.call("GET", "/places?q=sleep").json()["total"] == 1
    assert rig.call("GET", f"/places/{place['id']}").json()["kind"] == "SLEEP"
    renamed = rig.call("PUT", f"/places/{place['id']}", {"name": "Sample Sleep Lab"})
    assert renamed.json()["name"] == "Sample Sleep Lab"
    assert rig.call("POST", f"/places/{place['id']}/deactivate").json()["active"] is False
    assert rig.call("GET", "/places").json()["total"] == 0
    assert rig.call("POST", f"/places/{place['id']}/reactivate").json()["active"] is True


def test_without_the_permission_nothing_is_seen_or_changed() -> None:
    rig = Rig().in_memory()
    rig.may_change = False
    for method, path, body in (
        ("POST", "/people", PAT),
        ("PUT", f"/people/{UUID(int=1)}", PAT),
        ("POST", f"/people/{UUID(int=1)}/deactivate", None),
        ("POST", f"/people/{UUID(int=1)}/reactivate", None),
        ("POST", "/places", {"name": "Sample Sleep Center"}),
        ("PUT", f"/places/{UUID(int=1)}", {"name": "Sample Sleep Center"}),
        ("POST", f"/places/{UUID(int=1)}/deactivate", None),
        ("POST", f"/places/{UUID(int=1)}/reactivate", None),
    ):
        refused = rig.call(method, path, body)
        assert refused.status_code == 403, (method, path, refused.text)
        assert refused.json()["error"]["code"] == "permission_denied"
    assert rig.store.people_rows == {} and rig.store.place_rows == {}
    # Looking needs only `directory.see`.
    assert rig.call("GET", "/people").status_code == 200
    rig.may_see = False
    for path in ("/people", f"/people/{UUID(int=1)}", "/places", f"/places/{UUID(int=1)}"):
        assert rig.call("GET", path).status_code == 403, path


def test_a_tenant_the_person_does_not_belong_to_is_refused() -> None:
    # The real dependencies: refused before any database is opened.
    rig = Rig()
    for method, path, body in (
        ("GET", "/people", None),
        ("GET", f"/people/{UUID(int=1)}", None),
        ("POST", "/people", PAT),
        ("PUT", f"/people/{UUID(int=1)}", PAT),
        ("POST", f"/people/{UUID(int=1)}/deactivate", None),
        ("GET", "/places", None),
        ("POST", "/places", {"name": "Sample Sleep Center"}),
        ("POST", f"/places/{UUID(int=1)}/reactivate", None),
    ):
        answer = rig.call(method, path, body, tenant_ids=str(OTHER))
        assert answer.status_code == 403, (method, path, answer.text)
        assert answer.json()["error"]["code"] == "permission_denied"
