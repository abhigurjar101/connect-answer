"""Every client route staff may reach is listed here (D49). Staff are refused on a client
route unless it declares `needs(..., staff=True)`; adding or removing one must change this
list, so a change of staff access is always reviewed."""

from connect.hosts.api.app import create_app
from connect.platform.auth.permissions import EXTENSION
from connect.platform.config.settings import Settings

STAFF_ROUTES = {
    ("DELETE", "/api/v1/tenants/{tenant_id}/branches/{branch_id}"),
    ("DELETE", "/api/v1/tenants/{tenant_id}/invitations/{invitation_id}"),
    ("DELETE", "/api/v1/tenants/{tenant_id}/members/{user_id}"),
    ("DELETE", "/api/v1/tenants/{tenant_id}/members/{user_id}/permissions/{code}"),
    ("DELETE", "/api/v1/tenants/{tenant_id}/people/{user_id}/pin"),
    ("DELETE", "/api/v1/tenants/{tenant_id}/roles/{code}"),
    ("DELETE", "/api/v1/tenants/{tenant_id}/teams/{team_id}/members/{user_id}"),
    ("GET", "/api/v1/tenants/{tenant_id}/accounts"),
    ("GET", "/api/v1/tenants/{tenant_id}/accounts/{user_id}"),
    ("GET", "/api/v1/tenants/{tenant_id}/accounts/{user_id}/activity"),
    ("GET", "/api/v1/tenants/{tenant_id}/api-accounts"),
    ("GET", "/api/v1/tenants/{tenant_id}/audit/changes"),
    ("GET", "/api/v1/tenants/{tenant_id}/audit/log"),
    ("GET", "/api/v1/tenants/{tenant_id}/audit/settings"),
    ("GET", "/api/v1/tenants/{tenant_id}/branch-choices"),
    ("GET", "/api/v1/tenants/{tenant_id}/branch-tree"),
    ("GET", "/api/v1/tenants/{tenant_id}/branches"),
    ("GET", "/api/v1/tenants/{tenant_id}/members/{user_id}/permissions"),
    ("GET", "/api/v1/tenants/{tenant_id}/members/{user_id}/profile"),
    ("GET", "/api/v1/tenants/{tenant_id}/modules"),
    ("GET", "/api/v1/tenants/{tenant_id}/onboarding"),
    ("GET", "/api/v1/tenants/{tenant_id}/onboarding/healthcare"),
    ("GET", "/api/v1/tenants/{tenant_id}/organization/branding"),
    ("GET", "/api/v1/tenants/{tenant_id}/organization/short-links"),
    ("GET", "/api/v1/tenants/{tenant_id}/people"),
    ("GET", "/api/v1/tenants/{tenant_id}/people-pins"),
    ("GET", "/api/v1/tenants/{tenant_id}/profile"),
    ("GET", "/api/v1/tenants/{tenant_id}/readiness/{feature}"),
    ("GET", "/api/v1/tenants/{tenant_id}/roles"),
    ("GET", "/api/v1/tenants/{tenant_id}/roles/{code}"),
    ("GET", "/api/v1/tenants/{tenant_id}/sign-in-options"),
    ("GET", "/api/v1/tenants/{tenant_id}/sign-in-settings"),
    ("GET", "/api/v1/tenants/{tenant_id}/single-sign-on"),
    ("GET", "/api/v1/tenants/{tenant_id}/staff-profile-choices"),
    ("GET", "/api/v1/tenants/{tenant_id}/teams"),
    ("GET", "/api/v1/tenants/{tenant_id}/teams/{team_id}"),
    ("POST", "/api/v1/tenants/{tenant_id}/accounts/{user_id}/deactivate"),
    ("POST", "/api/v1/tenants/{tenant_id}/accounts/{user_id}/reactivate"),
    ("POST", "/api/v1/tenants/{tenant_id}/accounts/{user_id}/reset-link"),
    ("POST", "/api/v1/tenants/{tenant_id}/accounts/{user_id}/unlock"),
    ("POST", "/api/v1/tenants/{tenant_id}/api-accounts"),
    ("POST", "/api/v1/tenants/{tenant_id}/api-accounts/{account_id}/revoke"),
    ("POST", "/api/v1/tenants/{tenant_id}/api-accounts/{account_id}/rotate"),
    ("POST", "/api/v1/tenants/{tenant_id}/audit/log/verify"),
    ("POST", "/api/v1/tenants/{tenant_id}/branches"),
    ("POST", "/api/v1/tenants/{tenant_id}/branches/{branch_id}/deactivate"),
    ("POST", "/api/v1/tenants/{tenant_id}/branches/{branch_id}/reactivate"),
    ("POST", "/api/v1/tenants/{tenant_id}/branches/{branch_id}/ticket-templates"),
    (
        "POST",
        "/api/v1/tenants/{tenant_id}/branches/{branch_id}/ticket-templates/{template_id}/deactivate",
    ),
    (
        "POST",
        "/api/v1/tenants/{tenant_id}/branches/{branch_id}/ticket-templates/{template_id}/reactivate",
    ),
    ("POST", "/api/v1/tenants/{tenant_id}/go-live-request"),
    ("POST", "/api/v1/tenants/{tenant_id}/invitations"),
    ("POST", "/api/v1/tenants/{tenant_id}/invitations/bulk"),
    ("POST", "/api/v1/tenants/{tenant_id}/invitations/{invitation_id}/resend"),
    ("POST", "/api/v1/tenants/{tenant_id}/onboarding/sections/{section}/skip"),
    ("POST", "/api/v1/tenants/{tenant_id}/organization/short-links"),
    ("POST", "/api/v1/tenants/{tenant_id}/organization/short-links/{code}/switch"),
    ("POST", "/api/v1/tenants/{tenant_id}/roles"),
    ("POST", "/api/v1/tenants/{tenant_id}/teams"),
    ("POST", "/api/v1/tenants/{tenant_id}/teams/{team_id}/deactivate"),
    ("POST", "/api/v1/tenants/{tenant_id}/teams/{team_id}/reactivate"),
    ("PUT", "/api/v1/tenants/{tenant_id}/api-accounts/{account_id}/scopes"),
    ("PUT", "/api/v1/tenants/{tenant_id}/audit/settings"),
    ("PUT", "/api/v1/tenants/{tenant_id}/branches/{branch_id}"),
    ("PUT", "/api/v1/tenants/{tenant_id}/branches/{branch_id}/parent"),
    ("PUT", "/api/v1/tenants/{tenant_id}/members/{user_id}"),
    ("PUT", "/api/v1/tenants/{tenant_id}/members/{user_id}/permissions/{code}"),
    ("PUT", "/api/v1/tenants/{tenant_id}/members/{user_id}/profile"),
    ("PUT", "/api/v1/tenants/{tenant_id}/organization/branding"),
    ("PUT", "/api/v1/tenants/{tenant_id}/profile"),
    ("PUT", "/api/v1/tenants/{tenant_id}/roles/{code}"),
    ("PUT", "/api/v1/tenants/{tenant_id}/roles/{code}/permissions/{functionality}"),
    ("PUT", "/api/v1/tenants/{tenant_id}/sign-in-options"),
    ("PUT", "/api/v1/tenants/{tenant_id}/sign-in-settings"),
    ("PUT", "/api/v1/tenants/{tenant_id}/single-sign-on"),
    ("PUT", "/api/v1/tenants/{tenant_id}/teams/{team_id}"),
    ("PUT", "/api/v1/tenants/{tenant_id}/teams/{team_id}/members/{user_id}"),
}


def test_only_the_listed_client_routes_let_staff_in() -> None:
    paths = create_app(Settings(env="local", anthropic_api_key="")).openapi()["paths"]
    found = {
        (method.upper(), path)
        for path, operations in paths.items()
        for method, operation in operations.items()
        if isinstance(operation, dict)
        and isinstance(operation.get(EXTENSION), dict)
        and operation[EXTENSION].get("staff") is True
    }
    assert found == STAFF_ROUTES
