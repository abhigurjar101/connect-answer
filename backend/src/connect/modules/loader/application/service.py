"""The loader's use cases: validate a load folder, load it, reconcile it.

A run first validates everything: the manifest, each file's checksum, header and row count,
each row's values and the records it names. A problem with the manifest, a file or a
header (a social security number column among them) fails the run before anything is
written. A row with a problem is counted as an error and not loaded.

Validating writes nothing to the organization's records: it says what a load would do.
Loading goes kind by kind in the format's order, each row through its owner's target in its
own savepoint, and commits after each kind. The same row loaded again changes nothing. A
changed row changes the record only when the loader made it and nobody changed it since;
otherwise it is a conflict. Reconciling counts the rows in the files against the records
the loader made and finds still there.

No problem, log line or count carries a row's values. Only staff run it, from the command.
"""

from __future__ import annotations

import hashlib
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

import structlog

from connect.integrations.ports import OutsideSystemError
from connect.modules.loader.application.ports import (
    FolderError,
    GroupTarget,
    LoaderStore,
    LoadFolder,
    NotUpdatable,
    Target,
)
from connect.modules.loader.domain.format import (
    BY_KIND,
    FORMAT,
    KINDS,
    MANIFEST,
    MAX_ROWS,
    KindSpec,
    RowProblem,
    canonical,
    check_header,
    clean_row,
    references,
)
from connect.modules.loader.domain.runs import (
    MAX_PROBLEMS,
    Counts,
    Entry,
    Outcome,
    Problem,
    Run,
    RunMode,
    RunStatus,
    check_run_move,
)
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    ValidationError,
)
from connect.platform.common.time import utcnow

log = structlog.get_logger(__name__)

Progress = Callable[[str, int, int], Awaitable[None]]
"""Told how far a run is: the phase (checking, loading, reconciling), rows done, rows in all.
Called every `PROGRESS_EVERY` rows and at the end of a phase."""
PROGRESS_EVERY = 500


def _named_kinds(spec: KindSpec) -> set[str]:
    kinds = {c.ref for c in spec.columns if c.type == "ref"}
    if spec.kind == "documents":
        kinds |= {"contacts", "orders"}
    return kinds


def _soft(
    spec: KindSpec, values: Mapping[str, Any], named: Mapping[str, Mapping[str, Entry]]
) -> dict[str, Any]:
    """The row with the records it names resolved where they were loaded."""
    resolved = dict(values)
    for column, kind, legacy_id in references(spec, values):
        entry = named.get(kind, {}).get(legacy_id)
        if entry is not None:
            resolved[column] = entry.record_id
    return resolved


class _Fatal(Exception):
    """The run cannot go on: the manifest or a file is wrong."""


@dataclass
class _Row:
    number: int
    values: dict[str, Any]


@dataclass
class _Plan:
    """What validation found: each kind's good rows, the manifest's facts, the problems."""

    rows: dict[str, list[_Row]] = field(default_factory=dict[str, list[_Row]])
    counts: dict[str, Counts] = field(default_factory=dict[str, Counts])
    problems: list[Problem] = field(default_factory=list[Problem])
    fatal: bool = False
    source_system: str = ""
    manifest_sha256: str = ""

    def problem(self, kind: str, row: int, column: str, reason: str) -> None:
        self.problems.append(Problem(kind=kind, row=row, field=column, reason=reason[:300]))

    def count(self, kind: str) -> Counts:
        return self.counts.setdefault(kind, Counts())


