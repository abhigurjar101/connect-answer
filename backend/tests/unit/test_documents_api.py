"""Documents over HTTP, with the records and files in memory: the routes, the permission
each needs, a tenant in the path the person does not belong to, a document id that is not
the organization's, and that `legacy_id` and the storage key are never returned; and
Intake's document lists still show where they were. All names and numbers are
invented."""

from __future__ import annotations

import base64
from typing import Any
from uuid import UUID

from fastapi import FastAPI
from fastapi.testclient import TestClient

from connect.hosts.api.app import create_app
from connect.modules.documents.api.dependencies import DocumentsClient, get_documents
from connect.modules.documents.api.permissions import CHANGE, SEE
from connect.modules.documents.application.service import DocumentService
from connect.modules.documents.domain.lists import DEFAULT_LISTS
from connect.modules.documents.tests.fakes import FixedLists, MemoryDocumentStore, MemoryFileStore
from connect.modules.intake.domain.lists import DEFAULT_LISTS as INTAKE_LISTS
from connect.platform.common.errors import PermissionDeniedError
from connect.platform.config.settings import Settings

TENANT = UUID("11111111-1111-4111-8111-111111111111")
OTHER = UUID("22222222-2222-4222-8222-222222222222")
USER = UUID("33333333-3333-4333-8333-333333333333")
PERSON = UUID("66666666-6666-4666-8666-666666666661")
BASE = f"/api/v1/tenants/{TENANT}/documents"
DENIED = "your permissions in this organization do not allow this"
PDF = b"%PDF-1.4 sample"
UPLOAD = {
    "owner_type": "contact",
    "owner_id": str(PERSON),
    "kind": "IC",
    "title": "Insurance card",
    "content_type": "application/pdf",
    "data": base64.b64encode(PDF).decode("ascii"),
}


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
        self.store = MemoryDocumentStore()
        self.files = MemoryFileStore()
        self.allowed = {"see": True, "change": True}
        self.client = TestClient(self.app)

    def in_memory(self) -> Rig:
        service = DocumentService(self.store, self.files, FixedLists(DEFAULT_LISTS))

        async def documents() -> DocumentsClient:
            return DocumentsClient(tenant_id=TENANT, user_id=USER, documents=service)

        def gate(name: str) -> Any:
            async def check() -> None:
                if not self.allowed[name]:
                    raise PermissionDeniedError(DENIED)

            return check

        self.app.dependency_overrides[get_documents] = documents
        self.app.dependency_overrides[SEE["dependencies"][0].dependency] = gate("see")
        self.app.dependency_overrides[CHANGE["dependencies"][0].dependency] = gate("change")
        return self

    def call(self, method: str, path: str, body: Any = None, **headers: str) -> Any:
        return self.client.request(method, BASE + path, json=body, headers=_headers(**headers))


def test_a_document_is_uploaded_found_downloaded_changed_linked_and_deactivated() -> None:
    rig = Rig().in_memory()
    added = rig.call("POST", "", UPLOAD)
    assert added.status_code == 200, added.text
    document = added.json()
    assert "legacy_id" not in document and "storage_key" not in document
    assert (document["size_bytes"], document["source"]) == (len(PDF), "person")
    doc_id = document["id"]
    listed = rig.call("GET", f"?owner_type=contact&owner_id={PERSON}").json()
    assert listed["total"] == 1
    file = rig.call("GET", f"/{doc_id}/download").json()
    assert (base64.b64decode(file["data"]), file["file_name"]) == (PDF, "Insurance-card.pdf")
    bad = rig.call("POST", "", {**UPLOAD, "data": "not base64!"})
    assert bad.status_code == 400
    changed = rig.call("PUT", f"/{doc_id}", {"kind": "CN", "title": "Chart notes"})
    assert changed.json()["kind"] == "CN"
    assert rig.call("PUT", f"/{doc_id}", {"kind": "NOPE"}).status_code == 400
    link = rig.call(
        "POST", f"/{doc_id}/links", {"owner_type": "intake_order", "owner_id": str(UUID(int=4))}
    )
    assert link.status_code == 200, link.text
    assert len(rig.call("GET", f"/{doc_id}/links").json()["links"]) == 1
    gone = rig.call("DELETE", f"/{doc_id}/links/{link.json()['id']}")
    assert gone.json()["links"] == []
    versions = rig.call("GET", f"/{doc_id}/versions").json()["versions"]
    assert [v["action"] for v in versions] == ["upload"]
    assert rig.call("POST", f"/{doc_id}/deactivate").json()["active"] is False
    assert rig.call("GET", f"/{doc_id}/download").status_code == 404
    assert rig.call("POST", f"/{doc_id}/reactivate").json()["active"] is True
    # There is no delete.
    assert rig.call("DELETE", f"/{doc_id}").status_code == 405


def test_a_document_id_that_is_not_the_organizations_is_not_found() -> None:
    rig = Rig().in_memory()
    other = DocumentService(rig.store, rig.files, FixedLists(DEFAULT_LISTS))
    import asyncio

    theirs = asyncio.run(
        other.upload(
            OTHER,
            USER,
            owner_type="contact",
            owner_id=PERSON,
            kind="IC",
            title="Theirs",
            data=PDF,
            content_type="application/pdf",
        )
    )
    for path in (f"/{theirs.id}", f"/{theirs.id}/download", f"/{theirs.id}/versions"):
        assert rig.call("GET", path).status_code == 404, path


def test_without_the_permission_nothing_is_seen_or_changed() -> None:
    rig = Rig().in_memory()
    doc_id = rig.call("POST", "", UPLOAD).json()["id"]
    rig.allowed["change"] = False
    for method, path, body in (
        ("POST", "", UPLOAD),
        ("PUT", f"/{doc_id}", {"kind": "CN"}),
        ("POST", f"/{doc_id}/deactivate", None),
        ("POST", f"/{doc_id}/reactivate", None),
        ("POST", f"/{doc_id}/links", {"owner_type": "intake_order", "owner_id": str(PERSON)}),
        ("DELETE", f"/{doc_id}/links/{UUID(int=1)}", None),
    ):
        assert rig.call(method, path, body).status_code == 403, (method, path)
    assert len(rig.store.rows) == 1
    rig.allowed["see"] = False
    for path in (f"?owner_type=contact&owner_id={PERSON}", f"/{doc_id}", f"/{doc_id}/download"):
        assert rig.call("GET", path).status_code == 403, path


def test_a_tenant_the_person_does_not_belong_to_is_refused() -> None:
    rig = Rig()
    for method, path, body in (
        ("GET", f"?owner_type=contact&owner_id={PERSON}", None),
        ("GET", f"/{UUID(int=1)}/download", None),
        ("POST", "", UPLOAD),
    ):
        answer = rig.call(method, path, body, tenant_ids=str(OTHER))
        assert answer.status_code == 403, (method, path, answer.text)
        assert answer.json()["error"]["code"] == "permission_denied"


def test_intakes_document_lists_show_where_they_were() -> None:
    keys = [item.key for item in INTAKE_LISTS]
    assert keys.index("fax_reject_reason") + 1 == keys.index("document_category")
    assert keys.index("document_type") + 1 == keys.index("document_status")
    owners = {item.key: item.owner for item in INTAKE_LISTS}
    assert (owners["document_type"], owners["document_status"]) == ("documents", "intake")
