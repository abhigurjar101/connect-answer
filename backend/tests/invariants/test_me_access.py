"""Invariant: `GET /auth/me/access` is the signed-in person's access snapshot (D49, slice 2).

Rule (AIDocs/14-Demo-Delivery/designs/me-access.md; AIDocs/architecture/authorization-base.md
section 4 and acceptance criterion 8):
- the organization and the person come from the platform token, never from the browser;
- 401 without a token, and with a token bound to no organization or to several;
- the body is exactly `tenant_id`, `role`, `permissions` ({code: "read"|"write"}) and
  `refresh_seconds` (30): no token, no PHI, no other personal fact;
- absent means deny: a deny, a retired functionality, a feature switched off and no grant at
  all all leave the code out;
- for every catalog code the level in the response is what the route check decides.

The platform token is stood in for by a verifier that accepts `Bearer <user id>.<tenant key>`;
the real token resolver then reads the organization's own database, as it does for a Hydra
token. Needs CONNECT_TEST_DATABASE_URL. Synthetic data only.
"""

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import pytest
from authz_probe import probe_client
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, pool, text
from sqlalchemy.engine import Engine

from connect.hosts.api.app import create_app
from connect.modules.identity.infrastructure.token_resolver import SqlTokenPrincipalResolver
from connect.platform.auth.hydra import HydraTokenVerifier, TokenClaims
from connect.platform.auth.principal import Principal
from connect.platform.common.ids import new_id
from connect.platform.persistence.databases import get_databases
from connect.platform.persistence.engine import dispose_engine
from connect.platform.security.catalog import (
    FEATURES,
    FUNCTIONALITIES,
    ORGANIZATION_PEOPLE,
    ORGANIZATION_SETUP,
    SALES_AGENT_LEADS,
    Level,
)
from testsupport import DatabaseUrls, TenantDatabases

pytestmark = [pytest.mark.integration]

PATH = "/api/v1/auth/me/access"
NOW = datetime(2026, 12, 15, tzinfo=UTC)
ONE = UUID("11111111-1111-4111-8111-111111111111")
TWO = UUID("22222222-2222-4222-8222-222222222222")
WORDS = {"read": Level.READ, "write": Level.WRITE}


@pytest.fixture
def two_organizations(
    database_urls: DatabaseUrls,
    admin_engine: Engine,
    tenant_dbs: TenantDatabases,
    clean_database: None,
) -> TenantDatabases:
    with admin_engine.begin() as connection:
        for tenant_id, slug in ((ONE, "one"), (TWO, "two")):
            connection.execute(
                text(
                    "INSERT INTO tenants (id, name, slug, healthcare_enabled, created_at,"
                    " updated_at, organization_type, lifecycle_status)"
                    " VALUES (:id, :name, :slug, false, :now, :now, 'business', 'active')"
                ),
                {"id": tenant_id, "name": f"{slug.title()} Co", "slug": slug, "now": NOW},
            )
    tenant_dbs.provision_all()
    return tenant_dbs


class _Verifier(HydraTokenVerifier):
    """Accepts `<user id>.<tenant key>` as a verified platform token."""

    def __init__(self) -> None:
        super().__init__(issuer="https://hydra.example.test", jwks=object())  # type: ignore[arg-type]

    def issued_by_us(self, token: str) -> bool:
        return "." in token

    def verify(self, token: str) -> TokenClaims:
        user, key = token.split(".", 1)
        return TokenClaims(
            user_id=UUID(user), tenant_key=key, session_id="s", acr="1", amr=("pwd",), auth_time=0
        )


class _Bound:
    """A resolver for tokens bound to a stated set of organizations (none, or several)."""

    def __init__(self, tenants: frozenset[UUID]) -> None:
        self.tenants = tenants

    async def resolve(self, claims: TokenClaims) -> Principal | None:
        return Principal(
            user_id=claims.user_id, email="a@example.test", kind="client", tenant_ids=self.tenants
        )


@pytest.fixture
def make_client(
    database_urls: DatabaseUrls, two_organizations: TenantDatabases, admin_engine: Engine
) -> Iterator[Any]:
    keys: dict[UUID, str] = {}
    with admin_engine.connect() as connection:
        for tenant in (ONE, TWO):
            keys[tenant] = connection.execute(
                text("SELECT key FROM tenants WHERE id = :id"), {"id": tenant}
            ).scalar_one()
    KEYS.update(keys)

    def build(bound: frozenset[UUID] | None = None) -> TestClient:
        dispose_engine()
        app = create_app(database_urls.settings(auth_dev_bypass=False))
        app.state.hydra_verifier = _Verifier()
        app.state.token_resolver = (
            SqlTokenPrincipalResolver(get_databases(database_urls.settings()))
            if bound is None
            else _Bound(bound)
        )
        return TestClient(app)

    try:
        yield build
    finally:
        dispose_engine()


