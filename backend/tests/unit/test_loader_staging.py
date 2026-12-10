"""Staged batches with no database: upload, mapping suggestions and saved mappings, the
loader's own checks per row in plain words, fixing failed rows and checking them again,
loading only a checked batch with the confirmed count, reconciling, clearing, the keep-until
clean-up, social security columns never kept, and staging from a bucket (a fake, never
AWS). All names and numbers are invented.
"""

from __future__ import annotations

import builtins
import hashlib
import io
from collections.abc import AsyncGenerator, Mapping, Sequence
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest

from connect.integrations.storage.s3.source import MemoryDocumentSource
from connect.modules.loader.application.service import LoaderService
from connect.modules.loader.application.staging import LoaderSetup, StagingService
from connect.modules.loader.application.staging_ports import SourceInfo, StaticSources
from connect.modules.loader.domain.format import BY_KIND
from connect.modules.loader.domain.runs import Entry, Problem, Run
from connect.modules.loader.domain.staging import (
    Batch,
    RowIssue,
    SavedMapping,
    StagedRow,
    keep_columns,
    suggest_mapping,
)
from connect.modules.loader.infrastructure.sheets import read_sheet
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    ServiceUnavailableError,
    ValidationError,
)

TENANT = UUID("7e57da7a-0000-4000-8000-000000000001")
NOW = datetime(2026, 12, 3, 9, 0, tzinfo=UTC)


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        return self.now


class MemoryLoaderStore:
    def __init__(self) -> None:
        self.run_by: dict[UUID, Run] = {}
        self.kept: dict[UUID, list[Problem]] = {}
        self.entries_by: dict[tuple[str, str], Entry] = {}

    async def add_run(self, run: Run) -> None:
        self.run_by[run.id] = run

    async def save_run(self, run: Run) -> None:
        self.run_by[run.id] = run

    async def get_run(self, tenant_id: UUID, run_id: UUID) -> Run | None:
        return self.run_by.get(run_id)

    async def runs(self, tenant_id: UUID, *, limit: int, offset: int) -> builtins.list[Run]:
        return list(self.run_by.values())

    async def add_problems(self, run: Run, problems: Sequence[Problem]) -> None:
        self.kept.setdefault(run.id, []).extend(problems)

    async def problems(
        self, tenant_id: UUID, run_id: UUID, *, limit: int, offset: int
    ) -> builtins.list[Problem]:
        return self.kept.get(run_id, [])[offset : offset + limit]

    async def entries(self, tenant_id: UUID, kind: str) -> dict[str, Entry]:
        return {legacy: e for (k, legacy), e in self.entries_by.items() if k == kind}

    async def put_entry(self, entry: Entry) -> None:
        self.entries_by[(entry.kind, entry.legacy_id)] = entry

    async def fingerprint(self, text: str) -> str:
        return hashlib.sha256(text.encode()).hexdigest()

    def savepoint(self) -> AbstractAsyncContextManager[object]:
        @asynccontextmanager
        async def nothing() -> AsyncGenerator[object]:
            yield None

        return nothing()

    async def commit(self) -> None:
        return None


class Vendors:
    """A target that keeps vendors in memory."""

    def __init__(self) -> None:
        self.records: dict[UUID, dict[str, Any]] = {}
        self.fail = False

    async def create(self, tenant_id: UUID, row: Mapping[str, Any]) -> UUID:
        if self.fail:
            raise RuntimeError("the vendor store is down")
        record = uuid4()
        self.records[record] = {"name": row["name"], "terms": row["terms_days"]}
        return record

    async def update(self, tenant_id: UUID, record_id: UUID, row: Mapping[str, Any]) -> None:
        self.records[record_id] = {"name": row["name"], "terms": row["terms_days"]}

    async def state(self, tenant_id: UUID, record_id: UUID, row: Mapping[str, Any]) -> str | None:
        found = self.records.get(record_id)
        return None if found is None else f"{found['name']}|{found['terms']}"


