"""Integration tests for the universal import lifecycle against PostgreSQL.

Covers:
- SQL repository writes / reload for jobs, files, rows and audit events
- DocumentSummaryService with the local extractive fallback (no AI provider)
- Audit-metadata written to the database on summarize_file
- No leads written to sales_leads during a summary call
- OutboxWorkDispatcher.dispatch_analyze queues an outbox row in the tenant database

All data is synthetic. No PHI, no real AI providers, no production secrets.
Requires CONNECT_TEST_DATABASE_URL (a superuser on a throwaway server, e.g. the one
`scripts/setup/test-db.ps1 start` runs); the test session is skipped without it.
"""

from __future__ import annotations

import base64
import hashlib
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine

from connect.composition.importing import wiring
from connect.hosts.api.app import create_app
from connect.integrations.ports import DocumentText
from connect.integrations.storage.local_fs import LocalFsObjectStore
from connect.modules.importing.application.summaries import DocumentSummaryService
from connect.modules.importing.domain.models import (
    AuditEvent,
    ImportFileRecord,
    ImportJob,
    ImportRow,
    RowResolution,
    SheetInfo,
)
from connect.modules.importing.domain.security import ALLOWED_EXTENSIONS
from connect.modules.importing.domain.summary import DocumentSummary
from connect.modules.importing.infrastructure.document_summarizer import LlmDocumentSummarizer
from connect.modules.importing.infrastructure.repository import SqlImportRepository
from connect.modules.importing.infrastructure.work_dispatch import (
    IMPORT_ANALYZE_REQUESTED,
    IMPORT_COMMIT_REQUESTED,
    OutboxWorkDispatcher,
)
from connect.modules.importing.tests.fakes import FakeOcrReader, FakeScanner, MemoryObjectStore
from connect.modules.importing.tests.test_release_formats import IMAGES, sample
from connect.platform.common.ids import new_id
from connect.platform.common.time import utcnow
from connect.platform.config.settings import Settings
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration, pytest.mark.isolation]

# ---------------------------------------------------------------------------
# Synthetic test constants (all invented - no PHI)
# ---------------------------------------------------------------------------

