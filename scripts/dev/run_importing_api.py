"""[MAIN LOCAL DEV SERVER] Standalone FastAPI server for the Universal Import Engine.

Runs the real `connect.modules.importing` FastAPI routes, multi-format parsers
(`CompositeFileParser`), native Apple Vision OCR (`LocalVisionDocumentReader`),
multimodal Vision LLM adapters (Azure OpenAI / Gemini / OpenAI / Anthropic / Ollama),
deduplication, and safe rollback. Persists jobs, files, staged rows, change logs,
and outreach leads in PostgreSQL (`importing_dev`) when reachable, with an in-memory
fallback when `IMPORTING_DEV_MEMORY=1` or no local database is running.
"""

from __future__ import annotations

import os
import sys
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

import uvicorn
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import create_engine, func, pool, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import Session

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend" / "src"))

from connect.composition.importing.outreach_adapter import LeadTargetAdapter  # noqa: E402
from connect.composition.importing.wiring import build_document_reader  # noqa: E402
from connect.hosts.api.errors import install_error_handlers  # noqa: E402
from connect.integrations.llm.azure.client import AzureOpenAiLanguageModel  # noqa: E402
from connect.integrations.llm.groq.client import GroqLanguageModel  # noqa: E402
from connect.integrations.llm.vision import (  # noqa: E402
    AnthropicVisionLanguageModel,
    GeminiVisionLanguageModel,
    OllamaVisionLanguageModel,
    OpenAiVisionLanguageModel,
)
from connect.integrations.ports import LanguageModel  # noqa: E402
from connect.integrations.security.clamav import NoopMalwareScanner  # noqa: E402
from connect.integrations.storage.local_fs import LocalFsObjectStore  # noqa: E402
from connect.modules.importing.api.dependencies import ImportingClient, get_importing  # noqa: E402
from connect.modules.importing.api.routes import router as importing_router  # noqa: E402
from connect.modules.importing.application.coordinator import ImportCoordinator  # noqa: E402
from connect.modules.importing.application.pipeline import ImportPipeline  # noqa: E402
from connect.modules.importing.application.ports import (  # noqa: E402
    ImportRepository,
    TargetRegistry,
    WorkDispatcherPort,
)
from connect.modules.importing.application.rollback import RollbackService  # noqa: E402
from connect.modules.importing.application.summaries import DocumentSummaryService  # noqa: E402
from connect.modules.importing.domain.models import (  # noqa: E402
    ImportFileRecord,
    ImportJob,
    ImportRow,
    MappingProfile,
    RecordChange,
    SheetInfo,
)
from connect.modules.importing.infrastructure.document_summarizer import (  # noqa: E402
    LlmDocumentSummarizer,
)
from connect.modules.importing.infrastructure.llm_mapper import LlmSemanticMapper  # noqa: E402
from connect.modules.importing.infrastructure.models import (  # noqa: E402
    ImportFileRow,
    ImportJobRow,
    ImportMappingProfileRow,
    ImportRecordChangeRow,
    ImportRowRow,
)
from connect.modules.importing.infrastructure.ocr_extractor import OcrDocumentExtractor  # noqa: E402
from connect.modules.importing.infrastructure.parsers.router import CompositeFileParser  # noqa: E402
from connect.modules.importing.infrastructure.repository import SqlImportRepository  # noqa: E402
from connect.modules.importing.infrastructure.work_dispatch import OutboxWorkDispatcher  # noqa: E402
from connect.modules.importing.tests.fakes import (  # noqa: E402
    MemoryImportRepository,
    MemoryTargetAdapter,
    NoopDispatcher,
)
from connect.modules.outreach.infrastructure.models import (  # noqa: E402
    SalesGroupMemberRow,
    SalesGroupRow,
    SalesLeadRow,
)
from connect.modules.tenants.infrastructure.fleet import sync_catalog  # noqa: E402
from connect.platform.auth.dependencies import get_principal  # noqa: E402
from connect.platform.auth.principal import Principal  # noqa: E402
from connect.platform.config.settings import Settings  # noqa: E402
from connect.platform.persistence import migrations  # noqa: E402
from connect.platform.persistence.databases import shared_engine  # noqa: E402
from connect.platform.security.catalog import FUNCTIONALITIES, Level  # noqa: E402

DEMO_USER_ID = UUID("00000000-0000-4000-8000-000000000001")
DEMO_TENANT_ID = UUID("00000000-0000-4000-8000-0000000000a1")
SEED_LEAD_MARCUS_ID = UUID("00000000-0000-4000-a000-000000000001")
SEED_LEAD_JORDAN_ID = UUID("00000000-0000-4000-a000-000000000002")
SEED_LEAD_ELENA_ID = UUID("00000000-0000-4000-a000-000000000003")
SEED_GROUP_REFERRALS_ID = UUID("00000000-0000-4000-b000-000000000001")
SEED_GROUP_PULMONARY_ID = UUID("00000000-0000-4000-b000-000000000002")
SEED_JOB_ID = UUID("00000000-0000-4000-9000-000000000001")
SEED_FILE_ID = UUID("00000000-0000-4000-9000-000000000011")
SEED_ROW_ID = UUID("00000000-0000-4000-9000-000000000021")
DEFAULT_PG_SERVER_URL = "postgresql+psycopg://connect:connect@localhost:5544/postgres"
DEMO_PRINCIPAL = Principal(
    user_id=DEMO_USER_ID,
    email="demo.owner@example.test",
    kind="client",
    tenant_ids=frozenset({DEMO_TENANT_ID}),
)