class MemoryBatches:
    def __init__(self) -> None:
        self.batch_by: dict[UUID, Batch] = {}
        self.rows_by: dict[UUID, dict[int, StagedRow]] = {}

    async def add_batch(self, batch: Batch, rows: Sequence[StagedRow]) -> None:
        self.batch_by[batch.id] = batch
        self.rows_by[batch.id] = {r.line: r for r in rows}

    async def save_batch(self, batch: Batch) -> None:
        self.batch_by[batch.id] = batch

    async def get_batch(self, tenant_id: UUID, batch_id: UUID) -> Batch | None:
        return self.batch_by.get(batch_id)

    async def batches(self, tenant_id: UUID, *, limit: int, offset: int) -> builtins.list[Batch]:
        return list(self.batch_by.values())

    async def rows(
        self,
        tenant_id: UUID,
        batch_id: UUID,
        *,
        lines: Sequence[int] | None = None,
        only_problems: bool = False,
        limit: int | None = None,
        offset: int = 0,
    ) -> builtins.list[StagedRow]:
        found = sorted(self.rows_by.get(batch_id, {}).values(), key=lambda r: r.line)
        if lines is not None:
            found = [r for r in found if r.line in lines]
        if only_problems:
            found = [r for r in found if r.problems]
        found = found[offset:]
        return found[:limit] if limit is not None else found

    async def count_rows(
        self, tenant_id: UUID, batch_id: UUID, *, only_problems: bool = False
    ) -> int:
        return len(await self.rows(tenant_id, batch_id, only_problems=only_problems))

    async def put_cells(
        self, tenant_id: UUID, batch_id: UUID, line: int, cells: Sequence[str]
    ) -> None:
        row = self.rows_by[batch_id][line]
        self.rows_by[batch_id][line] = replace(row, cells=tuple(cells), edited=True)

    async def set_problems(
        self,
        tenant_id: UUID,
        batch_id: UUID,
        problems: Mapping[int, Sequence[RowIssue]],
        *,
        all_rows: bool,
    ) -> None:
        rows = self.rows_by[batch_id]
        for line, row in rows.items():
            if line in problems:
                rows[line] = replace(row, problems=tuple(problems[line]))
            elif all_rows:
                rows[line] = replace(row, problems=())

    async def delete_rows(self, tenant_id: UUID, batch_id: UUID) -> None:
        self.rows_by.pop(batch_id, None)

    async def due(self, tenant_id: UUID, now: datetime) -> builtins.list[Batch]:
        return [b for b in self.batch_by.values() if b.status != "cleared" and b.keep_until < now]

    async def queued(self, tenant_id: UUID) -> builtins.list[Batch]:
        found = [b for b in self.batch_by.values() if b.job and b.job.state == "queued"]
        return sorted(found, key=lambda b: b.updated_at)

    async def claim(self, tenant_id: UUID, batch_id: UUID, now: datetime) -> bool:
        found = self.batch_by.get(batch_id)
        if found is None or found.job is None or found.job.state != "queued":
            return False
        job = replace(found.job, state="running", started_at=now, heartbeat_at=now)
        self.batch_by[batch_id] = replace(found, job=job)
        return True

    async def stalled(self, tenant_id: UUID, before: datetime) -> builtins.list[Batch]:
        return [
            b
            for b in self.batch_by.values()
            if b.job
            and b.job.state == "running"
            and b.job.heartbeat_at is not None
            and b.job.heartbeat_at < before
        ]

    async def commit(self) -> None:
        return None

    async def rollback(self) -> None:
        return None


class MemoryProgress:
    def __init__(self, batches: MemoryBatches) -> None:
        self.batches = batches
        self.said: list[tuple[str, int, int]] = []

    async def progress(
        self, tenant_id: UUID, batch_id: UUID, phase: str, done: int, total: int
    ) -> None:
        self.said.append((phase, done, total))
        found = self.batches.batch_by[batch_id]
        assert found.job is not None and found.job.state == "running"
        job = replace(found.job, phase=phase, done=done, total=total)
        self.batches.batch_by[batch_id] = replace(found, job=job)


class MemoryMappings:
    def __init__(self) -> None:
        self.kept: dict[UUID, SavedMapping] = {}

    async def mappings(self, kind: str | None) -> builtins.list[SavedMapping]:
        return [m for m in self.kept.values() if kind is None or m.kind == kind]

    async def get(self, mapping_id: UUID) -> SavedMapping | None:
        return self.kept.get(mapping_id)

    async def save(self, mapping: SavedMapping) -> SavedMapping:
        for found in self.kept.values():
            if (found.kind, found.name) == (mapping.kind, mapping.name):
                saved = replace(found, mapping=mapping.mapping)
                self.kept[found.id] = saved
                return saved
        self.kept[mapping.id] = mapping
        return mapping

    async def delete(self, mapping_id: UUID) -> bool:
        return self.kept.pop(mapping_id, None) is not None


