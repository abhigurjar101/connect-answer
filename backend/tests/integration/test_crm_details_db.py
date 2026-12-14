# pyright: reportPrivateUsage=false
"""An opportunity's and a CRM task's stored details against PostgreSQL (t_0086). All names
are invented."""

from datetime import UTC, date, datetime
from uuid import uuid4

import pytest
from sqlalchemy.engine import Engine
from test_crm_db import OWNER, _member
from test_outreach_send_db import TENANT, _tenants

from connect.composition.crm.wiring import crm_details, crm_opportunities, crm_with
from connect.composition.directory.wiring import directory_service
from connect.modules.crm.application.opportunities import OpportunityInput
from connect.modules.crm.domain.details import OpportunityDetails, TaskDetails
from connect.modules.directory.domain.entries import Place
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration]

NOW = datetime(2026, 12, 5, 15, 0, tzinfo=UTC)


@pytest.mark.isolation
async def test_opportunity_and_task_details_are_kept(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    await _member(tenant_dbs, OWNER)
    async with tenant_dbs.session(TENANT) as session:
        clinic = await directory_service(session).add_place(
            TENANT, OWNER, Place(uuid4(), TENANT, "Fixture Clinic", NOW, NOW, city="Faketown")
        )
        crm = crm_with(session)
        account = await crm.add_account(
            TENANT, OWNER, directory_kind="place", directory_id=clinic.id, owner_user_id=OWNER
        )
        deals = crm_opportunities(None)(session, crm)
        details = crm_details(session, crm, deals)
        found = await deals.add(TENANT, OWNER, account.account.id, OpportunityInput(name="Refit"))
        await details.save_opportunity_details(
            TENANT,
            found.id,
            OpportunityDetails(facility_type="Sleep lab", monthly_goal=12, locations="North"),
        )
        task_id = await crm.add_task(TENANT, OWNER, account.account.id, title="Drop off")
        await details.save_task_details(
            TENANT,
            OWNER,
            TaskDetails(
                task_id=task_id,
                tenant_id=TENANT,
                account_id=account.account.id,
                opportunity_id=found.id,
                start_on=date(2026, 12, 8),
                description="Brochures",
            ),
        )
        await session.commit()
    async with tenant_dbs.session(TENANT) as session:
        crm = crm_with(session)
        deals = crm_opportunities(None)(session, crm)
        details = crm_details(session, crm, deals)
        kept = await details.opportunity_details(TENANT, found.id)
        assert (kept.facility_type, kept.monthly_goal, kept.locations) == ("Sleep lab", 12, "North")
        task = await details.task_details(TENANT, OWNER, account.account.id, task_id)
        assert (task.opportunity_id, task.start_on, task.description) == (
            found.id,
            date(2026, 12, 8),
            "Brochures",
        )
        assert await details.opportunity_tasks(TENANT, found.id) == [task_id]
        await details.save_task_details(
            TENANT,
            OWNER,
            TaskDetails(task_id=task_id, tenant_id=TENANT, account_id=account.account.id),
        )
        assert await details.opportunity_tasks(TENANT, found.id) == []
