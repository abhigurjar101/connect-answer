# pyright: reportPrivateUsage=false
"""A branch's billing identity against PostgreSQL: t_0019 gives existing branches empty
values, the tax id is stored only sealed and opens again, the database refuses a second
default branch for billing, and choosing a new default clears the old one. Intake reads
the default branch through the host's adapter. All values are invented."""

from datetime import UTC, datetime
from uuid import UUID

import pytest
from sqlalchemy import create_engine, pool, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from test_outreach_send_db import OTHER, TENANT, _tenants

from connect.composition.tenants.branches import DefaultBillingBranch
from connect.modules.intake.domain.billing import BillingOffice
from connect.modules.tenants.domain.organization import Address, Branch
from connect.modules.tenants.infrastructure.models import BranchRow
from connect.modules.tenants.infrastructure.setup_repository import SqlBranchStore
from connect.platform.persistence import migrations
from testsupport import (
    DatabaseUrls,
    TenantDatabases,
    drop_database,
    recreate_database,
    with_database,
)

NOW = datetime(2026, 11, 26, tzinfo=UTC)
FIRST = UUID("55555555-5555-4555-8555-555555555551")
SECOND = UUID("55555555-5555-4555-8555-555555555552")


def _branch(branch_id: UUID, name: str, **values: object) -> Branch:
    return Branch(
        id=branch_id,
        tenant_id=TENANT,
        name=name,
        address=Address(),
        phone="",
        npi="1234567893",
        created_at=NOW,
        updated_at=NOW,
        **values,  # pyright: ignore[reportArgumentType]
    )


@pytest.mark.integration
@pytest.mark.migration
def test_t_0019_gives_existing_branches_empty_billing_values(database_urls: DatabaseUrls) -> None:
    name = f"{database_urls.prefix}_br_t0019"
    recreate_database(database_urls.server, name)
    url = with_database(database_urls.server, name)
    try:
        migrations.upgrade("tenant", url, "t_0018")
        engine = create_engine(url, poolclass=pool.NullPool)
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO tenant_branches (id, tenant_id, name, created_at, updated_at)"
                    " VALUES (:id, :tenant, 'Main Office', now(), now())"
                ),
                {"id": FIRST, "tenant": TENANT},
            )
        migrations.upgrade("tenant", url, "t_0019")
        with engine.connect() as connection:
            row = connection.execute(
                text(
                    "SELECT tax_id_sealed, ptan, taxonomy_code, time_zone, default_billing,"
                    " active, legacy_id, source FROM tenant_branches"
                )
            ).one()
            assert tuple(row) == (None, "", "", "", False, True, None, None)
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO tenant_branches (id, tenant_id, name, created_at, updated_at,"
                    " default_billing) VALUES (:id, :tenant, 'Annex', now(), now(), true)"
                ),
                {"id": SECOND, "tenant": TENANT},
            )
        with pytest.raises(IntegrityError), engine.begin() as connection:
            connection.execute(
                text("UPDATE tenant_branches SET default_billing = true WHERE id = :id"),
                {"id": FIRST},
            )
        with pytest.raises(IntegrityError), engine.begin() as connection:
            connection.execute(
                text("UPDATE tenant_branches SET taxonomy_code = 'nope' WHERE id = :id"),
                {"id": FIRST},
            )
        engine.dispose()
    finally:
        drop_database(database_urls.server, name)


@pytest.mark.integration
@pytest.mark.isolation
async def test_the_tax_id_is_sealed_and_one_branch_is_the_default(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    async with tenant_dbs.session(TENANT) as session:
        store = SqlBranchStore(session)
        await store.add(_branch(FIRST, "Main Office", tax_id="12-3456789", default_billing=True))
        await session.commit()
    async with tenant_dbs.session(TENANT) as session:
        sealed = (
            await session.execute(
                text("SELECT tax_id_sealed FROM tenant_branches WHERE id = :id"), {"id": FIRST}
            )
        ).scalar_one()
        assert isinstance(sealed, bytes) and b"3456789" not in sealed
        store = SqlBranchStore(session)
        found = await store.get(TENANT, FIRST)
        assert found is not None and found.tax_id == "12-3456789"
        assert found.tax_id_last4 == "6789"
        # The billing office carries the branch's address too, for prior authorization.
        assert await DefaultBillingBranch(session).default_billing(TENANT) == BillingOffice(
            "Main Office", "1234567893", "123456789"
        )
        # A new default: the service clears the old one first, as the store does here.
        await store.clear_default_billing(TENANT, keep=SECOND)
        await store.add(_branch(SECOND, "Annex", default_billing=True, time_zone="America/Denver"))
        await session.commit()
    async with tenant_dbs.session(TENANT) as session:
        store = SqlBranchStore(session)
        branches = {b.id: b for b in await store.list(TENANT)}
        assert (branches[FIRST].default_billing, branches[SECOND].default_billing) == (False, True)
        assert branches[SECOND].tax_id == "" and branches[SECOND].time_zone == "America/Denver"
        default = await store.default_billing(TENANT)
        assert default is not None and default.id == SECOND
        # An inactive branch is never the default Intake bills under.
        await store.update(_branch(SECOND, "Annex", default_billing=True, active=False))
        await session.commit()
        assert await store.default_billing(TENANT) is None
        assert len((await session.scalars(select(BranchRow.id))).all()) == 2
    async with tenant_dbs.session(OTHER) as session:
        assert await SqlBranchStore(session).list(OTHER) == []