class Rig:
    def __init__(self, sources: StaticSources | None = None, *, max_rows: int = 200_000) -> None:
        self.clock = Clock()
        self.vendors = Vendors()
        self.loader_store = MemoryLoaderStore()
        self.batches = MemoryBatches()
        self.progress = MemoryProgress(self.batches)
        self.mappings = MemoryMappings()
        self.setup = LoaderSetup(mappings=self.mappings, sources=sources, now=self.clock)
        self.staging = StagingService(
            self.batches,
            LoaderService(self.loader_store, targets={"vendors": self.vendors}, now=self.clock),
            reader=read_sheet,
            setup=self.setup,
            keep_days=7,
            max_rows=max_rows,
            progress=self.progress,
            now=self.clock,
        )


VENDORS_CSV = (
    b"Vendor ID,Vendor Name,Terms,SSN,Notes\n"
    b"V-1,Sample Supply,30,123-45-6789,x\n"
    b"V-2,,45,,\n"
    b"\n"
    b"V-3,Example Parts,forty,,\n"
)


async def _stage(rig: Rig) -> Batch:
    return await rig.staging.stage(
        TENANT, kind="vendors", file_name="C:\\exports\\vendors.csv", data=VENDORS_CSV, by="staff"
    )


def test_matches_are_suggested_from_headers_and_ssn_columns_are_never_kept() -> None:
    spec = BY_KIND["contacts"]
    found = suggest_mapping(spec, ["Patient ID", "First Name", "Surname", "Date of Birth", "x"])
    assert found == {
        "Patient ID": "legacy_id",
        "First Name": "first_name",
        "Surname": "last_name",
        "Date of Birth": "dob",
        "x": "",
    }
    assert suggest_mapping(spec, ["ID", "legacy_id"])["legacy_id"] == "legacy_id"
    kept, names, dropped = keep_columns(["ID", "Social Security", "ssn", "ID", ""])
    assert names == ["ID"] and dropped == ["Social Security", "ssn"] and kept == [0]


def test_an_excel_workbook_is_read_like_a_csv() -> None:
    import openpyxl

    book = openpyxl.Workbook()
    sheet = book.active
    assert sheet is not None
    sheet.append(["legacy_id", "name", "terms_days"])
    sheet.append(["V-1", "Sample Supply", 30])
    sheet.append([None, None, None])
    sheet.append(["V-2", "Example Parts", 45.0])
    out = io.BytesIO()
    book.save(out)
    header, rows = read_sheet("vendors.xlsx", out.getvalue())
    assert header == ["legacy_id", "name", "terms_days"]
    assert rows == [(2, ["V-1", "Sample Supply", "30"]), (4, ["V-2", "Example Parts", "45"])]
    with pytest.raises(ValidationError, match="could not be opened"):
        read_sheet("broken.xlsx", b"not a workbook")


async def test_a_file_is_staged_not_loaded_and_checked_by_the_loader_row_by_row() -> None:
    rig = Rig()
    batch = await _stage(rig)
    assert batch.status == "staged" and batch.file_name == "vendors.csv"
    assert batch.header == ("Vendor ID", "Vendor Name", "Terms", "Notes")
    assert batch.dropped == ("SSN",) and batch.row_count == 3
    assert batch.mapping["Vendor ID"] == "legacy_id" and batch.mapping["Notes"] == ""
    assert rig.vendors.records == {} and rig.loader_store.run_by == {}
    # "Vendor Name" and "Terms" are not suggested: the required name is missing.
    assert any(i.field == "name" for i in batch.file_problems)

    batch = await rig.staging.set_mapping(
        TENANT, batch.id, {"Vendor ID": "legacy_id", "Vendor Name": "name", "Terms": "terms_days"}
    )
    assert batch.file_problems == ()
    with pytest.raises(ValidationError, match="not a column"):
        await rig.staging.set_mapping(TENANT, batch.id, {"Notes": "colour"})

    batch = await rig.staging.validate(TENANT, batch.id, by="staff")
    assert batch.status == "validated" and batch.error_rows == 2
    assert batch.estimate["created"] == 1 and rig.vendors.records == {}
    failed, total = await rig.staging.rows(TENANT, batch.id, only_problems=True)
    assert total == 2
    assert [(r.line, r.problems) for r in failed] == [
        (3, (RowIssue("name", "a value is required"),)),
        (5, (RowIssue("terms_days", "not a whole number"),)),
    ]
    # Problems never carry the value.
    assert all("forty" not in i.reason for r in failed for i in r.problems)