@pytest.fixture
def client(make_client: Any) -> TestClient:
    built: TestClient = make_client()
    return built


KEYS: dict[UUID, str] = {}


def _headers(user: UUID, tenant: UUID) -> dict[str, str]:
    return {"authorization": f"Bearer {user}.{KEYS[tenant]}"}


def _sql(dbs: TenantDatabases, tenant: UUID, statement: str, **values: Any) -> None:
    engine = create_engine(dbs.url(tenant, admin=True), poolclass=pool.NullPool)
    try:
        with engine.begin() as connection:
            connection.execute(text(statement), values)
    finally:
        engine.dispose()


def _own(dbs: TenantDatabases, tenant: UUID, user: UUID, code: str, level: int) -> None:
    _sql(
        dbs,
        tenant,
        "INSERT INTO user_permission (user_id, functionality_code, level)"
        " VALUES (:user, :code, :level)",
        user=user,
        code=code,
        level=level,
    )


def _person(dbs: TenantDatabases, tenant: UUID, role: str | None) -> UUID:
    user = new_id()
    dbs.set_role(tenant, user, role)
    return user


def _access(client: TestClient, user: UUID, tenant: UUID = ONE) -> dict[str, Any]:
    response = client.get(PATH, headers=_headers(user, tenant))
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def _feature_of(code: str) -> str:
    return next(f.code for f in FEATURES if any(i.code == code for i in f.functionalities))


def test_a_signed_in_person_gets_their_organization_role_and_levels(
    client: TestClient, two_organizations: TenantDatabases
) -> None:
    """Design: the body is `tenant_id`, `role`, `permissions` ({code: level word}) and
    `refresh_seconds` 30, from the token's organization."""
    owner = _person(two_organizations, ONE, "owner")
    body = _access(client, owner)
    assert body["tenant_id"] == str(ONE)
    assert body["role"] == "owner"
    assert body["refresh_seconds"] == 30
    assert body["permissions"][ORGANIZATION_SETUP] == "write"
    assert set(body["permissions"].values()) <= {"read", "write"}
    assert set(body["permissions"]) <= FUNCTIONALITIES


def test_the_response_holds_only_the_four_keys_and_no_personal_data(
    client: TestClient, two_organizations: TenantDatabases
) -> None:
    """Design: no PHI or tokens; the role is the only personal fact."""
    person = _person(two_organizations, ONE, "member")
    response = client.get(PATH, headers=_headers(person, ONE))
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"tenant_id", "role", "permissions", "refresh_seconds"}
    text_form = response.text
    assert str(person) + "." not in text_form
    assert f"{person.hex[:12]}@example.test" not in text_form
    assert "Test person" not in text_form


def test_no_token_is_a_401(database_urls: DatabaseUrls) -> None:
    """Design: 401 without a token."""
    dispose_engine()
    try:
        app = create_app(database_urls.settings(auth_dev_bypass=False, entra_tenant_id=""))
        assert TestClient(app).get(PATH).status_code == 401
    finally:
        dispose_engine()


@pytest.mark.parametrize("tenants", [(), (ONE, TWO)], ids=["no-organization", "two-organizations"])
def test_a_token_not_bound_to_exactly_one_organization_is_a_401(
    make_client: Any, two_organizations: TenantDatabases, tenants: tuple[UUID, ...]
) -> None:
    """Design: 401 without a single-organization token, like `/auth/me`."""
    person = _person(two_organizations, ONE, "owner")
    response = make_client(frozenset(tenants)).get(PATH, headers=_headers(person, ONE))
    assert response.status_code == 401


async def test_a_deny_on_the_person_beats_the_roles_write(
    client: TestClient, two_organizations: TenantDatabases
) -> None:
    """Criterion 1: role admin has write on people; the person's own level 0 removes the code,
    the role's other codes stay."""
    admin = _person(two_organizations, ONE, "admin")
    assert _access(client, admin)["permissions"][ORGANIZATION_PEOPLE] == "write"
    _own(two_organizations, ONE, admin, ORGANIZATION_PEOPLE, 0)
    permissions = _access(client, admin)["permissions"]
    assert ORGANIZATION_PEOPLE not in permissions
    assert permissions[ORGANIZATION_SETUP] == "write"


