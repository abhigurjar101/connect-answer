"""Exercise the worker handlers against the actual outbox and business-lead tables."""

import asyncio
from collections.abc import Awaitable, Callable
from typing import NamedTuple
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.orm.exc import StaleDataError

from connect.composition.importing import wiring
from connect.modules.importing.api.dependencies import ImportingRuntime, coordinator_on
from connect.modules.importing.domain.models import ImportJob
from connect.modules.importing.infrastructure.parsers.router import CompositeFileParser
from connect.modules.importing.infrastructure.repository import SqlImportRepository
from connect.modules.importing.infrastructure.work_dispatch import (
    IMPORT_ANALYZE_REQUESTED,
    IMPORT_COMMIT_REQUESTED,
)
from connect.modules.importing.tests.fakes import FakeScanner, MemoryObjectStore
from connect.modules.outreach.domain.agent import Settings as OutreachSettings
from connect.modules.outreach.domain.template import clean_template, render
from connect.modules.outreach.infrastructure.repository import SqlLeadStore
from connect.platform.common.errors import ConflictError
from connect.platform.common.time import utcnow
from connect.platform.config.settings import Settings
from connect.platform.messaging.relay import OutboxMessage, relay_once
from testsupport import TenantDatabases

pytestmark = pytest.mark.integration


class RelayCase(NamedTuple):
    tenant: UUID
    actor: UUID
    runtime: ImportingRuntime
    relay: Callable[[list[str]], Awaitable[None]]


@pytest.fixture
def relay_case(
    admin_engine: Engine,
    tenant_dbs: TenantDatabases,
    clean_database: None,
    monkeypatch: pytest.MonkeyPatch,
) -> RelayCase:
    tenant, actor = uuid4(), uuid4()
    with admin_engine.begin() as db:
        db.execute(
            text(
                "INSERT INTO tenants (id, name, slug, healthcare_enabled, created_at,"
                " updated_at, organization_type, lifecycle_status)"
                " VALUES (:id, 'Synthetic Relay', 'relay-demo', false, :now, :now,"
                " 'business', 'onboarding')"
            ),
            {"id": tenant, "now": utcnow()},
        )
    tenant_dbs.provision_all()
    runtime = ImportingRuntime(
        store=MemoryObjectStore(),
        scanner=FakeScanner(),
        parsers=CompositeFileParser(),
        targets_factory=wiring.targets_factory,
    )
    monkeypatch.setattr(wiring, "build_importing_runtime", lambda _: runtime)
    handlers = wiring.importing_event_handlers(Settings(env="local"))

    async def relay(expected: list[str]) -> None:
        async with tenant_dbs.session(tenant) as session:
            delivered = await relay_once(session, now=utcnow(), handlers=handlers)
            assert [item["event_type"] for item in delivered] == expected
            await session.commit()

    return RelayCase(tenant, actor, runtime, relay)