async def test_failed_rows_are_fixed_and_checked_again_then_loaded_after_confirming() -> None:
    rig = Rig()
    batch = await _stage(rig)
    batch = await rig.staging.set_mapping(
        TENANT, batch.id, {"Vendor ID": "legacy_id", "Vendor Name": "name", "Terms": "terms_days"}
    )
    batch = await rig.staging.validate(TENANT, batch.id, by="staff")

    fixed = await rig.staging.edit_row(TENANT, batch.id, 5, {"Terms": "40"})
    assert fixed.edited and fixed.cells[2] == "40"
    with pytest.raises(ValidationError, match="no column"):
        await rig.staging.edit_row(TENANT, batch.id, 3, {"Colour": "x"})
    with pytest.raises(NotFoundError):
        await rig.staging.edit_row(TENANT, batch.id, 99, {"Terms": "1"})
    batch = await rig.staging.batch(TENANT, batch.id)
    assert batch.status == "staged"
    with pytest.raises(ConflictError, match="check the whole batch"):
        await rig.staging.load(TENANT, batch.id, by="staff", expected_rows=2)

    batch = await rig.staging.validate(TENANT, batch.id, by="staff", lines=[5])
    assert batch.status == "staged" and batch.error_rows == 1
    batch = await rig.staging.validate(TENANT, batch.id, by="staff")
    assert batch.status == "validated" and batch.error_rows == 1

    with pytest.raises(ConflictError, match="changed since you confirmed"):
        await rig.staging.load(TENANT, batch.id, by="staff", expected_rows=3)
    batch = await rig.staging.load(TENANT, batch.id, by="staff", expected_rows=2)
    assert batch.status == "loaded" and batch.loaded_counts["created"] == 2
    assert sorted(v["terms"] for v in rig.vendors.records.values()) == [30, 40]
    with pytest.raises(ConflictError):
        await rig.staging.edit_row(TENANT, batch.id, 3, {"Vendor Name": "Late"})

    batch = await rig.staging.reconcile(TENANT, batch.id, by="staff")
    assert batch.status == "reconciled"
    report = await rig.staging.report(TENANT, batch.id)
    assert (report.expected, report.refused, report.good, report.found) == (3, 1, 2, 2)
    assert report.balanced and report.gone == 0 and report.never_loaded == 0
    assert (3, "name", "a value is required") in report.problems

    # A loaded record that is no longer there shows as gone.
    rig.vendors.records.clear()
    await rig.staging.reconcile(TENANT, batch.id, by="staff")
    report = await rig.staging.report(TENANT, batch.id)
    assert report.gone == 2 and report.found == 0 and not report.balanced

    cleared = await rig.staging.clear(TENANT, batch.id, reason="done with it")
    assert cleared.status == "cleared" and rig.batches.rows_by.get(batch.id) is None
    assert await rig.staging.rows(TENANT, batch.id) == ([], 0)
    assert (await rig.staging.report(TENANT, batch.id)).expected == 3


async def test_batches_are_cleared_after_their_keep_until_date() -> None:
    rig = Rig()
    batch = await _stage(rig)
    assert batch.keep_until == NOW + timedelta(days=7)
    assert await rig.staging.clear_expired(TENANT) == 0
    rig.clock.now = NOW + timedelta(days=8)
    assert await rig.staging.clear_expired(TENANT) == 1
    found = await rig.staging.batch(TENANT, batch.id)
    assert found.status == "cleared" and "kept until" in found.cleared_reason
    assert rig.batches.rows_by.get(batch.id) is None


