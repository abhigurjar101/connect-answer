# pyright: reportPrivateUsage=false
"""GF15 and GF11's payer gap against PostgreSQL. All data is invented.

- Where the AI stops is kept on real storage: the settings, the case's stop and the person's
  task (its role and due time), and an organization with nothing set reads as before.
- GF11's known gap: a patient Intake added from a fax has no policy on file, so the orders
  and rules services could not tell the payer, its class or contract. The Configured checks
  stage now hands the checks the payer Intake matched on the case, read only and only while
  the patient has no policy at all; nothing is written to coverage. A check scoped to that
  payer's class runs; with a policy on file the policy is read as before.
"""

import pytest
from sqlalchemy.engine import Engine
from sqlalchemy.ext.asyncio import AsyncSession
from test_intake_configured_checks_db import (
    CONCENTRATOR,
    OXYGEN_FAX,
    _check,
    _count,
    _on_file,
    _oxygen,
)
from test_intake_db import _fax, _hire
from test_outreach_send_db import TENANT, _tenants

from connect.composition.coverage.wiring import payer_service
from connect.composition.intake.configured_checks import IntakeConfiguredChecks
from connect.composition.intake.wiring import intake_store
from connect.modules.coverage.infrastructure.records import SqlPolicyStore
from connect.modules.intake.domain.workflow import Endpoint, EndpointTask, Settings
from connect.modules.intake.tests.fakes import USER, World
from connect.modules.intake.tests.test_configured_checks import QUIET
from connect.modules.intake.tests.test_endpoint import RMS_OFF
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration, pytest.mark.isolation]

SALES_ORDER = EndpointTask("Create the sales order", "intake", "From the filed documents.", 24)


async def _medicaid_check(session: AsyncSession) -> None:
    await payer_service(session).set_payer_class(TENANT, "SHP01", "medicaid", by=USER)
    await _check(
        session,
        "medicaid_one_unit",
        "One unit per code",
        {"payer_class": "medicaid"},
        _count([CONCENTRATOR], 0),
    )


async def test_the_endpoint_and_the_stop_are_kept_on_real_storage(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    world = World(level="automatic")
    world.set_settings(
        off=RMS_OFF, endpoint=Endpoint("review", "order", SALES_ORDER), endpoint_on=True
    )
    async with tenant_dbs.session(TENANT) as session:
        engine = await _hire(session, world, TENANT)
        await session.commit()
        store = intake_store(session)
        agent = await store.agent(TENANT)
        assert agent is not None
        assert agent.settings.endpoint == Endpoint("review", "order", SALES_ORDER)
        assert agent.settings.endpoint_on is True

        case = await _fax(engine, TENANT)
        await session.commit()
        assert (case.stage, case.state) == ("done", "done")
        kept = await store.get_case(TENANT, case.id)
        assert kept is not None and kept.endpoint == case.endpoint
        assert kept.endpoint is not None and kept.endpoint.stopped_at == "review"
        tasks = [
            i for i in await store.items(TENANT, case_id=case.id) if i.reason == "endpoint_task"
        ]
        assert len(tasks) == 1
        assert tasks[0].assigned_role == "intake" and tasks[0].due_at is not None


async def test_an_organization_with_nothing_set_reads_as_before(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    world = World(level="automatic")
    world.set_settings(off=RMS_OFF)
    async with tenant_dbs.session(TENANT) as session:
        engine = await _hire(session, world, TENANT)
        await session.commit()
        agent = await intake_store(session).agent(TENANT)
        assert agent is not None and agent.settings.endpoint is None
        assert agent.settings.endpoint_on is False and agent.settings.stop() is None
        case = await _fax(engine, TENANT)
        await session.commit()
        assert case.endpoint is None and case.stage == "done"
        assert Settings().endpoint is None


async def test_a_patient_without_a_policy_is_checked_with_the_cases_own_payer(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    world = World(level="suggest")
    world.set_settings(off=QUIET, configured_checks=True)
    _oxygen(world)
    async with tenant_dbs.session(TENANT) as session:
        engine = await _hire(session, world, TENANT)
        engine.configured_checks = IntakeConfiguredChecks(session)
        await _medicaid_check(session)
        await session.commit()

        case = await _fax(engine, TENANT, OXYGEN_FAX)
        await session.commit()
        run = case.configured_checks
        assert run is not None and run.payer_fallback == "SHP01"
        fired = {f.key: f for f in run.findings}
        assert fired["custom.medicaid_one_unit"].outcome == "fail"
        # Read only: Intake still writes no policy.
        assert case.patient_id is not None
        policies = await SqlPolicyStore(session).of_contact(TENANT, case.patient_id)
        assert policies == []


async def test_a_patient_with_a_policy_on_file_is_read_from_coverage_as_before(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    world = World(level="suggest")
    world.set_settings(off=QUIET, configured_checks=True)
    _oxygen(world)
    async with tenant_dbs.session(TENANT) as session:
        engine = await _hire(session, world, TENANT)
        engine.configured_checks = IntakeConfiguredChecks(session)
        await _medicaid_check(session)
        await _on_file(session)
        await session.commit()

        case = await _fax(engine, TENANT, OXYGEN_FAX)
        await session.commit()
        run = case.configured_checks
        assert run is not None and run.payer_fallback == ""
        fired = {f.key: f for f in run.findings}
        assert fired["custom.medicaid_one_unit"].outcome == "fail"