class _DummySessionResult:
    def __iter__(self) -> Any:
        yield (DEMO_USER_ID, "importing.custom_fields", int(Level.WRITE))


class _LocalDevSession:
    async def execute(self, *args: Any, **kwargs: Any) -> _DummySessionResult:
        del args, kwargs
        return _DummySessionResult()

    async def commit(self) -> None:
        return None

    async def rollback(self) -> None:
        return None


def _select_vision_model(settings: Settings) -> tuple[LanguageModel | None, str]:
    if settings.groq_api_key:
        groq = GroqLanguageModel(
            api_key=settings.groq_api_key,
            model=settings.groq_vision_model,
            base_url=settings.groq_base_url,
        )
        return groq, f"GroqCloud ({settings.groq_vision_model})"
    azure = AzureOpenAiLanguageModel(
        endpoint=settings.azure_openai_endpoint,
        api_key=settings.azure_openai_api_key,
        deployment=settings.azure_openai_deployment,
        api_version=settings.azure_openai_api_version,
    )
    if azure.configured:
        return azure, f"Azure OpenAI ({settings.azure_openai_deployment})"
    if settings.gemini_api_key:
        model = GeminiVisionLanguageModel(
            api_key=settings.gemini_api_key, model=settings.gemini_model
        )
        return model, f"Gemini ({settings.gemini_model})"
    if settings.openai_api_key:
        model = OpenAiVisionLanguageModel(
            api_key=settings.openai_api_key, model=settings.openai_model
        )
        return model, f"OpenAI ({settings.openai_model})"
    if settings.anthropic_api_key:
        model = AnthropicVisionLanguageModel(
            api_key=settings.anthropic_api_key, model=settings.outreach_model
        )
        return model, f"Anthropic ({settings.outreach_model})"
    ollama = OllamaVisionLanguageModel(
        base_url=settings.ollama_base_url or "http://127.0.0.1:11434",
        model=settings.ollama_vision_model,
    )
    if ollama.configured:
        return ollama, f"Ollama ({ollama.resolve_model()})"
    return None, "none"


def _seed_demo_models() -> tuple[
    ImportJob, ImportFileRecord, ImportRow, RecordChange, MappingProfile
]:
    now = datetime(2026, 12, 15, 14, 20, tzinfo=UTC)
    job = ImportJob(
        id=SEED_JOB_ID,
        tenant_id=DEMO_TENANT_ID,
        entity_type="outreach.lead",
        target_scope_id="",
        origin="wizard",
        source_name="Q4 DME Referral Roster",
        status="completed",
        idempotency_key="seed-q4-roster",
        conflict_policy="enrich_missing",
        allow_blank_overwrite=False,
        options={},
        mapping_config={
            "columns": [
                {
                    "column_index": 0,
                    "source_header": "Email",
                    "target_field": "email",
                    "confidence": 1.0,
                    "method": "exact",
                },
                {
                    "column_index": 1,
                    "source_header": "First Name",
                    "target_field": "first_name",
                    "confidence": 0.99,
                    "method": "exact",
                },
                {
                    "column_index": 2,
                    "source_header": "Clinic",
                    "target_field": "company",
                    "confidence": 0.94,
                    "method": "alias",
                },
            ],
            "proposed_custom_fields": [],
        },
        summary_counts={
            "new": 1,
            "enrich": 0,
            "update": 0,
            "potential_conflict": 0,
            "duplicate": 0,
            "stopped": 1,
            "invalid": 0,
            "skipped": 0,
            "uncertain": 0,
            "applied": 1,
            "failed": 0,
        },
        mapping_profile_id=None,
        cancel_requested=False,
        error_message="",
        concurrency_token=UUID("00000000-0000-4000-9000-000000000099"),
        created_by=DEMO_USER_ID,
        created_at=now,
        started_at=now + timedelta(seconds=2),
        completed_at=now + timedelta(seconds=6),
        retention_expires_at=now + timedelta(days=30),
    )
    file_rec = ImportFileRecord(
        id=SEED_FILE_ID,
        tenant_id=DEMO_TENANT_ID,
        job_id=SEED_JOB_ID,
        original_filename="q4_dme_referral_roster.xlsx",
        mime_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        file_sha256="9b4f21c8e7a10456982bc139f7e01122a4d89e1f",
        size_bytes=48640,
        object_key="",
        av_scan_status="clean",
        detected_encoding="utf-8",
        sheet_metadata=(
            SheetInfo(
                name="Referrals",
                row_count=2,
                column_count=3,
                headers=("Email", "First Name", "Clinic"),
            ),
        ),
        created_at=now,
    )
    row = ImportRow(
        id=SEED_ROW_ID,
        tenant_id=DEMO_TENANT_ID,
        job_id=SEED_JOB_ID,
        file_id=SEED_FILE_ID,
        sheet_name="Referrals",
        row_index=1,
        row_content_hash="seedhash1",
        raw_payload={
            "Email": "elena.ross@northclinic.org",
            "First Name": "Elena",
            "Clinic": "North Valley Pulmonary",
        },
        normalized_payload={
            "email": "elena.ross@northclinic.org",
            "first_name": "Elena",
            "company": "North Valley Pulmonary",
        },
        identity_keys={"email": "elena.ross@northclinic.org"},
        classification="new",
        apply_status="applied",
    )
    change = RecordChange(
        id=UUID("00000000-0000-4000-9000-000000000031"),
        tenant_id=DEMO_TENANT_ID,
        job_id=SEED_JOB_ID,
        import_row_id=SEED_ROW_ID,
        entity_type="outreach.lead",
        record_id=str(SEED_LEAD_ELENA_ID),
        operation="insert",
        before_snapshot={},
        after_snapshot={
            "email": "elena.ross@northclinic.org",
            "first_name": "Elena",
            "company": "North Valley Pulmonary",
            "custom_fields": {},
        },
        changed_fields=("email", "first_name", "company"),
        rollback_status="",
        created_at=now + timedelta(seconds=6),
    )
    profile = MappingProfile(
        id=UUID("00000000-0000-4000-9000-000000000041"),
        tenant_id=DEMO_TENANT_ID,
        entity_type="outreach.lead",
        name="Clinic Referral Roster",
        header_signature="7f4e91c2a8b031d4",
        headers=("Email", "First Name", "Last Name", "Clinic", "Phone"),
        mapping={
            "Email": "email",
            "First Name": "first_name",
            "Last Name": "last_name",
            "Clinic": "company",
            "Phone": "phone",
        },
        approved_by=DEMO_USER_ID,
        usage_count=4,
        last_used_at=now,
        created_at=now,
        updated_at=now,
    )
    return job, file_rec, row, change, profile