async def test_a_saved_mapping_is_reused_for_the_next_file() -> None:
    rig = Rig()
    saved = await rig.setup.save_mapping(
        kind="vendors",
        name="Old system vendors",
        mapping={"Vendor ID": "legacy_id", "Vendor Name": "name", "Terms": "terms_days", "x": ""},
        by="staff",
    )
    assert saved.mapping == {"Vendor ID": "legacy_id", "Vendor Name": "name", "Terms": "terms_days"}
    again = await rig.setup.save_mapping(
        kind="vendors", name="Old system vendors", mapping={"Vendor ID": "legacy_id"}, by="staff"
    )
    assert again.id == saved.id and len(await rig.setup.saved_mappings("vendors")) == 1
    await rig.setup.save_mapping(
        kind="vendors",
        name="Old system vendors",
        mapping={"Vendor ID": "legacy_id", "Vendor Name": "name", "Terms": "terms_days"},
        by="staff",
    )
    with pytest.raises(ValidationError):
        await rig.setup.save_mapping(kind="vendors", name="Bad", mapping={"a": "nope"}, by="s")
    batch = await rig.staging.stage(
        TENANT,
        kind="vendors",
        file_name="vendors.csv",
        data=VENDORS_CSV,
        by="staff",
        mapping_id=saved.id,
    )
    assert batch.mapping["Vendor Name"] == "name" and batch.file_problems == ()
    with pytest.raises(ValidationError, match="another kind"):
        await rig.staging.stage(
            TENANT,
            kind="payers",
            file_name="p.csv",
            data=VENDORS_CSV,
            by="staff",
            mapping_id=saved.id,
        )
    await rig.setup.delete_mapping(saved.id)
    with pytest.raises(NotFoundError):
        await rig.setup.delete_mapping(saved.id)


async def test_files_that_cannot_be_staged_are_refused_in_words() -> None:
    rig = Rig()
    with pytest.raises(ValidationError, match="CSV file or an Excel"):
        await rig.staging.stage(TENANT, kind="vendors", file_name="a.pdf", data=b"x", by="s")
    with pytest.raises(ValidationError, match="not a kind"):
        await rig.staging.stage(TENANT, kind="nope", file_name="a.csv", data=b"x", by="s")
    with pytest.raises(ValidationError, match="no rows"):
        await rig.staging.stage(TENANT, kind="vendors", file_name="a.csv", data=b"a,b\n", by="s")
    with pytest.raises(ValidationError, match="empty"):
        await rig.staging.stage(TENANT, kind="vendors", file_name="a.csv", data=b"", by="s")


async def test_a_bucket_not_set_up_says_so() -> None:
    sources = StaticSources([(SourceInfo("s3", "Amazon S3", "", configured=False), None)])
    rig = Rig(sources)
    assert [s.configured for s in rig.setup.sources()] == [False]
    with pytest.raises(ServiceUnavailableError, match="not set up"):
        rig.setup.source_files("s3", "")
    with pytest.raises(ServiceUnavailableError, match="not set up"):
        await rig.staging.stage_from_source(
            TENANT, kind="vendors", source_key="s3", file_key="a.csv", by="s"
        )


async def test_a_file_is_staged_from_a_bucket_and_documents_are_read_beside_it() -> None:
    pdf = b"%PDF-1.4 invented"
    sha = hashlib.sha256(pdf).hexdigest()
    documents_csv = (
        "legacy_id,owner_kind,owner,kind,title,file,content_type,sha256\n"
        f"D-1,contact,C-1,LDC,Card,files/card.pdf,application/pdf,{sha}\n"
        f"D-2,contact,C-1,LDC,Card,../secret.pdf,application/pdf,{sha}\n"
    ).encode()
    bucket = MemoryDocumentSource(
        {
            "client-a/export/documents.csv": documents_csv,
            "client-a/export/files/card.pdf": pdf,
            "client-a/other.txt": b"x",
        }
    )
    sources = StaticSources([(SourceInfo("client-a", "Amazon S3", "client-a", True), bucket)])
    rig = Rig(sources)
    files = rig.setup.source_files("client-a", "/client-a/export")
    assert [f.key for f in files] == [
        "client-a/export/documents.csv",
        "client-a/export/files/card.pdf",
    ]
    with pytest.raises(ValidationError, match="CSV file"):
        await rig.staging.stage_from_source(
            TENANT, kind="documents", source_key="client-a", file_key="client-a/other.txt", by="s"
        )
    batch = await rig.staging.stage_from_source(
        TENANT,
        kind="documents",
        source_key="client-a",
        file_key="client-a/export/documents.csv",
        by="staff",
    )
    assert batch.source == "s3" and batch.source_bucket == "client-a"
    rig.loader_store.entries_by[("contacts", "C-1")] = Entry(
        TENANT, "contacts", "C-1", uuid4(), "h", "s", uuid4(), NOW, NOW
    )
    batch = await rig.staging.validate(TENANT, batch.id, by="staff")
    failed, _total = await rig.staging.rows(TENANT, batch.id, only_problems=True)
    assert [(r.line, r.problems[0].field) for r in failed] == [(3, "file")]
    assert "beside the staged file" in failed[0].problems[0].reason

    # The same file uploaded from a computer has no files beside it.
    uploaded = await rig.staging.stage(
        TENANT, kind="documents", file_name="documents.csv", data=documents_csv, by="staff"
    )
    uploaded = await rig.staging.validate(TENANT, uploaded.id, by="staff")
    assert uploaded.error_rows == 2


