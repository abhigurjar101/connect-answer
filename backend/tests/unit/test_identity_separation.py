"""Platform staff and tenant users are separate identities (audit rows C0064, C0065, C0077).

- A staff principal cannot act as a tenant user: every tenant workspace route refuses staff
  before it reads anything. The only tenant routes staff reach are the reviewed
  organization-setup and support routes listed below, where they act as staff (recorded as
  staff, never with a tenant role).
- A staff principal never holds a tenant membership: Entra sign-in gives no tenant ids, and
  a platform token only ever becomes a client of the one organization it names.
- A tenant user cannot call staff routes, and cannot hold a staff permission, even when its
  sign-in claims a staff role.

No database: the refusals happen before any data is read.
"""

from __future__ import annotations

import ast
import re
from uuid import UUID

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from connect.hosts.api.app import create_app
from connect.platform.auth.entra import principal_from_entra_claims
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import PermissionDeniedError
from connect.platform.config.settings import Settings
from connect.platform.security.permissions import permissions_of
from connect.platform.security.policies import require_staff
from testsupport import ROOT

TENANT = "11111111-1111-4111-8111-111111111111"
PERSON = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"

# Tenant routes staff reach on purpose: organization setup and support from the staff portal
# (identity and tenants modules). There they act as staff (`AdminActor(is_staff=True)`, the
# change trail records "staff"), never as a member with a role. Reviewed for C0064/C0065.
STAFF_SUPPORT_ROUTES = frozenset(
    {
        # Sign-in and people settings an organization's onboarding needs.
        "/api/v1/tenants/{tenant_id}/sign-in-options",
        "/api/v1/tenants/{tenant_id}/single-sign-on",
        "/api/v1/tenants/{tenant_id}/sign-in-settings",
        "/api/v1/tenants/{tenant_id}/people-pins",
        "/api/v1/tenants/{tenant_id}/people",
        "/api/v1/tenants/{tenant_id}/accounts",
        "/api/v1/tenants/{tenant_id}/api-accounts",
        "/api/v1/tenants/{tenant_id}/roles",
        "/api/v1/tenants/{tenant_id}/teams",
        "/api/v1/tenants/{tenant_id}/team-choices",
        "/api/v1/tenants/{tenant_id}/staff-profile-choices",
        # Organization profile, branches, modules and onboarding.
        "/api/v1/tenants/{tenant_id}/profile",
        "/api/v1/tenants/{tenant_id}/branches",
        "/api/v1/tenants/{tenant_id}/branch-tree",
        "/api/v1/tenants/{tenant_id}/branch-choices",
        "/api/v1/tenants/{tenant_id}/modules",
        "/api/v1/tenants/{tenant_id}/onboarding",
        "/api/v1/tenants/{tenant_id}/onboarding/healthcare",
        "/api/v1/tenants/{tenant_id}/organization/branding",
        "/api/v1/tenants/{tenant_id}/organization/short-links",
        # What the organization used and its audit trail, for support.
        "/api/v1/tenants/{tenant_id}/ai-usage",
        "/api/v1/tenants/{tenant_id}/audit/changes",
        "/api/v1/tenants/{tenant_id}/audit/log",
        "/api/v1/tenants/{tenant_id}/audit/settings",
    }
)


@pytest.fixture(scope="module")
def app() -> FastAPI:
    return create_app(
        Settings(
            env="local",
            auth_dev_bypass=True,
            entra_tenant_id="",
            entra_audience="",
            cors_origins="http://localhost:5173",
        )
    )


def _headers(kind: str) -> dict[str, str]:
    return {
        "x-connect-dev-kind": kind,
        "x-connect-dev-user-id": PERSON,
        "x-connect-dev-email": "person@connectanswer.test",
        # A client claiming staff roles, and a staff member claiming a tenant: both ignored.
        "x-connect-dev-roles": "Staff,Staff.SuperAdmin",
        "x-connect-dev-tenant-ids": TENANT,
    }


def _get_paths(app: FastAPI, prefix: str) -> list[str]:
    paths: dict[str, dict[str, object]] = app.openapi()["paths"]
    return sorted(
        path
        for path, operations in paths.items()
        if "get" in operations
        and path.startswith(prefix)
        and not re.search(r"\{(?!tenant_id\})", path)
    )


def test_a_staff_principal_is_refused_by_every_tenant_workspace_route(app: FastAPI) -> None:
    client = TestClient(app, raise_server_exceptions=False)
    paths = _get_paths(app, "/api/v1/tenants/{tenant_id}/")
    assert len(paths) > 300
    assert set(paths) >= STAFF_SUPPORT_ROUTES, "a listed support route no longer exists"
    let_through: list[str] = []
    for path in paths:
        if path in STAFF_SUPPORT_ROUTES:
            continue
        response = client.get(path.replace("{tenant_id}", TENANT), headers=_headers("staff"))
        if response.status_code != 403:
            let_through.append(f"{path}: {response.status_code}")
    # A new tenant route that lets staff in must be reviewed and listed above.
    assert let_through == []


def test_a_tenant_user_is_refused_by_every_staff_route(app: FastAPI) -> None:
    client = TestClient(app, raise_server_exceptions=False)
    paths = _get_paths(app, "/api/v1/admin/")
    assert "/api/v1/admin/me" in paths and len(paths) > 20
    let_through = [
        path for path in paths if client.get(path, headers=_headers("client")).status_code != 403
    ]
    assert let_through == []


def test_a_tenant_user_holds_no_staff_permission_even_when_claiming_a_staff_role() -> None:
    claiming = Principal(
        user_id=UUID(PERSON),
        email="person@connectanswer.test",
        kind="client",
        tenant_ids=frozenset(),
        roles=frozenset({"Staff", "Staff.SuperAdmin"}),
    )
    assert permissions_of(claiming) == frozenset()
    with pytest.raises(PermissionDeniedError):
        require_staff(claiming)


def test_a_staff_sign_in_carries_no_tenant_membership() -> None:
    staff = principal_from_entra_claims(
        {
            "roles": ["Staff", "Staff.Admin"],
            "oid": PERSON,
            "preferred_username": "reviewer@connectanswer.test",
            # Whatever a token says about tenants is not read.
            "tid": TENANT,
            "tenant_ids": [TENANT],
        }
    )
    assert staff.kind == "staff" and staff.tenant_ids == frozenset()
    assert permissions_of(staff)  # staff permissions come from staff roles only


def test_a_platform_token_only_ever_becomes_a_client_of_one_organization() -> None:
    """The token resolver (BFF and mobile sign-in) builds client principals only, bound to
    the one organization the token names: a staff identity cannot come in that way."""
    source = (
        ROOT / "backend/src/connect/modules/identity/infrastructure/token_resolver.py"
    ).read_text(encoding="utf-8")
    kinds = {
        keyword.value.value
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "Principal"
        for keyword in node.keywords
        if keyword.arg == "kind" and isinstance(keyword.value, ast.Constant)
    }
    assert kinds == {"client"}
    assert "tenant_ids=frozenset({record.id})" in source
