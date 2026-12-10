# pyright: reportPrivateUsage=false
"""The old tenant setup's new stores against PostgreSQL (t_0086): a person's work profile kept
by email and replaced on a second save, and holiday rules added, read back and removed (made
inactive, never deleted). All names are invented."""

from dataclasses import replace
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from sqlalchemy.engine import Engine
from test_outreach_send_db import TENANT, _tenants

from connect.modules.scheduling.domain.holidays import HolidayRule
from connect.modules.scheduling.infrastructure.holidays import SqlHolidayStore
from connect.modules.tenants.domain.staff_profile import StaffProfile
from connect.modules.tenants.infrastructure.staff_profile_repository import SqlStaffProfileStore
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration]

OWNER = UUID("33333333-3333-4333-8333-333333333333")
NOW = datetime(2026, 12, 6, 15, 0, tzinfo=UTC)


@pytest.mark.isolation
async def test_staff_profiles_and_holiday_rules_are_kept(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    branch = uuid4()
    floating = HolidayRule(
        id=uuid4(),
        tenant_id=TENANT,
        title="Fixture Day",
        kind="floating",
        month=11,
        weekday=3,
        occurrence=4,
        observed="nearest_weekday",
        created_at=NOW,
        created_by=OWNER,
    )
    async with tenant_dbs.session(TENANT) as session:
        profiles = SqlStaffProfileStore(session)
        await profiles.save(
            TENANT,
            "pat.fixture@example.test",
            StaffProfile(first_name="Pat", last_name="Fixture", branch_id=branch),
            by=OWNER,
            now=NOW,
        )
        await profiles.save(
            TENANT,
            "pat.fixture@example.test",
            StaffProfile(first_name="Pat", last_name="Fixture", phone="5550100"),
            by=OWNER,
            now=NOW,
        )
        holidays = SqlHolidayStore(session)
        await holidays.add(floating)
        await session.commit()
    async with tenant_dbs.session(TENANT) as session:
        kept = await SqlStaffProfileStore(session).get(TENANT, "pat.fixture@example.test")
        assert kept is not None
        assert (kept.first_name, kept.phone, kept.branch_id) == ("Pat", "5550100", None)
        assert await SqlStaffProfileStore(session).get(TENANT, "nobody@example.test") is None
        holidays = SqlHolidayStore(session)
        found = await holidays.get(TENANT, floating.id)
        assert found is not None
        assert found == floating
        await holidays.save(replace(found, active=False))
        await session.commit()
    async with tenant_dbs.session(TENANT) as session:
        rules = await SqlHolidayStore(session).list(TENANT)
        assert [(rule.id, rule.active) for rule in rules] == [(floating.id, False)]
