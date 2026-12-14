# pyright: reportPrivateUsage=false
"""Documents against PostgreSQL: t_0024 gives each of Intake's faxes a document with its
file, renames the fax versions to the documents' versions and moves the document lists; a
fax stored and edited through Intake keeps its file in its document; a document of one
organization is never found from another; and over HTTP a member uploads, finds,
downloads and links a document. All names and numbers are invented."""

import base64
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, pool, text
from sqlalchemy.engine import Engine
from test_intake_db import _fax, _hire
from test_outreach_send_db import OTHER, TENANT, _tenants

from connect.composition.documents.wiring import document_lists, document_service
from connect.composition.intake.wiring import intake_store
from connect.hosts.api.app import create_app
from connect.modules.documents.api.dependencies import DocumentsRuntime
from connect.modules.documents.domain.documents import Version, sha256_of
from connect.modules.documents.tests.fakes import MemoryFileStore
from connect.modules.intake.application.pages import PageTools
from connect.modules.intake.tests.fakes import World
from connect.platform.common.errors import NotFoundError, PermissionDeniedError
from connect.platform.persistence import migrations
from connect.platform.persistence.engine import dispose_engine
from testsupport import (
    DatabaseUrls,
    TenantDatabases,
    drop_database,
    recreate_database,
    with_database,
)

pytestmark = [pytest.mark.integration]

NOW = datetime(2026, 11, 27, tzinfo=UTC)
OWNER = UUID("33333333-3333-4333-8333-333333333333")
MEMBER = UUID("44444444-4444-4444-8444-444444444444")
FAX = UUID("55555555-5555-4555-8555-555555555551")
PERSON = UUID("66666666-6666-4666-8666-666666666661")
ORDER = UUID("77777777-7777-4777-8777-777777777771")

_NAMES = (
    # PostgreSQL 18 records NOT NULL as named constraints (contype n) that keep their old names.
    "SELECT conname FROM pg_constraint WHERE conrelid = to_regclass(:table) AND contype <> 'n'"
    " UNION SELECT indexname FROM pg_indexes WHERE tablename = :bare"
)


