"""One person's permissions over real HTTP and the organization's own database: the owner
denies a member something, the route check then refuses them, and clearing it gives it
back. Nobody changes their own permissions or the owner's."""

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from connect.hosts.api.app import create_app
from connect.platform.persistence.engine import dispose_engine
from connect.platform.security.catalog import ORGANIZATION_SETUP, SALES_AGENT_SETTINGS
from testsupport import DatabaseUrls, TenantDatabases

pytestmark = [pytest.mark.integration]

NOW = datetime(2026, 11, 19, tzinfo=UTC)
TENANT = UUID("11111111-1111-4111-8111-111111111111")
OWNER = UUID("33333333-3333-4333-8333-333333333333")
MEMBER = UUID("44444444-4444-4444-8444-444444444444")
ADMIN = UUID("55555555-5555-4555-8555-555555555555")


class Rig:
    def __init__(self, client: TestClient) -> None:
        self.client = client

    def call(self, who: UUID, method: str, path: str, body: Any = None) -> Any:
        headers = {
            "x-connect-dev-kind": "client",
            "x-connect-dev-user-id": str(who),
            "x-connect-dev-email": f"{who.hex[:12]}@example.test",
            "x-connect-dev-tenant-ids": str(TENANT),
        }
        return self.client.request(
            method, f"/api/v1/tenants/{TENANT}{path}", json=body, headers=headers
        )

    def permissions(self, who: UUID, person: UUID) -> Any:
        return self.call(who, "GET", f"/members/{person}/permissions")


@pytest.fixture
def rig(
    database_urls: DatabaseUrls,
    admin_engine: Engine,
    tenant_dbs: TenantDatabases,
    clean_database: None,
) -> Iterator[Rig]:
    with admin_engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO tenants (id, name, slug, healthcare_enabled, created_at,"
                " updated_at, organization_type, lifecycle_status)"
                " VALUES (:id, 'Example', 'example', false, :now, :now, 'business', 'active')"
            ),
            {"id": TENANT, "now": NOW},
        )
    tenant_dbs.provision(TENANT)
    tenant_dbs.set_role(TENANT, OWNER, "owner")
    tenant_dbs.set_role(TENANT, MEMBER, "member")
    tenant_dbs.set_role(TENANT, ADMIN, "admin")
    dispose_engine()
    app = create_app(database_urls.settings(auth_dev_bypass=True))
    try:
        yield Rig(TestClient(app))
    finally:
        dispose_engine()


def _item(body: dict[str, Any], code: str) -> dict[str, Any]:
    for feature in body["features"]:
        for item in feature["functionalities"]:
            if item["code"] == code:
                return item
    raise AssertionError(code)


def test_a_deny_on_a_member_is_enforced_and_clearing_it_gives_it_back(rig: Rig) -> None:
    assert rig.call(MEMBER, "GET", "/branches").status_code == 200
    seen = rig.permissions(OWNER, MEMBER)
    assert seen.status_code == 200, seen.text
    assert seen.json()["role"] == "member" and seen.json()["locked"] == ""
    assert _item(seen.json(), ORGANIZATION_SETUP) == {
        "code": ORGANIZATION_SETUP,
        "name": "Setup checklist, business profile, branches and go-live",
        "from_role": "read",
        "on_person": None,
        "effective": "read",
    }

    denied = rig.call(
        OWNER, "PUT", f"/members/{MEMBER}/permissions/{ORGANIZATION_SETUP}", {"level": "deny"}
    )
    assert denied.status_code == 200, denied.text
    assert _item(denied.json(), ORGANIZATION_SETUP)["effective"] == "deny"
    refused = rig.call(MEMBER, "GET", "/branches")
    assert refused.status_code == 403
    assert refused.json()["error"]["code"] == "permission_denied"

    cleared = rig.call(OWNER, "DELETE", f"/members/{MEMBER}/permissions/{ORGANIZATION_SETUP}")
    assert _item(cleared.json(), ORGANIZATION_SETUP)["on_person"] is None
    assert rig.call(MEMBER, "GET", "/branches").status_code == 200


def test_raising_a_member_above_their_role(rig: Rig) -> None:
    raised = rig.call(
        OWNER, "PUT", f"/members/{MEMBER}/permissions/{SALES_AGENT_SETTINGS}", {"level": "write"}
    )
    assert raised.status_code == 200, raised.text
    item = _item(raised.json(), SALES_AGENT_SETTINGS)
    assert item["from_role"] == "read" and item["effective"] == "write"


def test_what_cannot_be_changed(rig: Rig) -> None:
    path = f"/permissions/{ORGANIZATION_SETUP}"
    # A member has no people permission at all.
    assert rig.call(MEMBER, "GET", f"/members/{ADMIN}/permissions").status_code == 403
    assert rig.call(MEMBER, "PUT", f"/members/{ADMIN}{path}", {"level": "deny"}).status_code == 403
    # An administrator cannot change themselves or the owner.
    own = rig.call(ADMIN, "PUT", f"/members/{ADMIN}{path}", {"level": "deny"})
    assert own.status_code == 403 and "your own" in own.text
    owner = rig.call(ADMIN, "PUT", f"/members/{OWNER}{path}", {"level": "deny"})
    assert owner.status_code == 403 and "full access" in owner.text
    assert rig.permissions(ADMIN, OWNER).json()["locked"]
    # An allow where the role denies changes nothing, so it is refused.
    people = rig.call(
        OWNER, "PUT", f"/members/{MEMBER}/permissions/organization.people", {"level": "read"}
    )
    assert people.status_code == 400 and "deny always wins" in people.text
    # Unknown permissions, levels and people.
    unknown = rig.call(OWNER, "PUT", f"/members/{MEMBER}/permissions/x.y", {"level": "read"})
    assert unknown.status_code == 400
    bad = rig.call(OWNER, "PUT", f"/members/{MEMBER}{path}", {"level": "admin"})
    assert bad.status_code == 400
    nobody = UUID("66666666-6666-4666-8666-666666666666")
    assert rig.permissions(OWNER, nobody).status_code == 404