async def test_real_relay_imports_once_without_outbound_work(
    tenant_dbs: TenantDatabases, relay_case: RelayCase
) -> None:
    tenant, actor, runtime, relay = relay_case
    async with tenant_dbs.session(tenant) as session:
        coord, _ = coordinator_on(session, runtime)
        job = await coord.create_job(tenant_id=tenant, actor_id=actor, entity_type="outreach.lead")
        csv = b"Email,Company,First Name,EHR System\nteam@alpine.example,Alpine,Demo,SampleEHR\n"
        await coord.attach_file(
            tenant_id=tenant,
            job_id=job.id,
            actor_id=actor,
            filename="demo.csv",
            data=csv,
        )
        await coord.analyze(tenant_id=tenant, job_id=job.id)
        await session.commit()
    await relay([IMPORT_ANALYZE_REQUESTED])

    async with tenant_dbs.session(tenant) as session:
        coord, _ = coordinator_on(session, runtime)
        ready = await coord.get_job(tenant, job.id)
        assert ready.status == "ready_for_review"
        assert await session.scalar(text("SELECT count(*) FROM sales_leads")) == 0

    start = asyncio.Barrier(2)

    async def confirm(*, concurrent: bool) -> str:
        async with tenant_dbs.session(tenant) as session:
            coord, _ = coordinator_on(session, runtime)
            if concurrent:
                await start.wait()
            try:
                response = await coord.confirm(
                    tenant_id=tenant,
                    job_id=job.id,
                    actor_id=actor,
                    idempotency_key=str(job.id),
                    expected_token=ready.concurrency_token,
                )
                await session.commit()
                return response.status
            except ConflictError, StaleDataError:
                await session.rollback()
                return "conflict"

    async with asyncio.timeout(30):
        results = await asyncio.gather(confirm(concurrent=True), confirm(concurrent=True))
    assert "queued" in results and set(results) <= {"queued", "conflict"}
    assert await confirm(concurrent=False) == "queued"
    await relay([IMPORT_COMMIT_REQUESTED])
    await relay([])

    async with tenant_dbs.session(tenant) as session:
        coord, _ = coordinator_on(session, runtime)
        assert (await coord.get_job(tenant, job.id)).status == "completed"
        assert (await session.scalars(text("SELECT email FROM sales_leads"))).all() == [
            "team@alpine.example"
        ]
        assert await session.scalar(text("SELECT count(*) FROM import_record_changes")) == 1

        # A saved value must be usable downstream, not just visible in import metadata.
        leads = SqlLeadStore(session)
        (lead,) = await leads.list(tenant, query="sampleehr", status="active", limit=10, offset=0)
        assert lead.email == "team@alpine.example"
        assert lead.custom_fields["ehr_system"] == "SampleEHR"
        assert await leads.count(tenant, query="sampleehr", status="active") == 1
        assert await leads.count(tenant, query="other-system", status="active") == 0
        preview = render(
            clean_template(subject="Hello {{firstName}}", body="System: {{custom.ehr_system}}"),
            lead=lead,
            settings=OutreachSettings(),
        )
        assert preview.subject == "Hello Demo"
        assert preview.body == "System: SampleEHR"
        assert not preview.missing
    await relay([])


async def test_worker_reimport_and_rollback_across_commit_batches(
    tenant_dbs: TenantDatabases, relay_case: RelayCase
) -> None:
    tenant, actor, runtime, relay = relay_case

    async def run_import(filename: str, content: str, *, batches: int = 1) -> ImportJob:
        async with tenant_dbs.session(tenant) as session:
            coord, _ = coordinator_on(session, runtime)
            job = await coord.create_job(
                tenant_id=tenant, actor_id=actor, entity_type="outreach.lead", source_name=filename
            )
            await coord.attach_file(
                tenant_id=tenant,
                job_id=job.id,
                actor_id=actor,
                filename=filename,
                data=content.encode(),
            )
            await coord.analyze(tenant_id=tenant, job_id=job.id)
            await session.commit()
        await relay([IMPORT_ANALYZE_REQUESTED])
        async with tenant_dbs.session(tenant) as session:
            coord, _ = coordinator_on(session, runtime)
            ready = await coord.get_job(tenant, job.id)
            assert ready.status == "ready_for_review"
            await coord.confirm(
                tenant_id=tenant,
                job_id=job.id,
                actor_id=actor,
                expected_token=ready.concurrency_token,
                idempotency_key=str(job.id),
            )
            await session.commit()
        for _ in range(batches):
            await relay([IMPORT_COMMIT_REQUESTED])
        await relay([])
        async with tenant_dbs.session(tenant) as session:
            coord, _ = coordinator_on(session, runtime)
            done = await coord.get_job(tenant, job.id)
            assert done.status == "completed" and done.summary_counts["failed"] == 0
            assert len(await coord.list_changes(tenant, job.id)) == done.summary_counts["applied"]
            return done

    # The 251st lead crosses the 250-row commit boundary.
    original = "Email,First Name\n" + "".join(
        f"demo{i}@alpine.example,Demo{i}\n" for i in range(1, 252)
    )
    initial = await run_import("contacts.csv", original, batches=2)
    assert initial.summary_counts["new"] == 251
    assert initial.summary_counts["applied"] == 251
    reordered = "First Name,Email\n" + "".join(
        f"Demo{i},demo{i}@alpine.example\n" for i in range(251, 0, -1)
    )
    repeated = await run_import("renamed.csv", reordered)
    assert repeated.summary_counts["duplicate"] == 251
    assert repeated.summary_counts["applied"] == 0
    async with tenant_dbs.session(tenant) as session:
        coord, _ = coordinator_on(session, runtime)
        (profile,) = await coord.list_profiles(tenant)
        assert profile.id == repeated.mapping_profile_id and profile.usage_count == 2
        assert profile.name == "renamed.csv" and profile.headers == ("First Name", "Email")

    delta = await run_import(
        "increment.csv",
        "Email,First Name,City,Title\n"
        "demo251@alpine.example,Demo251,Austin,Director\n"
        "fresh@orchard.example,Harper,Boston,Officer\n",
    )
    assert delta.summary_counts["enrich"] == delta.summary_counts["new"] == 1
    assert delta.summary_counts["applied"] == 2
    async with tenant_dbs.session(tenant) as session:
        assert await session.scalar(text("SELECT count(*) FROM sales_leads")) == 252
        fresh_id = await session.scalar(
            text("SELECT id FROM sales_leads WHERE email = 'fresh@orchard.example'")
        )
        # The retry lookup must exclude updates and other jobs' records.
        assert await SqlImportRepository(session).inserted_record_ids(tenant, delta.id) == {
            str(fresh_id)
        }
        await session.execute(
            text("UPDATE sales_leads SET city = 'Houston' WHERE email = 'demo251@alpine.example'")
        )
        await session.commit()

    for dry_run in (True, False):
        async with tenant_dbs.session(tenant) as session:
            coord, _ = coordinator_on(session, runtime)
            result = await coord.rollback(
                tenant_id=tenant, job_id=delta.id, actor_id=actor, dry_run=dry_run
            )
            assert result.reverted == 1 and result.partial_conflict == 1
            await session.commit()
        async with tenant_dbs.session(tenant) as session:
            rows = await session.execute(text("SELECT email, city, title FROM sales_leads"))
            observed = {email: (city, title) for email, city, title in rows}
            assert len(observed) == (252 if dry_run else 251)
            assert observed["demo251@alpine.example"] == ("Houston", "Director" if dry_run else "")
            assert ("fresh@orchard.example" in observed) is dry_run
            assert all(observed[f"demo{i}@alpine.example"] == ("", "") for i in range(1, 251))
            if not dry_run:
                assert not await SqlImportRepository(session).inserted_record_ids(tenant, delta.id)
    await relay([])


