# pyright: reportPrivateUsage=false
"""Payables against PostgreSQL, wired to the real inventory and work queue: a vendor with
no bank detail, a purchase order approved within a role's limit, stock received into
inventory once per key, the three-way match (a mismatch raised once), two people for an
approval, payments and a credit in the ledger, a vendor's balance and aging, a payment
voided, the database refusing any change to the ledger, a wrong sign and a reversal that
is not the exact opposite, and nothing found from another organization. All names and
numbers are invented."""

from datetime import timedelta
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError, IntegrityError
from test_crm_db import _member
from test_outreach_send_db import OTHER, TENANT, _tenants

from connect.composition.inventory.wiring import inventory_service
from connect.composition.payables.wiring import payables_with
from connect.composition.workqueue.wiring import workqueue_service
from connect.modules.payables.application.service import (
    BillLineDraft,
    PoLineDraft,
    ReceiveDraft,
    VendorDraft,
)
from connect.modules.payables.domain.errors import ApprovalRefused
from connect.modules.payables.domain.records import Settings
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    ValidationError,
)
from connect.platform.common.time import utcnow
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration]

OWNER = UUID("33333333-3333-4333-8333-333333333333")
CLERK = UUID("44444444-4444-4444-8444-444444444444")


@pytest.mark.isolation
async def test_order_receive_bill_match_approve_and_pay(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    await _member(tenant_dbs, OWNER)
    await _member(tenant_dbs, CLERK, role="admin")
    today = utcnow().date()
    async with tenant_dbs.session(TENANT) as session:
        stock = inventory_service(session)
        item = await stock.add_item(TENANT, code="MASK-M", name="Fixture mask")
        shelf = await stock.add_location(
            TENANT, code="MAIN", name="Main shelf", kind="warehouse", branch_id=None
        )
        payables = payables_with(session)
        with pytest.raises(ValidationError, match="bank account numbers"):
            await payables.add_vendor(
                TENANT, OWNER, VendorDraft("Fixture Supply Co", remittance_note="acct 000123456789")
            )
        vendor = await payables.add_vendor(
            TENANT,
            OWNER,
            VendorDraft(
                "Fixture Supply Co",
                remittance_note="Pay by check to the box",
                remittance_secret_ref="vendor-fixture-bank",
            ),
        )
        po = await payables.add_po(
            TENANT,
            OWNER,
            vendor_id=vendor.id,
            lines=[
                PoLineDraft(quantity=10, unit_cost=500, item_id=item.id),
                PoLineDraft(quantity=1, unit_cost=2500, description="Freight"),
            ],
        )
        assert po.number == "PO-000001" and po.total == 7500
        stock_line, freight = po.lines
        assert stock_line.description == "MASK-M Fixture mask"

        await payables.save_settings(
            TENANT, OWNER, Settings(TENANT, approval_limits={"owner": None, "admin": 5000})
        )
        with pytest.raises(ApprovalRefused, match="above what your role"):
            await payables.approve_po(TENANT, CLERK, po.id)
        await payables.approve_po(TENANT, OWNER, po.id)
        with pytest.raises(ConflictError, match="sent purchase order"):
            await payables.receive(
                TENANT, OWNER, po.id, key="receipt-0001", lines=[ReceiveDraft(stock_line.id, 1)]
            )
        await payables.move_po(TENANT, OWNER, po.id, "sent")

        lines = [ReceiveDraft(stock_line.id, 6), ReceiveDraft(freight.id, 1)]
        first = await payables.receive(
            TENANT, CLERK, po.id, key="receipt-0001", location_id=shelf.id, lines=lines
        )
        again = await payables.receive(
            TENANT, CLERK, po.id, key="receipt-0001", location_id=shelf.id, lines=lines
        )
        assert again.id == first.id
        on_hand, _ = await stock.stock(TENANT, item_id=item.id)
        assert sum(s.on_hand for s in on_hand) == 6
        received = await payables.po(TENANT, po.id)
        assert received.status == "partly_received"
        assert [x.received for x in received.lines] == [6, 1]
        with pytest.raises(ValidationError, match="still to come"):
            await payables.receive(
                TENANT,
                CLERK,
                po.id,
                key="receipt-0002",
                location_id=shelf.id,
                lines=[ReceiveDraft(stock_line.id, 5)],
            )

        bill = await payables.enter_bill(
            TENANT,
            OWNER,
            vendor_id=vendor.id,
            invoice_number="INV-100",
            bill_date=today - timedelta(days=45),
            po_id=po.id,
            lines=[
                BillLineDraft(6, 500, po_line_id=stock_line.id),
                BillLineDraft(1, 2500, po_line_id=freight.id),
            ],
        )
        assert bill.total == 5500 and bill.due_date == today - timedelta(days=15)
        with pytest.raises(ConflictError, match="already entered"):
            await payables.enter_bill(
                TENANT,
                OWNER,
                vendor_id=vendor.id,
                invoice_number="inv-100",
                bill_date=today,
                lines=[BillLineDraft(1, 100, description="Again")],
            )
        assert (await payables.match_bill(TENANT, OWNER, bill.id)).status == "matched"
        extra = await payables.enter_bill(
            TENANT,
            OWNER,
            vendor_id=vendor.id,
            invoice_number="INV-101",
            bill_date=today,
            po_id=po.id,
            lines=[BillLineDraft(4, 500, po_line_id=stock_line.id)],
        )
        wrong = await payables.match_bill(TENANT, OWNER, extra.id)
        assert wrong.status == "entered"
        assert wrong.issues == ("order line 1 is billed for 10; 6 were received",)
        await payables.match_bill(TENANT, OWNER, extra.id)
        items = await workqueue_service(session).module_items(TENANT, module="payables")
        assert [(i.kind, i.record_id) for i in items] == [("payables_mismatch", extra.id)]
        accepted = await payables.accept_bill(TENANT, CLERK, extra.id, "Rest is on the truck")
        assert accepted.status == "matched"

        with pytest.raises(ApprovalRefused, match="someone other than"):
            await payables.approve_bill(TENANT, OWNER, bill.id)
        with pytest.raises(ApprovalRefused, match="above what your role"):
            await payables.approve_bill(TENANT, CLERK, bill.id)
        await payables.save_settings(TENANT, OWNER, Settings(TENANT))
        approved = await payables.approve_bill(TENANT, CLERK, bill.id)
        assert approved.status == "approved" and approved.approved_by == CLERK

        payment = await payables.record_payment(
            TENANT,
            OWNER,
            vendor_id=vendor.id,
            paid_on=today,
            method="check",
            reference="1001",
            lines=[(bill.id, 2000)],
        )
        with pytest.raises(ConflictError, match="already recorded"):
            await payables.record_payment(
                TENANT,
                OWNER,
                vendor_id=vendor.id,
                paid_on=today,
                method="check",
                reference="1001",
                lines=[(bill.id, 100)],
            )
        with pytest.raises(ValidationError, match="left to pay"):
            await payables.record_payment(
                TENANT,
                OWNER,
                vendor_id=vendor.id,
                paid_on=today,
                method="ach",
                lines=[(bill.id, 9999)],
            )
        credit = await payables.record_credit(
            TENANT, OWNER, vendor_id=vendor.id, number="CR-7", credit_date=today, amount=1500
        )
        assert (await payables.apply_credit(TENANT, OWNER, credit.id, bill.id, 1000)).status == (
            "approved"
        )
        assert await payables.bill_balance(TENANT, bill.id) == 2500
        balance = await payables.balance(TENANT, vendor.id)
        assert (balance.owed, balance.unapplied_credits) == (2000, 500)
        assert balance.buckets["days_1_30"] == 2500
        rows, total = await payables.aging(TENANT)
        assert total == 1 and rows[0].total == 2500 and rows[0].unapplied_credits == 500

        last = await payables.record_payment(
            TENANT,
            OWNER,
            vendor_id=vendor.id,
            paid_on=today,
            method="ach",
            reference="ACH-9",
            lines=[(bill.id, 2500)],
        )
        assert (await payables.bill(TENANT, bill.id)).status == "paid"
        await payables.void_payment(TENANT, OWNER, last.id, "Entered twice")
        assert (await payables.bill(TENANT, bill.id)).status == "approved"
        assert await payables.bill_balance(TENANT, bill.id) == 2500
        with pytest.raises(ConflictError, match="void it first"):
            await payables.void_bill(TENANT, CLERK, bill.id, "Wrong vendor")
        history = await payables.history(TENANT, "bill", bill.id)
        assert [h.to_status for h in history] == [
            "entered",
            "matched",
            "approved",
            "paid",
            "approved",
        ]
        found, total = await payables.bills(TENANT, q="inv-10", sort="invoice_number")
        assert total == 2 and [b.invoice_number for b in found] == ["INV-100", "INV-101"]
        assert payment.total == 2000
        await session.commit()
    async with tenant_dbs.session(TENANT, admin=True) as session:
        sealed = (
            await session.execute(text("SELECT remittance_note_sealed FROM payables_vendors"))
        ).scalar_one()
        assert sealed is not None and b"check" not in bytes(sealed)
        with pytest.raises(DBAPIError, match="cannot be changed"):
            await session.execute(text("UPDATE payables_ledger SET amount = 1"))
        await session.rollback()
        with pytest.raises(DBAPIError, match="cannot be changed"):
            await session.execute(text("DELETE FROM payables_history"))
        await session.rollback()
        with pytest.raises(IntegrityError, match="payables_ledger_sign"):
            await session.execute(
                text(
                    "INSERT INTO payables_ledger (id, tenant_id, posting_id, at, kind, vendor_id,"
                    " amount, currency, bill_id, payment_id) SELECT gen_random_uuid(), tenant_id,"
                    " gen_random_uuid(), now(), 'payment', vendor_id, 100, currency, bill_id,"
                    " payment_id FROM payables_ledger WHERE kind = 'payment' LIMIT 1"
                )
            )
        await session.rollback()
        with pytest.raises(DBAPIError, match="exact opposite"):
            await session.execute(
                text(
                    "INSERT INTO payables_ledger (id, tenant_id, posting_id, at, kind, vendor_id,"
                    " amount, currency, bill_id, reverses_id) SELECT gen_random_uuid(), tenant_id,"
                    " gen_random_uuid(), now(), 'reversal', vendor_id, -1, currency, bill_id, id"
                    " FROM payables_ledger WHERE kind = 'bill' LIMIT 1"
                )
            )
        await session.rollback()
    async with tenant_dbs.session(OTHER) as session:
        with pytest.raises(NotFoundError):
            await payables_with(session).vendor(OTHER, vendor.id)