@pytest.mark.migration
def test_t_0024_gives_each_fax_a_document_and_renames_its_versions(
    database_urls: DatabaseUrls,
) -> None:
    name = f"{database_urls.prefix}_doc_t0024"
    recreate_database(database_urls.server, name)
    url = with_database(database_urls.server, name)
    try:
        migrations.upgrade("tenant", url, "t_0023")
        engine = create_engine(url, poolclass=pool.NullPool)
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO intake_faxes (id, tenant_id, source, file_key, content_type,"
                    " received_at, state, page_count, version) VALUES (:id, :tenant, 'upload',"
                    " 'intake/x/faxes/y/document', 'application/pdf', now(), 'sorted', 3, 2)"
                ),
                {"id": FAX, "tenant": TENANT},
            )
            for number in (1, 2):
                connection.execute(
                    text(
                        "INSERT INTO intake_fax_versions (tenant_id, fax_id, number, action,"
                        " file_key, content_type, page_count, made_at) VALUES (:tenant, :fax,"
                        " :number, :action, :key, 'application/pdf', 3, now())"
                    ),
                    {
                        "tenant": TENANT,
                        "fax": FAX,
                        "number": number,
                        "action": "received" if number == 1 else "rotate",
                        "key": f"intake/x/faxes/y/v{number}",
                    },
                )
            for key in ("fax_status", "document_type"):
                connection.execute(
                    text(
                        "INSERT INTO reference_lists (tenant_id, owner, key, options, updated_at)"
                        " VALUES (:tenant, 'intake', :key, CAST(:options AS jsonb), now())"
                    ),
                    {"tenant": TENANT, "key": key, "options": '[["X", "X", true]]'},
                )
        migrations.upgrade("tenant", url, "t_0024")
        with engine.connect() as connection:
            document = connection.execute(
                text(
                    "SELECT id, kind, owner_type, owner_id, storage_key, page_count, version,"
                    " source, active, legacy_id FROM documents_files"
                )
            ).one()
            assert tuple(document) == (
                FAX,
                "FAX",
                "intake_fax",
                FAX,
                "intake/x/faxes/y/document",
                3,
                2,
                "intake",
                True,
                None,
            )
            fax = connection.execute(text("SELECT document_id FROM intake_faxes")).scalar_one()
            assert fax == FAX
            columns = set(
                connection.execute(
                    text(
                        "SELECT column_name FROM information_schema.columns"
                        " WHERE table_name = 'intake_faxes'"
                    )
                ).scalars()
            )
            assert not {"file_key", "content_type", "page_count", "version"} & columns
            versions = connection.execute(
                text(
                    "SELECT document_id, number, storage_key FROM documents_versions"
                    " ORDER BY number"
                )
            ).all()
            assert [tuple(v) for v in versions] == [
                (FAX, 1, "intake/x/faxes/y/v1"),
                (FAX, 2, "intake/x/faxes/y/v2"),
            ]
            assert (
                connection.execute(text("SELECT to_regclass('intake_fax_versions')")).scalar()
                is None
            )
            names = set(
                connection.execute(
                    text(_NAMES),
                    {"table": "public.documents_versions", "bare": "documents_versions"},
                ).scalars()
            )
            assert {
                "documents_versions_pkey",
                "documents_versions_number",
                "documents_versions_action",
                "documents_versions_tenant_idx",
                "documents_versions_document_fkey",
            } <= names
            assert not any(n.startswith("intake_") for n in names)
            keys = connection.execute(
                text(
                    "SELECT conname FROM pg_constraint WHERE contype = 'f'"
                    " AND conrelid = 'documents_versions'::regclass"
                    " AND confrelid = 'intake_faxes'::regclass"
                )
            ).all()
            assert keys == []
            owners = dict(connection.execute(text("SELECT key, owner FROM reference_lists")).all())
            assert owners == {"fax_status": "intake", "document_type": "documents"}
        engine.dispose()
    finally:
        drop_database(database_urls.server, name)


