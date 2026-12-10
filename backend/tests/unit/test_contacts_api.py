"""Contacts over HTTP, with the contacts in memory: the routes, the duplicate check on add,
links, merging, the patient profile, the permission each route needs, and a tenant in the
path the person does not belong to. The real permission check against the organization's
database is in `integration/test_contacts_db.py`. All names and numbers are invented."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import FastAPI
from fastapi.testclient import TestClient

from connect.hosts.api.app import create_app
from connect.modules.contacts.api.dependencies import ContactsClient, get_contacts
from connect.modules.contacts.api.permissions import (
    CHANGE,
    CHANGE_PROFILE,
    MERGE,
    SEE,
    SEE_PROFILE,
)
from connect.modules.contacts.application.contacts import ContactService
from connect.modules.contacts.application.profiles import PatientProfileService
from connect.modules.contacts.application.record import ContactRecordService
from connect.modules.contacts.application.record_ports import RecordPorts
from connect.modules.contacts.domain.lists import DEFAULT_LISTS
from connect.modules.contacts.tests.fakes import FixedLists, MemoryContactStore, MemoryProfileStore
from connect.modules.intake.domain.lists import DEFAULT_LISTS as INTAKE_LISTS
from connect.platform.common.errors import PermissionDeniedError
from connect.platform.config.settings import Settings

TENANT = UUID("11111111-1111-4111-8111-111111111111")
OTHER = UUID("22222222-2222-4222-8222-222222222222")
USER = UUID("33333333-3333-4333-8333-333333333333")
BASE = f"/api/v1/tenants/{TENANT}/contacts"
TESTA = {"first_name": "Testa", "last_name": "Sampleton", "dob": "01/02/1950", "gender": "F"}
DENIED = "your permissions in this organization do not allow this"
GUARDS = {"see": SEE, "change": CHANGE, "merge": MERGE, "profile": SEE_PROFILE}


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
        self.store = MemoryContactStore()
        self.profile_store = MemoryProfileStore()
        self.denied: set[str] = set()
        self.client = TestClient(self.app)

    def in_memory(self) -> Rig:
        lists = FixedLists((*DEFAULT_LISTS, *INTAKE_LISTS))
        contacts = ContactService(self.store, lists, profiles=self.profile_store)
        profiles = PatientProfileService(self.profile_store, self.store, lists)
        record = ContactRecordService(
            contacts, self.store, RecordPorts(), profiles=self.profile_store
        )

        async def _may(code: str) -> bool:
            return code not in self.denied

        async def client() -> ContactsClient:
            return ContactsClient(TENANT, USER, contacts, profiles, record, _may)

        self.app.dependency_overrides[get_contacts] = client
        for name, guard in (*GUARDS.items(), ("profile_change", CHANGE_PROFILE)):
            self.app.dependency_overrides[guard["dependencies"][0].dependency] = self._guard(name)
        return self

    def _guard(self, name: str) -> Any:
        async def check() -> None:
            if name in self.denied:
                raise PermissionDeniedError(DENIED)

        return check

    def call(self, method: str, path: str, body: Any = None, **headers: str) -> Any:
        return self.client.request(method, BASE + path, json=body, headers=_headers(**headers))


def test_contacts_are_added_once_found_changed_linked_and_merged() -> None:
    rig = Rig().in_memory()
    added = rig.call("POST", "", {**TESTA, "mobile": "(555) 010-0199"})
    assert added.status_code == 200, added.text
    testa = added.json()["contact"]
    assert (testa["dob"], testa["mobile"], testa["source"]) == (
        "1950-01-02",
        "5550100199",
        "person",
    )
    for hidden in ("legacy_id", "tenant_id", "merged_into"):
        assert hidden not in testa
    again = rig.call("POST", "", TESTA).json()
    assert again["contact"] is None and [d["id"] for d in again["duplicates"]] == [testa["id"]]
    twin = rig.call("POST", "", {**TESTA, "allow_duplicate": True}).json()["contact"]
    riley = rig.call("POST", "", {"first_name": "Riley", "last_name": "Fixture"}).json()["contact"]

    found = rig.call("GET", "?q=sampleton 1950-01-02").json()
    assert found["total"] == 2
    one = rig.call("GET", f"/{testa['id']}").json()
    assert {k: one["consent"][k] for k in ("text", "call", "email", "call_written")} == {
        "text": False,
        "call": False,
        "email": False,
        "call_written": False,
    }
    changed = rig.call("PUT", f"/{testa['id']}", {**TESTA, "email": "t@example.test"})
    assert changed.json()["email"] == "t@example.test"
    assert rig.call("POST", "", {**TESTA, "dob": "2099-01-01"}).status_code == 400

    link = rig.call(
        "POST", f"/{twin['id']}/links", {"linked_contact_id": riley["id"], "kind": "GU"}
    )
    assert link.status_code == 200, link.text
    assert rig.call("GET", f"/{riley['id']}/links").json()["links"][0]["kind"] == "GU"
    profile = rig.call("PUT", f"/{twin['id']}/patient-profile", {"weight_lbs": 180})
    assert profile.status_code == 200, profile.text

    merged = rig.call("POST", f"/{testa['id']}/merge", {"merged_id": twin["id"]})
    assert merged.status_code == 200, merged.text
    assert rig.call("GET", f"/{twin['id']}").json()["id"] == testa["id"]
    assert rig.call("GET", f"/{testa['id']}/links").json()["links"][0]["contact_id"] == testa["id"]
    assert rig.call("GET", f"/{testa['id']}/patient-profile").json()["weight_lbs"] == 180
    [merge] = rig.call("GET", f"/{testa['id']}/merges").json()["merges"]
    assert (merge["kept_id"], merge["merged_id"]) == (testa["id"], twin["id"])
    assert rig.call("POST", f"/{riley['id']}/merge", {"merged_id": twin["id"]}).status_code == 409
    assert rig.call("GET", "?q=sampleton").json()["total"] == 1
    assert rig.call("POST", f"/{riley['id']}/deactivate").json()["active"] is False
    assert rig.call("GET", f"/{riley['id']}/patient-profile").status_code == 404


def test_each_route_asks_for_its_permission() -> None:
    rig = Rig().in_memory()
    contact = UUID(int=1)
    routes = {
        "see": [
            ("GET", "", None),
            ("GET", f"/{contact}", None),
            ("GET", f"/{contact}/links", None),
        ],
        "change": [
            ("POST", "", TESTA),
            ("PUT", f"/{contact}", TESTA),
            ("POST", f"/{contact}/deactivate", None),
            ("POST", f"/{contact}/links", {"linked_contact_id": str(contact), "kind": "GU"}),
            ("DELETE", f"/{contact}/links/{contact}", None),
        ],
        "merge": [("POST", f"/{contact}/merge", {"merged_id": str(contact)})],
        "profile": [("GET", f"/{contact}/patient-profile", None)],
        "profile_change": [("PUT", f"/{contact}/patient-profile", {})],
    }
    for name, calls in routes.items():
        rig.denied = {name}
        for method, path, body in calls:
            refused = rig.call(method, path, body)
            assert refused.status_code == 403, (name, method, path, refused.text)
    assert rig.store.rows == {}


def test_a_tenant_the_person_does_not_belong_to_is_refused() -> None:
    rig = Rig()
    for method, path, body in (
        ("GET", "", None),
        ("POST", "", TESTA),
        ("GET", f"/{UUID(int=1)}/patient-profile", None),
        ("POST", f"/{UUID(int=1)}/merge", {"merged_id": str(UUID(int=2))}),
    ):
        answer = rig.call(method, path, body, tenant_ids=str(OTHER))
        assert answer.status_code == 403, (method, path, answer.text)
