"""Every job the scheduler host registers runs once, through the host's own wiring.

The same `build_scheduler(settings)` the host runs: definitions synced into the platform
job store, every trigger due at once, each job fired and recorded. The jobs reach two
organizations' own databases at head. Most jobs catch one organization's failure and log
it so the rest go on; the test fails on any such logged error too, since a broken query
would otherwise pass as "succeeded". When one organization's database cannot be reached,
the runs that needed it are recorded as partly failed, with the counts, and the other
organization's work is still done."""

from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from structlog.testing import capture_logs
from structlog.typing import EventDict

from connect.hosts.scheduler.main import build_scheduler, scheduled_jobs
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import set_databases
from connect.platform.persistence.engine import dispose_engine
from connect.platform.security.secrets import generate_key
from testsupport import DatabaseUrls, TenantDatabases

pytestmark = [pytest.mark.integration]

NOW = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)
LONG_AGO = datetime(2020, 1, 1, tzinfo=UTC)
FIRST = UUID("5c4ed000-0000-4000-8000-000000000001")
SECOND = UUID("5c4ed000-0000-4000-8000-000000000002")


def _two_organizations(
    database_urls: DatabaseUrls, admin_engine: Engine, tenant_dbs: TenantDatabases
) -> Settings:
    with admin_engine.begin() as connection:
        for tenant_id, slug, healthcare in ((FIRST, "jobsone", True), (SECOND, "jobstwo", False)):
            connection.execute(
                text(
                    "INSERT INTO tenants (id, name, slug, healthcare_enabled, created_at,"
                    " updated_at, organization_type, lifecycle_status) VALUES (:id, :name,"
                    " :slug, :hc, :now, :now, 'business', 'onboarding')"
                ),
                {"id": tenant_id, "name": slug.title(), "slug": slug, "hc": healthcare, "now": NOW},
            )
    tenant_dbs.provision_all()
    return database_urls.settings(
        secret_key=generate_key(),
        api_public_url="https://api.example.test",
        web_base_url="https://app.example.test",
        cors_origins="https://app.example.test",
    )


async def _run_every_job(settings: Settings) -> tuple[int, list[EventDict]]:
    dispose_engine()
    await set_databases(None)
    scheduler = build_scheduler(settings)
    try:
        await scheduler.sync()
        with capture_logs() as logs:
            ran = await scheduler.run_due()
    finally:
        dispose_engine()
        await set_databases(None)
    return ran, logs


def _fires(platform_engine: Engine) -> list[Any]:
    with platform_engine.connect() as connection:
        return list(
            connection.execute(
                text(
                    "SELECT d.code, f.state, f.error, f.organizations_tried AS tried,"
                    " f.organizations_done AS done, f.organizations_failed AS failed,"
                    " f.failed_organizations AS failures FROM job_fire f"
                    " JOIN job_trigger t ON t.id = f.trigger_id"
                    " JOIN job_definition d ON d.id = t.job_definition_id"
                )
            ).all()
        )


async def test_every_registered_job_runs_once_against_real_tenant_databases(
    database_urls: DatabaseUrls,
    admin_engine: Engine,
    platform_engine: Engine,
    tenant_dbs: TenantDatabases,
    clean_database: None,
) -> None:
    settings = _two_organizations(database_urls, admin_engine, tenant_dbs)
    codes = {job.code for job in scheduled_jobs(settings)}
    ran, logs = await _run_every_job(settings)

    assert ran == len(codes)
    fires = _fires(platform_engine)
    assert {row.code for row in fires} == codes
    assert [(row.code, row.state, row.error) for row in fires if row.state != "succeeded"] == []
    # The jobs that work in each organization's database tried both and did both.
    by_code = {row.code: row for row in fires}
    assert (by_code["purge-sessions"].tried, by_code["purge-sessions"].done) == (2, 2)
    assert by_code["purge-sessions"].failures == []
    # The jobs' own log lines were captured, so an error among them would show.
    assert any(entry.get("event") == "sessions.purged" for entry in logs)
    errors = [entry for entry in logs if entry.get("log_level") in ("error", "critical")]
    assert errors == [], errors