def _seed_demo_state(repo: MemoryImportRepository, adapter: MemoryTargetAdapter) -> None:
    job, file_rec, row, change, profile = _seed_demo_models()
    adapter.records[str(SEED_LEAD_MARCUS_ID)] = {
        "tenant_id": DEMO_TENANT_ID,
        "status": "active",
        "fields": {
            "email": "marcus.chen@sleepcare.io",
            "first_name": "Marcus",
            "last_name": "Chen",
            "company": "SleepCare Partners",
            "title": "Clinic Director",
            "phone": "+15550194",
            "city": "Austin",
        },
        "custom_fields": {},
    }
    adapter.records[str(SEED_LEAD_JORDAN_ID)] = {
        "tenant_id": DEMO_TENANT_ID,
        "status": "do_not_contact",
        "fields": {
            "email": "optout@medcenter.org",
            "first_name": "Jordan",
            "last_name": "Lee",
            "company": "MedCenter DME",
        },
        "custom_fields": {},
    }
    adapter.records[str(SEED_LEAD_ELENA_ID)] = {
        "tenant_id": DEMO_TENANT_ID,
        "status": "active",
        "fields": {
            "email": "elena.ross@northclinic.org",
            "first_name": "Elena",
            "company": "North Valley Pulmonary",
        },
        "custom_fields": {},
    }
    repo.jobs[job.id] = job
    repo.files[job.id] = [file_rec]
    repo.rows[job.id] = [row]
    repo.changes[job.id] = [change]
    repo.profiles[profile.id] = profile


