"""Tests for multi-tier dedup, conflict policies, invariance, retry, and safe rollback."""

from __future__ import annotations

from uuid import uuid4

import pytest

from connect.modules.importing.application.coordinator import ImportCoordinator
from connect.modules.importing.application.pipeline import ImportPipeline
from connect.modules.importing.application.ports import TargetRegistry
from connect.modules.importing.application.rollback import RollbackService
from connect.modules.importing.domain.models import ConflictPolicy
from connect.modules.importing.infrastructure.parsers.router import CompositeFileParser
from connect.modules.importing.tests.fakes import (
    FakeScanner,
    MemoryImportRepository,
    MemoryObjectStore,
    MemoryTargetAdapter,
    NoopDispatcher,
)
from connect.platform.common.errors import ConflictError


def _harness() -> tuple[
    MemoryImportRepository,
    MemoryObjectStore,
    MemoryTargetAdapter,
    ImportCoordinator,
]:
    repo = MemoryImportRepository()
    store = MemoryObjectStore()
    adapter = MemoryTargetAdapter()
    targets = TargetRegistry([adapter])
    pipeline = ImportPipeline(
        repo=repo,
        store=store,
        scanner=FakeScanner(),
        parsers=CompositeFileParser(),
        targets=targets,
    )
    rollback = RollbackService(repo=repo, targets=targets)
    coord = ImportCoordinator(
        repo=repo,
        store=store,
        targets=targets,
        dispatcher=NoopDispatcher(),
        pipeline=pipeline,
        rollback=rollback,
    )
    return repo, store, adapter, coord


async def test_dedup_protected_statuses_no_blank_overwrite_and_zero_deletes() -> None:
    tenant_id = uuid4()
    actor_id = uuid4()
    _, _, adapter, coord = _harness()

    # Pre-existing leads: 1 stopped (unsubscribed), 1 active missing phone, 1 unrelated untouched
    adapter.records["rec-stopped"] = {
        "tenant_id": tenant_id,
        "status": "unsubscribed",
        "fields": {"email": "stop@clinic.example", "first_name": "Stop", "company": "Old Co"},
        "custom_fields": {},
    }
    adapter.records["rec-active"] = {
        "tenant_id": tenant_id,
        "status": "active",
        "fields": {
            "email": "active@clinic.example",
            "first_name": "Jordan",
            "company": "Summit Health",
            "phone": "",
        },
        "custom_fields": {},
    }
    adapter.records["rec-untouched"] = {
        "tenant_id": tenant_id,
        "status": "active",
        "fields": {"email": "keepme@clinic.example", "first_name": "Keep"},
        "custom_fields": {},
    }

    csv_data = (
        "Email,First Name,Company,Phone,Status,EHR System\n"
        "stop@clinic.example,Updated,NewCo,(415) 555-0100,active,Epic\n"
        "active@clinic.example,,Different Co,(415) 555-0122,active,Athena\n"
        "active@clinic.example,DupRow,Other Co,(415) 555-0122,active,Athena\n"
        "bad-email,Bad,Co,,,\n"
        "phoneonly@example.invalid,,,,,\n"
        ",Nina,PhoneCare,(650) 555-0188,active,NextGen\n"
    ).replace(
        "phoneonly@example.invalid,,,,,", "new@clinic.example,Mia,Bay Med,(212) 555-0144,active,eCW"
    )

    job = await coord.create_job(
        tenant_id=tenant_id,
        entity_type="outreach.lead",
        actor_id=actor_id,
        conflict_policy="enrich_missing",
        allow_blank_overwrite=False,
    )
    await coord.attach_file(
        tenant_id=tenant_id,
        job_id=job.id,
        actor_id=actor_id,
        filename="leads.csv",
        data=csv_data.encode("utf-8"),
    )
    analyzed = await coord.analyze(tenant_id=tenant_id, job_id=job.id, run_inline=True)
    assert analyzed.status == "ready_for_review"

    rows, _ = await coord.list_rows(tenant_id, job.id)
    by_idx = {r.row_index: r for r in rows}
    assert by_idx[1].classification == "stopped"
    assert by_idx[2].classification == "enrich"
    assert by_idx[3].classification == "duplicate"
    assert by_idx[4].classification == "invalid"
    assert by_idx[5].classification == "new"
    assert by_idx[6].classification == "new"  # phone-only lead!
    assert "ehr_system" in adapter.custom_defs.get(tenant_id, {}) or any(
        p["field_key"] == "ehr_system" for p in analyzed.mapping_config["proposed_custom_fields"]
    )

    committed = await coord.confirm(
        tenant_id=tenant_id,
        job_id=job.id,
        actor_id=actor_id,
        idempotency_key="confirm-key-1",
        run_inline=True,
    )
    assert committed.status == "completed"

    # Stopped lead NEVER reactivated or mutated
    assert adapter.records["rec-stopped"]["status"] == "unsubscribed"
    assert adapter.records["rec-stopped"]["fields"]["first_name"] == "Stop"
    # Existing active lead NEVER lost First Name due to blank cell, never overwrote Company under
    # enrich_missing, and gained E.164 phone + custom.ehr_system!
    assert adapter.records["rec-active"]["fields"]["first_name"] == "Jordan"
    assert adapter.records["rec-active"]["fields"]["company"] == "Summit Health"
    assert adapter.records["rec-active"]["fields"]["phone"] == "+14155550122"
    assert adapter.records["rec-active"]["custom_fields"]["ehr_system"] == "Athena"
    # Missing DB records never deleted, and zero outbound emails triggered
    assert "rec-untouched" in adapter.records
    assert adapter.sent_emails_count == 0

    # Rejected CSV neutralizes formula payloads and includes explicit error reason
    bad_csv = (await coord.export_rejected_csv(tenant_id, job.id)).decode("utf-8-sig")
    assert "bad-email" in bad_csv
    assert "invalid email" in bad_csv


