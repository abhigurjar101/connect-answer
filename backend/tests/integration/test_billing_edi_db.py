# pyright: reportPrivateUsage=false
"""Claim files and the clearinghouse setup against PostgreSQL: the setup and options kept per
organization, a claim file sealed in the database and opened again whole, the database
refusing to change or remove a file's content, a status answer or a deposit reopening,
and the missing-setup check through the real modules. All names are invented."""

from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from test_outreach_send_db import TENANT, _tenants

from connect.composition.billing.wiring import edi_services
from connect.modules.billing.domain.edi import (
    BillingOptions,
    ClearinghouseSetup,
    DepositReopening,
    EdiFileRecord,
)
from connect.modules.billing.domain.remittance import Deposit
from connect.modules.billing.infrastructure.edi_repository import SqlEdiStore
from connect.modules.billing.infrastructure.remittance_repository import SqlRemittanceStore
from connect.platform.config.settings import Settings
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration]

OWNER = UUID("33333333-3333-4333-8333-333333333333")
NOW = datetime(2026, 12, 3, 15, 0, tzinfo=UTC)
SAMPLE = "ISA*00*          *00*          *ZZ*SUBMITTER01    *ZZ*CLEARHOUSE     ~"


@pytest.mark.isolation
async def test_files_setup_and_reopenings_are_kept(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    file_id = uuid4()
    deposit_id = uuid4()
    async with tenant_dbs.session(TENANT) as session:
        store = SqlEdiStore(session)
        await store.save_setup(
            ClearinghouseSetup(
                tenant_id=TENANT,
                updated_at=NOW,
                clearinghouse="files",
                submitter_id="SUBMITTER01",
                receiver_id="CLEARHOUSE",
                usage="test",
                status_requests=True,
                updated_by=OWNER,
            )
        )
        await store.save_options(
            BillingOptions(tenant_id=TENANT, updated_at=NOW, deposit_reopen=True)
        )
        await store.add_file(
            EdiFileRecord(
                id=file_id,
                tenant_id=TENANT,
                direction="sent",
                kind="837P",
                name="837P_20261203_000000001.x12",
                status="ready",
                created_at=NOW,
                size=len(SAMPLE),
                clearinghouse="files",
                claim_ids=(uuid4(),),
                control_number="000000001",
            ),
            SAMPLE,
        )
        rstore = SqlRemittanceStore(session)
        await rstore.add_deposit(
            Deposit(
                id=deposit_id,
                tenant_id=TENANT,
                number="DEP-000001",
                deposited_on=NOW.date(),
                status="closed",
                created_at=NOW,
                closed_at=NOW,
                closed_by=OWNER,
            )
        )
        await session.flush()
        await store.add_reopening(
            DepositReopening(uuid4(), TENANT, deposit_id, "keyed the wrong check", OWNER, NOW)
        )
        await session.commit()
    async with tenant_dbs.session(TENANT) as session:
        store = SqlEdiStore(session)
        setup = await store.setup(TENANT)
        assert setup is not None and setup.clearinghouse == "files" and setup.status_requests
        options = await store.options(TENANT)
        assert options is not None and options.deposit_reopen
        assert await store.content(TENANT, file_id) == SAMPLE
        assert await store.claims_waiting_in_files(TENANT)
        found, total = await store.files(TENANT, direction="sent", status=None, limit=10, offset=0)
        assert total == 1 and found[0].name.startswith("837P_")
        (reopened,) = await store.reopenings(TENANT, deposit_id)
        assert reopened.reason == "keyed the wrong check"
        service = edi_services(Settings(env="local", auth_dev_bypass=False))(session)
        view = await service.setup(TENANT)
        assert view.in_use == "files" and view.files_possible
        gaps = {g.key for g in await service.setup_check(TENANT)}
        assert {"npi", "schedule"} <= gaps
    async with tenant_dbs.session(TENANT, admin=True) as session:
        raw = (await session.execute(text("SELECT content_sealed FROM billing_edi_files"))).one()
        assert b"SUBMITTER01" not in bytes(raw[0]), "a claim file is sealed"
        with pytest.raises(DBAPIError, match="does not change"):
            await session.execute(
                text("UPDATE billing_edi_files SET content_sealed = 'x'::bytea WHERE id = :id"),
                {"id": file_id},
            )
        await session.rollback()
        with pytest.raises(DBAPIError, match="is kept"):
            await session.execute(
                text("DELETE FROM billing_edi_files WHERE id = :id"), {"id": file_id}
            )
        await session.rollback()
        with pytest.raises(DBAPIError):
            await session.execute(text("DELETE FROM billing_deposit_reopenings"))
        await session.rollback()
        await session.execute(
            text("UPDATE billing_edi_files SET status = 'uploaded', uploaded_at = now()")
        )