def _prepare_postgres_dev_db() -> str | None:
    if os.environ.get("IMPORTING_DEV_MEMORY", "").strip() == "1":
        return None
    explicit_url = os.environ.get("IMPORTING_DEV_DATABASE_URL", "").strip()
    server_url = explicit_url or DEFAULT_PG_SERVER_URL
    db_name = os.environ.get("IMPORTING_DEV_DB_NAME", "importing_dev").strip() or "importing_dev"
    admin_url = make_url(server_url).set(database="postgres").render_as_string(hide_password=False)
    try:
        admin_engine = create_engine(
            admin_url,
            connect_args={"connect_timeout": 2},
            isolation_level="AUTOCOMMIT",
            poolclass=pool.NullPool,
        )
        with admin_engine.connect() as conn:
            exists = conn.execute(
                text("SELECT 1 FROM pg_database WHERE datname = :name"),
                {"name": db_name},
            ).scalar()
            if not exists:
                conn.exec_driver_sql(f'CREATE DATABASE "{db_name}"')
        admin_engine.dispose()
    except SQLAlchemyError:
        if explicit_url:
            raise
        return None

    dev_url = make_url(server_url).set(database=db_name).render_as_string(hide_password=False)
    migrations.upgrade("tenant", dev_url)

    dev_engine = create_engine(dev_url, poolclass=pool.NullPool)
    now = datetime(2026, 12, 15, 14, 20, tzinfo=UTC)
    try:
        with dev_engine.begin() as conn:
            sync_catalog(conn)
            conn.execute(
                text(
                    "INSERT INTO app_user (id, email, full_name, status, created_at, updated_at)"
                    " VALUES (:id, 'demo.owner@example.test', 'Demo Owner', 'active', :now, :now)"
                    " ON CONFLICT (id) DO NOTHING"
                ),
                {"id": DEMO_USER_ID, "now": now},
            )
            conn.execute(
                text(
                    "INSERT INTO user_role (id, tenant_id, user_id, role, created_at)"
                    " VALUES (:rid, :tid, :uid, 'owner', :now)"
                    " ON CONFLICT (user_id) DO NOTHING"
                ),
                {
                    "rid": UUID("00000000-0000-4000-8000-0000000000f1"),
                    "tid": DEMO_TENANT_ID,
                    "uid": DEMO_USER_ID,
                    "now": now,
                },
            )
        with Session(dev_engine) as session:
            has_seed = session.get(ImportJobRow, SEED_JOB_ID) is not None
            if not has_seed:
                for lead in (
                    SalesLeadRow(
                        id=SEED_LEAD_MARCUS_ID,
                        tenant_id=DEMO_TENANT_ID,
                        email="marcus.chen@sleepcare.io",
                        first_name="Marcus",
                        last_name="Chen",
                        company="SleepCare Partners",
                        status="active",
                        source="file",
                        title="Clinic Director",
                        phone="+15550194",
                        phone_e164="+15550194",
                        city="Austin",
                        created_at=now,
                        updated_at=now,
                    ),
                    SalesLeadRow(
                        id=SEED_LEAD_JORDAN_ID,
                        tenant_id=DEMO_TENANT_ID,
                        email="optout@medcenter.org",
                        first_name="Jordan",
                        last_name="Lee",
                        company="MedCenter DME",
                        status="do_not_contact",
                        source="file",
                        created_at=now,
                        updated_at=now,
                    ),
                    SalesLeadRow(
                        id=SEED_LEAD_ELENA_ID,
                        tenant_id=DEMO_TENANT_ID,
                        email="elena.ross@northclinic.org",
                        first_name="Elena",
                        company="North Valley Pulmonary",
                        status="active",
                        source="file",
                        created_at=now,
                        updated_at=now,
                    ),
                ):
                    with session.no_autoflush:
                        if session.get(SalesLeadRow, lead.id) is None:
                            session.add(lead)
                for group_id, group_name in (
                    (SEED_GROUP_REFERRALS_ID, "Q4 Clinic Referrals"),
                    (SEED_GROUP_PULMONARY_ID, "Pulmonary Practices"),
                ):
                    if session.get(SalesGroupRow, group_id) is None:
                        session.add(
                            SalesGroupRow(
                                id=group_id,
                                tenant_id=DEMO_TENANT_ID,
                                name=group_name,
                                created_at=now,
                            )
                        )
                job, file_rec, row, change, profile = _seed_demo_models()
                session.add(
                    ImportMappingProfileRow(
                        id=profile.id,
                        tenant_id=profile.tenant_id,
                        entity_type=profile.entity_type,
                        name=profile.name,
                        header_signature=profile.header_signature,
                        headers=list(profile.headers),
                        mapping=dict(profile.mapping),
                        approved_by=profile.approved_by,
                        usage_count=profile.usage_count,
                        last_used_at=profile.last_used_at,
                        created_at=profile.created_at,
                        updated_at=profile.updated_at,
                    )
                )
                session.flush()
                session.add(
                    ImportJobRow(
                        id=job.id,
                        tenant_id=job.tenant_id,
                        entity_type=job.entity_type,
                        target_scope_id=job.target_scope_id,
                        origin=job.origin,
                        source_name=job.source_name,
                        status=job.status,
                        idempotency_key=job.idempotency_key,
                        conflict_policy=job.conflict_policy,
                        allow_blank_overwrite=job.allow_blank_overwrite,
                        options=dict(job.options),
                        mapping_config=dict(job.mapping_config),
                        summary_counts=dict(job.summary_counts),
                        mapping_profile_id=job.mapping_profile_id,
                        cancel_requested=job.cancel_requested,
                        error_message=job.error_message,
                        concurrency_token=job.concurrency_token,
                        created_by=job.created_by,
                        created_at=job.created_at,
                        started_at=job.started_at,
                        completed_at=job.completed_at,
                        retention_expires_at=job.retention_expires_at,
                    )
                )
                session.flush()
                session.add(
                    ImportFileRow(
                        id=file_rec.id,
                        tenant_id=file_rec.tenant_id,
                        job_id=file_rec.job_id,
                        original_filename=file_rec.original_filename,
                        mime_type=file_rec.mime_type,
                        file_sha256=file_rec.file_sha256,
                        size_bytes=file_rec.size_bytes,
                        object_key=file_rec.object_key,
                        av_scan_status=file_rec.av_scan_status,
                        detected_encoding=file_rec.detected_encoding,
                        sheet_metadata=[
                            {
                                "name": s.name,
                                "row_count": s.row_count,
                                "column_count": s.column_count,
                                "headers": list(s.headers),
                            }
                            for s in file_rec.sheet_metadata
                        ],
                        created_at=file_rec.created_at,
                    )
                )
                session.flush()
                session.add(
                    ImportRowRow(
                        id=row.id,
                        tenant_id=row.tenant_id,
                        job_id=row.job_id,
                        file_id=row.file_id,
                        sheet_name=row.sheet_name,
                        row_index=row.row_index,
                        row_content_hash=row.row_content_hash,
                        raw_payload=dict(row.raw_payload),
                        normalized_payload=dict(row.normalized_payload),
                        identity_keys=dict(row.identity_keys),
                        classification=row.classification,
                        apply_status=row.apply_status,
                    )
                )
                session.flush()
                session.add(
                    ImportRecordChangeRow(
                        id=change.id,
                        tenant_id=change.tenant_id,
                        job_id=change.job_id,
                        import_row_id=change.import_row_id,
                        entity_type=change.entity_type,
                        record_id=change.record_id,
                        operation=change.operation,
                        before_snapshot=dict(change.before_snapshot),
                        after_snapshot=dict(change.after_snapshot),
                        changed_fields=list(change.changed_fields),
                        rollback_status=change.rollback_status,
                        rollback_note=change.rollback_note,
                        created_at=change.created_at,
                    )
                )
                session.commit()
    finally:
        dev_engine.dispose()
    return dev_url