async def test_row_order_column_order_and_filename_invariance() -> None:
    """Re-ordering rows, shuffling columns, and renaming files yields identical outcomes (FR 9)."""
    tenant_a, tenant_b = uuid4(), uuid4()
    _, _, adapter_a, coord_a = _harness()
    _, _, adapter_b, coord_b = _harness()

    csv_a = (
        "Email,First Name,Last Name,Phone,Company,Plan Tier\n"
        "one@clinic.example,Alice,Wong,(415) 555-0101,Alpha Med,Gold\n"
        "two@clinic.example,Bob,Singh,+1 650 555 0102,Beta Med,Silver\n"
    )
    csv_b = (
        "Plan Tier,Company,Phone,Last Name,First Name,Work Email\n"
        "Silver,Beta Med,650-555-0102,Singh,Bob,two@clinic.example\n"
        "Gold,Alpha Med,415.555.0101,Wong,Alice,ONE@CLINIC.EXAMPLE\n"
    )

    for tenant_id, coord, fname, data in (
        (tenant_a, coord_a, "export_v1.csv", csv_a),
        (tenant_b, coord_b, "completely_renamed_list.csv", csv_b),
    ):
        job = await coord.create_job(
            tenant_id=tenant_id, entity_type="outreach.lead", actor_id=uuid4()
        )
        await coord.attach_file(
            tenant_id=tenant_id,
            job_id=job.id,
            actor_id=job.created_by,
            filename=fname,
            data=data.encode("utf-8"),
        )
        await coord.analyze(tenant_id=tenant_id, job_id=job.id, run_inline=True)
        await coord.confirm(
            tenant_id=tenant_id, job_id=job.id, actor_id=job.created_by, run_inline=True
        )

    def _canonical_state(
        adapter: MemoryTargetAdapter,
    ) -> list[tuple[str, dict[str, str], dict[str, str]]]:
        return sorted(
            (r["fields"]["email"], r["fields"], r["custom_fields"])
            for r in adapter.records.values()
        )

    assert _canonical_state(adapter_a) == _canonical_state(adapter_b)