async def test_cancel_between_commit_batches_keeps_progress_and_rolls_back(
    tenant_dbs: TenantDatabases, relay_case: RelayCase
) -> None:
    tenant, actor, runtime, relay = relay_case
    async with tenant_dbs.session(tenant) as session:
        coord, _ = coordinator_on(session, runtime)
        job = await coord.create_job(tenant_id=tenant, actor_id=actor, entity_type="outreach.lead")
        await coord.attach_file(
            tenant_id=tenant,
            job_id=job.id,
            actor_id=actor,
            filename="contacts.csv",
            data=(
                "Email,First Name\n"
                + "".join(f"demo{i}@alpine.example,Demo{i}\n" for i in range(1, 252))
            ).encode(),
        )
        await coord.analyze(tenant_id=tenant, job_id=job.id)
        await session.commit()
    await relay([IMPORT_ANALYZE_REQUESTED])
    async with tenant_dbs.session(tenant) as session:
        coord, _ = coordinator_on(session, runtime)
        ready = await coord.get_job(tenant, job.id)
        await coord.confirm(
            tenant_id=tenant,
            job_id=job.id,
            actor_id=actor,
            expected_token=ready.concurrency_token,
            idempotency_key=str(job.id),
        )
        await session.commit()

    # The first delivery commits one batch and queues the next.
    await relay([IMPORT_COMMIT_REQUESTED])
    async with tenant_dbs.session(tenant) as session:
        coord, _ = coordinator_on(session, runtime)
        midway = await coord.get_job(tenant, job.id)
        assert midway.status == "processing"
        assert midway.summary_counts["applied"] == 250
        assert await session.scalar(text("SELECT count(*) FROM sales_leads")) == 250

    # A separate session cancels while the second batch is still queued.
    async with tenant_dbs.session(tenant) as session:
        coord, _ = coordinator_on(session, runtime)
        cancelled = await coord.cancel(tenant_id=tenant, job_id=job.id, actor_id=actor)
        assert cancelled.status == "cancelled"
        await session.commit()

    await relay([IMPORT_COMMIT_REQUESTED])  # The redelivered follow-up must do nothing.
    await relay([])
    async with tenant_dbs.session(tenant) as session:
        coord, _ = coordinator_on(session, runtime)
        final = await coord.get_job(tenant, job.id)
        assert final.status == "cancelled" and final.summary_counts["applied"] == 250
        assert await session.scalar(text("SELECT count(*) FROM sales_leads")) == 250
        assert len(await coord.list_changes(tenant, job.id)) == 250

        result = await coord.rollback(
            tenant_id=tenant, job_id=job.id, actor_id=actor, dry_run=False
        )
        assert result.reverted == 250 and result.partial_conflict == 0
        await session.commit()
    async with tenant_dbs.session(tenant) as session:
        assert await session.scalar(text("SELECT count(*) FROM sales_leads")) == 0
    await relay([])


