"""HTTP tests for the staff portal's entry point and its roles."""

from uuid import UUID

from fastapi.testclient import TestClient

from connect.hosts.api.app import create_app
from connect.platform.auth.entra import principal_from_entra_claims
from connect.platform.auth.principal import Principal
from connect.platform.config.settings import Settings
from connect.platform.security.permissions import permissions_of

ME = "/api/v1/admin/me"
STAFF_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"


async def _client(*, bypass: bool = True) -> TestClient:
    return TestClient(
        create_app(
            Settings(
                env="local",
                auth_dev_bypass=bypass,
                entra_tenant_id="",
                entra_audience="",
                cors_origins="http://localhost:5173",
            )
        )
    )


def _headers(kind: str = "staff", roles: str | None = None) -> dict[str, str]:
    headers = {
        "x-connect-dev-kind": kind,
        "x-connect-dev-user-id": STAFF_ID,
        "x-connect-dev-email": "reviewer@connectanswer.test",
    }
    if roles is not None:
        headers["x-connect-dev-roles"] = roles
    return headers


async def test_staff_see_their_roles_and_permissions() -> None:
    response = (await _client()).get(ME, headers=_headers(roles="Staff,Staff.Admin"))
    assert response.status_code == 200
    assert response.json() == {
        "email": "reviewer@connectanswer.test",
        "roles": ["Staff", "Staff.Admin"],
        "permissions": [
            "ai_usage.manage",
            "ai_usage.read",
            "alerts.manage",
            "alerts.read",
            "apps.manage",
            "audit.read",
            "billing.manage",
            "billing.read",
            "integration_log.read",
            "jobs.manage",
            "jobs.read",
            "loader.manage",
            "loader.read",
            "modules.manage",
            "tenants.approve",
            "tenants.invite",
            "tenants.read",
            "tenants.suspend",
        ],
    }


async def test_a_support_role_can_only_read() -> None:
    response = (await _client()).get(ME, headers=_headers(roles="Staff,Staff.Support"))
    assert response.json()["permissions"] == [
        "ai_usage.read",
        "alerts.read",
        "billing.read",
        "integration_log.read",
        "jobs.read",
        "tenants.read",
    ]


async def test_local_staff_with_no_stated_role_can_do_everything() -> None:
    response = (await _client()).get(ME, headers=_headers())
    assert "tenants.archive" in response.json()["permissions"]


async def test_a_client_is_refused_and_gets_no_staff_roles_from_a_header() -> None:
    client = await _client()
    response = client.get(ME, headers=_headers(kind="client", roles="Staff.SuperAdmin"))
    assert response.status_code == 403
    assert response.json()["error"]["message"] == "staff access required"
    for path in ("/api/v1/admin/tenants", "/api/v1/admin/audit"):
        assert (client.get(path, headers=_headers(kind="client"))).status_code == 403


async def test_without_sign_in_the_portal_is_closed() -> None:
    client = await _client(bypass=False)
    for path in (ME, "/api/v1/admin/tenants", "/api/v1/admin/audit"):
        assert (client.get(path)).status_code == 401
    # Development headers mean nothing when the bypass is off.
    assert (client.get(ME, headers=_headers())).status_code == 401


def test_entra_roles_reach_the_principal() -> None:
    principal = principal_from_entra_claims(
        {
            "roles": ["Staff", "Staff.Billing", "SomethingElse"],
            "oid": STAFF_ID,
            "preferred_username": "billing@connectanswer.test",
        }
    )
    assert principal.roles == {"Staff", "Staff.Billing", "SomethingElse"}
    assert permissions_of(principal) == {
        "tenants.read",
        "alerts.read",
        "billing.read",
        "billing.manage",
        "ai_usage.read",
        "ai_usage.manage",
        "jobs.read",
        "integration_log.read",
    }


def test_an_unknown_role_grants_nothing() -> None:
    principal = Principal(
        user_id=UUID(STAFF_ID),
        email="x@connectanswer.test",
        kind="staff",
        tenant_ids=frozenset(),
        roles=frozenset({"Staff.Owner", "staff.superadmin"}),
    )
    assert permissions_of(principal) == frozenset()
