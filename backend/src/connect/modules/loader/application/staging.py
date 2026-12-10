"""Staged batches: upload, map, validate, fix, load, reconcile and clear, for staff.

Every check and every write of a record is `LoaderService`'s: a batch is handed to it as a
load folder of one file (`BatchFolder`). This service keeps the batch, its rows and their
problems, and moves the batch along:

- staged: kept, not loaded. A change to the mapping or to a row stages it again.
- validated: the whole batch was checked and nothing changed since; only now may it load.
- loaded: staff pressed Load after confirming the count; rows with problems were left out.
- reconciled: the rows were counted against the records the loader made.
- cleared: the rows are deleted; the counts stay. Staff clear a batch, or it is cleared
  when its keep-until date passes.

Checking a whole batch, loading it and reconciling it run as background jobs: the request
queues the job on the batch (`queue`) with every check a person's request makes, and the
platform's job system runs it (`run_queued`), saying how far it is as it goes. While a job
is queued or running the batch cannot be changed, queued again or cleared. A job that stops
saying how far it is for `STALL_AFTER` is marked failed; a load run again changes nothing
already loaded. Checking a few fixed rows still answers at once.

Logs carry the batch id, its kind and counts, never a value or a file name.
"""

from __future__ import annotations

import posixpath
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from uuid import UUID, uuid4

import structlog

from connect.integrations.ports import DocumentSource, OutsideSystemError, SourceFile
from connect.modules.loader.application.batch_folder import BatchFolder
from connect.modules.loader.application.service import LoaderService
from connect.modules.loader.application.staging_ports import (
    BatchStore,
    MappingStore,
    ProgressSink,
    SheetReader,
    SourceCatalog,
    SourceInfo,
)
from connect.modules.loader.domain.format import BY_KIND, KindSpec
from connect.modules.loader.domain.runs import MAX_PROBLEMS, Problem, Run, RunMode
from connect.modules.loader.domain.staging import (
    DEFAULT_MAX_ROWS,
    IGNORE,
    LEGACY_ID,
    MAX_FILE_BYTES,
    MAX_UPLOAD_BYTES,
    Batch,
    BatchJob,
    BatchSource,
    BatchStatus,
    JobAction,
    RowIssue,
    SavedMapping,
    StagedRow,
    check_batch_move,
    clean_mapping,
    clip,
    keep_columns,
    mapping_problems,
    suggest_mapping,
)
from connect.platform.common.errors import (
    ConflictError,
    ConnectError,
    NotFoundError,
    ServiceUnavailableError,
    ValidationError,
)
from connect.platform.common.time import utcnow

log = structlog.get_logger(__name__)

