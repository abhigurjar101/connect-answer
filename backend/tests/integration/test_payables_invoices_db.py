# pyright: reportPrivateUsage=false
"""Invoice files against PostgreSQL: a file kept sealed with its pages, a cover page
rejected with a reason, pages read into a draft by a fake reader, the bill entered from
them, the same-date same-amount duplicate refused until a person says otherwise,
adjustments by reason, notes, links to orders, a bill closed without a payable, the
invoice rules holding an approval back, a vendor's statement, and the database refusing a
change to a note. All names and numbers are invented."""

from collections.abc import Sequence
from datetime import timedelta
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from test_crm_db import _member
from test_outreach_send_db import OTHER, TENANT, _tenants

from connect.composition.payables.wiring import payables_with
from connect.modules.payables.application.invoices import InvoiceService, OrderFacts
from connect.modules.payables.application.service import BillLineDraft, VendorDraft
from connect.modules.payables.domain.invoices import DraftLine, InvoiceDraft
from connect.modules.payables.infrastructure.invoice_repository import SqlInvoiceStore
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError
from connect.platform.common.time import utcnow
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration]

OWNER = UUID("33333333-3333-4333-8333-333333333333")
CLERK = UUID("44444444-4444-4444-8444-444444444444")
ORDER = UUID("77777777-7777-4777-8777-777777777777")
ITEM = UUID("88888888-8888-4888-8888-888888888888")
PDF = b"%PDF-1.4 fixture invoice"


class ThreePages:
    def count(self, data: bytes, content_type: str) -> int:
        return 3

    def read(self, *, data: bytes, content_type: str, pages: Sequence[int]) -> InvoiceDraft:
        return InvoiceDraft(
            invoice_number="CLM-42",
            vendor_name="Fixture Oxygen Partners",
            total=4000,
            lines=(DraftLine("E1390 concentrator", 1, 4000),),
            found=(("invoice_number", "Claim CLM-42", 2),),
        )


class OneOrder:
    async def order(self, tenant_id: UUID, order_id: UUID) -> OrderFacts | None:
        if order_id != ORDER:
            return None
        return OrderFacts(ORDER, "ORD-000123", ((ITEM, "E1390", 1),))

    async def by_number(self, tenant_id: UUID, number: str) -> list[OrderFacts]:
        found = await self.order(tenant_id, ORDER)
        return [found] if found and number in found.number else []


