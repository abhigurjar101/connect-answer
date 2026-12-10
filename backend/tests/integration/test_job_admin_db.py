"""Staff work with the job store on PostgreSQL: the jobs with their last run, a run now
asked for with a reason (for one organization or every one) that the scheduler runs once,
and a job switched off for one organization that its passes then skip."""

from datetime import timedelta
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from connect.platform.common.errors import ConflictError, ValidationError
from connect.platform.common.time import utcnow
from connect.platform.jobs import Job, JobScheduler, TenantPass, each_tenant
from connect.platform.jobs.admin import JobAdmin
from connect.platform.persistence.databases import shared_engine

pytestmark = [pytest.mark.integration]

FIRST = UUID("5c4ed000-0000-4000-8000-0000000000a1")
SECOND = UUID("5c4ed000-0000-4000-8000-0000000000a2")


def _async(engine: Engine) -> AsyncEngine:
    return shared_engine(engine.url.render_as_string(hide_password=False), null_pool=True)


class _Rig:
    def __init__(self, engine: Engine) -> None:
        self.engine = _async(engine)
        self.worked: list[UUID] = []

        async def per_org() -> TenantPass:
            async def one(tenant_id: UUID) -> int:
                self.worked.append(tenant_id)
                return 1

            return await each_tenant([FIRST, SECOND], one, event="test.failed")

        async def whole() -> None:
            return None

        self.scheduler = JobScheduler(
            self.engine,
            [
                Job(code="per-org", module="m", every=timedelta(hours=1), run=per_org),
                Job(code="whole", module="m", every=timedelta(hours=1), run=whole),
            ],
            clock=lambda: utcnow() + timedelta(seconds=5),
        )

    async def admin(self) -> tuple[JobAdmin, AsyncSession]:
        session = AsyncSession(self.engine, expire_on_commit=False)
        return JobAdmin(session), session


async def test_staff_see_jobs_run_one_now_and_switch_one_off_for_an_organization(
    platform_engine: Engine, clean_database: None
) -> None:
    rig = _Rig(platform_engine)
    await rig.scheduler.sync()
    assert await rig.scheduler.run_due() == 2
    assert sorted(rig.worked) == sorted([FIRST, SECOND])

    admin, session = await rig.admin()
    jobs = {job.code: job for job in await admin.jobs()}
    assert jobs["per-org"].per_organization and not jobs["whole"].per_organization
    assert jobs["per-org"].last_run is not None
    assert jobs["per-org"].last_run.state == "succeeded"
    assert jobs["per-org"].last_run.organizations_done == 2

    # A per-organization switch is refused for a job that does not work that way.
    with pytest.raises(ValidationError):
        await admin.switch("whole", FIRST, enabled=False, reason="Not needed")
    assert await admin.switch("per-org", FIRST, enabled=False, reason="Asked by the client")
    pending = await admin.run_now("per-org", tenant_id=None, reason="Catch up after fix", by="s@x")
    with pytest.raises(ConflictError):
        await admin.run_now("per-org", tenant_id=None, reason="Again", by="s@x")
    await session.commit()
    await session.close()

    rig.worked.clear()
    assert await rig.scheduler.run_due() == 1
    assert rig.worked == [SECOND]  # switched off for the first
    assert await rig.scheduler.run_due() == 0  # used up: never twice

    admin, session = await rig.admin()
    await admin.run_now("per-org", tenant_id=FIRST, reason="Run just this one", by="s@x")
    await session.commit()
    await session.close()
    rig.worked.clear()
    assert await rig.scheduler.run_due() == 1
    assert rig.worked == [FIRST]  # asked for by name, even though switched off

    admin, session = await rig.admin()
    detail = await admin.job("per-org")
    await session.close()
    assert detail.switched_off == [FIRST]
    assert detail.pending == []
    by_person = [run for run in detail.runs if run.by_person]
    assert [(run.reason, run.tenant_id) for run in by_person] == [
        ("Run just this one", FIRST),
        ("Catch up after fix", None),
    ]
    assert pending.reason == "Catch up after fix"
    with platform_engine.connect() as connection:
        states = connection.execute(text("SELECT state FROM job_trigger WHERE kind = 1")).scalars()
        assert set(states) == {"unscheduled"}
    await rig.engine.dispose()
