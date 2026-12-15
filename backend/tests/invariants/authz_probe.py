"""A tiny app with one probe route per permission, for the authorization invariants.

The probe route answers 200 `{"ok": true}` when the check lets the caller through, so a test
sees exactly what the route check decided. The caller is whatever `kind` the test sets; no
tenant database is read by the probe itself.
"""

from typing import Any
from uuid import UUID

from fastapi import FastAPI
from fastapi.testclient import TestClient

from connect.hosts.api.envelope import install_envelope
from connect.platform.auth.dependencies import get_principal
from connect.platform.auth.permissions import needs
from connect.platform.auth.principal import Principal, PrincipalKind
from connect.platform.config.settings import Settings
from connect.platform.security.catalog import Level


def probe_client(
    settings: Settings,
    *,
    user_id: UUID,
    tenant_id: UUID,
    kind: PrincipalKind = "client",
    code: str,
    level: Level,
    **options: Any,
) -> TestClient:
    """A client whose caller is `user_id` and whose only route, `GET /tenants/{id}/probe`,
    is declared `needs(code, level, **options)`."""
    app = FastAPI()
    install_envelope(app)
    app.state.settings = settings

    @app.get("/tenants/{tenant_id}/probe", **needs(code, level, **options))
    async def probe(tenant_id: UUID) -> dict[str, bool]:
        return {"ok": True}

    principal = Principal(
        user_id=user_id,
        email=f"{user_id.hex[:12]}@example.test",
        kind=kind,
        tenant_ids=frozenset({tenant_id}) if kind == "client" else frozenset(),
    )
    app.dependency_overrides[get_principal] = lambda: principal
    return TestClient(app, raise_server_exceptions=False)
