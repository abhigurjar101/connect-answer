"""HTTP endpoint tests for `/api/v1/tenants/{tenant_id}/imports` including RBAC."""

from __future__ import annotations

import base64
from typing import Any
from unittest.mock import AsyncMock, patch
from uuid import UUID

from fastapi import FastAPI
from fastapi.testclient import TestClient

from connect.hosts.api.app import create_app
from connect.modules.importing.api.dependencies import ImportingClient, get_importing
from connect.modules.importing.api.permissions import CHANGE, ROLLBACK, SEE
from connect.modules.importing.application.coordinator import ImportCoordinator
from connect.modules.importing.application.pipeline import ImportPipeline
from connect.modules.importing.application.ports import TargetRegistry
from connect.modules.importing.application.rollback import RollbackService
from connect.modules.importing.infrastructure.parsers.router import CompositeFileParser
from connect.modules.importing.tests.fakes import (
    FakeScanner,
    MemoryImportRepository,
    MemoryObjectStore,
    MemoryTargetAdapter,
    NoopDispatcher,
)
from connect.platform.common.errors import PermissionDeniedError
from connect.platform.config.settings import Settings

TENANT = UUID("11111111-1111-4111-8111-111111111111")
OTHER_TENANT = UUID("22222222-2222-4222-8222-222222222222")
USER = UUID("33333333-3333-4333-8333-333333333333")
BASE = f"/api/v1/tenants/{TENANT}/imports"


def _headers(tenant_ids: str = str(TENANT)) -> dict[str, str]:
    return {
        "x-connect-dev-kind": "client",
        "x-connect-dev-user-id": str(USER),
        "x-connect-dev-email": "importer@example.test",
        "x-connect-dev-tenant-ids": tenant_ids,
    }


class ImportApiRig:
    def __init__(self) -> None:
        self.app: FastAPI = create_app(
            Settings(env="local", auth_dev_bypass=True, anthropic_api_key="")
        )
        self.repo = MemoryImportRepository()
        self.store = MemoryObjectStore()
        self.adapter = MemoryTargetAdapter()
        self.targets = TargetRegistry([self.adapter])
        self.coordinator = ImportCoordinator(
            repo=self.repo,
            store=self.store,
            targets=self.targets,
            dispatcher=NoopDispatcher(),
            pipeline=ImportPipeline(
                repo=self.repo,
                store=self.store,
                scanner=FakeScanner(),
                parsers=CompositeFileParser(),
                targets=self.targets,
            ),
            rollback=RollbackService(repo=self.repo, targets=self.targets),
        )
        self.allowed = {"see": True, "change": True, "custom_fields": True, "rollback": True}
        self.client = TestClient(self.app)

        async def _dep() -> ImportingClient:
            return ImportingClient(
                tenant_id=TENANT,
                user_id=USER,
                session=None,  # type: ignore[arg-type]
                coordinator=self.coordinator,
                targets=self.targets,
                max_file_bytes=50_000_000,
            )

        def _gate(key: str) -> Any:
            async def check() -> None:
                if not self.allowed[key]:
                    raise PermissionDeniedError("permission denied")

            return check

        self.app.dependency_overrides[get_importing] = _dep
        self.app.dependency_overrides[SEE["dependencies"][0].dependency] = _gate("see")
        self.app.dependency_overrides[CHANGE["dependencies"][0].dependency] = _gate("change")
        self.app.dependency_overrides[ROLLBACK["dependencies"][0].dependency] = _gate("rollback")

        import connect.modules.importing.api.routes as routes_mod

        async def _custom_gate(session: Any, user_id: UUID) -> bool:
            del session, user_id
            return self.allowed["custom_fields"]

        self._orig_custom_gate = routes_mod.can_manage_custom_fields
        routes_mod.can_manage_custom_fields = _custom_gate

    def cleanup(self) -> None:
        import connect.modules.importing.api.routes as routes_mod

        routes_mod.can_manage_custom_fields = self._orig_custom_gate

    def call(
        self,
        method: str,
        path: str,
        *,
        body: Any = None,
        content: bytes | None = None,
        tenant_id: UUID = TENANT,
    ) -> Any:
        url = f"/api/v1/tenants/{tenant_id}/imports{path}"
        return self.client.request(method, url, json=body, content=content, headers=_headers())


