"""In-memory test fakes for the Universal Intelligent File Import Engine."""

from __future__ import annotations

from collections.abc import Generator, Sequence
from dataclasses import dataclass, replace
from typing import Any, cast
from uuid import UUID

from connect.integrations.ports import (
    DocumentText,
    LlmConversation,
    LlmError,
    LlmMessage,
    LlmTextDelta,
    LlmToolResult,
    LlmToolSpec,
    LlmTurnEnd,
    MalwareScanResult,
    PageBox,
    PageContent,
    PageLine,
)
from connect.modules.importing.domain.diff import TargetRecord
from connect.modules.importing.domain.models import (
    AuditEvent,
    AvScanStatus,
    FieldDefinition,
    ImportFileRecord,
    ImportJob,
    ImportRow,
    MappingProfile,
    RecordChange,
    RollbackStatus,
    SheetInfo,
)
from connect.modules.importing.domain.normalizers import normalize_phone_e164
from connect.modules.importing.domain.target import (
    CustomFieldSpec,
    EntityMatchQuery,
    ResolvedRowOp,
    RevertOutcome,
    RowApplyOutcome,
)
from connect.platform.common.errors import ConflictError
from connect.platform.common.ids import new_id
from connect.platform.common.time import utcnow

PROTECTED_FIELDS: frozenset[str] = frozenset(
    {
        "status",
        "do_not_contact",
        "unsubscribed",
        "bounced",
        "replied",
        "opted_out",
        "consent",
        "dnc",
        "suppressed",
        "stopped",
    }
)

STANDARD_FIELDS: tuple[FieldDefinition, ...] = (
    FieldDefinition(key="email", label="Email", data_type="email"),
    FieldDefinition(key="first_name", label="First Name", data_type="text"),
    FieldDefinition(key="last_name", label="Last Name", data_type="text"),
    FieldDefinition(key="full_name", label="Full Name", data_type="text"),
    FieldDefinition(key="company", label="Company", data_type="text"),
    FieldDefinition(key="title", label="Job Title", data_type="text"),
    FieldDefinition(key="phone", label="Phone", data_type="phone"),
    FieldDefinition(key="website", label="Website", data_type="url"),
    FieldDefinition(key="city", label="City", data_type="text"),
    FieldDefinition(key="industry", label="Industry", data_type="text"),
    FieldDefinition(key="notes", label="Notes", data_type="text"),
)


class MemoryObjectStore:
    def __init__(self) -> None:
        self.blobs: dict[str, bytes] = {}

    async def put(self, *, key: str, data: bytes, content_type: str) -> str:
        del content_type
        self.blobs[key] = data
        return key

    async def get(self, *, key: str) -> bytes:
        return self.blobs[key]

    async def delete(self, *, key: str) -> None:
        self.blobs.pop(key, None)


class FakeScanner:
    async def scan(self, *, data: bytes, filename: str = "") -> MalwareScanResult:
        del filename
        if b"EICAR" in data or b"INFECTED_PAYLOAD" in data:
            return MalwareScanResult(clean=False, signature="Eicar-Test-Signature", engine="fake")
        return MalwareScanResult(clean=True, engine="fake")


class NoopDispatcher:
    def __init__(self) -> None:
        self.dispatched: list[tuple[str, UUID, UUID, bool]] = []

    async def dispatch_analyze(self, *, tenant_id: UUID, job_id: UUID) -> None:
        self.dispatched.append(("analyze", tenant_id, job_id, False))

    async def dispatch_commit(
        self, *, tenant_id: UUID, job_id: UUID, retry_only: bool = False, offset: int = 0
    ) -> None:
        del offset
        self.dispatched.append(("commit", tenant_id, job_id, retry_only))


class FakeOcrReader:
    def __init__(self, pages: Sequence[Sequence[tuple[str, float | None]]]) -> None:
        self._doc = DocumentText(
            pages=tuple(
                PageContent(
                    number=idx,
                    lines=tuple(
                        PageLine(
                            text=text,
                            box=PageBox(left=0.0, top=0.0, right=1.0, bottom=0.1),
                            confidence=conf,
                        )
                        for text, conf in page_lines
                    ),
                )
                for idx, page_lines in enumerate(pages, start=1)
            )
        )

    def read(self, *, data: bytes, content_type: str) -> DocumentText:
        del data, content_type
        return self._doc