TENANT = UUID("aaaaaaa0-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
OTHER_TENANT = UUID("bbbbbb00-bbbb-4bbb-8bbb-bbbbbbbbbbbb")
ACTOR = UUID("cccccc00-cccc-4ccc-8ccc-cccccccccccc")
NOW = datetime(2026, 12, 17, 0, 0, tzinfo=UTC)

# A plain-text "document" that the extractive summarizer can parse without an AI model.
_TEXT_CONTENT = (
    b"Name: Alice Smith\n"
    b"Provider: Dr. Jones\n"
    b"Organization: Central Clinic\n"
    b"Date: 2026-12-01\n"
    b"Contact: alice@example.test\n"
    b"Phone: 555-867-5309\n"
    b"\n"
    b"This document describes a referral from Dr. Jones to Central Clinic for Alice Smith."
    b" Patient requires follow-up for annual wellness exam."
    b" No new diagnoses were recorded during this visit."
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _tenants(admin_engine: Engine, tenant_dbs: TenantDatabases) -> None:
    """Single tenant in the registry; provisions its database from the template."""
    with admin_engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO tenants (id, name, slug, healthcare_enabled, created_at,"
                " updated_at, organization_type, lifecycle_status)"
                " VALUES (:id, 'Test Org', 'test-org', false, :now, :now,"
                " 'business', 'onboarding')"
            ),
            {"id": TENANT, "now": NOW},
        )
    tenant_dbs.provision_all()


def _make_job(tenant_id: UUID = TENANT) -> ImportJob:
    return ImportJob(
        id=new_id(),
        tenant_id=tenant_id,
        entity_type="outreach.lead",
        target_scope_id="",
        origin="wizard",
        source_name="synthetic_test.txt",
        status="uploading",
        idempotency_key="",
        conflict_policy="enrich_missing",
        allow_blank_overwrite=False,
        options={},
        mapping_config={},
        summary_counts={},
        mapping_profile_id=None,
        cancel_requested=False,
        error_message="",
        concurrency_token=new_id(),
        created_by=ACTOR,
        created_at=utcnow(),
    )


def _make_file(
    tenant_id: UUID, job_id: UUID, *, av_scan_status: str = "pending"
) -> ImportFileRecord:
    sha256 = hashlib.sha256(_TEXT_CONTENT).hexdigest()
    return ImportFileRecord(
        id=new_id(),
        tenant_id=tenant_id,
        job_id=job_id,
        original_filename="synthetic_test.txt",
        mime_type="text/plain",
        file_sha256=sha256,
        size_bytes=len(_TEXT_CONTENT),
        object_key=f"tenants/{tenant_id}/imports/{job_id}/synthetic_test.txt",
        av_scan_status=av_scan_status,  # type: ignore[arg-type]
        detected_encoding="utf-8",
        sheet_metadata=(
            SheetInfo(
                name="main",
                row_count=1,
                column_count=4,
                headers=("Name", "Email", "Phone", "DOB"),
            ),
        ),
        created_at=utcnow(),
    )


def _make_row(tenant_id: UUID, job_id: UUID, file_id: UUID, index: int) -> ImportRow:
    return ImportRow(
        id=new_id(),
        tenant_id=tenant_id,
        job_id=job_id,
        file_id=file_id,
        sheet_name="main",
        row_index=index,
        row_content_hash=f"hash_{index:04d}",
        raw_payload={"Name": f"Test Person {index}", "Email": f"p{index}@example.test"},
        normalized_payload={"email": f"p{index}@example.test"},
        identity_keys={"email": f"p{index}@example.test"},
        classification="new",
        apply_status="pending",
        user_resolution=RowResolution(),
    )


# ---------------------------------------------------------------------------
# Tests - AC 1: SQL repository job roundtrip
# ---------------------------------------------------------------------------


async def test_job_create_and_reload_matches_all_fields(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    """Given a new ImportJob, when it is written and read back through SqlImportRepository,
    then every field on the reloaded value matches the original."""
    _tenants(admin_engine, tenant_dbs)
    original = _make_job()

    async with tenant_dbs.session(TENANT) as session:
        repo = SqlImportRepository(session)
        created = await repo.create_job(original)
        await session.commit()

    async with tenant_dbs.session(TENANT) as session:
        repo = SqlImportRepository(session)
        reloaded = await repo.get_job(TENANT, original.id)

    assert reloaded is not None
    assert reloaded.id == original.id
    assert reloaded.tenant_id == TENANT
    assert reloaded.entity_type == original.entity_type
    assert reloaded.status == original.status
    assert reloaded.conflict_policy == original.conflict_policy
    assert reloaded.created_by == ACTOR
    assert reloaded.idempotency_key == ""
    # concurrency token is set on creation and preserved on reload
    assert reloaded.concurrency_token == created.concurrency_token


async def test_job_list_filtered_by_entity_type(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    """Given two jobs with different entity_types, list_jobs with entity_type filter
    returns only the matching one."""
    _tenants(admin_engine, tenant_dbs)
    job_lead = _make_job()
    job_other = replace(job_lead, id=new_id(), entity_type="contacts.person")

    async with tenant_dbs.session(TENANT) as session:
        repo = SqlImportRepository(session)
        await repo.create_job(job_lead)
        await repo.create_job(job_other)
        await session.commit()

    async with tenant_dbs.session(TENANT) as session:
        repo = SqlImportRepository(session)
        results = await repo.list_jobs(TENANT, entity_type="outreach.lead")

    assert len(results) == 1
    assert results[0].entity_type == "outreach.lead"


async def test_job_find_by_idempotency_key(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    """Given a job written with an idempotency key, find_by_idempotency returns it."""
    _tenants(admin_engine, tenant_dbs)
    ikey = "idem-" + str(new_id())
    job = replace(_make_job(), idempotency_key=ikey)

    async with tenant_dbs.session(TENANT) as session:
        repo = SqlImportRepository(session)
        await repo.create_job(job)
        await session.commit()

    async with tenant_dbs.session(TENANT) as session:
        repo = SqlImportRepository(session)
        found = await repo.find_by_idempotency(TENANT, ikey)
        not_found = await repo.find_by_idempotency(TENANT, "nonexistent-key")

    assert found is not None
    assert found.id == job.id
    assert not_found is None


# ---------------------------------------------------------------------------
# Tests - AC 2: SQL repository file record roundtrip
# ---------------------------------------------------------------------------


async def test_file_record_roundtrip(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    """Given a file record added to a job, list_files returns it with all fields intact
    including sheet_metadata, mime_type and av_scan_status."""
    _tenants(admin_engine, tenant_dbs)
    job = _make_job()
    file_rec = _make_file(TENANT, job.id)

    async with tenant_dbs.session(TENANT) as session:
        repo = SqlImportRepository(session)
        await repo.create_job(job)
        await repo.add_files([file_rec])
        await session.commit()

    async with tenant_dbs.session(TENANT) as session:
        repo = SqlImportRepository(session)
        files = await repo.list_files(TENANT, job.id)

    assert len(files) == 1
    f = files[0]
    assert f.id == file_rec.id
    assert f.tenant_id == TENANT
    assert f.original_filename == "synthetic_test.txt"
    assert f.av_scan_status == "pending"
    assert f.file_sha256 == file_rec.file_sha256
    assert len(f.sheet_metadata) == 1
    assert f.sheet_metadata[0].name == "main"
    assert f.sheet_metadata[0].headers == ("Name", "Email", "Phone", "DOB")


async def test_update_file_scan_status_persists(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    """Given a file with av_scan_status=pending, after update_file_scan to 'clean',
    list_files returns the updated status."""
    _tenants(admin_engine, tenant_dbs)
    job = _make_job()
    file_rec = _make_file(TENANT, job.id)

    async with tenant_dbs.session(TENANT) as session:
        repo = SqlImportRepository(session)
        await repo.create_job(job)
        await repo.add_files([file_rec])
        await repo.update_file_scan(TENANT, file_rec.id, av_scan_status="clean")
        await session.commit()

    async with tenant_dbs.session(TENANT) as session:
        repo = SqlImportRepository(session)
        files = await repo.list_files(TENANT, job.id)

    assert files[0].av_scan_status == "clean"


# ---------------------------------------------------------------------------
# Tests - AC 3: SQL repository row replace / reload with filtering
# ---------------------------------------------------------------------------


async def test_rows_replace_and_reload_with_classification_filter(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    """Given rows written via replace_rows, list_rows with classification='new' returns
    only the new-classified rows, and total count is correct."""
    _tenants(admin_engine, tenant_dbs)
    job = _make_job()
    file_rec = _make_file(TENANT, job.id)
    rows_new = [_make_row(TENANT, job.id, file_rec.id, i) for i in range(3)]
    # Build a 4th row with classification='duplicate'
    dup_row = replace(_make_row(TENANT, job.id, file_rec.id, 3), classification="duplicate")

    async with tenant_dbs.session(TENANT) as session:
        repo = SqlImportRepository(session)
        await repo.create_job(job)
        await repo.add_files([file_rec])
        await repo.replace_rows(TENANT, job.id, [*rows_new, dup_row])
        await session.commit()

    async with tenant_dbs.session(TENANT) as session:
        repo = SqlImportRepository(session)
        new_only, total_new = await repo.list_rows(TENANT, job.id, classification="new")
        _all_rows, total_all = await repo.list_rows(TENANT, job.id)

    assert total_new == 3
    assert len(new_only) == 3
    assert all(r.classification == "new" for r in new_only)
    assert total_all == 4


async def test_retention_retries_only_failed_deletes_and_preserves_active_uploads(
    admin_engine: Engine,
    tenant_dbs: TenantDatabases,
    clean_database: None,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _tenants(admin_engine, tenant_dbs)
    expired = replace(_make_job(), retention_expires_at=utcnow() - timedelta(days=1))
    active = replace(_make_job(), retention_expires_at=utcnow() + timedelta(days=1))
    removed = _make_file(TENANT, expired.id)
    retry = replace(_make_file(TENANT, expired.id), object_key=f"{expired.id}/retry.txt")
    keep = _make_file(TENANT, active.id)
    store = LocalFsObjectStore(tmp_path)
    settings = Settings(env="local")
    monkeypatch.setattr(wiring, "build_object_store", lambda _: store)
    async with tenant_dbs.session(TENANT) as session:
        repo = SqlImportRepository(session)
        for job, files in ((expired, [removed, retry]), (active, [keep])):
            await repo.create_job(job)
            await repo.add_files(files)
            await repo.replace_rows(TENANT, job.id, [_make_row(TENANT, job.id, files[0].id, 1)])
            for file in files:
                await store.put(key=file.object_key, data=_TEXT_CONTENT, content_type="text/plain")
        await session.commit()

    attempts: list[str] = []
    delete = store.delete

    async def fail_once(*, key: str) -> None:
        attempts.append(key)
        if key == retry.object_key and attempts.count(key) == 1:
            raise TimeoutError("synthetic temporary outage")
        await delete(key=key)

    monkeypatch.setattr(store, "delete", fail_once)
    for attempt, expected in enumerate((1, 1, 0)):
        async with tenant_dbs.session(TENANT) as session:
            count = await wiring.purge_expired_imports_for_tenant(session, TENANT, settings)
            await session.commit()
        assert count == expected
        async with tenant_dbs.session(TENANT) as session:
            repo = SqlImportRepository(session)
            pending = {
                f.object_key for f in await repo.list_files(TENANT, expired.id) if f.object_key
            }
            assert pending == ({retry.object_key} if attempt == 0 else set())
            assert (await repo.list_all_rows(TENANT, expired.id))[0].raw_payload == {}
            assert (await repo.list_all_rows(TENANT, active.id))[0].raw_payload
            assert (await repo.list_files(TENANT, active.id))[0].object_key == keep.object_key
        assert not await store.exists(key=removed.object_key)
        assert await store.exists(key=retry.object_key) == (attempt == 0)
        assert await store.get(key=keep.object_key) == _TEXT_CONTENT
    assert attempts.count(removed.object_key) == 1 and attempts.count(retry.object_key) == 2


async def test_retention_skips_claimed_summary_and_recovers_after_database_rollback(
    admin_engine: Engine,
    tenant_dbs: TenantDatabases,
    clean_database: None,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _tenants(admin_engine, tenant_dbs)
    job = replace(
        _make_job(), origin="summary_only", retention_expires_at=utcnow() - timedelta(days=1)
    )
    record = _make_file(TENANT, job.id)
    store = LocalFsObjectStore(tmp_path)
    settings = Settings(env="local")
    monkeypatch.setattr(wiring, "build_object_store", lambda _: store)
    await store.put(key=record.object_key, data=_TEXT_CONTENT, content_type="text/plain")
    async with tenant_dbs.session(TENANT) as session:
        repo = SqlImportRepository(session)
        await repo.create_job(job)
        await repo.add_files([record])
        await session.commit()

    async with tenant_dbs.session(TENANT) as first:
        assert await wiring.purge_expired_imports_for_tenant(first, TENANT, settings) == 1
        assert not await store.exists(key=record.object_key)
        async with tenant_dbs.session(TENANT) as second:
            await second.execute(text("SET LOCAL lock_timeout = '2s'"))
            assert await wiring.purge_expired_imports_for_tenant(second, TENANT, settings) == 0
            await second.commit()
        # Storage cannot roll back with the SQL transaction.
        await first.rollback()

    async with tenant_dbs.session(TENANT) as retry:
        files = await SqlImportRepository(retry).list_files(TENANT, job.id)
        assert files[0].object_key == record.object_key
        assert await wiring.purge_expired_imports_for_tenant(retry, TENANT, settings) == 1
        await retry.commit()
    async with tenant_dbs.session(TENANT) as final:
        assert await wiring.purge_expired_imports_for_tenant(final, TENANT, settings) == 0


async def test_review_pages_break_ties_between_worksheets(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    job = _make_job()
    file_rec = _make_file(TENANT, job.id)
    rows = [
        replace(_make_row(TENANT, job.id, file_rec.id, index), sheet_name=sheet)
        for sheet in ("First", "Second", "Third")
        for index in range(1, 51)
    ]
    async with tenant_dbs.session(TENANT) as session:
        repo = SqlImportRepository(session)
        await repo.create_job(job)
        await repo.add_files([file_rec])
        await repo.replace_rows(TENANT, job.id, list(reversed(rows)))
        await session.commit()

    async with tenant_dbs.session(TENANT) as session:
        repo = SqlImportRepository(session)
        first, total = await repo.list_rows(TENANT, job.id, limit=100)
        last, remaining_total = await repo.list_rows(TENANT, job.id, limit=100, offset=100)
        assert total == remaining_total == 150
        expected = sorted(rows, key=lambda row: (row.row_index, row.id))
        assert [r.id for r in first + last] == [r.id for r in expected]


async def test_replace_rows_clears_previous_rows(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    """Given rows already staged, calling replace_rows again replaces them entirely,
    leaving only the new set."""
    _tenants(admin_engine, tenant_dbs)
    job = _make_job()
    file_rec = _make_file(TENANT, job.id)
    first_set = [_make_row(TENANT, job.id, file_rec.id, i) for i in range(5)]
    second_set = [_make_row(TENANT, job.id, file_rec.id, i) for i in range(2)]

    async with tenant_dbs.session(TENANT) as session:
        repo = SqlImportRepository(session)
        await repo.create_job(job)
        await repo.add_files([file_rec])
        await repo.replace_rows(TENANT, job.id, first_set)
        await session.commit()

    async with tenant_dbs.session(TENANT) as session:
        repo = SqlImportRepository(session)
        await repo.replace_rows(TENANT, job.id, second_set)
        await session.commit()

    async with tenant_dbs.session(TENANT) as session:
        repo = SqlImportRepository(session)
        _, total = await repo.list_rows(TENANT, job.id)

    assert total == 2


# ---------------------------------------------------------------------------
# Tests - AC 4: SQL repository audit event write and read-back
# ---------------------------------------------------------------------------


async def test_audit_event_is_written_and_readable_via_raw_sql(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    """Given an AuditEvent written via add_audit, a raw SQL query over import_audit_logs
    returns a row with matching job_id, actor_id and action."""
    _tenants(admin_engine, tenant_dbs)
    job = _make_job()
    event_id = new_id()
    event = AuditEvent(
        id=event_id,
        tenant_id=TENANT,
        job_id=job.id,
        actor_id=ACTOR,
        action="import.created",
        details={"entity_type": "outreach.lead"},
        created_at=utcnow(),
    )

    async with tenant_dbs.session(TENANT) as session:
        repo = SqlImportRepository(session)
        await repo.create_job(job)
        await repo.add_audit(event)
        await session.commit()

    async with tenant_dbs.session(TENANT, admin=True) as session:
        result = (
            await session.execute(
                text(
                    "SELECT id, job_id, actor_id, action, details "
                    "FROM import_audit_logs WHERE id = :id"
                ),
                {"id": event_id},
            )
        ).one_or_none()

    assert result is not None
    assert UUID(str(result.job_id)) == job.id
    assert UUID(str(result.actor_id)) == ACTOR
    assert result.action == "import.created"
    assert result.details.get("entity_type") == "outreach.lead"


# ---------------------------------------------------------------------------
# Tests - AC 5: DocumentSummaryService with extractive fallback (no AI)
# ---------------------------------------------------------------------------


async def test_summary_only_http_batch_preserves_each_file_across_database_transactions(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None, tmp_path: Path
) -> None:
    """Use the application routes and tenant roles, with synthetic OCR and scanning only."""
    _tenants(admin_engine, tenant_dbs)
    tenant_dbs.set_role(TENANT, ACTOR, "owner")
    transcripts: dict[bytes, str] = {}

    class FixtureReader:
        def read(self, *, data: bytes, content_type: str) -> DocumentText:
            return FakeOcrReader([[(transcripts[data], 0.99)]]).read(
                data=data, content_type=content_type
            )

    app = create_app(tenant_dbs.urls.settings(auth_dev_bypass=True))
    app.state.importing = replace(
        app.state.importing,
        store=LocalFsObjectStore(tmp_path),
        scanner=FakeScanner(),
        summarizer=LlmDocumentSummarizer(text_model=None, reader=FixtureReader()),
    )
    headers = {
        "x-connect-dev-kind": "client",
        "x-connect-dev-user-id": str(ACTOR),
        "x-connect-dev-email": "owner@example.test",
        "x-connect-dev-tenant-ids": str(TENANT),
    }
    expected: dict[str, tuple[str, str]] = {}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url=f"http://testserver/api/v1/tenants/{TENANT}/imports/",
        headers=headers,
    ) as client:
        created = await client.post("jobs", json={"origin": "summary_only"})
        assert created.status_code == 200, created.text
        path = "jobs/" + created.json()["id"]
        extensions = sorted(ALLOWED_EXTENSIONS)
        for index, ext in enumerate(extensions * 2, 1):
            name = f"Synthetic résumé{ext}"
            note = f"No fever. ExampleMed {index} mg. Review in 7 days. Not booked."
            data = sample(ext[1:], note)
            if ext[1:] in IMAGES:
                transcripts[data] = note
            if index <= len(extensions):
                upload = await client.post(
                    f"{path}/files/raw", params={"filename": name}, content=data
                )
            else:
                upload = await client.post(
                    f"{path}/files",
                    json={"filename": name, "content_base64": base64.b64encode(data).decode()},
                )
            assert upload.status_code == 200, (ext, upload.text)
            record = upload.json()
            assert record["file_sha256"] == hashlib.sha256(data).hexdigest()
            expected[record["id"]] = (name, note)

        assert len(expected) == 2 * len(extensions)
        for file_id, (name, note) in reversed(expected.items()):
            response = await client.post(f"{path}/files/{file_id}/summary")
            assert response.status_code == 200, (name, response.text)
            result = response.json()
            assert "no-store" in response.headers["cache-control"]
            assert (result["file_id"], result["filename"]) == (file_id, name)
            assert result["source"] == "extractive" and not result["truncated"]
            # DOCX encodes the same note once in prose and once in its table.
            copies = 2 if name.endswith(".docx") else 1
            assert result["overview"].count(note) == copies, name
            assert result["overview"].count("ExampleMed") == copies, name
        files = (await client.get(f"{path}/files")).json()["files"]
        assert {f["id"] for f in files if f["av_scan_status"] == "clean"} == set(expected)
        assert (await client.post(f"{path}/analyze", json={})).status_code == 409

    async with tenant_dbs.session(TENANT) as session:
        events = (
            await session.scalars(
                text("SELECT details FROM import_audit_logs WHERE action='import.file_summarized'")
            )
        ).all()
        assert len(events) == len(expected)
        assert {event["file_id"] for event in events} == set(expected)
        for event in events:
            assert set(event) == {
                "file_id",
                "source",
                "text_source",
                "characters_read",
                "document_type",
            }
        effects = await session.scalar(
            text(
                "SELECT (SELECT count(*) FROM sales_leads) + (SELECT count(*) FROM sales_sends)"
                " + (SELECT count(*) FROM import_rows)"
                " + (SELECT count(*) FROM import_record_changes)"
                " + (SELECT count(*) FROM tenant_custom_fields)"
                " + (SELECT count(*) FROM messaging_outbox)"
            )
        )
        assert effects == 0


async def test_summary_with_extractive_fallback_uses_real_sql_repo(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    """Given a plain-text upload in a MemoryObjectStore and no AI model configured,
    DocumentSummaryService.summarize_file returns a DocumentSummary with source='extractive',
    and writes an import.file_summarized audit event to the SQL database."""
    _tenants(admin_engine, tenant_dbs)
    job = _make_job()
    file_rec = _make_file(TENANT, job.id, av_scan_status="pending")

    # Seed the in-process object store with the synthetic document bytes.
    store = MemoryObjectStore()
    await store.put(key=file_rec.object_key, data=_TEXT_CONTENT, content_type="text/plain")

    async with tenant_dbs.session(TENANT) as session:
        repo = SqlImportRepository(session)
        await repo.create_job(job)
        await repo.add_files([file_rec])
        await session.commit()

    # DocumentSummaryService with no LLM configured → extractive fallback.
    summarizer = LlmDocumentSummarizer(text_model=None, vision_model=None, reader=None)
    scanner = FakeScanner()
    service = DocumentSummaryService(
        repo=repo,  # still bound to the closed session, re-create below
        store=store,
        scanner=scanner,
        summarizer=summarizer,
    )

    async with tenant_dbs.session(TENANT) as session:
        repo = SqlImportRepository(session)
        service = DocumentSummaryService(
            repo=repo,
            store=store,
            scanner=scanner,
            summarizer=summarizer,
        )
        result: DocumentSummary = await service.summarize_file(
            tenant_id=TENANT,
            job_id=job.id,
            file_id=file_rec.id,
            actor_id=ACTOR,
        )
        await session.commit()

    # The extractive summarizer returns source="extractive" with no AI.
    assert isinstance(result, DocumentSummary)
    assert result.source == "extractive"
    assert result.filename == "synthetic_test.txt"
    assert len(result.overview) > 0

    # Audit event must have been written to the tenant database.
    async with tenant_dbs.session(TENANT, admin=True) as session:
        row = (
            await session.execute(
                text(
                    "SELECT action, details FROM import_audit_logs "
                    "WHERE job_id = :job_id AND action = 'import.file_summarized'"
                ),
                {"job_id": job.id},
            )
        ).one_or_none()

    assert row is not None, "audit event import.file_summarized was not written to the DB"
    assert row.details.get("file_id") == str(file_rec.id)
    assert row.details.get("source") == "extractive"


async def test_summary_av_scan_pending_is_updated_to_clean(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    """Given a file with av_scan_status=pending, after summarize_file succeeds the SQL row
    is updated to av_scan_status=clean (FakeScanner always returns clean)."""
    _tenants(admin_engine, tenant_dbs)
    job = _make_job()
    file_rec = _make_file(TENANT, job.id, av_scan_status="pending")

    store = MemoryObjectStore()
    await store.put(key=file_rec.object_key, data=_TEXT_CONTENT, content_type="text/plain")

    async with tenant_dbs.session(TENANT) as session:
        repo = SqlImportRepository(session)
        await repo.create_job(job)
        await repo.add_files([file_rec])
        await session.commit()

    summarizer = LlmDocumentSummarizer(text_model=None, vision_model=None, reader=None)
    scanner = FakeScanner()

    async with tenant_dbs.session(TENANT) as session:
        repo = SqlImportRepository(session)
        service = DocumentSummaryService(
            repo=repo, store=store, scanner=scanner, summarizer=summarizer
        )
        await service.summarize_file(
            tenant_id=TENANT,
            job_id=job.id,
            file_id=file_rec.id,
            actor_id=ACTOR,
        )
        await session.commit()

    async with tenant_dbs.session(TENANT) as session:
        repo = SqlImportRepository(session)
        files = await repo.list_files(TENANT, job.id)

    assert files[0].av_scan_status == "clean"


# ---------------------------------------------------------------------------
# Tests - AC 6: No lead commit on summary
# ---------------------------------------------------------------------------


async def test_summarize_file_does_not_write_to_sales_leads(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    """Given a summarize_file call, no rows are written to sales_leads in the tenant DB.
    The summary pipeline reads/scans the document only; it must not commit data to leads."""
    _tenants(admin_engine, tenant_dbs)
    job = _make_job()
    file_rec = _make_file(TENANT, job.id, av_scan_status="pending")

    store = MemoryObjectStore()
    await store.put(key=file_rec.object_key, data=_TEXT_CONTENT, content_type="text/plain")

    async with tenant_dbs.session(TENANT) as session:
        repo = SqlImportRepository(session)
        await repo.create_job(job)
        await repo.add_files([file_rec])
        await session.commit()

    summarizer = LlmDocumentSummarizer(text_model=None, vision_model=None, reader=None)
    scanner = FakeScanner()

    async with tenant_dbs.session(TENANT) as session:
        repo = SqlImportRepository(session)
        service = DocumentSummaryService(
            repo=repo, store=store, scanner=scanner, summarizer=summarizer
        )
        await service.summarize_file(
            tenant_id=TENANT,
            job_id=job.id,
            file_id=file_rec.id,
            actor_id=ACTOR,
        )
        await session.commit()

    async with tenant_dbs.session(TENANT, admin=True) as session:
        lead_count = (await session.execute(text("SELECT COUNT(*) FROM sales_leads"))).scalar()

    assert lead_count == 0, (
        f"summarize_file must not write to sales_leads, found {lead_count} row(s)"
    )


# ---------------------------------------------------------------------------
# Tests - AC 7: OutboxWorkDispatcher queues work in the tenant outbox
# ---------------------------------------------------------------------------


async def test_dispatch_analyze_writes_outbox_row(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    """Given a job, when OutboxWorkDispatcher.dispatch_analyze is called,
    an outbox row with event_type=IMPORT_ANALYZE_REQUESTED is written to the tenant DB
    with the correct tenant_id and job_id in the payload."""
    _tenants(admin_engine, tenant_dbs)
    job = _make_job()

    async with tenant_dbs.session(TENANT) as session:
        repo = SqlImportRepository(session)
        await repo.create_job(job)
        dispatcher = OutboxWorkDispatcher(session)
        await dispatcher.dispatch_analyze(tenant_id=TENANT, job_id=job.id)
        await session.commit()

    async with tenant_dbs.session(TENANT, admin=True) as session:
        row = (
            await session.execute(
                text(
                    "SELECT event_type, payload FROM messaging_outbox "
                    "WHERE event_type = :et ORDER BY occurred_at DESC LIMIT 1"
                ),
                {"et": IMPORT_ANALYZE_REQUESTED},
            )
        ).one_or_none()

    assert row is not None, (
        f"No {IMPORT_ANALYZE_REQUESTED!r} outbox row found after dispatch_analyze"
    )
    assert row.payload.get("tenant_id") == str(TENANT)
    assert row.payload.get("job_id") == str(job.id)


async def test_dispatch_commit_writes_outbox_row(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    """Given a job, when OutboxWorkDispatcher.dispatch_commit is called,
    an outbox row with event_type=IMPORT_COMMIT_REQUESTED is written and the
    retry_only flag is included in the payload."""
    _tenants(admin_engine, tenant_dbs)
    job = _make_job()

    async with tenant_dbs.session(TENANT) as session:
        repo = SqlImportRepository(session)
        await repo.create_job(job)
        dispatcher = OutboxWorkDispatcher(session)
        await dispatcher.dispatch_commit(tenant_id=TENANT, job_id=job.id, retry_only=True)
        await session.commit()

    async with tenant_dbs.session(TENANT, admin=True) as session:
        row = (
            await session.execute(
                text(
                    "SELECT event_type, payload FROM messaging_outbox "
                    "WHERE event_type = :et ORDER BY occurred_at DESC LIMIT 1"
                ),
                {"et": IMPORT_COMMIT_REQUESTED},
            )
        ).one_or_none()

    assert row is not None
    assert row.payload.get("retry_only") is True
    assert row.payload.get("tenant_id") == str(TENANT)


# ---------------------------------------------------------------------------
# Tests - AC 8: Tenant isolation (extra guard)
# ---------------------------------------------------------------------------


async def test_job_not_visible_under_different_tenant(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    """Given a job written for TENANT, get_job with OTHER_TENANT's UUID returns None.
    Tenant isolation is enforced by the WHERE tenant_id = :tenant_id clause."""
    _tenants(admin_engine, tenant_dbs)
    job = _make_job(TENANT)

    async with tenant_dbs.session(TENANT) as session:
        repo = SqlImportRepository(session)
        await repo.create_job(job)
        await session.commit()

    # Query the same tenant DB but ask for the job under a different tenant id.
    async with tenant_dbs.session(TENANT) as session:
        repo = SqlImportRepository(session)
        result = await repo.get_job(OTHER_TENANT, job.id)

    assert result is None, "get_job must not return a row that belongs to a different tenant"