@pytest.mark.isolation
async def test_a_fax_keeps_its_file_in_its_document_and_another_organization_sees_nothing(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    world = World()
    async with tenant_dbs.session(TENANT) as session:
        engine = await _hire(session, world, TENANT)
        case = await _fax(engine, TENANT)
        await session.commit()
    async with tenant_dbs.session(TENANT) as session:
        store = intake_store(session)
        fax = await store.get_fax(TENANT, case.fax_id)
        assert fax is not None
        documents = document_service(session, world.files)
        document = await documents.existing(TENANT, fax.id)
        data = world.files.data[fax.file_key]
        assert (document.owner_type, document.owner_id, document.kind) == (
            "intake_fax",
            fax.id,
            "FAX",
        )
        assert (document.storage_key, document.size_bytes, document.sha256) == (
            fax.file_key,
            len(data),
            sha256_of(data),
        )
        assert (await documents.download(TENANT, fax.id)).data == data
        assert [f.id for f in await store.list_faxes(TENANT, limit=10)] == [fax.id]
        await session.commit()
    async with tenant_dbs.session(OTHER) as session:
        with pytest.raises(NotFoundError):
            await document_service(session, world.files).download(OTHER, case.fax_id)


@pytest.mark.isolation
async def test_page_edits_add_document_versions_on_real_storage(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    from connect.integrations.documents.pages import DocumentPages
    from connect.modules.intake.application.desk import Actor
    from connect.modules.intake.tests.test_page_tools import NO_NAME, PdfWords, pdf_of

    _tenants(admin_engine, tenant_dbs)
    world = World()
    pages = DocumentPages()
    world.outside = replace(
        world.outside, words=PdfWords(), pages=pages, editor=pages, second_reads_words=True
    )
    async with tenant_dbs.session(TENANT) as session:
        engine = await _hire(session, world, TENANT)
        fax = await engine.receive(
            TENANT,
            data=pdf_of(NO_NAME),
            content_type="application/pdf",
            source="upload",
            sender="t",
        )
        tools = PageTools(intake_store(session), engine, world.outside, now=lambda: world.clock)
        await tools.rotate(TENANT, Actor(OWNER, administrator=True), fax.id, page=1, degrees=90)
        await session.commit()
    async with tenant_dbs.session(TENANT) as session:
        versions = await document_service(session, MemoryFileStore()).history(TENANT, fax.id)
        assert [(v.number, v.action) for v in versions] == [(1, "received"), (2, "rotate")]
        document = await document_service(session, MemoryFileStore()).existing(TENANT, fax.id)
        stored = await intake_store(session).get_fax(TENANT, fax.id)
        assert stored is not None
        assert (document.version, document.storage_key) == (stored.version, stored.file_key)
        assert stored.version == 2


class Rig:
    def __init__(self, client: TestClient) -> None:
        self.client = client

    def call(self, who: UUID, method: str, path: str, body: Any = None) -> Any:
        headers = {
            "x-connect-dev-kind": "client",
            "x-connect-dev-user-id": str(who),
            "x-connect-dev-email": f"{who.hex[:12]}@example.test",
            "x-connect-dev-tenant-ids": str(TENANT),
        }
        return self.client.request(
            method, f"/api/v1/tenants/{TENANT}/documents{path}", json=body, headers=headers
        )


@pytest.fixture
def rig(
    database_urls: DatabaseUrls,
    admin_engine: Engine,
    tenant_dbs: TenantDatabases,
    clean_database: None,
) -> Iterator[Rig]:
    with admin_engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO tenants (id, name, slug, healthcare_enabled, created_at,"
                " updated_at, organization_type, lifecycle_status)"
                " VALUES (:id, 'Example', 'example', false, :now, :now, 'business', 'active')"
            ),
            {"id": TENANT, "now": NOW},
        )
    tenant_dbs.provision(TENANT)
    tenant_dbs.set_role(TENANT, OWNER, "owner")
    tenant_dbs.set_role(TENANT, MEMBER, "member")
    dispose_engine()
    app = create_app(database_urls.settings(auth_dev_bypass=True))
    try:
        yield Rig(TestClient(app))
    finally:
        dispose_engine()


@pytest.mark.migration
def test_t_0045_restricts_every_version_before_a_kept_redaction(
    database_urls: DatabaseUrls,
) -> None:
    name = f"{database_urls.prefix}_doc_t0045"
    recreate_database(database_urls.server, name)
    url = with_database(database_urls.server, name)
    redacted, plain = UUID(int=0xA1), UUID(int=0xB2)
    try:
        migrations.upgrade("tenant", url, "t_0044")
        engine = create_engine(url, poolclass=pool.NullPool)
        with engine.begin() as connection:
            for document_id, actions in (
                (redacted, ("received", "rotate", "redact", "rotate")),
                (plain, ("received", "rotate")),
            ):
                connection.execute(
                    text(
                        "INSERT INTO documents_files (id, tenant_id, kind, owner_type, owner_id,"
                        " content_type, storage_key, version, received_at, updated_at, source)"
                        " VALUES (:id, :tenant, 'FAX', 'intake_fax', :id, 'application/pdf',"
                        " 'k', :version, now(), now(), 'intake')"
                    ),
                    {"id": document_id, "tenant": TENANT, "version": len(actions)},
                )
                for number, action in enumerate(actions, start=1):
                    connection.execute(
                        text(
                            "INSERT INTO documents_versions (tenant_id, document_id, number,"
                            " action, storage_key, content_type, page_count, made_at) VALUES"
                            " (:tenant, :doc, :number, :action, :key, 'application/pdf', 1,"
                            " now())"
                        ),
                        {
                            "tenant": TENANT,
                            "doc": document_id,
                            "number": number,
                            "action": action,
                            "key": f"k{number}",
                        },
                    )
        migrations.upgrade("tenant", url, "t_0045")
        with engine.connect() as connection:
            rows = connection.execute(
                text(
                    "SELECT document_id, number, superseded_by_redaction FROM documents_versions"
                    " ORDER BY document_id, number"
                )
            ).all()
        assert [tuple(row) for row in rows] == [
            (redacted, 1, True),
            (redacted, 2, True),
            (redacted, 3, False),
            (redacted, 4, False),
            (plain, 1, False),
            (plain, 2, False),
        ]
        engine.dispose()
    finally:
        drop_database(database_urls.server, name)


ORIGINAL = b"%PDF-1.4 original with member id ZZT0001234"
REDACTED = b"%PDF-1.4 redacted"


async def _redacted_document(session: Any, files: MemoryFileStore) -> UUID:
    """A document as it arrived (1) and redacted (2), through the document service."""
    service = document_service(session, files)
    document = await service.upload(
        TENANT,
        OWNER,
        owner_type="contact",
        owner_id=PERSON,
        kind="IC",
        title="Insurance card",
        data=ORIGINAL,
        content_type="application/pdf",
    )
    await service.add_version(
        Version(TENANT, document.id, 1, "upload", document.storage_key, "application/pdf", 1, NOW)
    )
    key = f"documents/{TENANT}/{document.id}/v2"
    await files.put(key=key, data=REDACTED, content_type="application/pdf")
    await service.add_version(
        Version(TENANT, document.id, 2, "redact", key, "application/pdf", 1, NOW, previous=1)
    )
    await service.point_at(
        TENANT,
        document.id,
        storage_key=key,
        content_type="application/pdf",
        page_count=1,
        version=2,
    )
    return document.id


def _opened(tenant_dbs: TenantDatabases) -> list[tuple[Any, ...]]:
    engine = create_engine(tenant_dbs.url(TENANT, admin=True), poolclass=pool.NullPool)
    with engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT actor_id, target_type, target_id, detail->>'version', detail->>'via'"
                " FROM audit_entry WHERE action = 'documents.original_opened' ORDER BY chain_seq"
            )
        ).all()
    engine.dispose()
    return [tuple(row) for row in rows]