@dataclass
class _FakeConv:
    text: str
    error: Exception | None = None

    def stream_turn(self) -> Generator[LlmTextDelta | LlmTurnEnd]:
        if self.error is not None:
            raise self.error
        yield LlmTextDelta(text=self.text)
        yield LlmTurnEnd(stop_reason="end")

    def add_tool_results(self, results: Sequence[LlmToolResult]) -> None:
        del results


class RecordingFakeModel:
    def __init__(self, reply_text: str = "[]", *, error: Exception | None = None) -> None:
        self.reply_text = reply_text
        self.error = error
        self.calls: list[tuple[str, str]] = []

    def start(
        self,
        *,
        system: str,
        tools: Sequence[LlmToolSpec],
        messages: Sequence[LlmMessage],
    ) -> LlmConversation:
        del tools
        user_msg = "\n".join(m.content for m in messages)
        self.calls.append((system, user_msg))
        return _FakeConv(self.reply_text, error=self.error)


class RaisingFeatureOffModel(RecordingFakeModel):
    def __init__(self) -> None:
        super().__init__(error=LlmError("AI feature is switched off"))


class MemoryImportRepository:
    def __init__(self) -> None:
        self.jobs: dict[UUID, ImportJob] = {}
        self.files: dict[UUID, list[ImportFileRecord]] = {}
        self.rows: dict[UUID, list[ImportRow]] = {}
        self.changes: dict[UUID, list[RecordChange]] = {}
        self.profiles: dict[UUID, MappingProfile] = {}
        self.audits: list[AuditEvent] = []
        self.locks_acquired: list[list[str]] = []

    async def create_job(self, job: ImportJob) -> ImportJob:
        self.jobs[job.id] = job
        return job

    async def get_job(self, tenant_id: UUID, job_id: UUID) -> ImportJob | None:
        job = self.jobs.get(job_id)
        return job if job is not None and job.tenant_id == tenant_id else None

    async def find_by_idempotency(self, tenant_id: UUID, idempotency_key: str) -> ImportJob | None:
        if not idempotency_key:
            return None
        for job in self.jobs.values():
            if job.tenant_id == tenant_id and job.idempotency_key == idempotency_key:
                return job
        return None

    async def list_jobs(
        self, tenant_id: UUID, *, entity_type: str = "", limit: int = 25, offset: int = 0
    ) -> list[ImportJob]:
        found = [
            j
            for j in self.jobs.values()
            if j.tenant_id == tenant_id and (not entity_type or j.entity_type == entity_type)
        ]
        found.sort(key=lambda j: j.created_at, reverse=True)
        return found[offset : offset + limit]

    async def save_job(self, job: ImportJob, *, expected_token: UUID | None = None) -> ImportJob:
        current = self.jobs.get(job.id)
        if (
            current is not None
            and expected_token is not None
            and current.concurrency_token != expected_token
        ):
            raise ConflictError("stale concurrency token")
        updated = replace(job, concurrency_token=new_id())
        self.jobs[job.id] = updated
        return updated

    async def request_cancel(self, tenant_id: UUID, job_id: UUID) -> ImportJob | None:
        job = await self.get_job(tenant_id, job_id)
        if job is None:
            return None
        if job.status in ("completed", "failed", "cancelled", "rolled_back"):
            return job
        status = (
            "cancelled"
            if job.status in ("uploading", "ready_for_review", "queued", "processing")
            else job.status
        )
        return await self.save_job(replace(job, cancel_requested=True, status=status))

    async def add_files(self, files: Sequence[ImportFileRecord]) -> None:
        for f in files:
            self.files.setdefault(f.job_id, []).append(f)

    async def list_files(self, tenant_id: UUID, job_id: UUID) -> list[ImportFileRecord]:
        return [f for f in self.files.get(job_id, []) if f.tenant_id == tenant_id]

    async def update_file_scan(
        self,
        tenant_id: UUID,
        file_id: UUID,
        *,
        av_scan_status: str,
        detected_encoding: str = "",
        sheet_metadata: Sequence[dict[str, Any]] = (),
    ) -> None:
        sheets = tuple(
            SheetInfo(
                name=str(s.get("name", "")),
                row_count=int(s.get("row_count", 0)),
                column_count=int(s.get("column_count", 0)),
                headers=tuple(str(h) for h in s.get("headers", [])),
                selected=bool(s.get("selected", True)),
            )
            for s in sheet_metadata
        )
        for job_files in self.files.values():
            for idx, item in enumerate(job_files):
                if item.tenant_id == tenant_id and item.id == file_id:
                    job_files[idx] = replace(
                        item,
                        av_scan_status=cast(AvScanStatus, av_scan_status),
                        detected_encoding=detected_encoding,
                        sheet_metadata=sheets or item.sheet_metadata,
                    )

    async def replace_rows(self, tenant_id: UUID, job_id: UUID, rows: Sequence[ImportRow]) -> None:
        self.rows[job_id] = [r for r in rows if r.tenant_id == tenant_id]

    async def list_rows(
        self,
        tenant_id: UUID,
        job_id: UUID,
        *,
        classification: str = "",
        apply_status: str = "",
        uncertain_only: bool = False,
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[list[ImportRow], int]:
        filtered = [
            r
            for r in self.rows.get(job_id, [])
            if r.tenant_id == tenant_id
            and (not classification or r.classification == classification)
            and (not apply_status or r.apply_status == apply_status)
            and (not uncertain_only or bool(r.extraction_uncertainties))
        ]
        return filtered[offset : offset + limit], len(filtered)

    async def list_all_rows(self, tenant_id: UUID, job_id: UUID) -> list[ImportRow]:
        return [r for r in self.rows.get(job_id, []) if r.tenant_id == tenant_id]

    async def get_row(self, tenant_id: UUID, job_id: UUID, row_id: UUID) -> ImportRow | None:
        return next(
            (r for r in self.rows.get(job_id, []) if r.tenant_id == tenant_id and r.id == row_id),
            None,
        )

    async def save_row(self, row: ImportRow) -> None:
        job_rows = self.rows.setdefault(row.job_id, [])
        for idx, item in enumerate(job_rows):
            if item.id == row.id:
                job_rows[idx] = row
                return
        job_rows.append(row)

    async def update_rows_apply_status(
        self, tenant_id: UUID, updates: Sequence[tuple[UUID, str, str]]
    ) -> None:
        del tenant_id
        by_id = {row_id: (status, err) for row_id, status, err in updates}
        for job_rows in self.rows.values():
            for idx, item in enumerate(job_rows):
                if item.id in by_id:
                    status, err = by_id[item.id]
                    job_rows[idx] = replace(item, apply_status=status, apply_error=err)  # type: ignore[arg-type]

    async def add_changes(self, changes: Sequence[RecordChange]) -> None:
        for c in changes:
            self.changes.setdefault(c.job_id, []).append(c)

    async def inserted_record_ids(self, tenant_id: UUID, job_id: UUID) -> set[str]:
        changes = await self.list_changes(tenant_id, job_id, only_unreverted=True)
        return {c.record_id for c in changes if c.operation == "insert"}

    async def list_changes(
        self, tenant_id: UUID, job_id: UUID, *, only_unreverted: bool = False
    ) -> list[RecordChange]:
        return [
            c
            for c in self.changes.get(job_id, [])
            if c.tenant_id == tenant_id and (not only_unreverted or c.rolled_back_at is None)
        ]

    async def mark_changes_reverted(
        self, tenant_id: UUID, outcomes: Sequence[RevertOutcome]
    ) -> None:
        del tenant_id
        by_id = {o.change_id: o for o in outcomes}
        now = utcnow()
        for job_changes in self.changes.values():
            for idx, item in enumerate(job_changes):
                if item.id in by_id:
                    o = by_id[item.id]
                    job_changes[idx] = replace(
                        item,
                        rolled_back_at=now,
                        rollback_status=cast(RollbackStatus, o.status),
                        rollback_note=o.note,
                    )

    async def list_profiles(
        self, tenant_id: UUID, *, entity_type: str = ""
    ) -> list[MappingProfile]:
        return [
            p
            for p in self.profiles.values()
            if p.tenant_id == tenant_id and (not entity_type or p.entity_type == entity_type)
        ]

    async def save_profile(self, profile: MappingProfile) -> MappingProfile:
        for pid, existing in self.profiles.items():
            if (
                existing.tenant_id == profile.tenant_id
                and existing.entity_type == profile.entity_type
                and existing.header_signature == profile.header_signature
            ):
                updated = replace(
                    profile,
                    id=existing.id,
                    created_at=existing.created_at,
                    usage_count=existing.usage_count + 1,
                )
                self.profiles[pid] = updated
                return updated
        self.profiles[profile.id] = profile
        return profile

    async def add_audit(self, event: AuditEvent) -> None:
        self.audits.append(event)

    async def acquire_identity_locks(self, tenant_id: UUID, lock_keys: Sequence[str]) -> None:
        del tenant_id
        self.locks_acquired.append(list(lock_keys))

    async def purge_expired_raw_data(self, tenant_id: UUID) -> list[str]:
        now = utcnow()
        keys: list[str] = []
        for j in self.jobs.values():
            if (
                j.tenant_id == tenant_id
                and j.retention_expires_at
                and j.retention_expires_at <= now
            ):
                for f in self.files.get(j.id, []):
                    if f.object_key:
                        keys.append(f.object_key)
                self.rows[j.id] = [replace(r, raw_payload={}) for r in self.rows.get(j.id, [])]
        return keys

    async def mark_expired_blobs_deleted(self, tenant_id: UUID, keys: Sequence[str]) -> None:
        now = utcnow()
        deleted = set(keys)
        for job in self.jobs.values():
            if job.tenant_id != tenant_id or not job.retention_expires_at:
                continue
            if job.retention_expires_at <= now:
                self.files[job.id] = [
                    replace(f, object_key="") if f.object_key in deleted else f
                    for f in self.files.get(job.id, [])
                ]


class MemoryTargetAdapter:
    """High-fidelity in-memory TargetEntityPort simulating outreach.lead semantics."""

    def __init__(self) -> None:
        self.records: dict[str, dict[str, Any]] = {}
        self.custom_defs: dict[UUID, dict[str, FieldDefinition]] = {}
        self.fail_on_emails: set[str] = set()
        self.sent_emails_count = 0

    @property
    def entity_type(self) -> str:
        return "outreach.lead"

    async def get_standard_fields(self, tenant_id: UUID) -> list[FieldDefinition]:
        del tenant_id
        return list(STANDARD_FIELDS)

    async def get_custom_fields(self, tenant_id: UUID) -> list[FieldDefinition]:
        return list(self.custom_defs.get(tenant_id, {}).values())

    async def provision_custom_fields(
        self, tenant_id: UUID, specs: Sequence[CustomFieldSpec]
    ) -> list[FieldDefinition]:
        defs = self.custom_defs.setdefault(tenant_id, {})
        for s in specs:
            key = f"custom.{s.field_key.removeprefix('custom.')}"
            if key not in defs:
                defs[key] = FieldDefinition(
                    key=key,
                    label=s.display_label,
                    data_type=s.data_type,
                    is_custom=True,
                )
        return list(defs.values())

    def get_protected_field_keys(self) -> frozenset[str]:
        return PROTECTED_FIELDS

    async def find_candidate_matches(
        self, tenant_id: UUID, scope_id: str, query: EntityMatchQuery
    ) -> list[TargetRecord]:
        del scope_id, query
        out: list[TargetRecord] = []
        for rec_id, rec in self.records.items():
            if rec["tenant_id"] != tenant_id:
                continue
            status = str(rec.get("status", "active"))
            out.append(
                TargetRecord(
                    record_id=rec_id,
                    status=status,
                    is_stopped=status != "active",
                    stop_reason=f"Lead is marked {status}" if status != "active" else "",
                    fields=dict(rec["fields"]),
                    custom_fields={
                        f"custom.{k}": v for k, v in rec.get("custom_fields", {}).items()
                    },
                    protected_fields=PROTECTED_FIELDS,
                )
            )
        return out

    async def apply_batch(
        self,
        tenant_id: UUID,
        scope_id: str,
        ops: Sequence[ResolvedRowOp],
        *,
        options: dict[str, Any],
    ) -> list[RowApplyOutcome]:
        del scope_id, options
        outcomes: list[RowApplyOutcome] = []
        for op in ops:
            email = op.payload.get("email", "").strip().lower()
            if email in self.fail_on_emails:
                outcomes.append(
                    RowApplyOutcome(
                        import_row_id=op.import_row_id,
                        ok=False,
                        error="simulated transient write error",
                    )
                )
                continue
            if op.operation == "insert":
                rec_id = str(new_id())
                fields = dict(op.payload)
                if "phone" in fields:
                    p_e164, err = normalize_phone_e164(fields["phone"])
                    if not err:
                        fields["phone"] = p_e164
                custom = {
                    k.removeprefix("custom."): v for k, v in op.custom_fields.items() if v != ""
                }
                self.records[rec_id] = {
                    "tenant_id": tenant_id,
                    "status": "active",
                    "fields": fields,
                    "custom_fields": custom,
                }
                outcomes.append(
                    RowApplyOutcome(
                        import_row_id=op.import_row_id,
                        ok=True,
                        record_id=rec_id,
                        operation="insert",
                        before_snapshot={},
                        after_snapshot={**fields, "custom_fields": dict(custom)},
                    )
                )
            else:
                rec = self.records[op.target_record_id]
                before: dict[str, Any] = {}
                after: dict[str, Any] = {}
                changed: list[str] = []
                for k, v in op.payload.items():
                    if k in PROTECTED_FIELDS:
                        continue
                    old = str(rec["fields"].get(k, ""))
                    if old != v:
                        before[k] = old
                        after[k] = v
                        rec["fields"][k] = v
                        changed.append(k)
                for k, v in op.custom_fields.items():
                    ck = k.removeprefix("custom.")
                    old = str(rec["custom_fields"].get(ck, ""))
                    if old != v:
                        fname = f"custom.{ck}"
                        before[fname] = old
                        after[fname] = v
                        if v == "":
                            rec["custom_fields"].pop(ck, None)
                        else:
                            rec["custom_fields"][ck] = v
                        changed.append(fname)
                outcomes.append(
                    RowApplyOutcome(
                        import_row_id=op.import_row_id,
                        ok=True,
                        record_id=op.target_record_id,
                        operation=op.operation,
                        before_snapshot=before,
                        after_snapshot=after,
                        changed_fields=tuple(changed),
                    )
                )
        return outcomes

    async def revert_changes(
        self,
        tenant_id: UUID,
        changes: Sequence[RecordChange],
        *,
        dry_run: bool = False,
    ) -> list[RevertOutcome]:
        outcomes: list[RevertOutcome] = []
        for c in reversed(changes):
            rec = self.records.get(c.record_id)
            if c.operation == "insert":
                if rec is None or rec["tenant_id"] != tenant_id:
                    outcomes.append(RevertOutcome(c.id, "reverted", "already removed"))
                    continue
                if rec["status"] != "active":
                    outcomes.append(RevertOutcome(c.id, "skipped_conflict", "status changed"))
                    continue
                current_snap = {**rec["fields"], "custom_fields": dict(rec["custom_fields"])}
                if current_snap != c.after_snapshot:
                    outcomes.append(RevertOutcome(c.id, "skipped_conflict", "edited after import"))
                    continue
                if not dry_run:
                    self.records.pop(c.record_id, None)
                outcomes.append(RevertOutcome(c.id, "reverted", "deleted imported record"))
            else:
                if rec is None:
                    outcomes.append(RevertOutcome(c.id, "skipped_conflict", "missing"))
                    continue
                reverted_n = 0
                conflicts: list[str] = []
                for f in c.changed_fields:
                    exp_after = str(c.after_snapshot.get(f, ""))
                    prev = str(c.before_snapshot.get(f, ""))
                    if f.startswith("custom."):
                        ck = f.removeprefix("custom.")
                        if rec["custom_fields"].get(ck, "") != exp_after:
                            conflicts.append(f)
                            continue
                        if not dry_run:
                            if prev == "":
                                rec["custom_fields"].pop(ck, None)
                            else:
                                rec["custom_fields"][ck] = prev
                        reverted_n += 1
                    else:
                        if rec["fields"].get(f, "") != exp_after:
                            conflicts.append(f)
                            continue
                        if not dry_run:
                            rec["fields"][f] = prev
                        reverted_n += 1
                if reverted_n == 0:
                    outcomes.append(RevertOutcome(c.id, "skipped_conflict", "edited post-import"))
                elif conflicts:
                    outcomes.append(RevertOutcome(c.id, "partial_conflict", ",".join(conflicts)))
                else:
                    outcomes.append(RevertOutcome(c.id, "reverted", "restored"))
        return outcomes