def _commit_message(tenant: UUID, job_id: UUID, offset: int) -> OutboxMessage:
    return OutboxMessage(
        id=uuid4(),
        tenant_id=tenant,
        event_type=IMPORT_COMMIT_REQUESTED,
        payload={
            "tenant_id": str(tenant),
            "job_id": str(job_id),
            "retry_only": False,
            "offset": offset,
        },
        occurred_at=utcnow(),
    )


async def test_restart_replays_the_first_batch_without_duplicating_rows(
    tenant_dbs: TenantDatabases, relay_case: RelayCase
) -> None:
    tenant, actor, runtime, relay = relay_case
    async with tenant_dbs.session(tenant) as session:
        coord, _ = coordinator_on(session, runtime)
        job = await coord.create_job(tenant_id=tenant, actor_id=actor, entity_type="outreach.lead")
        await coord.attach_file(
            tenant_id=tenant,
            job_id=job.id,
            actor_id=actor,
            filename="contacts.csv",
            data=(
                "Email,First Name\n"
                + "".join(f"demo{i}@alpine.example,Demo{i}\n" for i in range(1, 252))
            ).encode(),
        )
        await coord.analyze(tenant_id=tenant, job_id=job.id)
        await session.commit()
    await relay([IMPORT_ANALYZE_REQUESTED])
    async with tenant_dbs.session(tenant) as session:
        coord, _ = coordinator_on(session, runtime)
        ready = await coord.get_job(tenant, job.id)
        await coord.confirm(
            tenant_id=tenant,
            job_id=job.id,
            actor_id=actor,
            expected_token=ready.concurrency_token,
            idempotency_key=str(job.id),
        )
        await session.commit()

    await relay([IMPORT_COMMIT_REQUESTED])
    # A new worker replays the first delivery after the batch has already committed.
    handlers = wiring.importing_event_handlers(Settings(env="local"))
    async with tenant_dbs.session(tenant) as session:
        await handlers[IMPORT_COMMIT_REQUESTED](session, _commit_message(tenant, job.id, 0))
        await session.commit()
        assert await session.scalar(text("SELECT count(*) FROM sales_leads")) == 251
    await relay([IMPORT_COMMIT_REQUESTED])
    await relay([])
    async with tenant_dbs.session(tenant) as session:
        emails = (await session.scalars(text("SELECT email FROM sales_leads"))).all()
        assert len(emails) == 251 and len(set(emails)) == 251
        coord, _ = coordinator_on(session, runtime)
        done = await coord.get_job(tenant, job.id)
        assert done.status == "completed" and done.summary_counts["applied"] == 251


async def test_cancel_after_the_import_finishes_leaves_saved_rows(
    tenant_dbs: TenantDatabases, relay_case: RelayCase
) -> None:
    tenant, actor, runtime, relay = relay_case
    async with tenant_dbs.session(tenant) as session:
        coord, _ = coordinator_on(session, runtime)
        job = await coord.create_job(tenant_id=tenant, actor_id=actor, entity_type="outreach.lead")
        await coord.attach_file(
            tenant_id=tenant,
            job_id=job.id,
            actor_id=actor,
            filename="contacts.csv",
            data=b"Email,First Name\nteam@alpine.example,Demo\n",
        )
        await coord.analyze(tenant_id=tenant, job_id=job.id)
        await session.commit()
    await relay([IMPORT_ANALYZE_REQUESTED])
    async with tenant_dbs.session(tenant) as session:
        coord, _ = coordinator_on(session, runtime)
        ready = await coord.get_job(tenant, job.id)
        await coord.confirm(
            tenant_id=tenant,
            job_id=job.id,
            actor_id=actor,
            expected_token=ready.concurrency_token,
            idempotency_key=str(job.id),
        )
        await session.commit()
    await relay([IMPORT_COMMIT_REQUESTED])
    await relay([])
    async with tenant_dbs.session(tenant) as session:
        coord, _ = coordinator_on(session, runtime)
        finished = await coord.cancel(tenant_id=tenant, job_id=job.id, actor_id=actor)
        assert finished.status == "completed"
        await session.commit()
        assert await session.scalar(text("SELECT count(*) FROM sales_leads")) == 1
    await relay([])
