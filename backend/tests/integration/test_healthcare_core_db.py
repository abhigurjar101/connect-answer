# pyright: reportPrivateUsage=false
"""Healthcare Core readiness against PostgreSQL (master prompt 3, 3A and 14B): t_0091's
parent link on a branch with its dates and the database refusing a branch as its own
parent, the branch tree reporting reads on a day, a person's branch access for roll-up
reports, exclusion screening results kept per doctor with the day checked, and the setup
counts read through each module for an organization with nothing set up. All names and
numbers are invented."""

from dataclasses import replace
from datetime import UTC, date, datetime
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from test_outreach_send_db import OTHER, TENANT, _tenants

from connect.composition.directory.wiring import directory_service
from connect.composition.reporting.wiring import ContactsBranchAccess, TenantBranchTree
from connect.composition.tenants.healthcare_setup import ModuleSetupCounts
from connect.modules.contacts.infrastructure.record_repository import SqlRecordStore
from connect.modules.directory.domain.entries import Person
from connect.modules.directory.domain.exclusions import ExclusionCheck, ListedEntry
from connect.modules.directory.infrastructure.exclusions_repository import SqlExclusionStore
from connect.modules.tenants.domain.branch_tree import BranchLink, tree
from connect.modules.tenants.domain.onboarding import SetupCounts
from connect.modules.tenants.domain.organization import Address, Branch
from connect.modules.tenants.infrastructure.setup_repository import SqlBranchStore
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration, pytest.mark.isolation]

NOW = datetime(2026, 12, 6, 15, 0, tzinfo=UTC)
USER = UUID("33333333-3333-4333-8333-333333333333")
REGION = UUID("a0000000-0000-4000-8000-000000000001")
EAST = UUID("a0000000-0000-4000-8000-000000000002")
WEST = UUID("a0000000-0000-4000-8000-000000000003")


def _branch(branch_id: UUID, name: str) -> Branch:
    return Branch(
        id=branch_id,
        tenant_id=TENANT,
        name=name,
        address=Address(),
        phone="",
        npi="",
        created_at=NOW,
        updated_at=NOW,
    )


