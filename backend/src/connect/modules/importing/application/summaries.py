"""[APPLICATION - SUMMARIES] Summarize an uploaded import file, whatever its format.

Called by `api/routes.py` (`POST .../summary`). See `modules/importing/README.md`.
"""

from __future__ import annotations

from uuid import UUID

from connect.integrations.ports import MalwareScanner
from connect.modules.importing.application.ports import (
    DocumentSummarizerPort,
    ImportObjectStore,
    ImportRepository,
)
from connect.modules.importing.domain.models import AuditEvent
from connect.modules.importing.domain.summary import DocumentSummary, is_clinical_document_type
from connect.platform.common.errors import ConflictError, NotFoundError
from connect.platform.common.ids import new_id
from connect.platform.common.time import utcnow


class DocumentSummaryService:
    """Loads one stored upload, checks it for malware, and asks the summarizer about it.

    The summary is computed on request and returned. It is not stored, so no document text
    outlives the request and the retention clock on the upload stays the only one.
    """

    def __init__(
        self,
        *,
        repo: ImportRepository,
        store: ImportObjectStore,
        scanner: MalwareScanner,
        summarizer: DocumentSummarizerPort,
    ) -> None:
        self._repo = repo
        self._store = store
        self._scanner = scanner
        self._summarizer = summarizer

    async def summarize_file(
        self,
        *,
        tenant_id: UUID,
        job_id: UUID,
        file_id: UUID,
        actor_id: UUID | None,
    ) -> DocumentSummary:
        job = await self._repo.get_job(tenant_id, job_id)
        if job is None:
            raise NotFoundError("import job not found")
        if job.retention_expires_at is not None and job.retention_expires_at <= utcnow():
            raise NotFoundError("the uploaded file has expired")
        if job.cancel_requested or job.status == "cancelled":
            raise ConflictError("this import was cancelled")
        files = await self._repo.list_files(tenant_id, job_id)
        record = next((f for f in files if f.id == file_id), None)
        if record is None:
            raise NotFoundError("uploaded file not found")
        if record.av_scan_status == "infected":
            raise ConflictError("this file was blocked by the malware scan")
        if not record.object_key:
            raise NotFoundError("the uploaded file is no longer available")

        data = await self._store.get(key=record.object_key)
        # Historical "clean" flags may predate the current scanner configuration.
        scan = await self._scanner.scan(data=data, filename=record.original_filename)
        if not scan.clean:
            await self._store.delete(key=record.object_key)
            await self._repo.update_file_scan(tenant_id, record.id, av_scan_status="infected")
            raise ConflictError("this file was blocked by the malware scan")
        if record.av_scan_status != "clean":
            await self._repo.update_file_scan(tenant_id, record.id, av_scan_status="clean")

        summary = await self._summarizer.summarize(
            filename=record.original_filename,
            data=data,
            mime_type=record.mime_type,
        )
        # Stage/prod summarizer is extractive-only unless opted in, so this check does
        # not send clinical text to Azure for default cloud configs. Local/opt-in LLM
        # may have already seen the bytes; the ConflictError still blocks lead use.
        if (
            job.entity_type == "outreach.lead"
            and job.origin != "summary_only"
            and is_clinical_document_type(summary.document_type)
        ):
            raise ConflictError(
                "clinical documents cannot be imported as sales leads — use Summarize only"
            )
        await self._repo.add_audit(
            AuditEvent(
                id=new_id(),
                tenant_id=tenant_id,
                job_id=job_id,
                actor_id=actor_id,
                action="import.file_summarized",
                details={
                    "file_id": str(file_id),
                    "source": summary.source,
                    "text_source": summary.text_source,
                    "characters_read": summary.characters_read,
                    "document_type": summary.document_type[:80],
                },
                created_at=utcnow(),
            )
        )
        return summary
