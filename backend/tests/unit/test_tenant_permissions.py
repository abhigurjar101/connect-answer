"""The tenant permission catalog and how routes declare it."""

import pytest

from connect.hosts.api.app import create_app
from connect.platform.auth.permissions import EXTENSION, require_permission
from connect.platform.security.catalog import (
    FUNCTIONALITIES,
    ORGANIZATION_PEOPLE,
    ORGANIZATION_SETUP,
    ROLE_DEFAULTS,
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


def test_a_route_cannot_ask_for_a_code_outside_the_catalog() -> None:
    with pytest.raises(ValueError, match="not in the permission catalog"):
        require_permission("organization.nothing", Level.READ)
    with pytest.raises(ValueError, match="never deny"):
        require_permission(ORGANIZATION_SETUP, Level.DENY)


def test_openapi_carries_the_permission_each_setup_route_needs() -> None:
    paths = create_app().openapi()["paths"]
    profile = paths["/api/v1/tenants/{tenant_id}/profile"]
    assert profile["get"][EXTENSION] == {"code": ORGANIZATION_SETUP, "level": "read"}
    assert profile["put"][EXTENSION] == {"code": ORGANIZATION_SETUP, "level": "write"}
    people = paths["/api/v1/tenants/{tenant_id}/people"]["get"]
    assert people[EXTENSION] == {"code": ORGANIZATION_PEOPLE, "level": "read"}
    invite = paths["/api/v1/tenants/{tenant_id}/invitations"]["post"]
    assert invite[EXTENSION] == {"code": ORGANIZATION_PEOPLE, "level": "write"}
    # Routes that declare nothing get nothing.
    assert EXTENSION not in paths["/api/v1/auth/me"]["get"]