class LoaderService:
    def __init__(
        self,
        store: LoaderStore,
        *,
        targets: Mapping[str, Target],
        groups: Mapping[str, GroupTarget] | None = None,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._store = store
        self._targets = targets
        self._groups: Mapping[str, GroupTarget] = groups or {}
        self._now = now
        self._new_id = new_id
        self._progress: Progress | None = None
        self._loaded = 0
        self._to_load = 0

    async def _tick(self, phase: str, done: int, total: int) -> None:
        if self._progress is not None and (done % PROGRESS_EVERY == 0 or done >= total):
            await self._progress(phase, done, total)

    # ---- runs ----------------------------------------------------------------------------

    async def _move(self, run: Run, to: RunStatus, **changes: Any) -> Run:
        check_run_move(run.status, to)
        moved = replace(run, status=to, updated_at=self._now(), **changes)
        ends = to in ("done", "failed", "cancelled") or (
            to == "validated" and run.mode == "validate"
        )
        if ends and moved.finished_at is None:
            moved = replace(moved, finished_at=self._now())
        await self._store.save_run(moved)
        await self._store.commit()
        log.info("loader.run_moved", run_id=str(run.id), status=to, mode=run.mode)
        return moved

    async def cancel(self, tenant_id: UUID, run_id: UUID) -> Run:
        found = await self._store.get_run(tenant_id, run_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that run is not in this organization's records")
        return await self._move(found, "cancelled", message="cancelled by the person who ran it")

    async def runs(self, tenant_id: UUID, *, limit: int = 50, offset: int = 0) -> list[Run]:
        return await self._store.runs(tenant_id, limit=max(1, min(limit, 200)), offset=offset)

    async def problems(
        self, tenant_id: UUID, run_id: UUID, *, limit: int = 200, offset: int = 0
    ) -> list[Problem]:
        """A run's problems. Raises `NotFoundError` for a run not in these records."""
        found = await self._store.get_run(tenant_id, run_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that run is not in this organization's records")
        return await self._store.problems(
            tenant_id, run_id, limit=max(1, min(limit, 5000)), offset=max(0, offset)
        )

    async def start(
        self, tenant_id: UUID, folder: LoadFolder, mode: RunMode, *, run_by: str = ""
    ) -> Run:
        now = self._now()
        run = Run(
            id=self._new_id(),
            tenant_id=tenant_id,
            mode=mode,
            status="planned",
            folder=folder.name[:200],
            created_at=now,
            updated_at=now,
            run_by=" ".join(run_by.split())[:120],
        )
        await self._store.add_run(run)
        await self._store.commit()
        return run

    async def run(
        self,
        tenant_id: UUID,
        folder: LoadFolder,
        mode: RunMode,
        *,
        run_by: str = "",
        progress: Progress | None = None,
    ) -> Run:
        """Validate, then load or reconcile when asked. Returns the run as it ended."""
        run = await self.start(tenant_id, folder, mode, run_by=run_by)
        return await self.go(run, folder, progress=progress)

    async def go(self, run: Run, folder: LoadFolder, *, progress: Progress | None = None) -> Run:
        self._progress = progress
        try:
            return await self._go(run, folder)
        finally:
            self._progress = None

    async def _go(self, run: Run, folder: LoadFolder) -> Run:
        run = await self._move(run, "validating")
        plan = _Plan()
        try:
            await self._validate(run.tenant_id, folder, plan, estimate=run.mode == "validate")
        except _Fatal:
            plan.fatal = True
        run = replace(run, source_system=plan.source_system, manifest_sha256=plan.manifest_sha256)
        if plan.fatal:
            return await self._finish(run, plan, "failed", "the folder cannot be loaded")
        if run.mode == "validate":
            return await self._finish(run, plan, "validated", "")
        run = await self._move(run, "validated", counts=self._counts(plan))
        if run.mode == "reconcile":
            await self._reconcile(run.tenant_id, plan)
            return await self._finish(run, plan, "done", "")
        run = await self._move(run, "loading")
        self._loaded = 0
        self._to_load = sum(len(rows) for rows in plan.rows.values())
        try:
            for spec in KINDS:
                if spec.kind in plan.rows:
                    await self._load_kind(run.tenant_id, spec, plan, folder, run.id)
                    run = replace(run, counts=self._counts(plan))
                    await self._store.save_run(run)
                    await self._store.commit()
        except Exception as error:
            log.exception("loader.run_failed", run_id=str(run.id))
            return await self._finish(run, plan, "failed", f"stopped: {type(error).__name__}")
        return await self._finish(run, plan, "done", "")

    async def _finish(self, run: Run, plan: _Plan, to: RunStatus, message: str) -> Run:
        kept = plan.problems[:MAX_PROBLEMS]
        if kept:
            await self._store.add_problems(run, kept)
        return await self._move(
            run,
            to,
            counts=self._counts(plan),
            problem_count=len(plan.problems),
            message=message,
        )

    @staticmethod
    def _counts(plan: _Plan) -> dict[str, dict[str, int]]:
        return {kind: counts.as_dict() for kind, counts in plan.counts.items()}

    # ---- validating ----------------------------------------------------------------------

    def _manifest(self, folder: LoadFolder, plan: _Plan) -> dict[str, tuple[str, int, str]]:
        try:
            sha, found = folder.manifest()
        except FolderError as error:
            plan.problem("", 0, MANIFEST, str(error))
            raise _Fatal() from None
        plan.manifest_sha256 = sha
        if not isinstance(found, dict) or found.get("format") != FORMAT:  # pyright: ignore
            plan.problem("", 0, "format", f"the manifest's format is not {FORMAT}")
            raise _Fatal()
        manifest: dict[str, Any] = found  # pyright: ignore[reportUnknownVariableType]
        plan.source_system = " ".join(str(manifest.get("source_system", "")).split())[:120]
        files = manifest.get("files")
        if not isinstance(files, list) or not files:
            plan.problem("", 0, "files", "the manifest lists no files")
            raise _Fatal()
        listed: dict[str, tuple[str, int, str]] = {}
        for item in files:  # pyright: ignore[reportUnknownVariableType]
            if not isinstance(item, dict):
                plan.problem("", 0, "files", "each file is an object")
                raise _Fatal()
            kind = str(item.get("kind", ""))  # pyright: ignore[reportUnknownMemberType]
            spec = BY_KIND.get(kind)
            name = str(item.get("file", ""))  # pyright: ignore[reportUnknownMemberType]
            rows = item.get("rows")  # pyright: ignore[reportUnknownMemberType]
            sha256 = str(item.get("sha256", "")).lower()  # pyright: ignore
            if spec is None:
                plan.problem(kind[:60], 0, "kind", "not a kind the loader takes")
            elif name != spec.file:
                plan.problem(kind, 0, "file", f"the file of this kind is {spec.file}")
            elif kind in listed:
                plan.problem(kind, 0, "kind", "listed twice")
            elif isinstance(rows, bool) or not isinstance(rows, int) or not 0 <= rows <= MAX_ROWS:
                plan.problem(kind, 0, "rows", f"a row count from 0 to {MAX_ROWS}")
            elif len(sha256) != 64:
                plan.problem(kind, 0, "sha256", "a SHA-256 in hexadecimal")
            else:
                listed[kind] = (name, rows, sha256)
        if plan.problems:
            raise _Fatal()
        return listed

    async def _validate(
        self, tenant_id: UUID, folder: LoadFolder, plan: _Plan, *, estimate: bool
    ) -> None:
        listed = self._manifest(folder, plan)
        files: dict[str, list[dict[str, str]]] = {}
        for spec in KINDS:
            if spec.kind not in listed:
                continue
            name, rows, sha256 = listed[spec.kind]
            try:
                found_sha, header, raw_rows = folder.read(name)
            except FolderError as error:
                plan.problem(spec.kind, 0, name, str(error))
                continue
            if found_sha != sha256:
                plan.problem(spec.kind, 0, name, "the file is not the one the manifest lists")
            for column, reason in check_header(spec, header):
                plan.problem(spec.kind, 1, column, reason)
            if len(raw_rows) != rows:
                plan.problem(
                    spec.kind, 0, name, f"the file has {len(raw_rows)} rows, the manifest {rows}"
                )
            files[spec.kind] = raw_rows
        if plan.problems:
            raise _Fatal()
        known: dict[str, set[str]] = {}
        total = sum(len(rows) for rows in files.values())
        checked = 0
        for spec in KINDS:
            if spec.kind not in files:
                continue
            loaded = await self._store.entries(tenant_id, spec.kind)
            known[spec.kind] = set(loaded)
            good: list[_Row] = []
            seen: set[str] = set()
            counts = plan.count(spec.kind)
            for index, raw in enumerate(files[spec.kind]):
                number = index + 2
                counts.add("read")
                checked += 1
                await self._tick("checking", checked, total)
                try:
                    values = clean_row(spec, raw)
                    if values["legacy_id"] in seen:
                        raise RowProblem("legacy_id", "the legacy_id is given twice in the file")
                    seen.add(values["legacy_id"])
                    for column, kind, legacy_id in references(spec, values):
                        if kind not in known:
                            known[kind] = set(await self._store.entries(tenant_id, kind))
                        if legacy_id not in known[kind]:
                            raise RowProblem(
                                column,
                                f"names a {kind} record that is neither in the files nor"
                                " loaded before",
                            )
                    if spec.kind == "documents":
                        self._check_file(folder, values)
                except RowProblem as problem:
                    plan.problem(spec.kind, number, problem.field, problem.reason)
                    counts.add("error")
                    continue
                good.append(_Row(number, values))
            known[spec.kind] |= {row.values["legacy_id"] for row in good}
            plan.rows[spec.kind] = good
            if estimate:
                await self._estimate(tenant_id, spec, good, loaded, plan)

    def _check_file(self, folder: LoadFolder, values: Mapping[str, Any]) -> bytes:
        try:
            data = folder.file_bytes(str(values["file"]))
        except FolderError as error:
            raise RowProblem("file", str(error)) from None
        if hashlib.sha256(data).hexdigest() != values["sha256"]:
            raise RowProblem("sha256", "the file is not the one the row names")
        return data

    async def _estimate(
        self,
        tenant_id: UUID,
        spec: KindSpec,
        rows: Sequence[_Row],
        loaded: Mapping[str, Entry],
        plan: _Plan,
    ) -> None:
        """What a load would do with each good row, reading only."""
        counts = plan.count(spec.kind)
        named = {k: await self._store.entries(tenant_id, k) for k in _named_kinds(spec)}
        for row in rows:
            entry = loaded.get(row.values["legacy_id"])
            if entry is None:
                counts.add("created")
                continue
            if entry.row_hash == await self._store.fingerprint(canonical(spec, row.values)):
                counts.add("unchanged")
                continue
            if spec.group:
                counts.add("updated")
                continue
            target = self._targets.get(spec.kind)
            soft = _soft(spec, row.values, named)
            state = await target.state(tenant_id, entry.record_id, soft) if target else None
            if state is None or await self._store.fingerprint(state) != entry.record_stamp:
                counts.add("conflict")
                plan.problem(spec.kind, row.number, "", "the record changed since it was loaded")
            else:
                counts.add("updated")

    # ---- loading -------------------------------------------------------------------------

    def _resolve(
        self, spec: KindSpec, values: Mapping[str, Any], loaded: Mapping[str, Mapping[str, Entry]]
    ) -> dict[str, Any]:
        resolved = dict(values)
        for column, kind, legacy_id in references(spec, values):
            entry = loaded.get(kind, {}).get(legacy_id)
            if entry is None:
                raise RowProblem(column, f"the {kind} record it names was not loaded")
            resolved[column] = entry.record_id
        return resolved

    async def _load_kind(
        self, tenant_id: UUID, spec: KindSpec, plan: _Plan, folder: LoadFolder, run_id: UUID
    ) -> None:
        loaded: dict[str, dict[str, Entry]] = {
            spec.kind: await self._store.entries(tenant_id, spec.kind)
        }
        for kind in _named_kinds(spec):
            if kind not in loaded:
                loaded[kind] = await self._store.entries(tenant_id, kind)
        if spec.group:
            await self._load_groups(tenant_id, spec, plan, loaded, run_id)
            return
        target = self._targets.get(spec.kind)
        counts = plan.count(spec.kind)
        for row in plan.rows[spec.kind]:
            outcome = await self._load_row(
                tenant_id, spec, row, target, loaded, folder, run_id, plan
            )
            counts.add(outcome)
            self._loaded += 1
            await self._tick("loading", self._loaded, self._to_load)

    async def _load_row(
        self,
        tenant_id: UUID,
        spec: KindSpec,
        row: _Row,
        target: Target | None,
        loaded: dict[str, dict[str, Entry]],
        folder: LoadFolder,
        run_id: UUID,
        plan: _Plan,
    ) -> Outcome:
        legacy_id = str(row.values["legacy_id"])
        try:
            if target is None:
                raise RowProblem("", "this kind is not loaded here")
            resolved = self._resolve(spec, row.values, loaded)
            if spec.kind == "documents":
                resolved["data"] = self._check_file(folder, row.values)
        except RowProblem as problem:
            plan.problem(spec.kind, row.number, problem.field, problem.reason)
            return "skipped" if "was not loaded" in problem.reason else "error"
        row_hash = await self._store.fingerprint(canonical(spec, row.values))
        entry = loaded[spec.kind].get(legacy_id)
        if entry is not None and entry.row_hash == row_hash:
            return "unchanged"
        try:
            async with self._store.savepoint():
                if entry is None:
                    record_id = await target.create(tenant_id, resolved)
                else:
                    state = await target.state(tenant_id, entry.record_id, resolved)
                    if state is None:
                        raise NotFoundError("the record it made is no longer there")
                    if await self._store.fingerprint(state) != entry.record_stamp:
                        raise NotUpdatable("the record changed since it was loaded")
                    record_id = entry.record_id
                    await target.update(tenant_id, record_id, resolved)
                state = await target.state(tenant_id, record_id, resolved)
                now = self._now()
                kept = Entry(
                    tenant_id=tenant_id,
                    kind=spec.kind,
                    legacy_id=legacy_id,
                    record_id=record_id,
                    row_hash=row_hash,
                    record_stamp=await self._store.fingerprint(state or ""),
                    run_id=run_id,
                    loaded_at=entry.loaded_at if entry else now,
                    updated_at=now,
                )
                await self._store.put_entry(kept)
        except NotUpdatable as found:
            plan.problem(spec.kind, row.number, "", str(found))
            return "conflict"
        except (ValidationError, ConflictError, NotFoundError, OutsideSystemError) as found:
            plan.problem(spec.kind, row.number, "", str(found))
            return "error"
        loaded[spec.kind][legacy_id] = kept
        return "created" if entry is None else "updated"

    async def _load_groups(
        self,
        tenant_id: UUID,
        spec: KindSpec,
        plan: _Plan,
        loaded: dict[str, dict[str, Entry]],
        run_id: UUID,
    ) -> None:
        target = self._groups.get(spec.kind)
        counts = plan.count(spec.kind)
        groups: dict[UUID, list[tuple[_Row, dict[str, Any], str]]] = {}
        for row in plan.rows[spec.kind]:
            try:
                if target is None:
                    raise RowProblem("", "this kind is not loaded here")
                resolved = self._resolve(spec, row.values, loaded)
            except RowProblem as problem:
                plan.problem(spec.kind, row.number, problem.field, problem.reason)
                counts.add("skipped" if "was not loaded" in problem.reason else "error")
                continue
            row_hash = await self._store.fingerprint(canonical(spec, row.values))
            groups.setdefault(resolved[spec.group], []).append((row, resolved, row_hash))
        if target is None:
            return
        own = loaded[spec.kind]
        for parent_id, members in groups.items():
            entries = [own.get(str(row.values["legacy_id"])) for row, _r, _h in members]
            if all(
                e is not None and e.row_hash == h
                for e, (_r, _v, h) in zip(entries, members, strict=True)
            ):
                for _ in members:
                    counts.add("unchanged")
                continue
            stamps = {e.record_stamp for e in entries if e is not None}
            if stamps:
                state = await target.group_state(tenant_id, parent_id)
                current = await self._store.fingerprint(state or "")
                if current not in stamps or len(stamps) > 1:
                    for (row, _v, h), entry in zip(members, entries, strict=True):
                        if entry is not None and entry.row_hash == h:
                            counts.add("unchanged")
                        else:
                            counts.add("conflict")
                            plan.problem(
                                spec.kind, row.number, "", "the set changed since it was loaded"
                            )
                    continue
            try:
                async with self._store.savepoint():
                    ids = await target.save_group(
                        tenant_id, parent_id, [v for _r, v, _h in members]
                    )
                    stamp = await self._store.fingerprint(
                        await target.group_state(tenant_id, parent_id) or ""
                    )
                    now = self._now()
                    for (row, _v, row_hash), entry in zip(members, entries, strict=True):
                        legacy_id = str(row.values["legacy_id"])
                        kept = Entry(
                            tenant_id=tenant_id,
                            kind=spec.kind,
                            legacy_id=legacy_id,
                            record_id=ids[legacy_id],
                            row_hash=row_hash,
                            record_stamp=stamp,
                            run_id=run_id,
                            loaded_at=entry.loaded_at if entry else now,
                            updated_at=now,
                        )
                        await self._store.put_entry(kept)
                        own[legacy_id] = kept
            except (ValidationError, ConflictError, NotFoundError, OutsideSystemError) as found:
                for row, _v, _h in members:
                    counts.add("error")
                    plan.problem(spec.kind, row.number, "", str(found))
                continue
            self._loaded += len(members)
            await self._tick("loading", self._loaded, self._to_load)
            for (_row, _v, row_hash), entry in zip(members, entries, strict=True):
                counts.add(
                    "created"
                    if entry is None
                    else "unchanged"
                    if entry.row_hash == row_hash
                    else "updated"
                )

    # ---- reconciling ---------------------------------------------------------------------

    async def _reconcile(self, tenant_id: UUID, plan: _Plan) -> None:
        """For each kind: the rows in the files against the records the loader made and
        finds still there, by their owner's own read."""
        total = sum(len(rows) for rows in plan.rows.values())
        seen = 0
        for spec in KINDS:
            if spec.kind not in plan.rows:
                continue
            counts = Counts(read=plan.count(spec.kind).read, error=plan.count(spec.kind).error)
            plan.counts[spec.kind] = counts
            entries = await self._store.entries(tenant_id, spec.kind)
            target = self._targets.get(spec.kind)
            group = self._groups.get(spec.kind)
            present = 0
            named = {k: await self._store.entries(tenant_id, k) for k in _named_kinds(spec)}
            for row in plan.rows[spec.kind]:
                seen += 1
                await self._tick("reconciling", seen, total)
                entry = entries.get(str(row.values["legacy_id"]))
                if entry is None:
                    counts.add("skipped")
                    continue
                if group is not None:
                    there = True
                else:
                    soft = _soft(spec, row.values, named)
                    state = await target.state(tenant_id, entry.record_id, soft) if target else None
                    there = state is not None
                if not there:
                    counts.add("error")
                    plan.problem(spec.kind, row.number, "", "the record it made is no longer there")
                    continue
                present += 1
                same = entry.row_hash == await self._store.fingerprint(canonical(spec, row.values))
                counts.add("unchanged" if same else "conflict")
            files = len(plan.rows[spec.kind])
            if present != files:
                plan.problem(
                    spec.kind,
                    0,
                    "",
                    f"the files have {files} good rows, the organization {present} loaded records",
                )
