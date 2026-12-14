# pyright: reportPrivateUsage=false
"""What the old AP screens show, against PostgreSQL: an incoming invoice's patient (kept
sealed) and its lines' modifiers, the invoice file a bill came from, order links with
whom the order is for, its type and claims, a vendor's audit, and a payment's comments.
All names and numbers are invented."""

from collections.abc import Sequence
from datetime import date
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from test_crm_db import _member
from test_outreach_send_db import TENANT, _tenants

from connect.composition.payables.wiring import payables_with
from connect.modules.payables.application.invoices import InvoiceService, OrderFacts
from connect.modules.payables.application.service import BillLineDraft, VendorDraft
from connect.modules.payables.domain.invoices import InvoiceDraft
from connect.modules.payables.domain.records import BillPatient, Settings
from connect.modules.payables.infrastructure.invoice_repository import SqlInvoiceStore
from connect.platform.common.errors import ValidationError
from connect.platform.common.time import utcnow
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration]

OWNER = UUID("33333333-3333-4333-8333-333333333333")
CLERK = UUID("44444444-4444-4444-8444-444444444444")
ORDER = UUID("77777777-7777-4777-8777-777777777777")
ITEM = UUID("88888888-8888-4888-8888-888888888888")
PDF = b"%PDF-1.4 fixture invoice"


class TwoPages:
    def count(self, data: bytes, content_type: str) -> int:
        return 2

    def read(self, *, data: bytes, content_type: str, pages: Sequence[int]) -> InvoiceDraft:
        return InvoiceDraft(invoice_number="AP-1")


class OneOrder:
    async def order(self, tenant_id: UUID, order_id: UUID) -> OrderFacts | None:
        if order_id != ORDER:
            return None
        return OrderFacts(
            ORDER,
            "ORD-000777",
            ((ITEM, "E0601", 1),),
            order_type="cpap",
            patient_name="Robin Fixture",
            claim_numbers=("CLM-9",),
        )

    async def by_number(self, tenant_id: UUID, number: str) -> list[OrderFacts]:
        return []


async def test_classic_ap_fields_round_trip(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    await _member(tenant_dbs, OWNER)
    await _member(tenant_dbs, CLERK, role="admin")
    today = utcnow().date()
    async with tenant_dbs.session(TENANT) as session:
        payables = payables_with(session)
        invoices = InvoiceService(
            SqlInvoiceStore(session), payables, reader=TwoPages(), orders=OneOrder()
        )
        vendor = await payables.add_vendor(TENANT, OWNER, VendorDraft("Fixture Sleep Supply"))
        await payables.change_vendor(
            TENANT, vendor.id, VendorDraft("Fixture Sleep Supply", phone="555-0100"), by=OWNER
        )
        await payables.change_vendor(
            TENANT, vendor.id, VendorDraft("Fixture Sleep Supply", phone="555-0100"), by=OWNER
        )
        audit = await payables.history(TENANT, "vendor", vendor.id)
        assert [(m.to_status, m.reason) for m in audit] == [
            ("active", "added"),
            ("active", "changed: phone"),
        ]

        file = await invoices.upload(
            TENANT, CLERK, name="inv.pdf", content_type="application/pdf", data=PDF
        )
        with pytest.raises(ValidationError, match="modifier"):
            await invoices.bill_from_pages(
                TENANT,
                CLERK,
                file.id,
                [1, 2],
                vendor_id=vendor.id,
                invoice_number="AP-1",
                bill_date=today,
                lines=[BillLineDraft(1, 9000, "E0601 CPAP", modifiers=("NUX",))],
            )
        patient = BillPatient(
            first_name="Robin",
            last_name="Fixture",
            gender="female",
            dob=date(1970, 2, 3),
            policy_number="POL-12",
        )
        bill = await invoices.bill_from_pages(
            TENANT,
            CLERK,
            file.id,
            [1, 2],
            vendor_id=vendor.id,
            invoice_number="AP-1",
            bill_date=today,
            lines=[BillLineDraft(1, 9000, "E0601 CPAP", modifiers=("nu", "KX"))],
            patient=patient,
        )
        again = await payables.bill(TENANT, bill.id)
        assert again.patient == patient
        assert again.lines[0].modifiers == ("NU", "KX")
        sealed = await session.scalar(
            text("SELECT patient_sealed FROM payables_bills WHERE id = :id"), {"id": bill.id}
        )
        assert sealed is not None and b"Robin" not in bytes(sealed)

        files = await invoices.files_of_bill(TENANT, bill.id)
        assert [f.id for f in files] == [file.id]

        await invoices.link_order(TENANT, CLERK, bill.id, line_id=bill.lines[0].id, order_id=ORDER)
        views = await invoices.link_views(TENANT, [bill.id])
        assert [
            (v.link.order_number, v.order_type, v.patient_name, v.claim_numbers) for v in views
        ] == [("ORD-000777", "cpap", "Robin Fixture", ("CLM-9",))]

        await payables.accept_bill(TENANT, OWNER, bill.id, "No purchase order")
        await payables.save_settings(TENANT, OWNER, Settings(TENANT))
        await payables.approve_bill(TENANT, OWNER, bill.id)
        payment = await payables.record_payment(
            TENANT,
            OWNER,
            vendor_id=vendor.id,
            paid_on=today,
            method="check",
            reference="2001",
            lines=[(bill.id, 9000)],
            comments="Mailed with the March batch",
        )
        stored = await payables.payment(TENANT, payment.id)
        assert stored.comments == "Mailed with the March batch"