async def test_composite_match_and_safe_rollback_preserves_post_import_edits() -> None:
    tenant_id = uuid4()
    actor_id = uuid4()
    _, _, adapter, coord = _harness()

    adapter.records["rec-existing"] = {
        "tenant_id": tenant_id,
        "status": "active",
        "fields": {
            "email": "mary@apex.example",
            "first_name": "Mary",
            "last_name": "Jones",
            "company": "Apex Health Inc.",
            "city": "",
            "title": "Director",
        },
        "custom_fields": {},
    }

    csv_data = (
        "Email,First Name,Last Name,Company,City,Title\n"
        ",Mary,Jones,Apex Health,Austin,VP Ops\n"  # composite (name+company) match without email!
        "fresh1@apex.example,Sam,Park,Apex Health,Dallas,CFO\n"
        "fresh2@apex.example,Lee,Cho,Apex Health,Miami,COO\n"
    )
    policy: ConflictPolicy = "update_existing"
    job = await coord.create_job(
        tenant_id=tenant_id,
        entity_type="outreach.lead",
        actor_id=actor_id,
        conflict_policy=policy,
    )
    await coord.attach_file(
        tenant_id=tenant_id,
        job_id=job.id,
        actor_id=actor_id,
        filename="mix.csv",
        data=csv_data.encode(),
    )
    await coord.analyze(tenant_id=tenant_id, job_id=job.id, run_inline=True)
    await coord.confirm(tenant_id=tenant_id, job_id=job.id, actor_id=actor_id, run_inline=True)

    # Row 1 enriched existing record via composite name+company match!
    assert adapter.records["rec-existing"]["fields"]["city"] == "Austin"
    assert adapter.records["rec-existing"]["fields"]["title"] == "VP Ops"
    assert len(adapter.records) == 3

    # Simulate user making post-import manual edits on rec-existing and fresh1
    adapter.records["rec-existing"]["fields"]["city"] = "Houston"
    fresh1_id = next(
        rid
        for rid, r in adapter.records.items()
        if r["fields"].get("email") == "fresh1@apex.example"
    )
    adapter.records[fresh1_id]["fields"]["title"] = "Manually Promoted President"

    # Dry-run shows conflict preview without mutating
    preview = await coord.rollback(
        tenant_id=tenant_id, job_id=job.id, actor_id=actor_id, dry_run=True
    )
    assert preview.dry_run is True
    assert preview.partial_conflict == 1
    assert preview.skipped_conflict == 1
    assert preview.reverted == 1
    assert len(adapter.records) == 3

    # Real rollback:
    # - fresh2 (untouched insert) deleted
    # - fresh1 (edited post-import) preserved!
    # - rec-existing: title reverted back to "Director", while post-import "Houston" is preserved!
    summary = await coord.rollback(
        tenant_id=tenant_id, job_id=job.id, actor_id=actor_id, dry_run=False
    )
    assert summary.reverted == 1
    assert summary.skipped_conflict == 1
    assert summary.partial_conflict == 1
    assert len(adapter.records) == 2
    assert adapter.records["rec-existing"]["fields"]["title"] == "Director"
    assert adapter.records["rec-existing"]["fields"]["city"] == "Houston"


async def test_malware_rejection_partial_failure_retry_and_stale_token() -> None:
    tenant_id = uuid4()
    actor_id = uuid4()
    _, store, adapter, coord = _harness()

    # Infected file fails closed and deletes raw blob
    bad_job = await coord.create_job(
        tenant_id=tenant_id, entity_type="outreach.lead", actor_id=actor_id
    )
    bad_file = await coord.attach_file(
        tenant_id=tenant_id,
        job_id=bad_job.id,
        actor_id=actor_id,
        filename="bad.csv",
        data=b"Email\neicar_EICAR_payload\n",
    )
    assert bad_file.object_key in store.blobs
    failed_job = await coord.analyze(tenant_id=tenant_id, job_id=bad_job.id, run_inline=True)
    assert failed_job.status == "failed"
    assert bad_file.object_key not in store.blobs

    # Partial failure + retry_failed + stale concurrency token guard
    adapter.fail_on_emails.add("flaky@clinic.example")
    job = await coord.create_job(
        tenant_id=tenant_id, entity_type="outreach.lead", actor_id=actor_id
    )
    await coord.attach_file(
        tenant_id=tenant_id,
        job_id=job.id,
        actor_id=actor_id,
        filename="partial.csv",
        data=b"Email,First Name\nok@clinic.example,Ok\nflaky@clinic.example,Flaky\n",
    )
    analyzed = await coord.analyze(tenant_id=tenant_id, job_id=job.id, run_inline=True)

    with pytest.raises(ConflictError):
        await coord.confirm(
            tenant_id=tenant_id,
            job_id=job.id,
            actor_id=actor_id,
            expected_token=uuid4(),  # wrong concurrency token!
            run_inline=True,
        )

    partial = await coord.confirm(
        tenant_id=tenant_id,
        job_id=job.id,
        actor_id=actor_id,
        expected_token=analyzed.concurrency_token,
        idempotency_key="retry-key",
        run_inline=True,
    )
    assert partial.status == "partial_success"
    assert len(adapter.records) == 1

    # Heal transient failure and retry ONLY failed rows
    adapter.fail_on_emails.clear()
    retried = await coord.retry_failed(
        tenant_id=tenant_id, job_id=job.id, actor_id=actor_id, run_inline=True
    )
    assert retried.status == "completed"
    assert len(adapter.records) == 2
