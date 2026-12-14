# pyright: reportPrivateUsage=false
"""Billing extras against PostgreSQL (t_0081): fee rules and a cancellation fee made once
and waived, an overdue invoice found by the late-fee query, code lists loaded and
changed, an EOB file and a receipt file sealed and opened again whole, the database
refusing to change kept content, custom check wording kept, and the summary read. All
names and amounts are invented."""

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from test_outreach_send_db import TENANT, _tenants

from connect.composition.billing.wiring import claim_service, fee_service
from connect.modules.billing.domain.extras import (
    AdjustmentCode,
    CancellationFee,
    EobDraft,
    EobFile,
    EobLine,
    FeeRules,
    ReceiptFile,
)
from connect.modules.billing.domain.orders import BillingOrder
from connect.modules.billing.domain.remittance import Deposit
from connect.modules.billing.infrastructure.extras_repository import SqlExtrasStore
from connect.modules.billing.infrastructure.remittance_repository import SqlRemittanceStore
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration]

OWNER = UUID("33333333-3333-4333-8333-333333333333")
NOW = datetime(2026, 12, 4, 15, 0, tzinfo=UTC)
CONTACT = uuid4()


@pytest.mark.isolation
async def test_fees_codes_files_and_the_summary_are_kept(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    order = BillingOrder(
        id=uuid4(),
        tenant_id=TENANT,
        contact_id=CONTACT,
        number="ORD-SYN-1",
        status="cancelled",
        items=(),
        order_type="Rental",
    )
    eob_id = uuid4()
    receipt_id = uuid4()
    deposit_id = uuid4()
    async with tenant_dbs.session(TENANT) as session:
        fees = fee_service(session)
        await fees.save_fee_rules(
            TENANT,
            OWNER,
            FeeRules(
                TENANT,
                cancellation=(CancellationFee("Rental", "CXL", 2500),),
                late_enabled=True,
                late_amount_cents=500,
            ),
        )
        fee = await fees.order_cancelled(order)
        assert fee is not None
        assert await fees.order_cancelled(order) is None, "one fee per order"
        await session.execute(
            text(
                "INSERT INTO billing_patient_invoices (id, tenant_id, number, contact_id, kind,"
                " issued_on, due_on, total_cents, status, created_at) VALUES (:id, :t, 'INV-1',"
                " :c, 'invoice', :issued, :due, 2500, 'open', :now)"
            ),
            {
                "id": (invoice := uuid4()),
                "t": TENANT,
                "c": CONTACT,
                "issued": date(2026, 10, 1),
                "due": date(2026, 10, 15),
                "now": NOW,
            },
        )
        await session.execute(
            text(
                "INSERT INTO billing_patient_invoice_lines (id, tenant_id, invoice_id, number,"
                " description, amount_cents, charge_id) VALUES (:id, :t, :i, 1, 'Fee', 2500, :c)"
            ),
            {"id": uuid4(), "t": TENANT, "i": invoice, "c": fee.charge_id},
        )
        store = SqlExtrasStore(session)
        (overdue,) = await store.overdue_invoices(
            TENANT, due_before=NOW.date() - timedelta(days=30), limit=10
        )
        assert overdue.invoice_id == invoice and overdue.order_id == order.id
        assert await store.patient_balance(TENANT, overdue.charge_ids) == 2500
        assert await fees.raise_late_fees(TENANT) == 1
        assert await fees.raise_late_fees(TENANT) == 0
        waived = await fees.waive(TENANT, OWNER, fee.id, "Courtesy")
        assert waived.status == "waived"

        assert await store.save_codes(
            [AdjustmentCode(TENANT, "carc", "45", "Charge exceeds fee schedule", updated_at=NOW)]
        ) == (1, 0)
        assert await store.save_codes(
            [AdjustmentCode(TENANT, "carc", "45", "Changed wording", updated_at=NOW)]
        ) == (0, 1)
        found, total = await store.codes(TENANT, kind="carc", text="wording", limit=10, offset=0)
        assert total == 1 and found[0].description == "Changed wording"

        await store.add_eob(
            EobFile(
                id=eob_id,
                tenant_id=TENANT,
                name="eob-synthetic.pdf",
                content_type="application/pdf",
                size=9,
                status="uploaded",
                created_at=NOW,
                by_user=OWNER,
            ),
            b"%PDF-SYNTH",
        )
        file = await store.eob(TENANT, eob_id)
        assert file is not None
        await store.save_eob(
            replace(
                file,
                status="read",
                draft=EobDraft(
                    reference="CHK-SYN",
                    paid_on=date(2026, 11, 20),
                    lines=(EobLine(claim_number="CLM-SYN", paid_cents=100),),
                ),
            )
        )
        await SqlRemittanceStore(session).add_deposit(
            Deposit(
                id=deposit_id,
                tenant_id=TENANT,
                number="DEP-SYN-1",
                deposited_on=NOW.date(),
                status="open",
                created_at=NOW,
            )
        )
        await session.flush()
        assert await store.record_exists(TENANT, "deposit", deposit_id)
        assert not await store.record_exists(TENANT, "payment", deposit_id)
        await store.add_receipt(
            ReceiptFile(
                receipt_id,
                TENANT,
                "deposit",
                deposit_id,
                "check-synthetic.png",
                "image/png",
                3,
                NOW,
                OWNER,
            ),
            b"PNG",
        )
        claims = claim_service(session)
        await claims.save_settings(
            TENANT,
            OWNER,
            rental_cap_months=13,
            scrub_checks={},
            scrub_words={"lines_present": "Add at least one line"},
        )
        await session.commit()

    async with tenant_dbs.session(TENANT) as session:
        store = SqlExtrasStore(session)
        read = await store.eob(TENANT, eob_id)
        assert read is not None and read.status == "read" and read.draft is not None
        assert read.draft.reference == "CHK-SYN" and read.name == "eob-synthetic.pdf"
        assert await store.eob_content(TENANT, eob_id) == b"%PDF-SYNTH"
        (receipt,) = await store.receipts(TENANT, "deposit", deposit_id)
        assert receipt.name == "check-synthetic.png"
        assert await store.receipt_content(TENANT, receipt_id) == b"PNG"
        settings = await claim_service(session).settings(TENANT)
        assert settings.scrub_words == {"lines_present": "Add at least one line"}
        summary = {b.key: b for b in await store.summary(TENANT, NOW.date())}
        assert summary["invoices_overdue"].count == 1
        assert summary["eobs_waiting"].count == 1
        assert summary["deposits_open"].count == 1
        assert summary["fees_this_month"].count >= 1
        listed, total = await fee_service(session).fees(TENANT, contact_id=CONTACT)
        assert total == 2 and {f.kind for f in listed} == {"cancellation", "late"}

    async with tenant_dbs.session(TENANT, admin=True) as session:
        raw = (await session.execute(text("SELECT sealed FROM billing_eob_content"))).one()
        assert b"%PDF-SYNTH" not in bytes(raw[0]), "an EOB is sealed"
        with pytest.raises(DBAPIError):
            await session.execute(
                text("UPDATE billing_receipt_content SET sealed = 'x'::bytea WHERE file_id = :id"),
                {"id": receipt_id},
            )
        await session.rollback()
        with pytest.raises(DBAPIError):
            await session.execute(
                text(
                    "INSERT INTO billing_fees (id, tenant_id, contact_id, kind, key, charge_id,"
                    " order_id, code, amount_cents, created_at) VALUES (:id, :t, :c, 'late',"
                    " 'k', :id, :id, 'X', 0, now())"
                ),
                {"id": uuid4(), "t": TENANT, "c": CONTACT},
            )
