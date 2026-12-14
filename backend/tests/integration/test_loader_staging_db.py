# pyright: reportPrivateUsage=false
"""Staged loader batches on PostgreSQL: a staff upload kept as a batch with its values
sealed (never in clear text in the table), checked by the loader, a failed row fixed and
checked again, loaded through the owner (vendors) as a background job saying how far it
is on a second session, reconciled, cleared (rows deleted, counts kept); a saved mapping in
the platform database. All names and numbers are invented."""

from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.ext.asyncio import AsyncSession
from test_outreach_send_db import TENANT, _tenants

from connect.composition.loader.wiring import loader_with
from connect.composition.payables.wiring import payables_service
from connect.modules.loader.application.staging import LoaderSetup, StagingService
from connect.modules.loader.infrastructure.sheets import read_sheet
from connect.modules.loader.infrastructure.staging_repository import (
    SqlBatchStore,
    SqlMappingStore,
    SqlProgressSink,
)
from connect.platform.common.time import utcnow
from connect.platform.persistence.databases import shared_engine
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration]

CSV = (
    b"Vendor ID,Vendor Name,Terms,Social Security\n"
    b"SV-1,Staged Supply,30,123-45-6789\n"
    b"SV-2,Staged Parts,sixty,\n"
)


class NoFiles:
    async def put(self, *, key: str, data: bytes, content_type: str) -> str:
        return key

    async def get(self, *, key: str) -> bytes:
        raise KeyError(key)


def _staging(
    session: AsyncSession,
    setup: LoaderSetup | None = None,
    progress: SqlProgressSink | None = None,
) -> StagingService:
    return StagingService(
        SqlBatchStore(session),
        loader_with(session, TENANT, NoFiles()),
        reader=read_sheet,
        setup=setup,
        progress=progress,
    )


@pytest.mark.isolation
async def test_a_batch_is_staged_sealed_fixed_loaded_reconciled_and_cleared(
    admin_engine: Engine,
    platform_engine: Engine,
    tenant_dbs: TenantDatabases,
    clean_database: None,
) -> None:
    _tenants(admin_engine, tenant_dbs)
    engine = shared_engine(
        platform_engine.url.render_as_string(hide_password=False), null_pool=True
    )
    platform = AsyncSession(engine, expire_on_commit=False)
    try:
        await platform.execute(text("DELETE FROM loader_saved_mappings"))
        setup = LoaderSetup(mappings=SqlMappingStore(platform))
        saved = await setup.save_mapping(
            kind="vendors",
            name="Staged vendors",
            mapping={"Vendor ID": "legacy_id", "Vendor Name": "name", "Terms": "terms_days"},
            by="staff@example.test",
        )
        await platform.commit()
        assert [m.name for m in await setup.saved_mappings("vendors")] == ["Staged vendors"]

        async with tenant_dbs.session(TENANT) as session, tenant_dbs.session(TENANT) as side:
            staging = _staging(session, setup, SqlProgressSink(side, utcnow))
            batch = await staging.stage(
                TENANT,
                kind="vendors",
                file_name="vendors.csv",
                data=CSV,
                by="staff@example.test",
                mapping_id=saved.id,
            )
            assert batch.dropped == ("Social Security",) and batch.file_problems == ()
            clear = await session.scalar(
                text(
                    "SELECT count(*) FROM loader_batch_rows"
                    " WHERE position(convert_to('Staged', 'UTF8') in cells) > 0"
                )
            )
            assert clear == 0

            batch = await staging.validate(TENANT, batch.id, by="staff")
            assert batch.status == "validated" and batch.error_rows == 1
            rows, total = await staging.rows(TENANT, batch.id, only_problems=True)
            assert total == 1 and rows[0].line == 3
            assert rows[0].problems[0].field == "terms_days"

            await staging.edit_row(TENANT, batch.id, 3, {"Terms": "60"})
            batch = await staging.validate(TENANT, batch.id, by="staff", lines=[3])
            assert batch.status == "staged" and batch.error_rows == 0
            batch = await staging.queue(TENANT, batch.id, "validate", by="staff")
            assert await staging.run_queued(TENANT) == 1
            batch = await staging.queue(TENANT, batch.id, "load", by="staff", expected_rows=2)
            assert batch.job is not None and batch.job.state == "queued"
            assert [b.id for b in await SqlBatchStore(side).queued(TENANT)] == [batch.id]
            assert await staging.run_queued(TENANT) == 1
            batch = await staging.batch(TENANT, batch.id)
            assert batch.status == "loaded" and batch.loaded_counts["created"] == 2
            assert batch.job is not None and batch.job.state == "done"
            assert (batch.job.phase, batch.job.done, batch.job.total) == ("loading", 2, 2)

            vendors, _total = await payables_service(session).vendors(TENANT)
            assert sorted((v.legacy_id, v.terms_days) for v in vendors) == [
                ("SV-1", 30),
                ("SV-2", 60),
            ]

            batch = await staging.reconcile(TENANT, batch.id, by="staff")
            report = await staging.report(TENANT, batch.id)
            assert report.balanced and report.found == 2

            listed = await staging.batches(TENANT)
            assert [b.id for b in listed] == [batch.id]

            cleared = await staging.clear(TENANT, batch.id, reason="finished")
            assert cleared.status == "cleared"
            left = await session.scalar(
                text("SELECT count(*) FROM loader_batch_rows WHERE batch_id = :id"),
                {"id": batch.id},
            )
            assert left == 0
            assert (await staging.batch(TENANT, batch.id)).reconciled_counts["unchanged"] == 2
            assert await staging.clear_expired(TENANT) == 0

        await setup.delete_mapping(saved.id)
        await platform.commit()
        assert await setup.saved_mappings(None) == []
    finally:
        await platform.close()
        await engine.dispose()


@pytest.mark.isolation
async def test_another_organizations_batch_is_not_found(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    async with tenant_dbs.session(TENANT) as session:
        staging = _staging(session)
        batch = await staging.stage(TENANT, kind="vendors", file_name="v.csv", data=CSV, by="staff")
        from connect.platform.common.errors import NotFoundError

        with pytest.raises(NotFoundError):
            await staging.batch(uuid4(), batch.id)
