"""FastAPI composition dependencies for Universal Import routes."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from connect.integrations.ports import MalwareScanner
from connect.modules.importing.application.coordinator import ImportCoordinator
from connect.modules.importing.application.pipeline import ImportPipeline
from connect.modules.importing.application.ports import (
    DocumentExtractorPort,
    DocumentSummarizerPort,
    FileParserPort,
    ImportObjectStore,
    SemanticMapperPort,
    TargetRegistry,
)
from connect.modules.importing.application.rollback import RollbackService
from connect.modules.importing.application.summaries import DocumentSummaryService
from connect.modules.importing.infrastructure.repository import SqlImportRepository
from connect.modules.importing.infrastructure.work_dispatch import OutboxWorkDispatcher
from connect.platform.auth.dependencies import get_principal, get_request_settings
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import PermissionDeniedError, ServiceUnavailableError
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import get_databases
from connect.platform.security.policies import require_tenant_access


@dataclass(frozen=True, slots=True)
class ImportingRuntime:
    """Process-wide runtime singletons wired by the host composition root."""

    store: ImportObjectStore
    scanner: MalwareScanner
    parsers: FileParserPort
    targets_factory: Callable[[AsyncSession], TargetRegistry]
    semantic_mapper: SemanticMapperPort | None = None
    ocr_extractor: DocumentExtractorPort | None = None
    summarizer: DocumentSummarizerPort | None = None
    max_file_bytes: int = 50_000_000
    max_rows: int = 100_000
    retention_days: int = 30


@dataclass(frozen=True, slots=True)
class ImportingClient:
    """Request-scoped client bound to one authenticated tenant and SQLAlchemy session."""

    tenant_id: UUID
    user_id: UUID
    session: AsyncSession
    coordinator: ImportCoordinator
    targets: TargetRegistry
    max_file_bytes: int
    summaries: DocumentSummaryService | None = None


def summaries_on(session: AsyncSession, runtime: ImportingRuntime) -> DocumentSummaryService | None:
    """Assemble the document summary service for one tenant session, when a summarizer is wired."""
    if runtime.summarizer is None:
        return None
    return DocumentSummaryService(
        repo=SqlImportRepository(session),
        store=runtime.store,
        scanner=runtime.scanner,
        summarizer=runtime.summarizer,
    )


def coordinator_on(
    session: AsyncSession, runtime: ImportingRuntime
) -> tuple[ImportCoordinator, TargetRegistry]:
    """Assemble `ImportCoordinator` and `TargetRegistry` bound to a single tenant `AsyncSession`."""
    repo = SqlImportRepository(session)
    targets = runtime.targets_factory(session)
    dispatcher = OutboxWorkDispatcher(session)
    pipeline = ImportPipeline(
        repo=repo,
        store=runtime.store,
        scanner=runtime.scanner,
        parsers=runtime.parsers,
        targets=targets,
        semantic_mapper=runtime.semantic_mapper,
        ocr_extractor=runtime.ocr_extractor,
        max_rows=runtime.max_rows,
    )
    rollback = RollbackService(repo=repo, targets=targets)
    coordinator = ImportCoordinator(
        repo=repo,
        store=runtime.store,
        targets=targets,
        dispatcher=dispatcher,
        pipeline=pipeline,
        rollback=rollback,
        max_file_bytes=runtime.max_file_bytes,
        retention_days=runtime.retention_days,
    )
    return coordinator, targets


def get_importing_runtime(request: Request) -> ImportingRuntime:
    runtime = getattr(request.app.state, "importing", None)
    if not isinstance(runtime, ImportingRuntime):
        raise ServiceUnavailableError("importing service is not configured")
    return runtime


async def get_importing(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[ImportingRuntime, Depends(get_importing_runtime)],
) -> AsyncIterator[ImportingClient]:
    """Ensure the caller belongs to `tenant_id` and provide a transactional coordinator."""
    if principal.kind != "client":
        raise PermissionDeniedError("sign in to the organization workspace to manage imports")
    require_tenant_access(principal, tenant_id)
    async with get_databases(settings).tenant(tenant_id) as session:
        try:
            coordinator, targets = coordinator_on(session, runtime)
            yield ImportingClient(
                tenant_id=tenant_id,
                user_id=principal.user_id,
                session=session,
                coordinator=coordinator,
                targets=targets,
                max_file_bytes=runtime.max_file_bytes,
                summaries=summaries_on(session, runtime),
            )
            await session.commit()
        except Exception:
            await session.rollback()
            raise
