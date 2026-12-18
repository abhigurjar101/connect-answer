"""[MAIN WIRING] Composition wiring for the Universal Intelligent File Import Engine.

Selects object storage, malware scanner, OCR reader, Groq/Azure LLM models, and summarizer.
See `modules/importing/README.md` for the full backend code map.
"""

from __future__ import annotations

from pathlib import Path
from uuid import UUID

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from connect.composition.ai.wiring import azure_model, groq_model, metered
from connect.composition.importing.outreach_adapter import LeadTargetAdapter
from connect.integrations.documents.azure import AzureDocumentReader
from connect.integrations.documents.local_ocr import (
    CompositeDocumentReader,
    LocalVisionDocumentReader,
)
from connect.integrations.llm.vision import (
    AnthropicVisionLanguageModel,
    GeminiVisionLanguageModel,
    OllamaVisionLanguageModel,
    OpenAiVisionLanguageModel,
)
from connect.integrations.ports import DocumentReader, LanguageModel, MalwareScanner
from connect.integrations.security.clamav import ClamAvScanner, NoopMalwareScanner
from connect.integrations.storage.azure_blob import AzureBlobObjectStore
from connect.integrations.storage.local_fs import LocalFsObjectStore
from connect.modules.importing.api.dependencies import ImportingRuntime
from connect.modules.importing.application.pipeline import ImportPipeline
from connect.modules.importing.application.ports import ImportObjectStore, TargetRegistry
from connect.modules.importing.infrastructure.document_summarizer import (
    SUMMARY_PROMPT_VERSION,
    LlmDocumentSummarizer,
)
from connect.modules.importing.infrastructure.llm_mapper import (
    IMPORT_MAPPER_PROMPT_VERSION,
    LlmSemanticMapper,
)
from connect.modules.importing.infrastructure.ocr_extractor import (
    IMPORT_EXTRACT_PROMPT_VERSION,
    OcrDocumentExtractor,
)
from connect.modules.importing.infrastructure.parsers.router import CompositeFileParser
from connect.modules.importing.infrastructure.repository import SqlImportRepository
from connect.modules.importing.infrastructure.work_dispatch import (
    IMPORT_ANALYZE_REQUESTED,
    IMPORT_COMMIT_REQUESTED,
    OutboxWorkDispatcher,
)
from connect.platform.config.settings import Settings
from connect.platform.messaging.relay import OutboxHandler, OutboxMessage

_log = structlog.get_logger()
_LOCAL_IMPORTS_DIR = ".local/universal-imports"


class AzureBlobImportStore:
    """Context-managed Azure Blob store so no async client is bound during sync app startup."""

    def __init__(self, *, account_url: str, container: str) -> None:
        self._account_url = account_url
        self._container = container

    async def put(self, *, key: str, data: bytes, content_type: str) -> str:
        async with AzureBlobObjectStore.from_account_url(
            self._account_url, container=self._container
        ) as store:
            return await store.put(key=key, data=data, content_type=content_type)

    async def get(self, *, key: str) -> bytes:
        async with AzureBlobObjectStore.from_account_url(
            self._account_url, container=self._container
        ) as store:
            return await store.get(key=key)

    async def delete(self, *, key: str) -> None:
        async with AzureBlobObjectStore.from_account_url(
            self._account_url, container=self._container
        ) as store:
            await store.delete(key=key)


def build_object_store(settings: Settings) -> ImportObjectStore:
    account_url = (
        settings.imports_storage_account_url.strip() or settings.azure_blob_account_url.strip()
    )
    if account_url:
        return AzureBlobImportStore(
            account_url=account_url,
            container=settings.imports_storage_container.strip() or "universal-imports",
        )
    # No Azure account is configured. Keep uploads on local disk so the
    # import path still stores and deletes files.
    return LocalFsObjectStore(Path(_LOCAL_IMPORTS_DIR))


def build_malware_scanner(settings: Settings) -> MalwareScanner:
    if settings.clamav_host or settings.env in ("stage", "prod"):
        return ClamAvScanner(host=settings.clamav_host, port=settings.clamav_port)
    return NoopMalwareScanner()