async def test_a_retired_functionality_is_absent_even_with_the_persons_own_write(
    client: TestClient, two_organizations: TenantDatabases
) -> None:
    """Criterion 3: `is_active = false` removes the code, for the person's own write grant and
    the role's alike (an owner holds both)."""
    member = _person(two_organizations, ONE, "owner")
    _own(two_organizations, ONE, member, ORGANIZATION_PEOPLE, 2)
    assert _access(client, member)["permissions"][ORGANIZATION_PEOPLE] == "write"
    _sql(
        two_organizations,
        ONE,
        "UPDATE auth_functionality SET is_active = false WHERE code = :code",
        code=ORGANIZATION_PEOPLE,
    )
    assert ORGANIZATION_PEOPLE not in _access(client, member)["permissions"]


async def test_a_feature_switched_off_has_its_codes_absent(
    client: TestClient, two_organizations: TenantDatabases
) -> None:
    """Criterion 2: `auth_feature.is_enabled = false` removes every code of the feature, while
    other features stay."""
    owner = _person(two_organizations, ONE, "owner")
    feature = _feature_of(SALES_AGENT_LEADS)
    codes = {i.code for f in FEATURES if f.code == feature for i in f.functionalities}
    assert codes & set(_access(client, owner)["permissions"])
    _sql(
        two_organizations,
        ONE,
        "UPDATE auth_feature SET is_enabled = false WHERE code = :code",
        code=feature,
    )
    permissions = _access(client, owner)["permissions"]
    assert not codes & set(permissions)
    assert permissions[ORGANIZATION_SETUP] == "write"


async def test_no_grant_means_absent_and_the_highest_grant_wins(
    client: TestClient, two_organizations: TenantDatabases
) -> None:
    """Rule 3: a code nobody granted is absent; read 1 plus write 2 gives write whichever
    side (role or person) holds which."""
    member = _person(two_organizations, ONE, "member")  # role: read on organization.setup
    assert _access(client, member)["permissions"][ORGANIZATION_SETUP] == "read"
    assert ORGANIZATION_PEOPLE not in _access(client, member)["permissions"]
    _own(two_organizations, ONE, member, ORGANIZATION_SETUP, 2)
    assert _access(client, member)["permissions"][ORGANIZATION_SETUP] == "write"
    owner = _person(two_organizations, ONE, "owner")  # role: write
    _own(two_organizations, ONE, owner, ORGANIZATION_SETUP, 1)
    assert _access(client, owner)["permissions"][ORGANIZATION_SETUP] == "write"


async def test_the_response_agrees_with_the_route_check_for_every_code(
    client: TestClient, database_urls: DatabaseUrls, two_organizations: TenantDatabases
) -> None:
    """Criterion 8: for every catalog code, the level in the response (absent = deny) equals
    what `needs()` decides for that person at read and at write. The person has a deny, an own
    write, a retired code and a disabled feature, so every branch of the rule is in play."""
    person = _person(two_organizations, ONE, "member")
    _own(two_organizations, ONE, person, ORGANIZATION_SETUP, 0)
    _own(two_organizations, ONE, person, ORGANIZATION_PEOPLE, 2)
    _sql(
        two_organizations,
        ONE,
        "UPDATE auth_functionality SET is_active = false WHERE code = :code",
        code=ORGANIZATION_PEOPLE,
    )
    _sql(
        two_organizations,
        ONE,
        "UPDATE auth_feature SET is_enabled = false WHERE code = :code",
        code=_feature_of(SALES_AGENT_LEADS),
    )
    permissions = _access(client, person)["permissions"]
    assert permissions  # the member's other grants remain
    for code in sorted(FUNCTIONALITIES):
        decided = Level.DENY
        for level in (Level.READ, Level.WRITE):
            probe = probe_client(
                database_urls.settings(), user_id=person, tenant_id=ONE, code=code, level=level
            )
            if probe.get(f"/tenants/{ONE}/probe").status_code == 200:
                decided = level
        assert WORDS.get(permissions.get(code, ""), Level.DENY) is decided, code


async def test_each_organization_reads_only_its_own_database(
    client: TestClient, two_organizations: TenantDatabases
) -> None:
    """ADR-002: the same user id is an owner in one organization and a bare member with a deny
    in the other; each token sees only its own database's answer."""
    user = new_id()
    two_organizations.set_role(ONE, user, "owner")
    two_organizations.set_role(TWO, user, "member")
    _own(two_organizations, TWO, user, ORGANIZATION_SETUP, 0)
    first = _access(client, user, ONE)
    second = _access(client, user, TWO)
    assert (first["tenant_id"], first["role"]) == (str(ONE), "owner")
    assert (second["tenant_id"], second["role"]) == (str(TWO), "member")
    assert first["permissions"][ORGANIZATION_SETUP] == "write"
    assert ORGANIZATION_SETUP not in second["permissions"]
    assert first["permissions"] != second["permissions"]