async def test_checking_loading_and_reconciling_run_as_background_jobs() -> None:
    rig = Rig()
    batch = await _stage(rig)
    batch = await rig.staging.set_mapping(
        TENANT, batch.id, {"Vendor ID": "legacy_id", "Vendor Name": "name", "Terms": "terms_days"}
    )
    # Asking queues the job and returns; nothing is checked yet.
    batch = await rig.staging.queue(TENANT, batch.id, "validate", by="staff")
    assert batch.busy and batch.job is not None and batch.job.state == "queued"
    assert batch.status == "staged" and rig.loader_store.run_by == {}
    # While it waits, the batch cannot be changed, queued again or cleared.
    with pytest.raises(ConflictError, match="Wait for it"):
        await rig.staging.edit_row(TENANT, batch.id, 5, {"Terms": "40"})
    with pytest.raises(ConflictError, match="Wait for it"):
        await rig.staging.queue(TENANT, batch.id, "validate", by="staff")
    with pytest.raises(ConflictError, match="Wait for it"):
        await rig.staging.clear(TENANT, batch.id, reason="not now")

    assert await rig.staging.run_queued(TENANT) == 1
    batch = await rig.staging.batch(TENANT, batch.id)
    assert batch.status == "validated" and batch.error_rows == 2 and not batch.busy
    assert batch.job is not None and batch.job.state == "done" and batch.job.finished_at
    assert ("checking", 3, 3) in rig.progress.said
    assert await rig.staging.run_queued(TENANT) == 0

    # The load keeps the confirm step: the good rows must still be the number confirmed.
    with pytest.raises(ConflictError, match="changed since you confirmed"):
        await rig.staging.queue(TENANT, batch.id, "load", by="staff", expected_rows=3)
    batch = await rig.staging.queue(TENANT, batch.id, "load", by="staff", expected_rows=1)
    assert batch.job is not None and batch.job.expected_rows == 1
    assert rig.vendors.records == {}
    await rig.staging.run_queued(TENANT)
    batch = await rig.staging.batch(TENANT, batch.id)
    assert batch.status == "loaded" and batch.loaded_counts["created"] == 1
    assert len(rig.vendors.records) == 1
    assert any(phase == "loading" for phase, _done, _total in rig.progress.said)

    batch = await rig.staging.queue(TENANT, batch.id, "reconcile", by="staff")
    await rig.staging.run_queued(TENANT)
    batch = await rig.staging.batch(TENANT, batch.id)
    assert batch.status == "reconciled" and batch.job is not None and batch.job.state == "done"
    assert (await rig.staging.report(TENANT, batch.id)).balanced


async def test_a_job_that_fails_or_goes_quiet_is_marked_failed() -> None:
    rig = Rig()
    batch = await _stage(rig)
    batch = await rig.staging.set_mapping(
        TENANT, batch.id, {"Vendor ID": "legacy_id", "Vendor Name": "name", "Terms": "terms_days"}
    )
    batch = await rig.staging.validate(TENANT, batch.id, by="staff")
    await rig.staging.queue(TENANT, batch.id, "load", by="staff", expected_rows=1)
    rig.vendors.fail = True
    await rig.staging.run_queued(TENANT)
    batch = await rig.staging.batch(TENANT, batch.id)
    assert batch.job is not None and batch.job.state == "failed"
    assert batch.job.message and not batch.busy

    # A running job that has said nothing for half an hour is marked failed.
    rig.vendors.fail = False
    await rig.staging.queue(TENANT, batch.id, "validate", by="staff")
    assert await rig.batches.claim(TENANT, batch.id, rig.clock())
    rig.clock.now = rig.clock.now + timedelta(minutes=31)
    assert await rig.staging.run_queued(TENANT) == 0
    batch = await rig.staging.batch(TENANT, batch.id)
    assert batch.job is not None and batch.job.state == "failed"
    assert "stopped without finishing" in batch.job.message


async def test_the_row_cap_is_a_setting() -> None:
    rig = Rig(max_rows=2)
    with pytest.raises(ValidationError, match="at most 2 rows"):
        await _stage(rig)
    assert Rig().staging.max_rows == 200_000