def test_full_import_wizard_flow_over_http_and_rbac() -> None:
    rig = ImportApiRig()
    try:
        targets = rig.call("GET", "/targets")
        assert targets.status_code == 200
        assert "outreach.lead" in targets.json()["entity_types"]

        fields = rig.call("GET", "/targets/outreach.lead/fields")
        assert fields.status_code == 200
        assert any(f["key"] == "email" for f in fields.json()["standard_fields"])

        created = rig.call(
            "POST", "/jobs", body={"entity_type": "outreach.lead", "source_name": "Hub"}
        )
        assert created.status_code == 200, created.text
        job_id = created.json()["id"]

        csv_bytes = (
            b"Email,First Name,Custom Score\n"
            b"http1@med.example,Zara,95\n"
            b"http2@med.example,Leo,=evil()\n"
        )
        uploaded = rig.call(
            "POST",
            f"/jobs/{job_id}/files/raw?filename=leads.csv",
            content=csv_bytes,
        )
        assert uploaded.status_code == 200, uploaded.text

        b64_upload = rig.call(
            "POST",
            f"/jobs/{job_id}/files",
            body={
                "filename": "more.csv",
                "content_base64": base64.b64encode(
                    b"Email,First Name,Custom Score\nhttp3@med.example,Kai,88\n"
                ).decode(),
            },
        )
        assert b64_upload.status_code == 200, b64_upload.text

        analyzed = rig.call("POST", f"/jobs/{job_id}/analyze", body={"run_inline": True})
        assert analyzed.status_code == 200
        assert analyzed.json()["status"] == "ready_for_review"

        rows_resp = rig.call("GET", f"/jobs/{job_id}/rows")
        assert rows_resp.status_code == 200
        assert rows_resp.json()["total"] == 3

        # Member without importing.custom_fields cannot confirm new custom field approval
        rig.allowed["custom_fields"] = False
        denied_custom = rig.call("POST", f"/jobs/{job_id}/confirm", body={"run_inline": True})
        assert denied_custom.status_code == 403

        # Member can still unapprove or remap custom fields cleanly
        unmapped = rig.call(
            "PATCH",
            f"/jobs/{job_id}/mapping",
            body={
                "custom_field_decisions": [
                    {"field_key": "custom_score", "approved": False},
                ]
            },
        )
        assert unmapped.status_code == 200

        # Re-enable custom_fields as admin and re-approve
        rig.allowed["custom_fields"] = True
        reapproved = rig.call(
            "PATCH",
            f"/jobs/{job_id}/mapping",
            body={"custom_field_decisions": [{"field_key": "custom_score", "approved": True}]},
        )
        assert reapproved.status_code == 200

        confirmed = rig.call(
            "POST",
            f"/jobs/{job_id}/confirm",
            body={"idempotency_key": "http-idemp-1", "run_inline": True},
        )
        assert confirmed.status_code == 200, confirmed.text
        assert confirmed.json()["status"] == "completed"
        assert len(rig.adapter.records) == 3

        changes = rig.call("GET", f"/jobs/{job_id}/changes")
        assert changes.status_code == 200
        assert len(changes.json()["changes"]) == 3

        # Member without importing.rollback cannot rollback
        rig.allowed["rollback"] = False
        assert (
            rig.call("POST", f"/jobs/{job_id}/rollback", body={"dry_run": False}).status_code == 403
        )

        rig.allowed["rollback"] = True
        rolled = rig.call("POST", f"/jobs/{job_id}/rollback", body={"dry_run": False})
        assert rolled.status_code == 200
        assert rolled.json()["reverted"] == 3
        assert len(rig.adapter.records) == 0

        # Cross-tenant route isolation / rejected csv check
        assert rig.call("GET", f"/jobs/{job_id}/rejected.csv").status_code == 200
        assert rig.call("GET", "/profiles").status_code == 200
    finally:
        rig.cleanup()


def test_upload_preserves_display_name_without_putting_it_in_the_storage_key() -> None:
    from connect.integrations.storage.errors import validate_key

    rig = ImportApiRig()
    try:
        job_id = rig.call("POST", "/jobs", body={"origin": "summary_only"}).json()["id"]
        name = "Résumé - sample (1).txt"
        response = rig.call(
            "POST",
            f"/jobs/{job_id}/files",
            body={"filename": name, "content_base64": base64.b64encode(b"Synthetic").decode()},
        )
        assert response.status_code == 200
        assert response.json()["original_filename"] == name
        (key,) = rig.store.blobs
        assert validate_key(key) == key
        assert key == f"tenants/{TENANT}/imports/{job_id}/{response.json()['id']}"
    finally:
        rig.cleanup()


def test_summary_route_denies_cross_tenant_and_missing_read_permission() -> None:
    rig = ImportApiRig()
    try:
        # Use the real route permission and tenant checks, with no grant database.
        del rig.app.dependency_overrides[SEE["dependencies"][0].dependency]
        path = f"/jobs/{USER}/files/{TENANT}/summary"
        snapshot = AsyncMock(return_value={})
        with patch("connect.platform.auth.permissions.request_snapshot", snapshot):
            denied = rig.call("POST", path, tenant_id=OTHER_TENANT)
            assert denied.status_code == 403
            snapshot.assert_not_awaited()
            assert rig.call("POST", path).status_code == 403
            snapshot.assert_awaited_once()
        assert not rig.repo.audits
    finally:
        rig.cleanup()


def test_summary_route_without_a_summarizer_returns_service_unavailable() -> None:
    rig = ImportApiRig()
    try:
        response = rig.call("POST", f"/jobs/{USER}/files/{TENANT}/summary")
        assert response.status_code == 503
        assert "document summaries are not configured" in response.text
    finally:
        rig.cleanup()