async def test_a_branch_parent_link_is_kept_with_its_dates(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    async with tenant_dbs.session(TENANT) as session:
        store = SqlBranchStore(session)
        for branch_id, name in ((REGION, "North Region"), (EAST, "East"), (WEST, "West")):
            await store.add(_branch(branch_id, name))
        assert await store.set_link(TENANT, BranchLink(EAST, REGION, None, None), now=NOW)
        assert await store.set_link(
            TENANT, BranchLink(WEST, REGION, date(2027, 1, 1), None), now=NOW
        )
        await session.commit()
    async with tenant_dbs.session(TENANT) as session:
        store = SqlBranchStore(session)
        links = {link.branch_id: link for link in await store.links(TENANT)}
        assert links[EAST].parent_id == REGION and links[REGION].parent_id is None
        assert links[WEST].starts_on == date(2027, 1, 1)
        east = await store.get(TENANT, EAST)
        assert east is not None and east.parent_branch_id == REGION
        # Saving the branch's other values leaves its parent alone.
        await store.update(replace(east, name="East Office", parent_branch_id=None))
        await session.commit()
        assert (await store.get(TENANT, EAST)).parent_branch_id == REGION  # pyright: ignore[reportOptionalMemberAccess]
        branches = [(b.id, b.name, b.active) for b in await store.list(TENANT)]
        # Before the west link starts, the west office stands on its own.
        nodes = {n.id: n for n in tree(branches, await store.links(TENANT), date(2026, 12, 6))}
        assert (nodes[EAST].depth, nodes[WEST].depth) == (1, 0)
        later = await TenantBranchTree(session).nodes(TENANT, date(2027, 2, 1))
        assert {n.id: n.parent_id for n in later}[WEST] == REGION
        # The database itself refuses a branch as its own parent and reversed dates.
        with pytest.raises(IntegrityError):
            await session.execute(
                text("UPDATE tenant_branches SET parent_branch_id = id WHERE id = :id"),
                {"id": EAST},
            )
        await session.rollback()
        with pytest.raises(IntegrityError):
            await session.execute(
                text(
                    "UPDATE tenant_branches SET parent_from = '2027-02-01',"
                    " parent_until = '2027-01-01' WHERE id = :id"
                ),
                {"id": WEST},
            )
        await session.rollback()
    async with tenant_dbs.session(TENANT) as session:
        # Removing the parent branch leaves its children on their own.
        await session.execute(text("DELETE FROM tenant_branches WHERE id = :id"), {"id": REGION})
        await session.commit()
        links = {link.branch_id: link for link in await SqlBranchStore(session).links(TENANT)}
        assert links[EAST].parent_id is None
    async with tenant_dbs.session(OTHER) as session:
        assert await SqlBranchStore(session).links(OTHER) == []


async def test_a_persons_branch_access_limits_roll_up_reports(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    async with tenant_dbs.session(TENANT) as session:
        store = SqlBranchStore(session)
        for branch_id, name in ((REGION, "North Region"), (EAST, "East")):
            await store.add(_branch(branch_id, name))
        access = ContactsBranchAccess(session)
        # No branches set: not limited.
        assert await access.allowed(TENANT, USER) is None
        await SqlRecordStore(session).set_branch_access(TENANT, USER, frozenset({EAST}), USER, NOW)
        await session.commit()
        assert await access.allowed(TENANT, USER) == frozenset({EAST})


async def test_exclusion_results_are_kept_per_doctor_with_the_day_checked(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    async with tenant_dbs.session(TENANT) as session:
        riley = await directory_service(session).add_person(
            TENANT,
            USER,
            Person(UUID(int=0), TENANT, "Riley", "Fixture", NOW, NOW, npi="1999999984"),
        )
        store = SqlExclusionStore(session)
        first = ExclusionCheck(
            uuid4(),
            TENANT,
            riley.id,
            "oig_leie",
            "possible_match",
            NOW,
            reason="Same NPI on the list.",
            matches=(ListedEntry(last_name="Fixture", npi="1999999984", matched_by="npi"),),
            list_date="2026-12-01",
            review_item_id=uuid4(),
        )
        await store.add_check(first)
        cleared = ExclusionCheck(
            uuid4(),
            TENANT,
            riley.id,
            "oig_leie",
            "cleared",
            NOW.replace(hour=16),
            reason="Different state.",
            checked_by=USER,
            reviews_check_id=first.id,
        )
        await store.add_check(cleared)
        await session.commit()
    async with tenant_dbs.session(TENANT) as session:
        store = SqlExclusionStore(session)
        history = await store.checks(TENANT, riley.id)
        assert [c.outcome for c in history] == ["cleared", "possible_match"]
        assert history[1] == first
        assert (await store.latest(TENANT, [riley.id]))[riley.id].id == cleared.id
        assert await store.get_check(TENANT, first.id) == first
        with pytest.raises(IntegrityError):
            await session.execute(
                text("UPDATE directory_exclusion_checks SET outcome = 'excluded'")
            )
        await session.rollback()
    async with tenant_dbs.session(OTHER) as session:
        assert await SqlExclusionStore(session).checks(OTHER, riley.id) == []


async def test_setup_counts_for_an_organization_with_nothing_set_up(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    async with tenant_dbs.session(TENANT) as session:
        await directory_service(session).add_person(
            TENANT,
            USER,
            Person(UUID(int=0), TENANT, "Riley", "Fixture", NOW, NOW, npi="1999999984"),
        )
        await directory_service(session).add_person(
            TENANT, USER, Person(UUID(int=0), TENANT, "Pat", "Exampleson", NOW, NOW)
        )
        await session.commit()
        counts = await ModuleSetupCounts(session).counts(TENANT)
        # Only the doctor with an NPI counts; nothing else is set up.
        assert counts.doctors == 1
        assert replace(counts, doctors=0, order_types_listed=0) == replace(
            SetupCounts(), order_types_listed=0
        )