def build_document_reader(settings: Settings) -> DocumentReader | None:
    azure_reader = AzureDocumentReader(
        endpoint=settings.intake_document_reader_endpoint,
        headers=lambda: {"Ocp-Apim-Subscription-Key": settings.intake_document_reader_key},
        barcodes=settings.intake_document_reader_barcodes,
    )
    active_azure = (
        azure_reader if (azure_reader.configured and settings.intake_document_reader_key) else None
    )
    local_reader = LocalVisionDocumentReader()
    active_local = local_reader if settings.env == "local" and local_reader.available else None
    readers = [r for r in (active_azure, active_local) if r is not None]
    if not readers:
        return None
    if len(readers) == 1:
        return readers[0]
    return CompositeDocumentReader(*readers)


def build_importing_model(
    settings: Settings, *, feature: str, prompt_version: str = ""
) -> LanguageModel | None:
    """Groq serves import models whenever its key is set. Azure is the fallback."""
    if settings.groq_api_key.strip():
        chosen_model = (
            settings.groq_vision_model
            if feature in ("ocr_extraction", "summary_vision")
            else settings.groq_model
        )
        groq_chosen = groq_model(
            settings,
            employee="importing",
            feature=feature,
            model_name=chosen_model,
            prompt_version=prompt_version,
        )
        if groq_chosen is not None:
            return groq_chosen
    chosen = azure_model(
        settings,
        employee="importing",
        feature=feature,
        prompt_version=prompt_version,
        allow_groq=False,
    )
    if chosen is not None:
        return chosen
    if settings.env in ("local", "dev"):
        if settings.gemini_api_key:
            return metered(
                GeminiVisionLanguageModel(
                    api_key=settings.gemini_api_key, model=settings.gemini_model
                ),
                settings,
                provider="gemini",
                employee="importing",
                feature=feature,
                model_name=settings.gemini_model,
                prompt_version=prompt_version,
            )
        if settings.openai_api_key:
            return metered(
                OpenAiVisionLanguageModel(
                    api_key=settings.openai_api_key, model=settings.openai_model
                ),
                settings,
                provider="openai",
                employee="importing",
                feature=feature,
                model_name=settings.openai_model,
                prompt_version=prompt_version,
            )
        if settings.anthropic_api_key:
            return metered(
                AnthropicVisionLanguageModel(
                    api_key=settings.anthropic_api_key, model=settings.outreach_model
                ),
                settings,
                provider="anthropic",
                employee="importing",
                feature=feature,
                model_name=settings.outreach_model,
                prompt_version=prompt_version,
            )
        if settings.ollama_base_url or settings.ollama_vision_model:
            ollama = OllamaVisionLanguageModel(
                base_url=settings.ollama_base_url or "http://127.0.0.1:11434",
                model=settings.ollama_vision_model,
            )
            if ollama.configured:
                return ollama
    return None


def build_ocr_extractor(settings: Settings) -> OcrDocumentExtractor:
    reader = build_document_reader(settings)
    model = build_importing_model(
        settings, feature="ocr_extraction", prompt_version=IMPORT_EXTRACT_PROMPT_VERSION
    )
    return OcrDocumentExtractor(reader=reader, model=model)


def build_document_summarizer(settings: Settings) -> LlmDocumentSummarizer:
    """Summaries read any format: a text model for words, OCR and a vision model for scans.

    A configured Groq key wires the summary models in every environment. With no
    Groq key, stage and prod stay extractive until CONNECT_IMPORT_LLM_SUMMARY_ENABLED.
    """
    reader = build_document_reader(settings)
    allow_llm = (
        settings.env == "local"
        or settings.import_llm_summary_enabled
        or bool(settings.groq_api_key.strip())
    )
    if not allow_llm:
        return LlmDocumentSummarizer(text_model=None, vision_model=None, reader=reader)
    return LlmDocumentSummarizer(
        text_model=build_importing_model(
            settings, feature="summary", prompt_version=SUMMARY_PROMPT_VERSION
        ),
        vision_model=build_importing_model(
            settings, feature="summary_vision", prompt_version=SUMMARY_PROMPT_VERSION
        ),
        reader=reader,
    )


