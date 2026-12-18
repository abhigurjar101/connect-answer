"""Standalone FastAPI dev server for the Universal Intelligent File Import Engine.

Runs the real `connect.modules.importing` FastAPI routes, multi-format parsers
(`CompositeFileParser`), native Apple Vision OCR (`LocalVisionDocumentReader`),
multimodal Vision LLM adapters (Azure OpenAI / Gemini / OpenAI / Anthropic / Ollama),
deduplication, and safe rollback without requiring PostgreSQL, Docker, or Hydra.
"""

from __future__ import annotations

import os
import sys
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

import uvicorn
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend" / "src"))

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
from connect.modules.importing.application.ports import TargetRegistry  # noqa: E402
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
from connect.modules.importing.infrastructure.ocr_extractor import OcrDocumentExtractor  # noqa: E402
from connect.modules.importing.infrastructure.parsers.router import CompositeFileParser  # noqa: E402
from connect.modules.importing.tests.fakes import (  # noqa: E402
    MemoryImportRepository,
    MemoryTargetAdapter,
    NoopDispatcher,
)
from connect.platform.auth.dependencies import get_principal  # noqa: E402
from connect.platform.auth.principal import Principal  # noqa: E402
from connect.platform.config.settings import Settings  # noqa: E402
from connect.platform.security.catalog import FUNCTIONALITIES, Level  # noqa: E402

DEMO_USER_ID = UUID("00000000-0000-4000-8000-000000000001")
DEMO_TENANT_ID = UUID("00000000-0000-4000-8000-0000000000a1")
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


def _seed_demo_state(repo: MemoryImportRepository, adapter: MemoryTargetAdapter) -> None:
    now = datetime(2026, 12, 15, 14, 20, tzinfo=UTC)
    adapter.records["lead-existing-1"] = {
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
    adapter.records["lead-stopped-9"] = {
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
    adapter.records["lead-seed-elena"] = {
        "tenant_id": DEMO_TENANT_ID,
        "status": "active",
        "fields": {
            "email": "elena.ross@northclinic.org",
            "first_name": "Elena",
            "company": "North Valley Pulmonary",
        },
        "custom_fields": {},
    }

    seed_job_id = UUID("00000000-0000-4000-9000-000000000001")
    seed_file_id = UUID("00000000-0000-4000-9000-000000000011")
    seed_row_id = UUID("00000000-0000-4000-9000-000000000021")

    repo.jobs[seed_job_id] = ImportJob(
        id=seed_job_id,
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
    repo.files[seed_job_id] = [
        ImportFileRecord(
            id=seed_file_id,
            tenant_id=DEMO_TENANT_ID,
            job_id=seed_job_id,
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
    ]
    repo.rows[seed_job_id] = [
        ImportRow(
            id=seed_row_id,
            tenant_id=DEMO_TENANT_ID,
            job_id=seed_job_id,
            file_id=seed_file_id,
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
    ]
    repo.changes[seed_job_id] = [
        RecordChange(
            id=UUID("00000000-0000-4000-9000-000000000031"),
            tenant_id=DEMO_TENANT_ID,
            job_id=seed_job_id,
            import_row_id=seed_row_id,
            entity_type="outreach.lead",
            record_id="lead-seed-elena",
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
    ]
    prof_id = UUID("00000000-0000-4000-9000-000000000041")
    repo.profiles[prof_id] = MappingProfile(
        id=prof_id,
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


def create_app() -> FastAPI:
    env_file = ROOT / ".env"
    settings = Settings(
        _env_file=str(env_file) if env_file.exists() else None,  # type: ignore[call-arg]
        env="local",
        auth_dev_bypass=True,
    )

    repo = MemoryImportRepository()
    adapter = MemoryTargetAdapter()
    _seed_demo_state(repo, adapter)

    store = LocalFsObjectStore(ROOT / ".local" / "importing-dev" / "blobs")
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
    summaries = DocumentSummaryService(
        repo=repo,
        store=store,
        scanner=scanner,
        summarizer=LlmDocumentSummarizer(
            text_model=text_model, vision_model=vision_model, reader=reader
        ),
    )
    targets = TargetRegistry([adapter])
    dispatcher = NoopDispatcher()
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
    coordinator = ImportCoordinator(
        repo=repo,
        store=store,
        targets=targets,
        dispatcher=dispatcher,
        pipeline=pipeline,
        rollback=rollback,
        max_file_bytes=settings.import_max_file_bytes,
        retention_days=settings.import_retention_days,
    )

    app = FastAPI(title="Connect Answer — Local Importing & OCR API")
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
        yield ImportingClient(
            tenant_id=tenant_id,
            user_id=DEMO_USER_ID,
            session=_LocalDevSession(),  # type: ignore[arg-type]
            coordinator=coordinator,
            targets=targets,
            max_file_bytes=settings.import_max_file_bytes,
            summaries=summaries,
        )

    app.dependency_overrides[get_importing] = override_importing
    app.include_router(importing_router, prefix="/api/v1")

    # Lightweight BFF / Workspace / Sam endpoints so main-web works without Postgres/Hydra.
    chosen_look = {"ui": "new"}

    @app.get("/health")
    async def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "ocr_reader": type(reader).__name__ if reader else "none",
            "vision_model": model_label,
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

    @app.get("/api/v1/tenants/{tenant_id}/sales-agent")
    async def sam_overview(tenant_id: UUID) -> dict[str, Any]:
        del tenant_id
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
            "active_leads": sum(
                1 for r in adapter.records.values() if r.get("status", "active") == "active"
            ),
            "stopped_leads": sum(
                1 for r in adapter.records.values() if r.get("status", "active") != "active"
            ),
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
        del tenant_id
        return {
            "items": [
                {
                    "id": "grp-referrals",
                    "name": "Q4 Clinic Referrals",
                    "size": 12,
                    "template_id": None,
                },
                {
                    "id": "grp-pulmonary",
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
        for rec_id, rec in adapter.records.items():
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
    print(f"[importing-api] OCR reader={reader_name} | Vision/LLM={model_label}", flush=True)
    return app


app = create_app()

if __name__ == "__main__":
    port = int(os.environ.get("IMPORTING_API_PORT", "8008"))
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="info")
