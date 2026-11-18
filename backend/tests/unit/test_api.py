"""HTTP tests using in-memory tenant handlers."""

from datetime import UTC, datetime
from uuid import UUID

from fastapi.testclient import TestClient

from connect.hosts.api.app import create_app
from connect.modules.tenants.api.dependencies import TenantHandlers, get_handlers
from connect.modules.tenants.application.services import (
    AddMembership,
    CreateTenant,
    GetTenant,
    ListTenants,
)
from connect.modules.tenants.tests.fakes import MemoryMemberships, MemoryOutbox, MemoryTenants
from connect.platform.auth.dependencies import get_principal
from connect.platform.auth.principal import Principal
from connect.platform.config.settings import Settings

STAFF_ID = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
CLIENT_ID = UUID("33333333-3333-4333-8333-333333333333")


async def _client(principal: Principal | None) -> tuple[TestClient, MemoryTenants]:
    settings = Settings(env="local", auth_dev_bypass=principal is None)
    app = create_app(settings)
    tenants = MemoryTenants()
    outbox = MemoryOutbox()

    def clock() -> datetime:
        return datetime(2026, 11, 12, tzinfo=UTC)

    handlers = TenantHandlers(
        create_tenant=CreateTenant(tenants, outbox, clock=clock),
        get_tenant=GetTenant(tenants),
        list_tenants=ListTenants(tenants),
        add_membership=AddMembership(tenants, MemoryMemberships(), outbox, clock=clock),
    )
    app.dependency_overrides[get_handlers] = lambda: handlers
    if principal is not None:
        app.dependency_overrides[get_principal] = lambda: principal
    return TestClient(app), tenants


async def test_health_sets_a_request_id() -> None:
    client, _tenants = await _client(None)
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert response.headers["x-request-id"]


async def test_staff_can_create_a_tenant_and_a_client_cannot() -> None:
    staff = Principal(
        user_id=STAFF_ID, email="staff@example.test", kind="staff", tenant_ids=frozenset()
    )
    client, _tenants = await _client(staff)
    created = client.post(
        "/api/v1/tenants",
        json={"name": "Example Medical", "slug": "Example-Medical", "healthcare_enabled": True},
    )
    assert created.status_code == 201
    body = created.json()
    assert body["slug"] == "example-medical"
    tenant_id = body["id"]

    member = Principal(
        user_id=CLIENT_ID,
        email="owner@example.test",
        kind="client",
        tenant_ids=frozenset({UUID(tenant_id)}),
    )
    member_client, _same = await _client(member)
    denied = member_client.post(
        "/api/v1/tenants",
        json={"name": "Other", "slug": "other", "healthcare_enabled": False},
    )
    assert denied.status_code == 403
    assert denied.json()["error"]["code"] == "permission_denied"


async def test_missing_credentials_are_unauthorized() -> None:
    settings = Settings(env="local", auth_dev_bypass=False)
    app = create_app(settings)
    response = TestClient(app).get("/api/v1/tenants")
    assert response.status_code == 401


async def test_dev_bypass_accepts_local_headers() -> None:
    client, _tenants = await _client(None)
    response = client.get(
        "/api/v1/tenants",
        headers={
            "x-connect-dev-kind": "staff",
            "x-connect-dev-user-id": str(STAFF_ID),
            "x-connect-dev-email": "staff@example.test",
        },
    )
    assert response.status_code == 200
    assert response.json() == {"items": [], "next_cursor": None}