SHEET_ENDINGS = (".csv", ".xlsx")
STALL_AFTER = timedelta(minutes=30)
Tick = Callable[[str, int, int], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class ReconcileReport:
    """Rows expected against records loaded, from the last reconcile."""

    expected: int
    """Rows in the batch."""
    refused: int
    """Rows the checks refused; never loaded."""
    good: int
    found: int
    """Good rows whose record the loader made and finds still there."""
    changed_since: int
    """Of those, rows that differ from what was loaded (loaded again they would update)."""
    never_loaded: int
    gone: int
    """Rows whose record was loaded and is no longer there."""
    balanced: bool
    problems: tuple[tuple[int, str, str], ...]
    """(line, column, reason) for every row with a problem; never a value."""


def _spec(kind: str) -> KindSpec:
    spec = BY_KIND.get(kind)
    if spec is None:
        raise ValidationError("that is not a kind of record the loader takes")
    return spec


def _clean_name(file_name: str) -> str:
    name = posixpath.basename(file_name.replace("\\", "/")).strip()
    if not name.lower().endswith(SHEET_ENDINGS):
        raise ValidationError("upload a CSV file or an Excel workbook (.xlsx)")
    return name[:200]


class LoaderSetup:
    """What staff set up once and reuse: saved column mappings (platform database) and the
    buckets files may be staged from."""

    def __init__(
        self,
        *,
        mappings: MappingStore | None = None,
        sources: SourceCatalog | None = None,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._mappings = mappings
        self._sources = sources
        self._now = now
        self._new_id = new_id

    def document_source(self, key: str) -> DocumentSource | None:
        found = self._sources.source(key) if self._sources else None
        return found[1] if found else None

    def sources(self) -> list[SourceInfo]:
        return self._sources.sources() if self._sources else []

    def source_for(self, key: str) -> tuple[SourceInfo, DocumentSource]:
        found = self._sources.source(key) if self._sources else None
        if found is None:
            raise ServiceUnavailableError(
                "that bucket is not set up. It needs the owner's AWS account details"
            )
        return found

    def source_files(self, key: str, prefix: str) -> list[SourceFile]:
        prefix = prefix.strip().lstrip("/")
        if len(prefix) > 300:
            raise ValidationError("a folder in the bucket is at most 300 characters")
        _info, source = self.source_for(key)
        try:
            return source.list(prefix, limit=500)
        except OutsideSystemError as error:
            raise ServiceUnavailableError(str(error)) from None

    async def saved(self, mapping_id: UUID) -> SavedMapping:
        found = await self._mappings.get(mapping_id) if self._mappings else None
        if found is None:
            raise NotFoundError("that saved mapping is not there")
        return found

    async def saved_mappings(self, kind: str | None) -> list[SavedMapping]:
        if kind is not None:
            _spec(kind)
        return await self._mappings.mappings(kind) if self._mappings else []

    async def save_mapping(
        self, *, kind: str, name: str, mapping: Mapping[str, str], by: str
    ) -> SavedMapping:
        if self._mappings is None:
            raise ServiceUnavailableError("saved mappings are not available")
        spec = _spec(kind)
        label = " ".join(name.split())[:80]
        if len(label) < 2:
            raise ValidationError("give the mapping a name")
        allowed = {LEGACY_ID, *(c.name for c in spec.columns)}
        kept: dict[str, str] = {}
        for header, target in mapping.items():
            header = " ".join(str(header).split())[:120]
            target = str(target or "").strip()
            if not header or not target:
                continue
            if target not in allowed:
                raise ValidationError(f"{target[:60]} is not a column of {kind}")
            kept[header] = target
        if not kept:
            raise ValidationError("the mapping maps no column")
        now = self._now()
        return await self._mappings.save(
            SavedMapping(
                id=self._new_id(),
                kind=kind,
                name=label,
                mapping=kept,
                created_by=" ".join(by.split())[:120],
                created_at=now,
                updated_at=now,
            )
        )

    async def delete_mapping(self, mapping_id: UUID) -> None:
        if self._mappings is None or not await self._mappings.delete(mapping_id):
            raise NotFoundError("that saved mapping is not there")


class StagingService:
    def __init__(
        self,
        batches: BatchStore,
        loader: LoaderService,
        *,
        reader: SheetReader,
        setup: LoaderSetup | None = None,
        keep_days: int = 7,
        max_rows: int = DEFAULT_MAX_ROWS,
        progress: ProgressSink | None = None,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._batches = batches
        self._loader = loader
        self._reader = reader
        self._setup = setup or LoaderSetup(now=now, new_id=new_id)
        self._keep = timedelta(days=max(1, keep_days))
        self._max_rows = max(1, min(max_rows, DEFAULT_MAX_ROWS))
        self._progress = progress
        self._now = now
        self._new_id = new_id

    @property
    def max_rows(self) -> int:
        return self._max_rows

    # ---- reading -------------------------------------------------------------------------

    async def batch(self, tenant_id: UUID, batch_id: UUID) -> Batch:
        found = await self._batches.get_batch(tenant_id, batch_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that batch is not in this organization's records")
        return found

    async def batches(self, tenant_id: UUID, *, limit: int = 50, offset: int = 0) -> list[Batch]:
        return await self._batches.batches(
            tenant_id, limit=max(1, min(limit, 200)), offset=max(0, offset)
        )

    async def rows(
        self,
        tenant_id: UUID,
        batch_id: UUID,
        *,
        only_problems: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[StagedRow], int]:
        batch = await self.batch(tenant_id, batch_id)
        if batch.status == "cleared":
            return [], 0
        rows = await self._batches.rows(
            tenant_id,
            batch_id,
            only_problems=only_problems,
            limit=max(1, min(limit, 200)),
            offset=max(0, offset),
        )
        total = await self._batches.count_rows(tenant_id, batch_id, only_problems=only_problems)
        return rows, total

    def suggested(self, batch: Batch) -> dict[str, str]:
        return suggest_mapping(_spec(batch.kind), batch.header)

    @staticmethod
    def _idle(batch: Batch) -> None:
        if batch.busy:
            raise ConflictError("a job is queued or running on this batch. Wait for it to finish")

    # ---- staging -------------------------------------------------------------------------

    async def stage(
        self,
        tenant_id: UUID,
        *,
        kind: str,
        file_name: str,
        data: bytes,
        by: str,
        mapping_id: UUID | None = None,
        source: BatchSource = "upload",
        source_bucket: str = "",
        source_key: str = "",
    ) -> Batch:
        """Keep a file as a staged batch. Nothing is loaded."""
        spec = _spec(kind)
        name = _clean_name(file_name)
        if not data:
            raise ValidationError("the file is empty")
        limit = MAX_UPLOAD_BYTES if source == "upload" else MAX_FILE_BYTES
        if len(data) > limit:
            raise ValidationError(
                f"a file can be at most {limit // (1024 * 1024)} MB. Split it into several files"
            )
        raw_header, raw_rows = self._reader(name, data, limit=self._max_rows)
        kept, header, dropped = keep_columns(raw_header)
        if not header:
            raise ValidationError("the file's first row has no column names")
        if len(raw_rows) > self._max_rows:
            raise ValidationError(
                f"a file can hold at most {self._max_rows:,} rows. Split it into several files"
            )
        rows = [
            StagedRow(
                line=line, cells=tuple(clip(cells[i]) if i < len(cells) else "" for i in kept)
            )
            for line, cells in raw_rows
        ]
        if not rows:
            raise ValidationError("the file has no rows under its column names")
        mapping = suggest_mapping(spec, header)
        if mapping_id is not None:
            saved = await self._setup.saved(mapping_id)
            if saved.kind != kind:
                raise ValidationError("that saved mapping is for another kind of record")
            mapping = clean_mapping(spec, header, saved.mapping)
        now = self._now()
        batch = Batch(
            id=self._new_id(),
            tenant_id=tenant_id,
            kind=kind,
            file_name=name,
            source=source,
            header=tuple(header),
            mapping=mapping,
            row_count=len(rows),
            status="staged",
            created_by=" ".join(by.split())[:120],
            created_at=now,
            updated_at=now,
            keep_until=now + self._keep,
            source_bucket=source_bucket,
            source_key=source_key,
            dropped=tuple(dropped),
            file_problems=tuple(mapping_problems(spec, header, mapping)),
        )
        await self._batches.add_batch(batch, rows)
        await self._batches.commit()
        log.info("loader.batch_staged", batch_id=str(batch.id), kind=kind, rows=len(rows))
        return batch

    async def stage_from_source(
        self,
        tenant_id: UUID,
        *,
        kind: str,
        source_key: str,
        file_key: str,
        by: str,
        mapping_id: UUID | None = None,
    ) -> Batch:
        info, source = self._setup.source_for(source_key)
        key = file_key.strip()
        if not key or len(key) > 500 or key.endswith("/"):
            raise ValidationError("choose a file in the bucket")
        name = _clean_name(key)
        try:
            data = source.fetch(key)
        except OutsideSystemError as error:
            raise ServiceUnavailableError(str(error)) from None
        return await self.stage(
            tenant_id,
            kind=kind,
            file_name=name,
            data=data,
            by=by,
            mapping_id=mapping_id,
            source="s3",
            source_bucket=info.key,
            source_key=key,
        )

    # ---- mapping -------------------------------------------------------------------------

    async def set_mapping(
        self, tenant_id: UUID, batch_id: UUID, mapping: Mapping[str, str]
    ) -> Batch:
        batch = await self.batch(tenant_id, batch_id)
        self._idle(batch)
        spec = _spec(batch.kind)
        cleaned = clean_mapping(spec, batch.header, mapping)
        allowed = {LEGACY_ID, IGNORE, *(c.name for c in spec.columns)}
        for target in cleaned.values():
            if target not in allowed:
                raise ValidationError(f"{target[:60]} is not a column of {batch.kind}")
        return await self._save(
            batch,
            "staged",
            mapping=cleaned,
            file_problems=tuple(mapping_problems(spec, batch.header, cleaned)),
            estimate={},
        )

    # ---- fixing rows ---------------------------------------------------------------------

    async def edit_row(
        self, tenant_id: UUID, batch_id: UUID, line: int, cells: Mapping[str, str]
    ) -> StagedRow:
        """Change a row's values by column name. The batch must be checked again."""
        batch = await self.batch(tenant_id, batch_id)
        self._idle(batch)
        if batch.status not in ("staged", "validated"):
            raise ConflictError(f"a batch that is {batch.status} cannot be changed")
        unknown = [name for name in cells if name not in batch.header]
        if unknown:
            raise ValidationError(f"the file has no column {unknown[0][:60]}")
        found = await self._batches.rows(tenant_id, batch_id, lines=[line])
        if not found:
            raise NotFoundError("that row is not in this batch")
        row = found[0]
        changed = tuple(
            clip(cells[name]) if name in cells else row.cells[index]
            for index, name in enumerate(batch.header)
        )
        await self._batches.put_cells(tenant_id, batch_id, line, changed)
        await self._save(batch, "staged")
        log.info("loader.batch_row_edited", batch_id=str(batch.id))
        return replace(row, cells=changed, edited=True)

    # ---- background jobs -----------------------------------------------------------------

    async def queue(
        self,
        tenant_id: UUID,
        batch_id: UUID,
        action: JobAction,
        *,
        by: str,
        expected_rows: int | None = None,
    ) -> Batch:
        """Ask for a check of the whole batch, a load or a reconcile, run in the background.
        Refused at once for what the job itself would refuse. A batch whose mapping is not
        right is not queued: its problems are shown straight away."""
        batch = await self.batch(tenant_id, batch_id)
        self._idle(batch)
        if action == "validate":
            self._can_validate(batch)
            problems = mapping_problems(_spec(batch.kind), batch.header, batch.mapping)
            if problems:
                return await self._save(batch, "staged", file_problems=tuple(problems), estimate={})
        elif action == "load":
            self._can_load(batch, expected_rows)
        else:
            self._can_reconcile(batch)
        job = BatchJob(
            action=action,
            state="queued",
            queued_by=" ".join(by.split())[:120],
            queued_at=self._now(),
            expected_rows=expected_rows,
        )
        queued = await self._save(batch, batch.status, job=job)
        log.info("loader.batch_job_queued", batch_id=str(batch.id), action=action)
        return queued

    async def run_queued(self, tenant_id: UUID) -> int:
        """Run this organization's queued jobs, oldest first, one after another. Marks a
        job that stopped saying how far it is as failed first. Returns how many ran."""
        for stalled in await self._batches.stalled(tenant_id, self._now() - STALL_AFTER):
            if stalled.job is not None:
                await self._save(
                    stalled,
                    stalled.status,
                    job=replace(
                        stalled.job,
                        state="failed",
                        finished_at=self._now(),
                        message=(
                            "the job stopped without finishing. Start it again; a load run"
                            " again changes nothing already loaded"
                        ),
                    ),
                )
        ran = 0
        for waiting in await self._batches.queued(tenant_id):
            if await self._batches.claim(tenant_id, waiting.id, self._now()):
                await self._batches.commit()
                await self._perform(await self.batch(tenant_id, waiting.id))
                ran += 1
        return ran

    async def _perform(self, batch: Batch) -> Batch:
        job = batch.job
        assert job is not None
        said: list[tuple[str, int, int]] = [(job.phase, job.done, job.total)]
        tick = self._ticker(batch, said)
        try:
            if job.action == "validate":
                self._can_validate(batch)
                done = await self._validate(batch, None, job.queued_by, tick)
                ok = done.status == "validated"
            elif job.action == "load":
                self._can_load(batch, job.expected_rows)
                done = await self._load(batch, job.queued_by, tick)
                ok = done.status == "loaded"
            else:
                self._can_reconcile(batch)
                done = await self._reconcile(batch, job.queued_by, tick)
                ok = True
            message = "" if ok else "; ".join(i.reason for i in done.file_problems)[:300]
            phase, so_far, total = said[-1]
            finished = replace(
                job,
                state="done" if ok else "failed",
                finished_at=self._now(),
                phase=phase,
                done=total if ok else so_far,
                total=total,
                message=message or ("" if ok else "see the problems on the batch"),
            )
        except Exception as error:
            await self._batches.rollback()
            log.exception("loader.batch_job_failed", batch_id=str(batch.id), action=job.action)
            done = await self.batch(batch.tenant_id, batch.id)
            words = str(error) if isinstance(error, ConnectError) else type(error).__name__
            phase, so_far, total = said[-1]
            finished = replace(
                job,
                state="failed",
                finished_at=self._now(),
                phase=phase,
                done=so_far,
                total=total,
                message=f"stopped: {words}"[:300],
            )
        saved = await self._save(done, done.status, job=finished)
        log.info(
            "loader.batch_job_finished",
            batch_id=str(batch.id),
            action=job.action,
            state=finished.state,
        )
        return saved

    def _ticker(self, batch: Batch, said: list[tuple[str, int, int]]) -> Tick:
        """Keeps the last word on how far the job is (for the finished job) and passes it to
        the progress sink, when there is one."""
        sink = self._progress

        async def tick(phase: str, done: int, total: int) -> None:
            said.append((phase, done, total))
            if sink is not None:
                await sink.progress(batch.tenant_id, batch.id, phase, done, total)

        return tick

    # ---- checking, loading, reconciling --------------------------------------------------

    @staticmethod
    def _can_validate(batch: Batch) -> None:
        if batch.status not in ("staged", "validated"):
            raise ConflictError(f"a batch that is {batch.status} is not checked again")

    @staticmethod
    def _can_load(batch: Batch, expected_rows: int | None) -> None:
        if batch.status != "validated":
            raise ConflictError("check the whole batch before loading it")
        if expected_rows != batch.row_count - batch.error_rows:
            raise ConflictError("the batch changed since you confirmed it. Look at it again")

    @staticmethod
    def _can_reconcile(batch: Batch) -> None:
        if batch.status not in ("loaded", "reconciled"):
            raise ConflictError("load the batch before reconciling it")

    def _folder(self, batch: Batch, rows: Sequence[StagedRow]) -> BatchFolder:
        documents: DocumentSource | None = None
        if batch.source == "s3" and batch.source_bucket:
            documents = self._setup.document_source(batch.source_bucket)
        return BatchFolder(batch, rows, documents=documents)

    async def _run(
        self,
        batch: Batch,
        rows: Sequence[StagedRow],
        mode: RunMode,
        by: str,
        tick: Tick | None = None,
    ) -> tuple[Run, dict[int, list[RowIssue]], list[RowIssue]]:
        folder = self._folder(batch, rows)
        run = await self._loader.run(batch.tenant_id, folder, mode, run_by=by, progress=tick)
        problems: list[Problem] = []
        if run.problem_count:
            problems = await self._loader.problems(batch.tenant_id, run.id, limit=MAX_PROBLEMS)
        by_line: dict[int, list[RowIssue]] = {}
        whole: list[RowIssue] = []
        for problem in problems:
            line = folder.line_of(problem.row)
            issue = RowIssue(problem.field, problem.reason)
            if line < 2:
                whole.append(issue)
            else:
                by_line.setdefault(line, []).append(issue)
        return run, by_line, whole

    @staticmethod
    def _notes(run: Run) -> list[RowIssue]:
        """A note when more problems were found than are kept on rows."""
        if run.problem_count <= MAX_PROBLEMS:
            return []
        return [
            RowIssue(
                "",
                f"{run.problem_count:,} problems were found; the first {MAX_PROBLEMS:,} are"
                " shown on their rows. Fix those and check again",
            )
        ]

    @staticmethod
    def _not_loaded(run: Run, kind: str, *outcomes: str) -> int:
        counts = run.counts.get(kind, {})
        return sum(int(counts.get(outcome, 0)) for outcome in outcomes)

    async def validate(
        self, tenant_id: UUID, batch_id: UUID, *, by: str, lines: Sequence[int] | None = None
    ) -> Batch:
        """Check the whole batch, or only the rows named (after fixing them), at once. Only
        a check of the whole batch makes it ready to load. Writes nothing to the records.
        Staff check a whole batch through `queue`; this is what the job runs."""
        batch = await self.batch(tenant_id, batch_id)
        self._idle(batch)
        self._can_validate(batch)
        return await self._validate(batch, lines, by, None)

    async def _validate(
        self, batch: Batch, lines: Sequence[int] | None, by: str, tick: Tick | None
    ) -> Batch:
        tenant_id, batch_id = batch.tenant_id, batch.id
        spec = _spec(batch.kind)
        problems = mapping_problems(spec, batch.header, batch.mapping)
        if problems:
            return await self._save(batch, "staged", file_problems=tuple(problems), estimate={})
        whole_batch = lines is None
        rows = await self._batches.rows(tenant_id, batch_id, lines=None if whole_batch else lines)
        if not rows:
            raise ValidationError("choose rows of this batch to check")
        run, by_line, whole = await self._run(batch, rows, "validate", by, tick)
        named = {row.line for row in rows}
        await self._batches.set_problems(
            tenant_id,
            batch_id,
            {line: by_line.get(line, []) for line in named},
            all_rows=whole_batch,
        )
        if not whole_batch:
            was = {row.line for row in rows if row.problems}
            now_bad = {line for line in named if by_line.get(line)}
            error_rows = max(0, batch.error_rows - len(was - now_bad) + len(now_bad - was))
            return await self._save(batch, "staged", error_rows=error_rows)
        ready = run.status == "validated" and not whole
        return await self._save(
            batch,
            "validated" if ready else "staged",
            error_rows=self._not_loaded(run, batch.kind, "error", "conflict"),
            file_problems=tuple(whole + self._notes(run)),
            estimate=dict(run.counts.get(batch.kind, {})),
            validated_run_id=run.id,
        )

    async def load(self, tenant_id: UUID, batch_id: UUID, *, by: str, expected_rows: int) -> Batch:
        """Load the batch's good rows through each record's owner, at once. Only a validated
        batch loads, and only when the count staff confirmed is still the count of good rows.
        Staff load through `queue`; this is what the job runs."""
        batch = await self.batch(tenant_id, batch_id)
        self._idle(batch)
        self._can_load(batch, expected_rows)
        return await self._load(batch, by, None)

    async def _load(self, batch: Batch, by: str, tick: Tick | None) -> Batch:
        rows = await self._batches.rows(batch.tenant_id, batch.id)
        run, by_line, whole = await self._run(batch, rows, "load", by, tick)
        await self._batches.set_problems(batch.tenant_id, batch.id, by_line, all_rows=True)
        counts = dict(run.counts.get(batch.kind, {}))
        if run.status != "done":
            whole.append(RowIssue("", run.message or "the load stopped"))
        log.info("loader.batch_loaded", batch_id=str(batch.id), status=run.status, **counts)
        return await self._save(
            batch,
            "loaded" if run.status == "done" else "validated",
            error_rows=self._not_loaded(run, batch.kind, "error", "conflict", "skipped"),
            file_problems=tuple(whole + self._notes(run)),
            load_run_id=run.id,
            loaded_counts=counts,
        )

    async def reconcile(self, tenant_id: UUID, batch_id: UUID, *, by: str) -> Batch:
        """Count the batch's rows against the records the loader made and finds still
        there, at once. Staff reconcile through `queue`; this is what the job runs."""
        batch = await self.batch(tenant_id, batch_id)
        self._idle(batch)
        self._can_reconcile(batch)
        return await self._reconcile(batch, by, None)

    async def _reconcile(self, batch: Batch, by: str, tick: Tick | None) -> Batch:
        rows = await self._batches.rows(batch.tenant_id, batch.id)
        run, by_line, whole = await self._run(batch, rows, "reconcile", by, tick)
        await self._batches.set_problems(batch.tenant_id, batch.id, by_line, all_rows=True)
        counts = dict(run.counts.get(batch.kind, {}))
        refused = sum(1 for issues in by_line.values() if any(issue.field for issue in issues))
        gone = sum(1 for issues in by_line.values() if issues and not any(i.field for i in issues))
        counts["refused"] = refused
        counts["gone"] = gone
        return await self._save(
            batch,
            "reconciled",
            error_rows=self._not_loaded(run, batch.kind, "error", "conflict", "skipped"),
            file_problems=tuple(whole + self._notes(run)),
            reconcile_run_id=run.id,
            reconciled_counts=counts,
        )

    async def report(self, tenant_id: UUID, batch_id: UUID) -> ReconcileReport:
        batch = await self.batch(tenant_id, batch_id)
        if batch.status not in ("reconciled", "cleared") or not batch.reconciled_counts:
            raise ConflictError("reconcile the batch first")
        counts = batch.reconciled_counts
        refused = counts.get("refused", 0)
        good = batch.row_count - refused
        found = counts.get("unchanged", 0) + counts.get("conflict", 0)
        problems: list[tuple[int, str, str]] = []
        if batch.status != "cleared":
            for row in await self._batches.rows(tenant_id, batch_id, only_problems=True):
                problems.extend((row.line, i.field, i.reason) for i in row.problems)
        problems.extend((0, i.field, i.reason) for i in batch.file_problems)
        return ReconcileReport(
            expected=batch.row_count,
            refused=refused,
            good=good,
            found=found,
            changed_since=counts.get("conflict", 0),
            never_loaded=counts.get("skipped", 0),
            gone=counts.get("gone", 0),
            balanced=found == good,
            problems=tuple(problems),
        )

    # ---- clearing ------------------------------------------------------------------------

    async def clear(self, tenant_id: UUID, batch_id: UUID, *, reason: str) -> Batch:
        """Delete the batch's rows; the counts stay. Records already loaded stay."""
        batch = await self.batch(tenant_id, batch_id)
        if batch.status == "cleared":
            return batch
        self._idle(batch)
        return await self._clear(batch, " ".join(reason.split())[:200] or "cleared by staff")

    async def _clear(self, batch: Batch, reason: str) -> Batch:
        await self._batches.delete_rows(batch.tenant_id, batch.id)
        cleared = await self._save(batch, "cleared", cleared_at=self._now(), cleared_reason=reason)
        log.info("loader.batch_cleared", batch_id=str(batch.id))
        return cleared

    async def clear_expired(self, tenant_id: UUID) -> int:
        """Clear every batch past its keep-until date, unless a job is on it. Returns how
        many."""
        due = [b for b in await self._batches.due(tenant_id, self._now()) if not b.busy]
        for batch in due:
            await self._clear(batch, "kept until its date, then cleared")
        return len(due)

    async def _save(self, batch: Batch, status: BatchStatus, **changes: object) -> Batch:
        check_batch_move(batch.status, status)
        saved = replace(batch, status=status, updated_at=self._now(), **changes)  # type: ignore[arg-type]
        await self._batches.save_batch(saved)
        await self._batches.commit()
        return saved