def build_semantic_mapper(settings: Settings) -> LlmSemanticMapper:
    return LlmSemanticMapper(
        build_importing_model(
            settings, feature="mapping", prompt_version=IMPORT_MAPPER_PROMPT_VERSION
        )
    )


def targets_factory(session: AsyncSession) -> TargetRegistry:
    """Register all target entity adapters bound to the active tenant SQLAlchemy session."""
    return TargetRegistry([LeadTargetAdapter(session)])


def build_importing_runtime(settings: Settings) -> ImportingRuntime:
    """Build process-wide runtime singletons for `/tenants/{tenant_id}/imports`."""
    return ImportingRuntime(
        store=build_object_store(settings),
        scanner=build_malware_scanner(settings),
        parsers=CompositeFileParser(),
        targets_factory=targets_factory,
        semantic_mapper=build_semantic_mapper(settings),
        ocr_extractor=build_ocr_extractor(settings),
        summarizer=build_document_summarizer(settings),
        max_file_bytes=settings.import_max_file_bytes,
        max_rows=settings.import_max_rows,
        retention_days=settings.import_retention_days,
    )


def importing_event_handlers(settings: Settings) -> dict[str, OutboxHandler]:
    """Build ContinuousWorker outbox handlers for async analyze and commit jobs."""
    runtime = build_importing_runtime(settings)

    def _pipeline(session: AsyncSession) -> ImportPipeline:
        return ImportPipeline(
            repo=SqlImportRepository(session),
            store=runtime.store,
            scanner=runtime.scanner,
            parsers=runtime.parsers,
            targets=runtime.targets_factory(session),
            semantic_mapper=runtime.semantic_mapper,
            ocr_extractor=runtime.ocr_extractor,
            max_rows=runtime.max_rows,
            dispatcher=OutboxWorkDispatcher(session),
        )

    async def handle_analyze(session: AsyncSession, message: OutboxMessage) -> None:
        raw_tenant = message.payload.get("tenant_id")
        raw_job = message.payload.get("job_id")
        if not raw_tenant or not raw_job:
            return
        await _pipeline(session).run_analyze(UUID(str(raw_tenant)), UUID(str(raw_job)))

    async def handle_commit(session: AsyncSession, message: OutboxMessage) -> None:
        raw_tenant = message.payload.get("tenant_id")
        raw_job = message.payload.get("job_id")
        if not raw_tenant or not raw_job:
            return
        retry_only = bool(message.payload.get("retry_only", False))
        raw_offset = message.payload.get("offset", 0)
        await _pipeline(session).run_commit(
            UUID(str(raw_tenant)),
            UUID(str(raw_job)),
            retry_only=retry_only,
            offset=raw_offset if isinstance(raw_offset, int) and raw_offset >= 0 else 0,
        )

    return {
        IMPORT_ANALYZE_REQUESTED: handle_analyze,
        IMPORT_COMMIT_REQUESTED: handle_commit,
    }


async def purge_expired_imports_for_tenant(
    session: AsyncSession,
    tenant_id: UUID,
    settings: Settings,
) -> int:
    """Purge raw staged payloads and raw uploaded blobs past retention expiry (FR 23)."""
    repo = SqlImportRepository(session)
    keys = await repo.purge_expired_raw_data(tenant_id)
    if not keys:
        return 0
    store = build_object_store(settings)
    deleted: list[str] = []
    for key in keys:
        try:
            await store.delete(key=key)
        except Exception as exc:
            _log.warning(
                "importing.retention_blob_delete_failed",
                tenant_id=str(tenant_id),
                error=type(exc).__name__,
            )
        else:
            deleted.append(key)
    await repo.mark_expired_blobs_deleted(tenant_id, deleted)
    return len(deleted)
