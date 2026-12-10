# pyright: reportPrivateUsage=false
"""The platform-owned job store on PostgreSQL (blueprint 02 §2.4): definitions and triggers
synced from code, due jobs fired once, the three misfire policies, unscheduling, and two
schedulers never firing the same slot twice."""

from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.ext.asyncio import AsyncEngine

from connect.platform.jobs import Job, JobScheduler, Misfire, TenantPass, each_tenant
from connect.platform.persistence.databases import shared_engine

pytestmark = [pytest.mark.integration]

START = datetime(2026, 11, 19, 12, 0, tzinfo=UTC)


class _Clock:
    def __init__(self) -> None:
        self.now = START

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def store(platform_engine: Engine, clean_database: None) -> Engine:
    """The platform database, synchronously, for the tests' own checks."""
    return platform_engine


def _async(engine: Engine) -> AsyncEngine:
    """The same database for the scheduler, through the async driver."""
    return shared_engine(engine.url.render_as_string(hide_password=False), null_pool=True)


def _recorder(calls: list[str], name: str):
    async def run() -> None:
        calls.append(name)

    return run


def _jobs(calls: list[str], misfire: Misfire = Misfire.SKIP) -> list[Job]:
    return [
        Job(
            code="outbox.purge",
            module="messaging",
            every=timedelta(minutes=5),
            run=_recorder(calls, "purge"),
            misfire=misfire,
        ),
    ]


def _fires(engine: Engine) -> list[str]:
    with engine.connect() as connection:
        return list(
            connection.execute(
                text("SELECT state FROM job_fire ORDER BY fired_at, state")
            ).scalars()
        )


async def test_sync_creates_one_definition_and_one_trigger_and_is_repeatable(store: Engine) -> None:
    clock = _Clock()
    scheduler = JobScheduler(_async(store), _jobs([]), clock=clock)
    await scheduler.sync()
    await scheduler.sync()
    with store.connect() as connection:
        definitions = (connection.execute(text("SELECT count(*) FROM job_definition"))).scalar()
        triggers = (connection.execute(text("SELECT count(*) FROM job_trigger"))).scalar()
    assert (definitions, triggers) == (1, 1)


async def test_a_due_job_runs_once_and_its_cursor_moves_on(store: Engine) -> None:
    calls: list[str] = []
    clock = _Clock()
    scheduler = JobScheduler(_async(store), _jobs(calls), clock=clock)
    await scheduler.sync()
    assert await scheduler.run_due() == 1
    assert await scheduler.run_due() == 0
    clock.now += timedelta(minutes=5)
    assert await scheduler.run_due() == 1
    assert calls == ["purge", "purge"] and _fires(store) == ["succeeded", "succeeded"]


async def test_a_failing_job_is_recorded_without_its_message(store: Engine) -> None:
    async def boom() -> None:
        raise RuntimeError("secret detail")

    scheduler = JobScheduler(
        _async(store),
        [Job(code="x", module="m", every=timedelta(minutes=1), run=boom)],
        clock=_Clock(),
    )
    await scheduler.sync()
    await scheduler.run_due()
    with store.connect() as connection:
        row = (connection.execute(text("SELECT state, error FROM job_fire"))).one()
    assert (row.state, row.error) == ("failed", "RuntimeError")


@pytest.mark.parametrize(
    ("failing", "state", "error"),
    [
        (set[int](), "succeeded", None),
        ({1}, "partial", "LookupError"),
        ({0, 1}, "failed", "KeyError, LookupError"),
    ],
)
async def test_a_pass_over_organizations_is_recorded_with_its_counts(
    store: Engine, failing: set[int], state: str, error: str | None
) -> None:
    tenants = [UUID(int=1), UUID(int=2)]
    errors = [KeyError("patient detail"), LookupError("patient detail")]

    async def run() -> TenantPass:
        async def one(tenant_id: UUID) -> int:
            index = tenants.index(tenant_id)
            if index in failing:
                raise errors[index]
            return 1

        return await each_tenant(tenants, one, event="test.pass_failed")

    scheduler = JobScheduler(
        _async(store),
        [Job(code="x", module="m", every=timedelta(minutes=1), run=run)],
        clock=_Clock(),
    )
    await scheduler.sync()
    await scheduler.run_due()
    with store.connect() as connection:
        row = connection.execute(
            text(
                "SELECT state, error, organizations_tried, organizations_done,"
                " organizations_failed, failed_organizations FROM job_fire"
            )
        ).one()
    assert (row.state, row.error) == (state, error)
    assert (row.organizations_tried, row.organizations_done, row.organizations_failed) == (
        2,
        2 - len(failing),
        len(failing),
    )
    assert row.failed_organizations == [
        {"tenant_id": str(tenants[index]), "error_type": type(errors[index]).__name__}
        for index in sorted(failing)
    ]
    assert "patient" not in repr(tuple(row))


async def test_a_job_that_is_not_per_organization_keeps_no_counts(store: Engine) -> None:
    scheduler = JobScheduler(_async(store), _jobs([]), clock=_Clock())
    await scheduler.sync()
    await scheduler.run_due()
    with store.connect() as connection:
        row = connection.execute(
            text("SELECT state, organizations_tried, failed_organizations FROM job_fire")
        ).one()
    assert tuple(row) == ("succeeded", None, None)


@pytest.mark.parametrize(
    ("policy", "runs", "states"),
    [
        (Misfire.SKIP, 0, ["misfired"]),
        (Misfire.FIRE_NOW, 1, ["succeeded"]),
        (Misfire.FIRE_ALL, 4, ["succeeded"] * 4),
    ],
)
async def test_the_misfire_policy_decides_what_a_late_scheduler_does(
    store: Engine, policy: Misfire, runs: int, states: list[str]
) -> None:
    calls: list[str] = []
    clock = _Clock()
    scheduler = JobScheduler(_async(store), _jobs(calls, misfire=policy), clock=clock)
    await scheduler.sync()
    # The scheduler was down for 16 minutes: slots at 0, 5, 10 and 15 minutes were missed.
    clock.now += timedelta(minutes=16)
    assert await scheduler.run_due() == runs
    assert len(calls) == runs and _fires(store) == states
    # Either way the cursor is now in the future.
    assert await scheduler.run_due() == 0


async def test_two_schedulers_never_fire_the_same_slot(store: Engine) -> None:
    calls: list[str] = []
    clock = _Clock()
    first = JobScheduler(_async(store), _jobs(calls), clock=clock)
    second = JobScheduler(_async(store), _jobs(calls), clock=clock)
    await first.sync()
    async with _async(store).connect() as connection:
        due = await first._due(connection)
    assert await first._fire(due[0]) == 1
    assert await second._fire(due[0]) == 0
    assert calls == ["purge"]


async def test_unscheduling_and_removing_from_code_keep_the_rows(store: Engine) -> None:
    calls: list[str] = []
    scheduler = JobScheduler(_async(store), _jobs(calls), clock=_Clock())
    await scheduler.sync()
    await scheduler.unschedule("outbox.purge")
    assert await scheduler.run_due() == 0
    await JobScheduler(_async(store), [], clock=_Clock()).sync()
    with store.connect() as connection:
        active = (connection.execute(text("SELECT is_active FROM job_definition"))).scalar()
        state = (connection.execute(text("SELECT state FROM job_trigger"))).scalar()
    assert (active, state) == (False, "unscheduled") and calls == []