@pytest.mark.isolation
async def test_only_a_holder_of_originals_downloads_the_original_and_it_is_audited(
    database_urls: DatabaseUrls,
    admin_engine: Engine,
    tenant_dbs: TenantDatabases,
    clean_database: None,
) -> None:
    _tenants(admin_engine, tenant_dbs)
    tenant_dbs.set_role(TENANT, OWNER, "owner")
    tenant_dbs.set_role(TENANT, MEMBER, "member")
    files = MemoryFileStore()
    async with tenant_dbs.session(TENANT) as session:
        document_id = await _redacted_document(session, files)
        await session.commit()
    dispose_engine()
    app = create_app(database_urls.settings(auth_dev_bypass=True))
    app.state.documents = DocumentsRuntime(files=files, lists=document_lists)
    try:
        rig = Rig(TestClient(app))
        versions = rig.call(MEMBER, "GET", f"/{document_id}/versions").json()["versions"]
        assert [(v["number"], v["restricted"], v["sha256"]) for v in versions] == [
            (1, True, ""),
            (2, False, ""),
        ]
        refused = rig.call(MEMBER, "GET", f"/{document_id}/download?version=1")
        assert refused.status_code == 403, refused.text
        assert refused.json()["error"]["code"] == "permission_denied"
        assert "documents.originals.see" in refused.json()["error"]["message"]
        # The redacted version, in force, is the member's as before.
        for path in (f"/{document_id}/download", f"/{document_id}/download?version=2"):
            answer = rig.call(MEMBER, "GET", path)
            assert base64.b64decode(answer.json()["data"]) == REDACTED, path
        assert _opened(tenant_dbs) == []
        # The owner holds `documents.originals.see` by default; the opening is audited.
        original = rig.call(OWNER, "GET", f"/{document_id}/download?version=1")
        assert original.status_code == 200, original.text
        assert base64.b64decode(original.json()["data"]) == ORIGINAL
        assert _opened(tenant_dbs) == [(OWNER, "document", str(document_id), "1", "download")]
    finally:
        dispose_engine()