async def test_an_unreachable_organization_makes_the_runs_partial_and_the_other_is_done(
    database_urls: DatabaseUrls,
    admin_engine: Engine,
    platform_engine: Engine,
    tenant_dbs: TenantDatabases,
    clean_database: None,
) -> None:
    settings = _two_organizations(database_urls, admin_engine, tenant_dbs)
    # An ended session in the first organization, for `purge-sessions` to remove.
    person = uuid4()
    tenant_dbs.set_role(FIRST, person, None)
    async with tenant_dbs.session(FIRST, admin=True) as session:
        await session.execute(
            text(
                "INSERT INTO user_session (id, user_id, token_hash, created_at, last_seen_at,"
                " expires_at, user_agent, client_hash) VALUES (:id, :user, :hash, :at, :at,"
                " :at, '', '')"
            ),
            {"id": uuid4(), "user": person, "hash": uuid4().hex, "at": LONG_AGO},
        )
        await session.commit()
    # The second organization's database cannot be reached.
    with admin_engine.begin() as connection:
        connection.execute(
            text("UPDATE tenants SET database_name = :db WHERE id = :id"),
            {"db": tenant_dbs.name("gone"), "id": SECOND},
        )

    ran, logs = await _run_every_job(settings)

    assert ran == len(scheduled_jobs(settings))
    fires = {row.code: row for row in _fires(platform_engine)}
    partial = {code for code, row in fires.items() if row.state == "partial"}
    # Every job that opens each organization's database tells the truth about it.
    assert {
        "purge-sessions",
        "send-due-messages",
        "watch-paperwork",
        "watch-stock",
        "run-timed-moves",
        "check-alerts",
    } <= partial
    for code in partial:
        row = fires[code]
        assert (row.tried, row.done, row.failed) == (2, 1, 1), code
        # A database that cannot be reached: the 503 from the driver's error, or at once
        # from the open breaker after a few tries. Type names only.
        [failure] = row.failures
        assert failure.pop("error_cause", "DBAPIError") in ("OperationalError", "DBAPIError")
        assert failure == {"tenant_id": str(SECOND), "error_type": "TenantStateError"}, code
        assert row.error == "TenantStateError"
    # Nothing failed as a whole, and every other run succeeded.
    assert {row.state for code, row in fires.items() if code not in partial} == {"succeeded"}
    # Jobs that are not per organization keep no counts.
    assert fires["purge-outbox"].tried is None

    # The first organization's work was done.
    async with tenant_dbs.session(FIRST, admin=True) as session:
        left = (await session.execute(text("SELECT count(*) FROM user_session"))).scalar()
    assert left == 0

    # Each logged error is about the second organization, and names no message.
    errors = [entry for entry in logs if entry.get("log_level") in ("error", "critical")]
    assert errors
    assert {entry.get("tenant_id") for entry in errors} == {str(SECOND)}
    warned = [entry for entry in logs if entry.get("event") == "job.organizations_failed"]
    assert {entry["job"] for entry in warned} == partial


async def test_jobs_that_cannot_do_their_work_are_recorded_failed_and_wait_for_their_slot(
    database_urls: DatabaseUrls,
    admin_engine: Engine,
    platform_engine: Engine,
    tenant_dbs: TenantDatabases,
    clean_database: None,
) -> None:
    """The control plane reached as a role that bypasses row-level security: every job
    that reads it as staff refuses, and the run is recorded as failed (never as succeeded
    with nothing done), with the error's type name only. The trigger has moved on to the
    job's next slot, so a failed run is not fired again at once."""
    settings = _two_organizations(database_urls, admin_engine, tenant_dbs).model_copy(
        update={
            "database_url": database_urls.admin,
            "control_plane_database_url": database_urls.admin,
        }
    )
    ran, logs = await _run_every_job(settings)

    assert ran == len(scheduled_jobs(settings))
    fires = {row.code: row for row in _fires(platform_engine)}
    failed = {code: row.error for code, row in fires.items() if row.state == "failed"}
    assert failed == dict.fromkeys(
        {
            "purge-outbox",
            "purge-unverified-signups",
            "send-outreach",
            "read-replies",
            "send-summaries",
            "run-crawls",
            "weekly-reports",
            "advance-intake",
            "run-eligibility-checks",
            "recheck-eligibility",
            "sample-intake-audits",
            "summarise-intake-quality",
        },
        "RowLevelSecurityBypassed",
    )
    for code in failed:
        assert fires[code].tried is None, code
    assert {row.state for code, row in fires.items() if code not in failed} == {"succeeded"}
    assert {entry["job"] for entry in logs if entry.get("event") == "job.failed"} == set(failed)

    # Nothing is due again until each job's next slot.
    dispose_engine()
    await set_databases(None)
    try:
        assert await build_scheduler(settings).run_due() == 0
    finally:
        dispose_engine()
        await set_databases(None)