def _build_coordinator(
    *,
    repo: ImportRepository,
    store: LocalFsObjectStore,
    scanner: NoopMalwareScanner,
    parsers: CompositeFileParser,
    targets: TargetRegistry,
    dispatcher: WorkDispatcherPort,
    semantic_mapper: LlmSemanticMapper,
    ocr_extractor: OcrDocumentExtractor,
    settings: Settings,
) -> ImportCoordinator:
    pipeline = ImportPipeline(
        repo=repo,
        store=store,
        scanner=scanner,
        parsers=parsers,
        targets=targets,
        semantic_mapper=semantic_mapper,
        ocr_extractor=ocr_extractor,
        max_rows=settings.import_max_rows,
    )
    rollback = RollbackService(repo=repo, targets=targets)
    return ImportCoordinator(
        repo=repo,
        store=store,
        targets=targets,
        dispatcher=dispatcher,
        pipeline=pipeline,
        rollback=rollback,
        max_file_bytes=settings.import_max_file_bytes,
        retention_days=settings.import_retention_days,
    )


def create_app() -> FastAPI:
    env_file = ROOT / ".env"
    settings = Settings(
        _env_file=str(env_file) if env_file.exists() else None,  # type: ignore[call-arg]
        env="local",
        auth_dev_bypass=True,
    )

    dev_db_url = _prepare_postgres_dev_db()
    db_engine = shared_engine(dev_db_url) if dev_db_url else None
    db_sessions: async_sessionmaker[AsyncSession] | None = (
        async_sessionmaker(db_engine, expire_on_commit=False) if db_engine else None
    )

    mem_repo: MemoryImportRepository | None = None
    mem_adapter: MemoryTargetAdapter | None = None
    if db_sessions is None:
        mem_repo = MemoryImportRepository()
        mem_adapter = MemoryTargetAdapter()
        _seed_demo_state(mem_repo, mem_adapter)

    blobs_dir = ROOT / ".local" / "importing-dev" / "blobs"
    store = LocalFsObjectStore(blobs_dir)
    scanner = NoopMalwareScanner()
    parsers = CompositeFileParser()
    reader = build_document_reader(settings)
    vision_model, model_label = _select_vision_model(settings)
    ocr_extractor = OcrDocumentExtractor(reader=reader, model=vision_model)
    semantic_mapper = LlmSemanticMapper(vision_model)
    text_model: LanguageModel | None = vision_model
    if settings.groq_api_key:
        text_model = GroqLanguageModel(
            api_key=settings.groq_api_key,
            model=settings.groq_model,
            base_url=settings.groq_base_url,
        )
    summarizer = LlmDocumentSummarizer(
        text_model=text_model, vision_model=vision_model, reader=reader
    )

    mem_targets: TargetRegistry | None = None
    mem_coordinator: ImportCoordinator | None = None
    mem_summaries: DocumentSummaryService | None = None
    if mem_repo is not None and mem_adapter is not None:
        mem_targets = TargetRegistry([mem_adapter])
        mem_summaries = DocumentSummaryService(
            repo=mem_repo,
            store=store,
            scanner=scanner,
            summarizer=summarizer,
        )
        mem_coordinator = _build_coordinator(
            repo=mem_repo,
            store=store,
            scanner=scanner,
            parsers=parsers,
            targets=mem_targets,
            dispatcher=NoopDispatcher(),
            semantic_mapper=semantic_mapper,
            ocr_extractor=ocr_extractor,
            settings=settings,
        )

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncGenerator[None]:
        try:
            yield
        finally:
            if db_engine is not None:
                await db_engine.dispose()

    app = FastAPI(title="Connect Answer — Local Importing & OCR API", lifespan=lifespan)
    app.state.settings = settings
    install_error_handlers(app)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:4184", "http://localhost:4174", "http://127.0.0.1:4184"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def attach_dev_permissions(request: Request, call_next: Any) -> Any:
        snapshot = {code: Level.WRITE for code in FUNCTIONALITIES}
        request.state.connect_access_snapshot = ((DEMO_TENANT_ID, DEMO_USER_ID), snapshot)
        return await call_next(request)

    app.dependency_overrides[get_principal] = lambda: DEMO_PRINCIPAL

    async def override_importing(tenant_id: UUID) -> AsyncIterator[ImportingClient]:
        if db_sessions is not None:
            async with db_sessions() as session:
                try:
                    repo = SqlImportRepository(session)
                    targets = TargetRegistry([LeadTargetAdapter(session)])
                    coordinator = _build_coordinator(
                        repo=repo,
                        store=store,
                        scanner=scanner,
                        parsers=parsers,
                        targets=targets,
                        dispatcher=OutboxWorkDispatcher(session),
                        semantic_mapper=semantic_mapper,
                        ocr_extractor=ocr_extractor,
                        settings=settings,
                    )
                    summaries = DocumentSummaryService(
                        repo=repo,
                        store=store,
                        scanner=scanner,
                        summarizer=summarizer,
                    )
                    yield ImportingClient(
                        tenant_id=tenant_id,
                        user_id=DEMO_USER_ID,
                        session=session,
                        coordinator=coordinator,
                        targets=targets,
                        max_file_bytes=settings.import_max_file_bytes,
                        summaries=summaries,
                    )
                    await session.commit()
                except Exception:
                    await session.rollback()
                    raise
            return

        assert mem_coordinator is not None and mem_targets is not None
        yield ImportingClient(
            tenant_id=tenant_id,
            user_id=DEMO_USER_ID,
            session=_LocalDevSession(),  # type: ignore[arg-type]
            coordinator=mem_coordinator,
            targets=mem_targets,
            max_file_bytes=settings.import_max_file_bytes,
            summaries=mem_summaries,
        )

    app.dependency_overrides[get_importing] = override_importing
    app.include_router(importing_router, prefix="/api/v1")

    # Lightweight BFF / Workspace / Sam endpoints so main-web works standalone or with Postgres.
    chosen_look = {"ui": "new"}

    @app.get("/health")
    async def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "ocr_reader": type(reader).__name__ if reader else "none",
            "vision_model": model_label,
            "database": "postgresql" if dev_db_url else "memory",
            "database_name": make_url(dev_db_url).database if dev_db_url else None,
            "object_store": str(blobs_dir),
        }

    @app.get("/bff/session")
    async def bff_session() -> dict[str, Any]:
        return {
            "authenticated": True,
            "user_id": str(DEMO_USER_ID),
            "tenant_key": "DEMO",
            "expires_at": "2099-01-01T00:00:00Z",
        }

    @app.get("/bff/organizations")
    @app.get("/bff/agency")
    async def bff_empty_list() -> dict[str, Any]:
        return {"items": []}

    @app.get("/api/v1/auth/me")
    async def auth_me() -> dict[str, Any]:
        return {
            "user": {
                "id": str(DEMO_USER_ID),
                "email": "demo.owner@example.test",
                "full_name": "Demo Owner",
            },
            "tenants": [
                {
                    "id": str(DEMO_TENANT_ID),
                    "name": "Demo DME",
                    "slug": "demo-dme",
                    "role": "owner",
                    "code": "DEMO",
                    "lifecycle_status": "active",
                }
            ],
        }

    @app.get("/api/v1/auth/me/access")
    async def auth_me_access() -> dict[str, Any]:
        return {
            "tenant_id": str(DEMO_TENANT_ID),
            "role": "owner",
            "permissions": {code: "write" for code in FUNCTIONALITIES},
            "refresh_seconds": 300,
        }

    @app.get("/api/v1/tenants/{tenant_id}/modules")
    async def tenant_modules(tenant_id: UUID) -> list[dict[str, Any]]:
        del tenant_id
        keys = [
            "brain",
            "employees",
            "contacts",
            "calls",
            "outreach",
            "intake",
            "workqueue",
            "workflows",
            "plans",
            "billing",
        ]
        return [{"key": k, "name": k, "description": "", "enabled": True} for k in keys]

    @app.get("/api/v1/me/preferences")
    async def get_preferences() -> dict[str, Any]:
        return {
            "preferences": [
                {
                    "key": "ui",
                    "chosen": chosen_look["ui"],
                    "organization_default": None,
                    "effective": chosen_look["ui"],
                }
            ],
            "can_set_defaults": True,
        }

    @app.put("/api/v1/me/preferences")
    async def save_preferences(request: Request) -> dict[str, Any]:
        body = await request.json()
        if isinstance(body, dict) and isinstance(body.get("ui"), str):
            chosen_look["ui"] = body["ui"]
        return await get_preferences()

    @app.get("/api/v1/tenants/{tenant_id}/ai-employees")
    async def ai_employees(tenant_id: UUID) -> dict[str, Any]:
        del tenant_id
        return {
            "setup_complete": True,
            "can_manage": True,
            "complimentary": True,
            "employees": [
                {
                    "key": "outbound_sales",
                    "name": "Sam",
                    "role": "Outbound Sales",
                    "summary": (
                        "Researches leads, imports contact lists, and writes outreach emails."
                    ),
                    "points": [
                        "Universal multi-format lead import",
                        "Intelligent document reader & summaries",
                    ],
                    "notice": "",
                    "available": True,
                    "by_admin": False,
                    "monthly_price_cents": 0,
                    "trial_days": 0,
                    "can_hire": True,
                    "hired": True,
                    "status": "active",
                    "next_charge_at": None,
                }
            ],
            "card": None,
            "card_form": {"publishable_key": "", "client_secret": ""},
        }

    @app.get("/api/v1/tenants/{tenant_id}/sales-agent")
    async def sam_overview(tenant_id: UUID) -> dict[str, Any]:
        if db_sessions is not None:
            async with db_sessions() as session:
                active_leads = int(
                    (
                        await session.execute(
                            select(func.count())
                            .select_from(SalesLeadRow)
                            .where(
                                SalesLeadRow.tenant_id == tenant_id,
                                SalesLeadRow.status == "active",
                            )
                        )
                    ).scalar_one()
                )
                stopped_leads = int(
                    (
                        await session.execute(
                            select(func.count())
                            .select_from(SalesLeadRow)
                            .where(
                                SalesLeadRow.tenant_id == tenant_id,
                                SalesLeadRow.status != "active",
                            )
                        )
                    ).scalar_one()
                )
        else:
            assert mem_adapter is not None
            active_leads = sum(
                1 for r in mem_adapter.records.values() if r.get("status", "active") == "active"
            )
            stopped_leads = sum(
                1 for r in mem_adapter.records.values() if r.get("status", "active") != "active"
            )
        return {
            "hired": True,
            "hired_at": "2026-12-01T10:00:00Z",
            "paid": True,
            "can_manage": True,
            "settings": {
                "agent_name": "Sam",
                "business_name": "Demo DME",
                "from_name": "Demo DME Intake",
                "reply_to": "sam@demodme.example",
                "mailing_address": "100 Medical Pkwy, Austin, TX 78701",
                "time_zone": "America/Chicago",
                "mode": "manual",
                "test_mode": False,
                "test_address": "",
                "follow_up_gap_days": 3,
                "max_touches": 3,
                "daily_cap": 50,
                "window_start": "08:30",
                "window_end": "17:00",
                "running": False,
                "track_opens": True,
                "summary": "weekly",
                "signature": "Best,\nSam",
                "booking_url": "",
                "append_booking": False,
                "hot_on": ["interested", "call_request"],
                "notify_emails": [],
                "report_emails": [],
                "weekly_report": True,
                "send_days": [0, 1, 2, 3, 4],
            },
            "checklist": {
                "items": [
                    {
                        "key": "business",
                        "title": "Business details",
                        "detail": "Saved",
                        "state": "done",
                    },
                    {"key": "leads", "title": "Import leads", "detail": "Ready", "state": "done"},
                    {"key": "email", "title": "First email", "detail": "Saved", "state": "done"},
                    {
                        "key": "mailbox",
                        "title": "Sending mailbox",
                        "detail": "Connected",
                        "state": "done",
                    },
                ],
                "done": 4,
                "total": 4,
                "ready": True,
            },
            "active_leads": active_leads,
            "stopped_leads": stopped_leads,
            "template_saved": True,
            "time_zones": [
                "America/New_York",
                "America/Chicago",
                "America/Denver",
                "America/Los_Angeles",
                "UTC",
            ],
        }

    @app.get("/api/v1/tenants/{tenant_id}/sales-agent/groups")
    async def sam_groups(tenant_id: UUID) -> dict[str, Any]:
        if db_sessions is not None:
            async with db_sessions() as session:
                stmt = (
                    select(
                        SalesGroupRow.id,
                        SalesGroupRow.name,
                        SalesGroupRow.template_id,
                        func.count(SalesGroupMemberRow.lead_id).label("size"),
                    )
                    .outerjoin(
                        SalesGroupMemberRow,
                        SalesGroupMemberRow.group_id == SalesGroupRow.id,
                    )
                    .where(SalesGroupRow.tenant_id == tenant_id)
                    .group_by(SalesGroupRow.id, SalesGroupRow.name, SalesGroupRow.template_id)
                    .order_by(SalesGroupRow.name)
                )
                rows = (await session.execute(stmt)).all()
                return {
                    "items": [
                        {
                            "id": str(row.id),
                            "name": row.name,
                            "size": int(row.size),
                            "template_id": str(row.template_id) if row.template_id else None,
                        }
                        for row in rows
                    ]
                }
        return {
            "items": [
                {
                    "id": str(SEED_GROUP_REFERRALS_ID),
                    "name": "Q4 Clinic Referrals",
                    "size": 12,
                    "template_id": None,
                },
                {
                    "id": str(SEED_GROUP_PULMONARY_ID),
                    "name": "Pulmonary Practices",
                    "size": 8,
                    "template_id": None,
                },
            ]
        }

    @app.get("/api/v1/tenants/{tenant_id}/sales-agent/leads")
    async def sam_leads(
        tenant_id: UUID,
        q: str = "",
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        needle = q.strip().lower()
        all_items: list[dict[str, Any]] = []
        if db_sessions is not None:
            async with db_sessions() as session:
                lead_rows = (
                    (
                        await session.execute(
                            select(SalesLeadRow)
                            .where(SalesLeadRow.tenant_id == tenant_id)
                            .order_by(SalesLeadRow.created_at.desc())
                        )
                    )
                    .scalars()
                    .all()
                )
                member_rows = (
                    await session.execute(
                        select(SalesGroupMemberRow.lead_id, SalesGroupMemberRow.group_id).where(
                            SalesGroupMemberRow.tenant_id == tenant_id
                        )
                    )
                ).all()
                groups_by_lead: dict[UUID, list[str]] = {}
                for lead_id, group_id in member_rows:
                    groups_by_lead.setdefault(lead_id, []).append(str(group_id))
                for lead in lead_rows:
                    all_items.append(
                        {
                            "id": str(lead.id),
                            "email": lead.email,
                            "first_name": lead.first_name,
                            "last_name": lead.last_name,
                            "company": lead.company,
                            "status": lead.status,
                            "source": lead.source,
                            "created_at": lead.created_at.isoformat(),
                            "title": lead.title,
                            "phone": lead.phone,
                            "website": lead.website,
                            "city": lead.city,
                            "industry": lead.industry,
                            "notes": lead.notes,
                            "guessed": [],
                            "template_id": str(lead.template_id) if lead.template_id else None,
                            "group_ids": groups_by_lead.get(lead.id, []),
                            "shared_inbox": False,
                            "custom_fields": dict(lead.custom_fields or {}),
                        }
                    )
        else:
            assert mem_adapter is not None
            for rec_id, rec in mem_adapter.records.items():
                if rec.get("tenant_id", DEMO_TENANT_ID) != tenant_id:
                    continue
                fields = rec.get("fields", rec)
                all_items.append(
                    {
                        "id": rec_id,
                        "email": fields.get("email", ""),
                        "first_name": fields.get("first_name", ""),
                        "last_name": fields.get("last_name", ""),
                        "company": fields.get("company", ""),
                        "status": rec.get("status", "active"),
                        "source": "Universal Import",
                        "created_at": "2026-12-16T12:00:00Z",
                        "title": fields.get("title", ""),
                        "phone": fields.get("phone", ""),
                        "website": fields.get("website", ""),
                        "city": fields.get("city", ""),
                        "industry": fields.get("industry", ""),
                        "notes": fields.get("notes", ""),
                        "guessed": [],
                        "template_id": None,
                        "group_ids": [],
                        "shared_inbox": False,
                        "custom_fields": rec.get("custom_fields", {}),
                    }
                )
        if needle:
            all_items = [
                item
                for item in all_items
                if needle
                in " ".join(
                    str(item.get(k, "")).lower()
                    for k in ("email", "first_name", "last_name", "company", "city", "title")
                )
            ]
        return {"items": all_items[offset : offset + limit], "total": len(all_items)}

    @app.get("/api/v1/tenants/{tenant_id}/sales-agent/templates")
    async def sam_templates(tenant_id: UUID) -> dict[str, Any]:
        del tenant_id
        return {
            "items": [],
            "max_templates": 10,
            "merge_fields": ["first_name", "last_name", "company", "email"],
            "max_words": 200,
            "max_chars": 1500,
            "max_subject": 120,
        }

    @app.get("/api/v1/tenants/{tenant_id}/sales-agent/imports")
    async def sam_imports(tenant_id: UUID) -> dict[str, Any]:
        del tenant_id
        return {"items": [], "fields": []}

    @app.get("/api/v1/tenants/{tenant_id}/sales-agent/orgs")
    async def sam_orgs(tenant_id: UUID) -> dict[str, Any]:
        del tenant_id
        return {"items": [], "total": 0}

    @app.get("/api/v1/tenants/{tenant_id}/sales-agent/domains/do-not-contact")
    async def sam_blocked_domains(tenant_id: UUID) -> dict[str, Any]:
        del tenant_id
        return {"domains": []}

    @app.get("/api/v1/tenants/{tenant_id}/sales-agent/email")
    async def sam_email(tenant_id: UUID) -> dict[str, Any]:
        del tenant_id
        return {"items": [], "total": 0}

    reader_name = type(reader).__name__ if reader else "none"
    db_label = f"postgresql/{make_url(dev_db_url).database}" if dev_db_url else "memory"
    print(
        f"[importing-api] DB={db_label} | OCR reader={reader_name} | Vision/LLM={model_label}",
        flush=True,
    )
    return app


app = create_app()

if __name__ == "__main__":
    port = int(os.environ.get("IMPORTING_API_PORT", "8008"))
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="info")