async def test_malware_scanners_noop_and_clamav_instream() -> None:
    import asyncio

    from connect.integrations.security.clamav import ClamAvScanner, NoopMalwareScanner

    noop = NoopMalwareScanner()
    res_noop = await noop.scan(data=b"Email\na@b.example\n", filename="clean.csv")
    assert res_noop.clean

    async def handle_clamav(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await reader.read(256)
        writer.write(b"stream: Eicar-Signature FOUND\x00")
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(handle_clamav, "127.0.0.1", 0)
    port = int(server.sockets[0].getsockname()[1])
    async with server:
        scanner = ClamAvScanner(host="127.0.0.1", port=port)
        res = await scanner.scan(data=b"payload", filename="sample.csv")
        assert not res.clean
        assert "Eicar" in res.signature


def test_production_importing_wiring_uses_azure_blob_and_azure_openai_only() -> None:
    from connect.ai.metering.application import MeteredLanguageModel
    from connect.composition.importing.wiring import (
        AzureBlobImportStore,
        build_importing_model,
        build_object_store,
    )
    from connect.integrations.llm.azure.client import AzureOpenAiLanguageModel
    from connect.modules.importing.domain.security import validate_upload_metadata
    from connect.platform.config.settings import Settings

    # Prod uses CONNECT_AZURE_BLOB_ACCOUNT_URL when CONNECT_IMPORTS_STORAGE_ACCOUNT_URL is unset.
    prod_settings = Settings.model_validate(
        {
            "env": "prod",
            "secret_store": "azure_key_vault",
            "key_vault_url": "https://kv-connect-prod.vault.azure.net/",
            "field_kek": "keyvault:https://kv-connect-prod.vault.azure.net/keys/field-kek",
            "azure_blob_account_url": "https://stconnectprod.blob.core.windows.net/",
            "azure_openai_endpoint": "https://prod-openai.openai.azure.com/",
            "azure_openai_api_key": "prod-test-key",
            "azure_openai_deployment": "gpt-5",
            "azure_openai_api_version": "2025-04-01-preview",
            "gemini_api_key": "non-prod-gemini-key",
            "openai_api_key": "non-prod-openai-key",
            "anthropic_api_key": "non-prod-anthropic-key",
        }
    )
    store = build_object_store(prod_settings)
    assert isinstance(store, AzureBlobImportStore)

    model = build_importing_model(
        prod_settings, feature="ocr_extraction", prompt_version="import-extract-v2"
    )
    assert isinstance(model, MeteredLanguageModel)
    assert isinstance(model.inner, AzureOpenAiLanguageModel)

    # Without Azure OpenAI, prod MUST NOT fall back to non-BAA Gemini/OpenAI/Anthropic.
    prod_no_azure = Settings.model_validate(
        {
            "env": "prod",
            "secret_store": "azure_key_vault",
            "key_vault_url": "https://kv-connect-prod.vault.azure.net/",
            "field_kek": "keyvault:https://kv-connect-prod.vault.azure.net/keys/field-kek",
            "gemini_api_key": "non-prod-gemini-key",
            "openai_api_key": "non-prod-openai-key",
            "anthropic_api_key": "non-prod-anthropic-key",
        }
    )
    assert build_importing_model(prod_no_azure, feature="ocr_extraction") is None

    # Image allowlist aligns with router for .bmp and .gif
    assert validate_upload_metadata("scan.bmp", b"BM1234", max_bytes=1024) == "scan.bmp"
    assert validate_upload_metadata("scan.gif", b"GIF89a", max_bytes=1024) == "scan.gif"


def test_deploy_stage_and_prod_common_env_boot_settings_cleanly() -> None:
    from pathlib import Path

    from connect.platform.config.settings import Settings

    root = Path(__file__).resolve().parents[3]

    def _load_env(path: Path) -> dict[str, str]:
        out: dict[str, str] = {}
        for line in path.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or "=" not in stripped:
                continue
            key, value = stripped.split("=", 1)
            if key.startswith("CONNECT_"):
                out[key.removeprefix("CONNECT_").lower()] = value
        return out

    base = _load_env(root / "deploy" / "config" / "base" / "common.env")
    for env_name in ("stage", "prod"):
        overlay_path = root / "deploy" / "config" / env_name / "common.env"
        overlay_text = overlay_path.read_text(encoding="utf-8")
        # Import release: Groq stays off in stage/prod; patient hosts must not inherit it.
        assert "CONNECT_GROQ_" not in overlay_text, env_name
        merged = {**base, **_load_env(overlay_path)}
        assert "groq_api_key" not in merged
        assert not any(key.startswith("groq_") for key in merged)
        # Ignore process-env Groq keys so this asserts deploy overlays only.
        cfg = Settings(_env_file=None, groq_api_key="", **merged)  # type: ignore[call-arg]
        assert cfg.env == env_name
        assert cfg.field_kek.startswith("keyvault:")
        assert cfg.azure_blob_account_url.startswith("https://")
        assert cfg.azure_openai_deployment == "gpt-5"
        assert cfg.clamav_host == ""  # fail-closed until ops sets CONNECT_CLAMAV_HOST
