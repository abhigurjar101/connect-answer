"""Invariant: one authorization rule, decided in the database (D49, slice 1).

Rule (AIDocs/architecture/authorization-base.md "What changes" 1 and 5, "Acceptance criteria"
1-4; blueprint 09 §2-3):
1. A feature that is off (`is_enabled = false`) or retired (`is_active = false`) is closed.
2. A retired functionality is closed, for role grants and the person's own grants alike.
3. A deny wins; otherwise the highest grant counts; no grant at all is a deny.
4. The route check `require_permission`/`needs` and `access_snapshot` give the same answer,
   and `granted_level`, `granted_levels` and `granted_codes` agree with the snapshot.
Plus the catalog's display metadata and its sync (kind, description, sort_order, is_enabled).

Needs CONNECT_TEST_DATABASE_URL (the tests skip without it). Synthetic data only.
"""

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import pytest
from authz_probe import probe_client
from sqlalchemy import create_engine, pool, text
from sqlalchemy.engine import Engine

from connect.modules.tenants.infrastructure.fleet import sync_catalog
from connect.platform.auth.permissions import granted_codes, granted_level, granted_levels
from connect.platform.common.ids import new_id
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

NOW = datetime(2026, 12, 15, tzinfo=UTC)
TENANT = UUID("11111111-1111-4111-8111-111111111111")


@pytest.fixture
def organization(
    database_urls: DatabaseUrls,
    admin_engine: Engine,
    tenant_dbs: TenantDatabases,
    clean_database: None,
) -> TenantDatabases:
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
    return tenant_dbs


def _sql(dbs: TenantDatabases, statement: str, **values: Any) -> None:
    engine = create_engine(dbs.url(TENANT, admin=True), poolclass=pool.NullPool)
    try:
        with engine.begin() as connection:
            connection.execute(text(statement), values)
    finally:
        engine.dispose()


def _person(dbs: TenantDatabases, role: str | None) -> UUID:
    user_id = new_id()
    dbs.set_role(TENANT, user_id, role)
    return user_id


def _own(dbs: TenantDatabases, user_id: UUID, code: str, level: int) -> None:
    _sql(
        dbs,
        "INSERT INTO user_permission (user_id, functionality_code, level)"
        " VALUES (:user, :code, :level)",
        user=user_id,
        code=code,
        level=level,
    )


def _feature_of(code: str) -> str:
    return next(f.code for f in FEATURES if any(i.code == code for i in f.functionalities))


async def _snapshot(dbs: TenantDatabases, user_id: UUID) -> dict[str, Level]:
    from connect.platform.auth.permissions import access_snapshot  # type: ignore[attr-defined]

    async with dbs.session(TENANT) as session:
        return await access_snapshot(session, user_id)  # type: ignore[no-any-return]


def _route(urls: DatabaseUrls, user_id: UUID, code: str, level: Level, **options: Any) -> int:
    client = probe_client(
        urls.settings(), user_id=user_id, tenant_id=TENANT, code=code, level=level, **options
    )
    return client.get(f"/tenants/{TENANT}/probe").status_code


async def test_the_probe_route_lets_a_granted_person_in(
    organization: TenantDatabases, database_urls: DatabaseUrls
) -> None:
    """Control for the tests below: with a plain grant the route answers 200, so a 403 later
    comes from the rule and not from the probe."""
    owner = _person(organization, "owner")
    assert _route(database_urls, owner, ORGANIZATION_PEOPLE, Level.WRITE) == 200
    assert (await _snapshot(organization, owner))[ORGANIZATION_PEOPLE] is Level.WRITE


async def test_a_deny_on_the_person_beats_write_from_their_role(
    organization: TenantDatabases, database_urls: DatabaseUrls
) -> None:
    """Criterion 1: role grants write (2), `user_permission` level 0 denies; both the route
    and the snapshot refuse, while the other codes of the role stay."""
    admin = _person(organization, "admin")
    _own(organization, admin, ORGANIZATION_PEOPLE, 0)
    for level in (Level.READ, Level.WRITE):
        assert _route(database_urls, admin, ORGANIZATION_PEOPLE, level) == 403
    snapshot = await _snapshot(organization, admin)
    assert ORGANIZATION_PEOPLE not in snapshot
    assert snapshot[ORGANIZATION_SETUP] is Level.WRITE
    assert _route(database_urls, admin, ORGANIZATION_SETUP, Level.WRITE) == 200


