"""Payment requests, payments, refunds, invoices and payment plans in the tenant's
database. A payment is kept once per provider reference; refunded never above paid."""

from __future__ import annotations

import builtins
from dataclasses import replace
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.billing.domain.payments import (
    PAYMENT_METHODS,
    REQUEST_STATUSES,
    Instalment,
    InstalmentStatus,
    Invoice,
    InvoiceLine,
    Payment,
    PaymentMethod,
    PaymentPlan,
    PaymentRequest,
    PlanStatus,
    Refund,
    RequestStatus,
)
from connect.modules.billing.infrastructure.models import (
    ChargeRow,
    CounterRow,
    InstalmentRow,
    InvoiceLineRow,
    InvoiceRow,
    LedgerEntryRow,
    PaymentPlanRow,
    PaymentRequestRow,
    PaymentRow,
    RefundRow,
)


def _request_status(value: str) -> RequestStatus:
    for status in REQUEST_STATUSES:
        if status == value:
            return status
    return "failed"


def _method(value: str) -> PaymentMethod:
    for method in PAYMENT_METHODS:
        if method == value:
            return method
    return "other"


def _plan_status(value: str) -> PlanStatus:
    return (
        "completed" if value == "completed" else "cancelled" if value == "cancelled" else "active"
    )


def _instalment_status(value: str) -> InstalmentStatus:
    for status in ("due", "paid", "cancelled"):
        if status == value:
            return status  # pyright: ignore[reportReturnType]
    return "scheduled"


def _request(row: PaymentRequestRow) -> PaymentRequest:
    return PaymentRequest(
        id=row.id,
        tenant_id=row.tenant_id,
        record_type=row.record_type,
        record_id=row.record_id,
        amount_cents=row.amount_cents,
        status=_request_status(row.status),
        created_at=row.created_at,
        updated_at=row.updated_at,
        contact_id=row.contact_id,
        session_id=row.session_id,
        url=row.url,
        currency=row.currency,
        description=row.description,
        invoice_id=row.invoice_id,
        instalment_id=row.instalment_id,
        payment_id=row.payment_id,
        by_user=row.by_user,
        fee_cents=row.fee_cents,
        branch_id=row.branch_id,
    )


def _payment(row: PaymentRow) -> Payment:
    return Payment(
        id=row.id,
        tenant_id=row.tenant_id,
        contact_id=row.contact_id,
        amount_cents=row.amount_cents,
        currency=row.currency,
        method=_method(row.method),
        source="manual" if row.source == "manual" else "provider",
        provider=row.provider,
        provider_ref=row.provider_ref,
        received_at=row.received_at,
        refunded_cents=row.refunded_cents,
        request_id=row.request_id,
        deposit_id=row.deposit_id,
        by_user=row.by_user,
        note=row.note,
        fee_cents=row.fee_cents,
        order_id=row.order_id,
        branch_id=row.branch_id,
    )


class SqlPaymentStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def next_number(self, tenant_id: UUID, series: str) -> str:
        value = await self._session.scalar(
            insert(CounterRow)
            .values(tenant_id=tenant_id, series=series, next_value=2)
            .on_conflict_do_update(
                index_elements=["tenant_id", "series"],
                set_={"next_value": CounterRow.next_value + 1},
            )
            .returning(CounterRow.next_value)
        )
        return f"{series}-{int(value or 2) - 1:06d}"

    # ---- requests ------------------------------------------------------------------------

    async def save_request(self, request: PaymentRequest) -> None:
        values: dict[str, Any] = {
            "contact_id": request.contact_id,
            "amount_cents": request.amount_cents,
            "currency": request.currency,
            "status": request.status,
            "session_id": request.session_id,
            "url": request.url,
            "description": request.description,
            "invoice_id": request.invoice_id,
            "instalment_id": request.instalment_id,
            "payment_id": request.payment_id,
            "updated_at": request.updated_at,
            "fee_cents": request.fee_cents,
            "branch_id": request.branch_id,
        }
        await self._session.execute(
            insert(PaymentRequestRow)
            .values(
                id=request.id,
                tenant_id=request.tenant_id,
                record_type=request.record_type,
                record_id=request.record_id,
                created_at=request.created_at,
                by_user=request.by_user,
                **values,
            )
            .on_conflict_do_update(index_elements=["id"], set_=values)
        )

    async def lock_request(self, tenant_id: UUID, request_id: UUID) -> PaymentRequest | None:
        row = await self._session.scalar(
            select(PaymentRequestRow)
            .where(PaymentRequestRow.tenant_id == tenant_id, PaymentRequestRow.id == request_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return _request(row) if row is not None else None

    async def request_of_record(
        self, tenant_id: UUID, record_type: str, record_id: UUID
    ) -> PaymentRequest | None:
        row = await self._session.scalar(
            select(PaymentRequestRow)
            .where(
                PaymentRequestRow.tenant_id == tenant_id,
                PaymentRequestRow.record_type == record_type,
                PaymentRequestRow.record_id == record_id,
            )
            .order_by(PaymentRequestRow.created_at.desc())
            .limit(1)
            .execution_options(populate_existing=True)
        )
        return _request(row) if row is not None else None

    async def request_by_session(self, tenant_id: UUID, session_id: str) -> PaymentRequest | None:
        row = await self._session.scalar(
            select(PaymentRequestRow).where(
                PaymentRequestRow.tenant_id == tenant_id,
                PaymentRequestRow.session_id == session_id,
            )
        )
        return _request(row) if row is not None else None

    async def requests(
        self, tenant_id: UUID, *, contact_id: UUID | None, limit: int, offset: int
    ) -> tuple[builtins.list[PaymentRequest], int]:
        query = select(PaymentRequestRow).where(PaymentRequestRow.tenant_id == tenant_id)
        if contact_id is not None:
            query = query.where(PaymentRequestRow.contact_id == contact_id)
        total = await self._session.scalar(select(func.count()).select_from(query.subquery()))
        rows = await self._session.scalars(
            query.order_by(PaymentRequestRow.created_at.desc(), PaymentRequestRow.id)
            .limit(limit)
            .offset(offset)
        )
        return [_request(row) for row in rows], int(total or 0)

    # ---- payments and refunds ------------------------------------------------------------

    async def add_payment(self, payment: Payment) -> None:
        self._session.add(
            PaymentRow(
                id=payment.id,
                tenant_id=payment.tenant_id,
                contact_id=payment.contact_id,
                amount_cents=payment.amount_cents,
                refunded_cents=payment.refunded_cents,
                currency=payment.currency,
                method=payment.method,
                source=payment.source,
                provider=payment.provider,
                provider_ref=payment.provider_ref,
                request_id=payment.request_id,
                deposit_id=payment.deposit_id,
                received_at=payment.received_at,
                by_user=payment.by_user,
                note=payment.note,
                fee_cents=payment.fee_cents,
                order_id=payment.order_id,
                branch_id=payment.branch_id,
            )
        )
        await self._session.flush()

    async def payment_by_reference(
        self, tenant_id: UUID, provider: str, reference: str
    ) -> Payment | None:
        row = await self._session.scalar(
            select(PaymentRow).where(
                PaymentRow.tenant_id == tenant_id,
                PaymentRow.provider == provider,
                PaymentRow.provider_ref == reference,
            )
        )
        return _payment(row) if row is not None else None

    async def get_payment(self, tenant_id: UUID, payment_id: UUID) -> Payment | None:
        row = await self._session.scalar(
            select(PaymentRow)
            .where(PaymentRow.tenant_id == tenant_id, PaymentRow.id == payment_id)
            .execution_options(populate_existing=True)
        )
        if row is None:
            return None
        return (await self._with_facts(tenant_id, [_payment(row)]))[0]

    async def lock_payment(self, tenant_id: UUID, payment_id: UUID) -> Payment | None:
        row = await self._session.scalar(
            select(PaymentRow)
            .where(PaymentRow.tenant_id == tenant_id, PaymentRow.id == payment_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return _payment(row) if row is not None else None

    async def save_payment(self, payment: Payment) -> None:
        await self._session.execute(
            update(PaymentRow)
            .where(PaymentRow.tenant_id == payment.tenant_id, PaymentRow.id == payment.id)
            .values(refunded_cents=payment.refunded_cents, deposit_id=payment.deposit_id)
        )

    async def payments(
        self, tenant_id: UUID, *, contact_id: UUID | None, limit: int, offset: int
    ) -> tuple[builtins.list[Payment], int]:
        query = select(PaymentRow).where(PaymentRow.tenant_id == tenant_id)
        if contact_id is not None:
            query = query.where(PaymentRow.contact_id == contact_id)
        total = await self._session.scalar(select(func.count()).select_from(query.subquery()))
        rows = await self._session.scalars(
            query.order_by(PaymentRow.received_at.desc(), PaymentRow.id)
            .limit(limit)
            .offset(offset)
            .execution_options(populate_existing=True)
        )
        found = await self._with_facts(tenant_id, [_payment(row) for row in rows])
        return found, int(total or 0)

    async def _with_facts(
        self, tenant_id: UUID, payments: builtins.list[Payment]
    ) -> builtins.list[Payment]:
        """Each payment with what of it was applied to charges and those charges' orders."""
        ids = [p.id for p in payments]
        if not ids:
            return payments
        applied: dict[UUID, int] = {}
        orders: dict[UUID, set[UUID]] = {}
        for payment_id, order_id, amount in await self._session.execute(
            select(
                LedgerEntryRow.payment_id, ChargeRow.order_id, func.sum(LedgerEntryRow.amount_cents)
            )
            .join(ChargeRow, ChargeRow.id == LedgerEntryRow.charge_id)
            .where(
                LedgerEntryRow.tenant_id == tenant_id,
                LedgerEntryRow.payment_id.in_(ids),
                LedgerEntryRow.kind == "patient_payment",
            )
            .group_by(LedgerEntryRow.payment_id, ChargeRow.order_id)
        ):
            if payment_id is None:
                continue
            applied[payment_id] = applied.get(payment_id, 0) - int(amount or 0)
            orders.setdefault(payment_id, set()).add(order_id)
        return [
            replace(
                p,
                applied_cents=applied.get(p.id, 0),
                order_ids=tuple(
                    sorted(
                        orders.get(p.id, set()) | ({p.order_id} if p.order_id else set()), key=str
                    )
                ),
            )
            for p in payments
        ]

    async def add_refund(self, refund: Refund) -> None:
        self._session.add(
            RefundRow(
                id=refund.id,
                tenant_id=refund.tenant_id,
                payment_id=refund.payment_id,
                amount_cents=refund.amount_cents,
                reason=refund.reason,
                provider_ref=refund.provider_ref,
                created_at=refund.created_at,
                by_user=refund.by_user,
            )
        )
        await self._session.flush()

    async def refunds(self, tenant_id: UUID, payment_id: UUID) -> builtins.list[Refund]:
        rows = await self._session.scalars(
            select(RefundRow)
            .where(RefundRow.tenant_id == tenant_id, RefundRow.payment_id == payment_id)
            .order_by(RefundRow.created_at)
        )
        return [
            Refund(
                id=row.id,
                tenant_id=row.tenant_id,
                payment_id=row.payment_id,
                amount_cents=row.amount_cents,
                reason=row.reason,
                created_at=row.created_at,
                provider_ref=row.provider_ref,
                by_user=row.by_user,
            )
            for row in rows
        ]

    # ---- invoices ------------------------------------------------------------------------

    async def _invoice(self, row: InvoiceRow) -> Invoice:
        lines = await self._session.scalars(
            select(InvoiceLineRow)
            .where(InvoiceLineRow.invoice_id == row.id)
            .order_by(InvoiceLineRow.number)
        )
        return Invoice(
            id=row.id,
            tenant_id=row.tenant_id,
            number=row.number,
            contact_id=row.contact_id,
            kind="statement" if row.kind == "statement" else "invoice",
            issued_on=row.issued_on,
            due_on=row.due_on,
            total_cents=row.total_cents,
            status="paid" if row.status == "paid" else "void" if row.status == "void" else "open",
            created_at=row.created_at,
            lines=tuple(
                InvoiceLine(
                    number=line.number,
                    description=line.description,
                    amount_cents=line.amount_cents,
                    charge_id=line.charge_id,
                    service_from=line.service_from,
                )
                for line in lines
            ),
            currency=row.currency,
            document_id=row.document_id,
            message_id=row.message_id,
            by_user=row.by_user,
        )

    async def add_invoice(self, invoice: Invoice) -> None:
        self._session.add(
            InvoiceRow(
                id=invoice.id,
                tenant_id=invoice.tenant_id,
                number=invoice.number,
                contact_id=invoice.contact_id,
                kind=invoice.kind,
                issued_on=invoice.issued_on,
                due_on=invoice.due_on,
                total_cents=invoice.total_cents,
                currency=invoice.currency,
                status=invoice.status,
                document_id=invoice.document_id,
                message_id=invoice.message_id,
                created_at=invoice.created_at,
                by_user=invoice.by_user,
            )
        )
        await self._session.flush()
        from uuid import uuid4

        self._session.add_all(
            InvoiceLineRow(
                id=uuid4(),
                tenant_id=invoice.tenant_id,
                invoice_id=invoice.id,
                number=line.number,
                description=line.description,
                amount_cents=line.amount_cents,
                charge_id=line.charge_id,
                service_from=line.service_from,
            )
            for line in invoice.lines
        )
        await self._session.flush()

    async def get_invoice(self, tenant_id: UUID, invoice_id: UUID) -> Invoice | None:
        row = await self._session.scalar(
            select(InvoiceRow)
            .where(InvoiceRow.tenant_id == tenant_id, InvoiceRow.id == invoice_id)
            .execution_options(populate_existing=True)
        )
        return await self._invoice(row) if row is not None else None

    async def save_invoice(self, invoice: Invoice) -> None:
        await self._session.execute(
            update(InvoiceRow)
            .where(InvoiceRow.tenant_id == invoice.tenant_id, InvoiceRow.id == invoice.id)
            .values(
                status=invoice.status,
                document_id=invoice.document_id,
                message_id=invoice.message_id,
            )
        )

    async def invoices(
        self, tenant_id: UUID, *, contact_id: UUID | None, limit: int, offset: int
    ) -> tuple[builtins.list[Invoice], int]:
        query = select(InvoiceRow).where(InvoiceRow.tenant_id == tenant_id)
        if contact_id is not None:
            query = query.where(InvoiceRow.contact_id == contact_id)
        total = await self._session.scalar(select(func.count()).select_from(query.subquery()))
        rows = await self._session.scalars(
            query.order_by(InvoiceRow.created_at.desc(), InvoiceRow.number.desc())
            .limit(limit)
            .offset(offset)
            .execution_options(populate_existing=True)
        )
        return [await self._invoice(row) for row in list(rows)], int(total or 0)

    async def open_invoices(self, tenant_id: UUID, contact_id: UUID) -> builtins.list[Invoice]:
        rows = await self._session.scalars(
            select(InvoiceRow)
            .where(
                InvoiceRow.tenant_id == tenant_id,
                InvoiceRow.contact_id == contact_id,
                InvoiceRow.status == "open",
            )
            .execution_options(populate_existing=True)
        )
        return [await self._invoice(row) for row in list(rows)]

    # ---- plans ---------------------------------------------------------------------------

    async def _plan(self, row: PaymentPlanRow) -> PaymentPlan:
        items = await self._session.scalars(
            select(InstalmentRow)
            .where(InstalmentRow.plan_id == row.id)
            .order_by(InstalmentRow.number)
            .execution_options(populate_existing=True)
        )
        return PaymentPlan(
            id=row.id,
            tenant_id=row.tenant_id,
            contact_id=row.contact_id,
            total_cents=row.total_cents,
            status=_plan_status(row.status),
            created_at=row.created_at,
            instalments=tuple(
                Instalment(
                    id=item.id,
                    plan_id=item.plan_id,
                    number=item.number,
                    due_on=item.due_on,
                    amount_cents=item.amount_cents,
                    status=_instalment_status(item.status),
                    raised_at=item.raised_at,
                )
                for item in items
            ),
            currency=row.currency,
            by_user=row.by_user,
            cancel_reason=row.cancel_reason,
        )

    async def add_plan(self, plan: PaymentPlan) -> None:
        self._session.add(
            PaymentPlanRow(
                id=plan.id,
                tenant_id=plan.tenant_id,
                contact_id=plan.contact_id,
                total_cents=plan.total_cents,
                currency=plan.currency,
                status=plan.status,
                cancel_reason=plan.cancel_reason,
                created_at=plan.created_at,
                by_user=plan.by_user,
            )
        )
        await self._session.flush()
        self._session.add_all(
            InstalmentRow(
                id=item.id,
                tenant_id=plan.tenant_id,
                plan_id=plan.id,
                number=item.number,
                due_on=item.due_on,
                amount_cents=item.amount_cents,
                status=item.status,
                raised_at=item.raised_at,
            )
            for item in plan.instalments
        )
        await self._session.flush()

    async def get_plan(self, tenant_id: UUID, plan_id: UUID) -> PaymentPlan | None:
        row = await self._session.scalar(
            select(PaymentPlanRow)
            .where(PaymentPlanRow.tenant_id == tenant_id, PaymentPlanRow.id == plan_id)
            .execution_options(populate_existing=True)
        )
        return await self._plan(row) if row is not None else None

    async def save_plan(self, plan: PaymentPlan) -> None:
        await self._session.execute(
            update(PaymentPlanRow)
            .where(PaymentPlanRow.tenant_id == plan.tenant_id, PaymentPlanRow.id == plan.id)
            .values(status=plan.status, cancel_reason=plan.cancel_reason)
        )

    async def plans(
        self, tenant_id: UUID, *, contact_id: UUID | None, limit: int, offset: int
    ) -> tuple[builtins.list[PaymentPlan], int]:
        query = select(PaymentPlanRow).where(PaymentPlanRow.tenant_id == tenant_id)
        if contact_id is not None:
            query = query.where(PaymentPlanRow.contact_id == contact_id)
        total = await self._session.scalar(select(func.count()).select_from(query.subquery()))
        rows = await self._session.scalars(
            query.order_by(PaymentPlanRow.created_at.desc(), PaymentPlanRow.id)
            .limit(limit)
            .offset(offset)
            .execution_options(populate_existing=True)
        )
        return [await self._plan(row) for row in list(rows)], int(total or 0)

    async def active_plans(self, tenant_id: UUID) -> builtins.list[PaymentPlan]:
        rows = await self._session.scalars(
            select(PaymentPlanRow)
            .where(PaymentPlanRow.tenant_id == tenant_id, PaymentPlanRow.status == "active")
            .execution_options(populate_existing=True)
        )
        return [await self._plan(row) for row in list(rows)]

    async def mark_instalment(
        self,
        tenant_id: UUID,
        instalment_id: UUID,
        status: InstalmentStatus,
        *,
        raised_at: datetime | None = None,
    ) -> None:
        values: dict[str, Any] = {"status": status}
        if raised_at is not None:
            values["raised_at"] = raised_at
        await self._session.execute(
            update(InstalmentRow)
            .where(InstalmentRow.tenant_id == tenant_id, InstalmentRow.id == instalment_id)
            .values(**values)
        )
