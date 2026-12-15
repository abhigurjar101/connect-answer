"""The tenant permission catalog and how routes declare it."""

import pytest

from connect.hosts.api.app import create_app
from connect.platform.auth.permissions import EXTENSION, require_permission
from connect.platform.security.catalog import (
    BILLING_ACCOUNT,
    BILLING_EMPLOYEES,
    FUNCTIONALITIES,
    ORGANIZATION_PEOPLE,
    ORGANIZATION_SETUP,
    ROLE_DEFAULTS,
    SALES_AGENT_BRAIN,
    SALES_AGENT_EMAILS,
    SALES_AGENT_LEADS,
    SALES_AGENT_MAILBOX,
    SALES_AGENT_REPLIES,
    SALES_AGENT_REPORTS,
    SALES_AGENT_SENDING,
    SALES_AGENT_SETTINGS,
    Level,
    effective_level,
)


def test_a_deny_anywhere_wins() -> None:
    assert effective_level([2, 1, 0]) is Level.DENY


def test_otherwise_the_highest_grant_counts() -> None:
    assert effective_level([1, 2]) is Level.WRITE
    assert effective_level([1]) is Level.READ


def test_nothing_granted_is_a_deny() -> None:
    assert effective_level([]) is Level.DENY


def test_every_role_names_every_functionality() -> None:
    for grants in ROLE_DEFAULTS.values():
        assert set(grants) == FUNCTIONALITIES


def test_member_defaults_keep_what_members_could_already_do() -> None:
    member = ROLE_DEFAULTS["member"]
    assert member[ORGANIZATION_SETUP] is Level.READ
    assert member[ORGANIZATION_PEOPLE] is Level.DENY
    # Members work with Sam's leads, emails, Brain and replies, and see the rest.
    for code in (SALES_AGENT_LEADS, SALES_AGENT_EMAILS, SALES_AGENT_BRAIN, SALES_AGENT_REPLIES):
        assert member[code] is Level.WRITE
    for code in (SALES_AGENT_SETTINGS, SALES_AGENT_MAILBOX, SALES_AGENT_SENDING):
        assert member[code] is Level.READ
    assert member[SALES_AGENT_REPORTS] is Level.READ
    assert member[BILLING_ACCOUNT] is Level.DENY
    assert member[BILLING_EMPLOYEES] is Level.READ


def test_administrators_start_with_everything() -> None:
    for role in ("owner", "admin"):
        assert set(ROLE_DEFAULTS[role].values()) == {Level.WRITE}


def test_a_route_cannot_ask_for_a_code_outside_the_catalog() -> None:
    with pytest.raises(ValueError, match="not in the permission catalog"):
        require_permission("organization.nothing", Level.READ)
    with pytest.raises(ValueError, match="never deny"):
        require_permission(ORGANIZATION_SETUP, Level.DENY)


def test_openapi_carries_the_permission_each_setup_route_needs() -> None:
    paths = create_app().openapi()["paths"]
    profile = paths["/api/v1/tenants/{tenant_id}/profile"]
    assert profile["get"][EXTENSION] == {"code": ORGANIZATION_SETUP, "level": "read", "staff": True}
    assert profile["put"][EXTENSION] == {
        "code": ORGANIZATION_SETUP,
        "level": "write",
        "staff": True,
    }
    people = paths["/api/v1/tenants/{tenant_id}/people"]["get"]
    assert people[EXTENSION] == {"code": ORGANIZATION_PEOPLE, "level": "read", "staff": True}
    invite = paths["/api/v1/tenants/{tenant_id}/invitations"]["post"]
    assert invite[EXTENSION] == {"code": ORGANIZATION_PEOPLE, "level": "write", "staff": True}
    # Setup routes let staff in on purpose (D49), and say so. Routes that declare nothing get
    # nothing.
    assert EXTENSION not in paths["/api/v1/auth/me"]["get"]


def test_openapi_carries_the_permission_each_sales_agent_route_needs() -> None:
    paths = create_app().openapi()["paths"]
    base = "/api/v1/tenants/{tenant_id}/sales-agent"
    assert paths[f"{base}/leads"]["get"][EXTENSION] == {"code": SALES_AGENT_LEADS, "level": "read"}
    assert paths[f"{base}/send"]["post"][EXTENSION] == {
        "code": SALES_AGENT_SENDING,
        "level": "write",
    }
    assert paths[f"{base}/send/test"]["post"][EXTENSION] == {
        "code": SALES_AGENT_EMAILS,
        "level": "write",
    }


# Any member of an organization may see its name and status; the page asks for it before
# the organization's own database exists. Any member may also look at the lists of values
# the screens offer, and search the ICD-10-CM codes (public CMS data); changing a list or
# loading the codes needs `reference.lists.change`.
UNCHECKED = {
    ("get", "/api/v1/tenants/{tenant_id}"),
    ("get", "/api/v1/tenants/{tenant_id}/reference/lists"),
    ("get", "/api/v1/tenants/{tenant_id}/reference/lists/{owner}/{key}"),
    ("get", "/api/v1/tenants/{tenant_id}/reference/views/{name}"),
    # A person's own notifications (the bell): membership of the organization is enough.
    ("get", "/api/v1/tenants/{tenant_id}/notifications"),
    ("post", "/api/v1/tenants/{tenant_id}/notifications/read"),
    ("delete", "/api/v1/tenants/{tenant_id}/notifications/{notification_id}"),
    ("get", "/api/v1/tenants/{tenant_id}/reference/icd"),
    # Code lookups (HCPCS, ICD-10) and the setup lists' rows are lists of values like the above.
    ("get", "/api/v1/tenants/{tenant_id}/reference/codes/hcpcs"),
    ("get", "/api/v1/tenants/{tenant_id}/reference/codes/icd"),
    ("get", "/api/v1/tenants/{tenant_id}/reference/records"),
    ("get", "/api/v1/tenants/{tenant_id}/reference/records/{owner}/{key}"),
    # A personal list (a profile, tickets sent): only the signed-in person's own rows.
    ("get", "/api/v1/tenants/{tenant_id}/reference/records/{owner}/{key}/mine"),
    ("post", "/api/v1/tenants/{tenant_id}/reference/records/{owner}/{key}/mine"),
    ("put", "/api/v1/tenants/{tenant_id}/reference/records/{owner}/{key}/mine/{record_id}"),
}


def test_every_client_route_of_an_organization_declares_a_permission() -> None:
    paths = create_app().openapi()["paths"]
    missing = [
        (method, path)
        for path, item in paths.items()
        if path.startswith("/api/v1/tenants/{tenant_id}")
        for method, operation in item.items()
        if method in {"get", "post", "put", "patch", "delete"}
        and EXTENSION not in operation
        and (method, path) not in UNCHECKED
    ]
    assert missing == []