@pytest.mark.parametrize("column", ["is_enabled", "is_active"])
async def test_a_feature_that_is_off_or_retired_is_closed(
    organization: TenantDatabases, database_urls: DatabaseUrls, column: str
) -> None:
    """Criterion 2: with `auth_feature.is_enabled` or `is_active` false, every functionality
    of the feature answers 403 on the route and is absent from the snapshot, for a role grant
    and for the person's own write grant alike; other features are untouched."""
    owner = _person(organization, "owner")
    member = _person(organization, "member")
    _own(organization, member, SALES_AGENT_LEADS, 2)
    feature = _feature_of(SALES_AGENT_LEADS)
    feature_codes = {i.code for f in FEATURES if f.code == feature for i in f.functionalities}
    assert len(feature_codes) > 0
    _sql(
        organization,
        f"UPDATE auth_feature SET {column} = false WHERE code = :code",
        code=feature,
    )
    for person in (owner, member):
        assert _route(database_urls, person, SALES_AGENT_LEADS, Level.READ) == 403
        snapshot = await _snapshot(organization, person)
        assert not feature_codes & set(snapshot)
    assert _route(database_urls, owner, ORGANIZATION_PEOPLE, Level.WRITE) == 200
    assert (await _snapshot(organization, owner))[ORGANIZATION_PEOPLE] is Level.WRITE


async def test_a_retired_functionality_is_closed_even_with_the_persons_own_write(
    organization: TenantDatabases, database_urls: DatabaseUrls
) -> None:
    """Criterion 3: `auth_functionality.is_active = false` closes the code for the person's
    own write grant (a person with no role, so no role deny) and for a role grant (owner),
    route and snapshot."""
    owner = _person(organization, "owner")
    member = _person(organization, None)
    _own(organization, member, ORGANIZATION_PEOPLE, 2)
    assert _route(database_urls, member, ORGANIZATION_PEOPLE, Level.WRITE) == 200
    _sql(
        organization,
        "UPDATE auth_functionality SET is_active = false WHERE code = :code",
        code=ORGANIZATION_PEOPLE,
    )
    for person in (owner, member):
        assert _route(database_urls, person, ORGANIZATION_PEOPLE, Level.READ) == 403
        assert ORGANIZATION_PEOPLE not in await _snapshot(organization, person)
    # Only the retired code closed.
    assert (await _snapshot(organization, owner))[ORGANIZATION_SETUP] is Level.WRITE


async def test_no_grant_at_all_is_a_deny(
    organization: TenantDatabases, database_urls: DatabaseUrls
) -> None:
    """Criterion 5: a person with no role and no own grants has an empty snapshot and gets 403."""
    nobody = _person(organization, None)
    assert await _snapshot(organization, nobody) == {}
    assert _route(database_urls, nobody, ORGANIZATION_SETUP, Level.READ) == 403
    # Also a person the organization has never heard of.
    assert await _snapshot(organization, new_id()) == {}


async def test_the_highest_grant_wins_when_nothing_is_denied(
    organization: TenantDatabases, database_urls: DatabaseUrls
) -> None:
    """Criterion 5: read 1 + write 2 = write, whichever side (role or person) holds which."""
    member = _person(organization, "member")  # role: read on organization.setup
    owner = _person(organization, "owner")  # role: write on organization.setup
    _own(organization, member, ORGANIZATION_SETUP, 2)
    _own(organization, owner, ORGANIZATION_SETUP, 1)
    for person in (member, owner):
        assert (await _snapshot(organization, person))[ORGANIZATION_SETUP] is Level.WRITE
        assert _route(database_urls, person, ORGANIZATION_SETUP, Level.WRITE) == 200


