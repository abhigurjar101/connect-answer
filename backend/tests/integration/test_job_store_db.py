# pyright: reportPrivateUsage=false
"""The platform-owned job store on PostgreSQL (blueprint 02 §2.4): definitions and triggers
synced from code, due jobs fired once, the three misfire policies, unscheduling, and two
schedulers never firing the same slot twice."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine

from connect.platform.jobs import Job, JobScheduler, Misfire

pytestmark = [pytest.mark.integration]

START = datetime(2026, 11, 19, 12, 0, tzinfo=UTC)


class _Clock:
    def __init__(self) -> None:
        self.now = START

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def store(platform_engine: Engine, clean_database: None) -> Engine:
    return platform_engine


def _jobs(calls: list[str], misfire: Misfire = Misfire.SKIP) -> list[Job]:
    return [
        Job(
            code="outbox.purge",
            module="messaging",
            every=timedelta(minutes=5),
            run=lambda: calls.append("purge"),
            misfire=misfire,
        ),  # type: ignore[arg-type]
    ]


def _fires(engine: Engine) -> list[str]:
    with engine.connect() as connection:
        return list(
            connection.execute(
                text("SELECT state FROM job_fire ORDER BY fired_at, state")
            ).scalars()
        )


def test_sync_creates_one_definition_and_one_trigger_and_is_repeatable(store: Engine) -> None:
    clock = _Clock()
    scheduler = JobScheduler(store, _jobs([]), clock=clock)
    scheduler.sync()
    scheduler.sync()
    with store.connect() as connection:
        definitions = connection.execute(text("SELECT count(*) FROM job_definition")).scalar()
        triggers = connection.execute(text("SELECT count(*) FROM job_trigger")).scalar()
    assert (definitions, triggers) == (1, 1)


def test_a_due_job_runs_once_and_its_cursor_moves_on(store: Engine) -> None:
    calls: list[str] = []
    clock = _Clock()
    scheduler = JobScheduler(store, _jobs(calls), clock=clock)
    scheduler.sync()
    assert scheduler.run_due() == 1
    assert scheduler.run_due() == 0
    clock.now += timedelta(minutes=5)
    assert scheduler.run_due() == 1
    assert calls == ["purge", "purge"] and _fires(store) == ["succeeded", "succeeded"]


def test_a_failing_job_is_recorded_without_its_message(store: Engine) -> None:
    def boom() -> None:
        raise RuntimeError("secret detail")

    scheduler = JobScheduler(
        store, [Job(code="x", module="m", every=timedelta(minutes=1), run=boom)], clock=_Clock()
    )
    scheduler.sync()
    scheduler.run_due()
    with store.connect() as connection:
        row = connection.execute(text("SELECT state, error FROM job_fire")).one()
    assert (row.state, row.error) == ("failed", "RuntimeError")


@pytest.mark.parametrize(
    ("policy", "runs", "states"),
    [
        (Misfire.SKIP, 0, ["misfired"]),
        (Misfire.FIRE_NOW, 1, ["succeeded"]),
        (Misfire.FIRE_ALL, 4, ["succeeded"] * 4),
    ],
)
def test_the_misfire_policy_decides_what_a_late_scheduler_does(
    store: Engine, policy: Misfire, runs: int, states: list[str]
) -> None:
    calls: list[str] = []
    clock = _Clock()
    scheduler = JobScheduler(store, _jobs(calls, misfire=policy), clock=clock)
    scheduler.sync()
    # The scheduler was down for 16 minutes: slots at 0, 5, 10 and 15 minutes were missed.
    clock.now += timedelta(minutes=16)
    assert scheduler.run_due() == runs
    assert len(calls) == runs and _fires(store) == states
    # Either way the cursor is now in the future.
    assert scheduler.run_due() == 0


def test_two_schedulers_never_fire_the_same_slot(store: Engine) -> None:
    calls: list[str] = []
    clock = _Clock()
    first = JobScheduler(store, _jobs(calls), clock=clock)
    second = JobScheduler(store, _jobs(calls), clock=clock)
    first.sync()
    with store.connect() as connection:
        due = first._due(connection)
    assert first._fire(due[0]) == 1
    assert second._fire(due[0]) == 0
    assert calls == ["purge"]


def test_unscheduling_and_removing_from_code_keep_the_rows(store: Engine) -> None:
    calls: list[str] = []
    scheduler = JobScheduler(store, _jobs(calls), clock=_Clock())
    scheduler.sync()
    scheduler.unschedule("outbox.purge")
    assert scheduler.run_due() == 0
    JobScheduler(store, [], clock=_Clock()).sync()
    with store.connect() as connection:
        active = connection.execute(text("SELECT is_active FROM job_definition")).scalar()
        state = connection.execute(text("SELECT state FROM job_trigger")).scalar()
    assert (active, state) == (False, "unscheduled") and calls == []