@pytest.mark.isolation
async def test_invoice_files_reconcile_adjust_and_close(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    await _member(tenant_dbs, OWNER)
    await _member(tenant_dbs, CLERK, role="admin")
    today = utcnow().date()
    async with tenant_dbs.session(TENANT) as session:
        payables = payables_with(session)
        invoices = InvoiceService(
            SqlInvoiceStore(session), payables, reader=ThreePages(), orders=OneOrder()
        )
        vendor = await payables.add_vendor(TENANT, OWNER, VendorDraft("Fixture Oxygen Partners"))
        with pytest.raises(ValidationError, match="PDF"):
            await invoices.upload(
                TENANT, CLERK, name="x.txt", content_type="text/plain", data=b"hello"
            )
        file = await invoices.upload(
            TENANT, CLERK, name="claims.pdf", content_type="application/pdf", data=PDF
        )
        assert file.page_count == 3 and file.status == "received"
        stored, data = await invoices.content(TENANT, file.id)
        assert data == PDF and stored.name == "claims.pdf"

        with pytest.raises(ValidationError, match="say why"):
            await invoices.reject_pages(TENANT, CLERK, file.id, [1], "  ")
        after = await invoices.reject_pages(TENANT, CLERK, file.id, [1], "Fax cover sheet")
        assert after.status == "in_review"
        with pytest.raises(ConflictError, match="already rejected"):
            await invoices.reject_pages(TENANT, CLERK, file.id, [1], "again")

        draft = await invoices.read(TENANT, file.id, [2, 3])
        assert draft.invoice_number == "CLM-42" and draft.pages == (2, 3)

        bill = await invoices.bill_from_pages(
            TENANT,
            CLERK,
            file.id,
            [2, 3],
            vendor_id=vendor.id,
            invoice_number=draft.invoice_number,
            bill_date=today,
            lines=[
                BillLineDraft(1, 4000, "E1390 concentrator"),
                BillLineDraft(1, 1000, "Delivery"),
            ],
        )
        done, pages = await invoices.file(TENANT, file.id)
        assert done.status == "done" and done.vendor_id == vendor.id
        assert [p.status for p in pages] == ["rejected", "billed", "billed"]
        with pytest.raises(ConflictError, match="already done"):
            await invoices.bill_from_pages(
                TENANT,
                CLERK,
                file.id,
                [2],
                vendor_id=vendor.id,
                invoice_number="X",
                bill_date=today,
                lines=[BillLineDraft(1, 5, "Tubing")],
            )

        with pytest.raises(ConflictError, match="same date and amount"):
            await invoices.enter_bill(
                TENANT,
                CLERK,
                vendor_id=vendor.id,
                invoice_number="CLM-43",
                bill_date=today,
                lines=[BillLineDraft(1, 5000, "Oxygen rental")],
            )
        other = await invoices.enter_bill(
            TENANT,
            CLERK,
            vendor_id=vendor.id,
            invoice_number="CLM-43",
            bill_date=today,
            lines=[BillLineDraft(1, 5000, "Oxygen rental")],
            not_duplicate=True,
        )
        assert other.total == 5000

        with pytest.raises(ValidationError, match="reason from the list"):
            await invoices.adjust(TENANT, OWNER, bill.id, amount=100, reason="whim")
        with pytest.raises(ValidationError, match="say what"):
            await invoices.adjust(TENANT, OWNER, bill.id, amount=100, reason="other")
        delivery = bill.lines[1]
        with pytest.raises(ValidationError, match="more than the line"):
            await invoices.adjust(
                TENANT, OWNER, bill.id, amount=1001, reason="not_ordered", line_id=delivery.id
            )
        changed, adjustment = await invoices.adjust(
            TENANT,
            OWNER,
            bill.id,
            amount=1000,
            reason="not_ordered",
            line_id=delivery.id,
            note="Delivery is in the contract",
        )
        assert changed.total == 4000 and changed.gross == 5000 and changed.adjusted == 1000
        assert (await payables.bill(TENANT, bill.id)).total == 4000
        kept = await invoices.adjustments(TENANT, bill.id)
        assert [a.id for a in kept] == [adjustment.id] and kept[0].note.startswith("Delivery")

        note = await invoices.add_note(TENANT, CLERK, "vendor", vendor.id, "Sends claims weekly")
        await invoices.add_note(TENANT, CLERK, "bill", bill.id, "Checked against the order")
        assert [n.text for n in await invoices.notes(TENANT, "vendor", vendor.id)] == [
            "Sends claims weekly"
        ]

        # The rules hold an approval back until every line is linked.
        await invoices.save_rules(TENANT, OWNER, required=["order_links"], same_amount_check=True)
        assert await invoices.unmet(changed) == ["every line linked to an order"]
        with pytest.raises(ValidationError, match="not a rule"):
            await invoices.save_rules(TENANT, OWNER, required=["magic"], same_amount_check=True)

        assert [o.number for o in await invoices.find_orders(TENANT, "123")] == ["ORD-000123"]
        with pytest.raises(NotFoundError):
            await invoices.link_order(
                TENANT, CLERK, bill.id, line_id=delivery.id, order_id=UUID(int=9)
            )
        with pytest.raises(ValidationError, match="link line 1"):
            await invoices.close_without_payable(TENANT, OWNER, bill.id, "Covered by contract")
        first = await invoices.link_order(
            TENANT, CLERK, bill.id, line_id=bill.lines[0].id, order_id=ORDER, order_item_id=ITEM
        )
        assert first.order_number == "ORD-000123"
        with pytest.raises(ConflictError, match="already linked"):
            await invoices.link_order(
                TENANT,
                CLERK,
                bill.id,
                line_id=bill.lines[0].id,
                order_id=ORDER,
                order_item_id=ITEM,
            )
        stray = await invoices.link_order(
            TENANT, CLERK, bill.id, line_id=delivery.id, order_id=ORDER
        )
        await invoices.unlink_order(TENANT, bill.id, stray.id)
        await invoices.link_order(TENANT, CLERK, bill.id, line_id=delivery.id, order_id=ORDER)
        assert await invoices.unmet(await payables.bill(TENANT, bill.id)) == []

        with pytest.raises(ValidationError, match="say why"):
            await invoices.close_without_payable(TENANT, OWNER, bill.id, "")
        closed = await invoices.close_without_payable(
            TENANT, OWNER, bill.id, "Paid by the payer directly"
        )
        assert closed.status == "closed"
        with pytest.raises(ConflictError):
            await invoices.adjust(TENANT, OWNER, bill.id, amount=1, reason="price")

        statement = await invoices.statement(
            TENANT, vendor.id, start=today - timedelta(days=30), end=today
        )
        assert statement.opening == 0 and statement.closing == 0 and statement.lines == ()

        with pytest.raises(DBAPIError, match="cannot be changed"):
            async with session.begin_nested():
                await session.execute(
                    text("UPDATE payables_notes SET at = now() WHERE id = :id"), {"id": note.id}
                )

        files, total = await invoices.files(TENANT, status="done")
        assert total == 1 and files[0].id == file.id
        await session.commit()

    async with tenant_dbs.session(OTHER) as session:
        elsewhere = InvoiceService(SqlInvoiceStore(session), payables_with(session))
        with pytest.raises(NotFoundError):
            await elsewhere.file(OTHER, file.id)
