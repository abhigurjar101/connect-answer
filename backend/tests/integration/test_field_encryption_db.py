"""Field encryption in an organization's own database (t_0005, D38): the tax id and a
person's phone are stored sealed, read back in plaintext, and older plaintext values are
sealed by `connect-migrate seal-fields`' steps."""

from datetime import UTC, datetime
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine

from connect.modules.identity.domain.user import User
from connect.modules.identity.infrastructure.repository import SqlUserRepository
from connect.modules.tenants.domain.organization import Address, TenantProfile
from connect.modules.tenants.infrastructure.models import ProfileRow
from connect.modules.tenants.infrastructure.setup_repository import SqlProfileStore
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration]

NOW = datetime(2026, 11, 21, tzinfo=UTC)
TENANT = UUID("11111111-1111-4111-8111-111111111111")
OTHER = UUID("22222222-2222-4222-8222-222222222222")
PERSON = UUID("33333333-3333-4333-8333-333333333333")


@pytest.fixture
def organizations(admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None) -> None:
    with admin_engine.begin() as connection:
        for tenant, slug in ((TENANT, "alpha"), (OTHER, "beta")):
            connection.execute(
                text(
                    "INSERT INTO tenants (id, name, slug, healthcare_enabled, created_at,"
                    " updated_at, organization_type, lifecycle_status)"
                    " VALUES (:id, :slug, :slug, true, :now, :now, 'clinic', 'active')"
                ),
                {"id": tenant, "slug": slug, "now": NOW},
            )
    tenant_dbs.provision_all()


def _profile(tenant: UUID, tax_id: str) -> TenantProfile:
    return TenantProfile(
        tenant_id=tenant,
        legal_name="Example Clinic LLC",
        tax_id=tax_id,
        npi="1234567893",
        address=Address(line1="1 Main St", city="Reston", state="VA", postal_code="20190"),
        go_live_date=None,
        updated_at=NOW,
    )


async def test_the_tax_id_is_stored_sealed(
    organizations: None, tenant_dbs: TenantDatabases
) -> None:
    async with tenant_dbs.session(TENANT) as session:
        await SqlProfileStore(session).save(
            _profile(TENANT, "12-3456789"), updated_by=PERSON, now=NOW
        )
        await session.commit()
    async with tenant_dbs.session(TENANT, admin=True) as session:
        row = (
            await session.execute(text("SELECT tax_id, tax_id_sealed FROM tenant_profiles"))
        ).one()
        keys = (await session.execute(text("SELECT count(*) FROM tenant_data_key"))).scalar()
    assert row.tax_id == ""
    assert row.tax_id_sealed is not None and b"3456789" not in bytes(row.tax_id_sealed)
    assert keys == 1
    async with tenant_dbs.session(TENANT) as session:
        found = await SqlProfileStore(session).get(TENANT)
    assert found is not None and found.tax_id == "12-3456789"


async def test_each_organization_has_its_own_key(
    organizations: None, tenant_dbs: TenantDatabases
) -> None:
    sealed = {}
    for tenant in (TENANT, OTHER):
        async with tenant_dbs.session(tenant) as session:
            await SqlProfileStore(session).save(
                _profile(tenant, "12-3456789"), updated_by=PERSON, now=NOW
            )
            await session.commit()
        async with tenant_dbs.session(tenant, admin=True) as session:
            sealed[tenant] = (
                await session.execute(text("SELECT id, wrapped_key FROM tenant_data_key"))
            ).one()
    assert sealed[TENANT].id != sealed[OTHER].id
    assert bytes(sealed[TENANT].wrapped_key) != bytes(sealed[OTHER].wrapped_key)


async def test_a_phone_is_stored_sealed(organizations: None, tenant_dbs: TenantDatabases) -> None:
    async with tenant_dbs.session(TENANT) as session:
        await SqlUserRepository(session).add(
            User(
                id=PERSON,
                email="pat@example.test",
                full_name="Pat Lee",
                phone="+17035550142",
                status="active",
                email_verified_at=NOW,
                created_at=NOW,
                updated_at=NOW,
                terms_version="2026-11",
                terms_accepted_at=NOW,
            )
        )
        await session.commit()
    async with tenant_dbs.session(TENANT, admin=True) as session:
        row = (await session.execute(text("SELECT phone, phone_sealed FROM app_user"))).one()
    assert row.phone == "" and b"5550142" not in bytes(row.phone_sealed)
    async with tenant_dbs.session(TENANT) as session:
        found = await SqlUserRepository(session).get_by_email("pat@example.test")
    assert found is not None and found.phone == "+17035550142"


async def test_older_plaintext_values_are_read_then_sealed(
    organizations: None, tenant_dbs: TenantDatabases
) -> None:
    """Rows saved before D38 still hold plaintext: they read as before, and the
    seal-fields steps seal them."""
    async with tenant_dbs.session(TENANT, admin=True) as session:
        await session.execute(
            text(
                "INSERT INTO tenant_profiles (tenant_id, legal_name, tax_id, updated_at)"
                " VALUES (:t, 'Old LLC', '98-7654321', :now)"
            ),
            {"t": TENANT, "now": NOW},
        )
        await session.execute(
            text(
                "INSERT INTO app_user (id, email, full_name, phone, created_at, updated_at)"
                " VALUES (:id, 'old@example.test', 'Old', '+12025550199', :now, :now)"
            ),
            {"id": PERSON, "now": NOW},
        )
        await session.commit()
    async with tenant_dbs.session(TENANT) as session:
        profiles, users = SqlProfileStore(session), SqlUserRepository(session)
        assert (await profiles.get(TENANT)).tax_id == "98-7654321"  # pyright: ignore[reportOptionalMemberAccess]
        assert (await users.get(PERSON)).phone == "+12025550199"  # pyright: ignore[reportOptionalMemberAccess]
        # What `connect-migrate seal-fields` does for each tenant.
        row = await session.get(ProfileRow, TENANT)
        assert row is not None
        await profiles.seal_tax_id(row, row.tax_id)
        assert await users.seal_phone(PERSON)
        assert not await users.seal_phone(PERSON)  # nothing left to seal
        await session.commit()
    async with tenant_dbs.session(TENANT, admin=True) as session:
        left = (
            await session.execute(
                text(
                    "SELECT (SELECT count(*) FROM tenant_profiles WHERE tax_id <> '')"
                    " + (SELECT count(*) FROM app_user WHERE phone <> '')"
                )
            )
        ).scalar()
    assert left == 0
    async with tenant_dbs.session(TENANT) as session:
        assert (await SqlProfileStore(session).get(TENANT)).tax_id == "98-7654321"  # pyright: ignore[reportOptionalMemberAccess]
        assert (await SqlUserRepository(session).get(PERSON)).phone == "+12025550199"  # pyright: ignore[reportOptionalMemberAccess]