async def test_the_helpers_agree_with_the_snapshot_for_every_code(
    organization: TenantDatabases,
) -> None:
    """`granted_level`, `granted_levels` and `granted_codes` use the rule `access_snapshot`
    does: for a person with a deny, an own write, a retired code and a disabled feature, every
    catalog code gets the same answer from each."""
    person = _person(organization, "member")
    _own(organization, person, ORGANIZATION_SETUP, 0)
    _own(organization, person, ORGANIZATION_PEOPLE, 2)
    retired = ORGANIZATION_PEOPLE
    _sql(
        organization,
        "UPDATE auth_functionality SET is_active = false WHERE code = :code",
        code=retired,
    )
    _sql(
        organization,
        "UPDATE auth_feature SET is_enabled = false WHERE code = :code",
        code=_feature_of(SALES_AGENT_LEADS),
    )
    snapshot = await _snapshot(organization, person)
    assert set(snapshot) <= FUNCTIONALITIES
    assert snapshot  # the member's other grants remain
    async with organization.session(TENANT) as session:
        for code in sorted(FUNCTIONALITIES):
            expected = snapshot.get(code, Level.DENY)
            assert await granted_level(session, person, code) is expected, code
            assert (await granted_levels(session, [person], code))[person] is expected, code
        assert await granted_codes(session, person, Level.READ) == frozenset(snapshot)
        assert await granted_codes(session, person, Level.WRITE) == frozenset(
            code for code, level in snapshot.items() if level is Level.WRITE
        )


def _rows(dbs: TenantDatabases, query: str) -> list[Any]:
    engine = create_engine(dbs.url(TENANT, admin=True), poolclass=pool.NullPool)
    try:
        with engine.connect() as connection:
            return list(connection.execute(text(query)).all())
    finally:
        engine.dispose()


def test_the_synced_catalog_carries_display_metadata(organization: TenantDatabases) -> None:
    """Criterion 6: after the fleet sync every `auth_functionality` row has the catalog's
    `kind` (1..5), `description` and a `sort_order`; every `auth_feature` row has a
    description, a sort order and `is_enabled` true."""
    functionalities = {
        row.code: row
        for row in _rows(
            organization,
            "SELECT code, kind, description, sort_order FROM auth_functionality",
        )
    }
    for feature in FEATURES:
        for item in feature.functionalities:
            row = functionalities[item.code]
            assert row.kind == item.kind, item.code  # type: ignore[attr-defined]
            assert row.description == item.description, item.code  # type: ignore[attr-defined]
            assert row.sort_order is not None, item.code
    features = _rows(
        organization, "SELECT code, description, sort_order, is_enabled FROM auth_feature"
    )
    assert {row.code for row in features} >= {f.code for f in FEATURES}
    for row in features:
        assert row.description is not None and row.sort_order is not None
        assert row.is_enabled is True, row.code


def test_kind_is_limited_to_one_through_five(organization: TenantDatabases) -> None:
    """Criterion 6: `auth_functionality.kind` has CHECK 1..5, so 0 and 6 are refused."""
    from sqlalchemy.exc import IntegrityError

    for bad in (0, 6):
        with pytest.raises(IntegrityError):
            _sql(
                organization,
                "UPDATE auth_functionality SET kind = :kind WHERE code = :code",
                kind=bad,
                code=ORGANIZATION_SETUP,
            )


def test_syncing_never_turns_a_disabled_feature_back_on(organization: TenantDatabases) -> None:
    """Criterion 6: once an organization sets `is_enabled` false, the next catalog sync keeps
    it false (the organization's choice, like its grants)."""
    feature = _feature_of(SALES_AGENT_LEADS)
    _sql(
        organization,
        "UPDATE auth_feature SET is_enabled = false WHERE code = :code",
        code=feature,
    )
    engine = create_engine(organization.url(TENANT, admin=True), poolclass=pool.NullPool)
    try:
        with engine.begin() as connection:
            sync_catalog(connection)
    finally:
        engine.dispose()
    rows = _rows(
        organization,
        f"SELECT is_enabled, is_active FROM auth_feature WHERE code = '{feature}'",
    )
    assert [(r.is_enabled, r.is_active) for r in rows] == [(False, True)]