@pytest.mark.isolation
async def test_an_intake_fax_original_page_needs_originals_even_for_an_administrator(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    from connect.integrations.documents.pages import DocumentPages
    from connect.modules.intake.application.desk import Actor
    from connect.modules.intake.tests.test_page_tools import NO_NAME, PdfWords, pdf_of

    _tenants(admin_engine, tenant_dbs)
    tenant_dbs.set_role(TENANT, OWNER, "owner")
    tenant_dbs.set_role(TENANT, MEMBER, "member")
    world = World()
    pages = DocumentPages()
    world.outside = replace(
        world.outside, words=PdfWords(), pages=pages, editor=pages, second_reads_words=True
    )
    owner, member = Actor(OWNER, administrator=True), Actor(MEMBER, administrator=True)
    async with tenant_dbs.session(TENANT) as session:
        engine = await _hire(session, world, TENANT)
        fax = await engine.receive(
            TENANT,
            data=pdf_of(NO_NAME),
            content_type="application/pdf",
            source="upload",
            sender="t",
        )
        tools = PageTools(intake_store(session), engine, world.outside, now=lambda: world.clock)
        await tools.redact(TENANT, owner, fax.id, page=1, boxes=[(0.0, 0.0, 1.0, 0.5)])
        await session.commit()
    async with tenant_dbs.session(TENANT) as session:
        tools = PageTools(intake_store(session), engine, world.outside, now=lambda: world.clock)
        _fax_now, versions = await tools.versions(TENANT, fax.id)
        assert [(v.number, v.restricted) for v in versions] == [(1, True), (2, False)]
        # Marked an administrator by Intake, but a member in the catalog: refused.
        with pytest.raises(PermissionDeniedError):
            await tools.version_picture(TENANT, member, fax.id, 1, 1, width=100)
        # The redacted version is not restricted.
        assert await tools.version_picture(TENANT, member, fax.id, 2, 1, width=100)
        assert await tools.version_picture(TENANT, owner, fax.id, 1, 1, width=100)
        await session.commit()
    assert _opened(tenant_dbs) == [(OWNER, "document", str(fax.id), "1", "intake_fax_page")]


@pytest.mark.isolation
def test_a_member_uploads_finds_downloads_links_and_deactivates_a_document(rig: Rig) -> None:
    data = b"%PDF-1.4 sample card"
    body = {
        "owner_type": "contact",
        "owner_id": str(PERSON),
        "kind": "IC",
        "title": "Insurance card",
        "content_type": "application/pdf",
        "data": base64.b64encode(data).decode("ascii"),
    }
    added = rig.call(MEMBER, "POST", "", body)
    assert added.status_code == 200, added.text
    document = added.json()
    assert "legacy_id" not in document and "storage_key" not in document
    found = rig.call(MEMBER, "GET", f"?owner_type=contact&owner_id={PERSON}").json()
    assert found["total"] == 1
    file = rig.call(MEMBER, "GET", f"/{document['id']}/download").json()
    assert base64.b64decode(file["data"]) == data and file["file_name"].endswith(".pdf")
    link = rig.call(
        MEMBER,
        "POST",
        f"/{document['id']}/links",
        {"owner_type": "intake_order", "owner_id": str(ORDER)},
    )
    assert link.status_code == 200, link.text
    assert (
        rig.call(MEMBER, "GET", f"?owner_type=intake_order&owner_id={ORDER}").json()["total"] == 1
    )
    # An id that is not this organization's document is not found.
    assert rig.call(MEMBER, "GET", f"/{UUID(int=7)}/download").status_code == 404
    assert rig.call(MEMBER, "POST", f"/{document['id']}/deactivate").json()["active"] is False
    assert rig.call(MEMBER, "GET", f"/{document['id']}/download").status_code == 404
    assert rig.call(MEMBER, "DELETE", f"/{document['id']}").status_code == 405
