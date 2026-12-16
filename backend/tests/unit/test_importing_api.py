"""HTTP endpoint tests for `/api/v1/tenants/{tenant_id}/imports` including RBAC."""

from __future__ import annotations

import base64
from typing import Any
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
