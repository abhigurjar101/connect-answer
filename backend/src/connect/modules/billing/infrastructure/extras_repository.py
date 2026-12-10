"""`ExtrasStore` on the tenant's database (t_0081).

File names, file content, EOB drafts and a claim's clinical answers are sealed, bound to
their table and row. File content is only ever added; the database refuses a change.
"""

from __future__ import annotations

import builtins
import json
from collections.abc import Sequence
from datetime import date
from typing import Any, cast
from uuid import UUID

from sqlalchemy import and_, func, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.billing.application.extras import OverdueInvoice
from connect.modules.billing.domain.extras import (
    AdjustmentCode,
    CancellationFee,
    ClinicalFields,
    CodeKind,
    CodeSetup,
    EobAdjustment,
    EobDraft,
    EobFile,
    EobLine,
    EobStatus,
    Fee,
    FeeBasis,
    FeeKind,
    FeeRules,
    FeeStatus,
    ReceiptFile,
    ReceiptRecord,
    SummaryBucket,
    clinical_body,
    clinical_of,
)
from connect.modules.billing.infrastructure.extras_models import (
    AdjustmentCodeRow,
    ClaimClinicalRow,
    EobContentRow,
    EobFileRow,
    FeeRow,
    FeeRulesRow,
    ReceiptContentRow,
    ReceiptFileRow,
)
from connect.modules.billing.infrastructure.models import (
    ChargeRow,
    DepositRow,
    InvoiceLineRow,
    InvoiceRow,
    LedgerEntryRow,
    PaymentRow,
    RemittanceRow,
)
from connect.platform.persistence.field_keys import field_cipher
from connect.platform.security.field_crypto import FieldCipher, place

EOB_FILES = "billing_eob_files"
EOB_CONTENT = "billing_eob_content"
RECEIPT_FILES = "billing_receipt_files"
RECEIPT_CONTENT = "billing_receipt_content"
CLINICAL = "billing_claim_clinical"


# ---- fees ----------------------------------------------------------------------------------


def _rules(row: FeeRulesRow) -> FeeRules:
    fees: list[CancellationFee] = []
    for item in row.cancellation:
        if isinstance(item, dict):
            entry = cast(dict[str, Any], item)
            fees.append(
                CancellationFee(
                    order_type=str(entry.get("order_type") or ""),
                    code=str(entry.get("code") or ""),
                    amount_cents=int(entry.get("amount_cents") or 0),
                )
            )
    return FeeRules(
        tenant_id=row.tenant_id,
        cancellation=tuple(fees),
        late_enabled=row.late_enabled,
        late_basis=cast(FeeBasis, row.late_basis),
        late_amount_cents=row.late_amount_cents,
        late_percent=row.late_percent,
        late_after_days=row.late_after_days,
        late_min_balance_cents=row.late_min_balance_cents,
        late_repeat_days=row.late_repeat_days,
        late_max_count=row.late_max_count,
        late_code=row.late_code,
        penalty_code=row.penalty_code,
        updated_at=row.updated_at,
        updated_by=row.updated_by,
    )


def _fee(row: FeeRow) -> Fee:
    return Fee(
        id=row.id,
        tenant_id=row.tenant_id,
        contact_id=row.contact_id,
        kind=cast(FeeKind, row.kind),
        key=row.key,
        charge_id=row.charge_id,
        order_id=row.order_id,
        code=row.code,
        amount_cents=row.amount_cents,
        reason=row.reason,
        created_at=row.created_at,
        status=cast(FeeStatus, row.status),
        invoice_id=row.invoice_id,
        by_user=row.by_user,
        by_module=row.by_module,
        waived_at=row.waived_at,
        waived_by=row.waived_by,
        waive_reason=row.waive_reason,
    )


def _code(row: AdjustmentCodeRow) -> AdjustmentCode:
    return AdjustmentCode(
        tenant_id=row.tenant_id,
        kind=cast(CodeKind, row.kind),
        code=row.code,
        description=row.description,
        starts_on=row.starts_on,
        ends_on=row.ends_on,
        active=row.active,
        updated_at=row.updated_at,
        updated_by=row.updated_by,
        setup=CodeSetup(
            group_code=row.group_code or "",
            payment_type=row.payment_type or "",
            allowed_cas=tuple(str(c) for c in (row.allowed_cas or ())),
            default_reason=bool(row.default_reason),
        ),
    )


# ---- EOB drafts ------------------------------------------------------------------------------


def _day(value: date | None) -> str:
    return value.isoformat() if value else ""


def _date(value: object) -> date | None:
    try:
        return date.fromisoformat(str(value)) if value else None
    except ValueError:
        return None


def draft_json(draft: EobDraft) -> str:
    return json.dumps(
        {
            "payer_name": draft.payer_name,
            "payer_id": draft.payer_id,
            "reference": draft.reference,
            "paid_on": _day(draft.paid_on),
            "total_cents": draft.total_cents,
            "lines": [
                {
                    "claim_number": line.claim_number,
                    "code": line.code,
                    "service_from": _day(line.service_from),
                    "billed_cents": line.billed_cents,
                    "paid_cents": line.paid_cents,
                    "adjustments": [[a.group, a.reason, a.amount_cents] for a in line.adjustments],
                    "claim_line_id": str(line.claim_line_id) if line.claim_line_id else "",
                }
                for line in draft.lines
            ],
            "found": [list(item) for item in draft.found],
        }
    )


def draft_of(textual: str) -> EobDraft:
    body = cast(dict[str, Any], json.loads(textual))
    lines: list[EobLine] = []
    for raw in cast(list[dict[str, Any]], body.get("lines") or []):
        claim_line = str(raw.get("claim_line_id") or "")
        lines.append(
            EobLine(
                claim_number=str(raw.get("claim_number") or ""),
                code=str(raw.get("code") or ""),
                service_from=_date(raw.get("service_from")),
                billed_cents=int(raw.get("billed_cents") or 0),
                paid_cents=int(raw.get("paid_cents") or 0),
                adjustments=tuple(
                    EobAdjustment(str(a[0]), str(a[1]), int(a[2]))
                    for a in cast(list[list[Any]], raw.get("adjustments") or [])
                ),
                claim_line_id=UUID(claim_line) if claim_line else None,
            )
        )
    total = body.get("total_cents")
    return EobDraft(
        payer_name=str(body.get("payer_name") or ""),
        payer_id=str(body.get("payer_id") or ""),
        reference=str(body.get("reference") or ""),
        paid_on=_date(body.get("paid_on")),
        total_cents=int(total) if isinstance(total, int) else None,
        lines=tuple(lines),
        found=tuple(
            (str(f[0]), str(f[1]), int(f[2]))
            for f in cast(list[list[Any]], body.get("found") or [])
        ),
    )


def _eob(row: EobFileRow, cipher: FieldCipher) -> EobFile:
    draft = (
        draft_of(cipher.open(bytes(row.draft_sealed), place(EOB_FILES, "draft", row.id)))
        if row.draft_sealed is not None
        else None
    )
    return EobFile(
        id=row.id,
        tenant_id=row.tenant_id,
        name=cipher.open(bytes(row.name_sealed), place(EOB_FILES, "name", row.id)),
        content_type=row.content_type,
        size=row.size,
        status=cast(EobStatus, row.status),
        created_at=row.created_at,
        by_user=row.by_user,
        page_count=row.page_count,
        draft=draft,
        read_at=row.read_at,
        remittance_id=row.remittance_id,
        posted_at=row.posted_at,
        posted_by=row.posted_by,
        reason=row.reason,
    )


def _receipt(row: ReceiptFileRow, cipher: FieldCipher) -> ReceiptFile:
    return ReceiptFile(
        id=row.id,
        tenant_id=row.tenant_id,
        record_kind=cast(ReceiptRecord, row.record_kind),
        record_id=row.record_id,
        name=cipher.open(bytes(row.name_sealed), place(RECEIPT_FILES, "name", row.id)),
        content_type=row.content_type,
        size=row.size,
        at=row.at,
        by_user=row.by_user,
        removed_at=row.removed_at,
        removed_by=row.removed_by,
        remove_reason=row.remove_reason,
    )


_CLAIM_BUCKETS: tuple[tuple[str, str], ...] = (
    ("draft", "Claims in draft"),
    ("ready", "Claims ready to send"),
    ("submitted", "Claims sent, no answer yet"),
    ("accepted", "Claims accepted by the payer"),
    ("rejected", "Claims rejected"),
    ("denied", "Claims denied"),
    ("partly_paid", "Claims partly paid"),
    ("appealed", "Claims appealed"),
)


class SqlExtrasStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # ---- fee rules and fees ------------------------------------------------------------

    async def fee_rules(self, tenant_id: UUID) -> FeeRules | None:
        row = await self._session.get(FeeRulesRow, tenant_id, populate_existing=True)
        return _rules(row) if row is not None else None

    async def save_fee_rules(self, rules: FeeRules) -> None:
        values: dict[str, Any] = {
            "cancellation": [
                {"order_type": f.order_type, "code": f.code, "amount_cents": f.amount_cents}
                for f in rules.cancellation
            ],
            "late_enabled": rules.late_enabled,
            "late_basis": rules.late_basis,
            "late_amount_cents": rules.late_amount_cents,
            "late_percent": rules.late_percent,
            "late_after_days": rules.late_after_days,
            "late_min_balance_cents": rules.late_min_balance_cents,
            "late_repeat_days": rules.late_repeat_days,
            "late_max_count": rules.late_max_count,
            "late_code": rules.late_code,
            "penalty_code": rules.penalty_code,
            "updated_at": rules.updated_at,
            "updated_by": rules.updated_by,
        }
        await self._session.execute(
            insert(FeeRulesRow)
            .values(tenant_id=rules.tenant_id, **values)
            .on_conflict_do_update(index_elements=["tenant_id"], set_=values)
        )

    async def add_fee(self, fee: Fee) -> bool:
        found = await self._session.execute(
            insert(FeeRow)
            .values(
                id=fee.id,
                tenant_id=fee.tenant_id,
                contact_id=fee.contact_id,
                kind=fee.kind,
                key=fee.key,
                charge_id=fee.charge_id,
                order_id=fee.order_id,
                invoice_id=fee.invoice_id,
                code=fee.code,
                amount_cents=fee.amount_cents,
                reason=fee.reason,
                status=fee.status,
                created_at=fee.created_at,
                by_user=fee.by_user,
                by_module=fee.by_module,
            )
            .on_conflict_do_nothing(index_elements=["tenant_id", "kind", "key"])
            .returning(FeeRow.id)
        )
        return found.scalar_one_or_none() is not None

    async def lock_fee(self, tenant_id: UUID, fee_id: UUID) -> Fee | None:
        row = await self._session.scalar(
            select(FeeRow)
            .where(FeeRow.tenant_id == tenant_id, FeeRow.id == fee_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return _fee(row) if row is not None else None

    async def save_fee(self, fee: Fee) -> None:
        await self._session.execute(
            update(FeeRow)
            .where(FeeRow.tenant_id == fee.tenant_id, FeeRow.id == fee.id)
            .values(
                status=fee.status,
                waived_at=fee.waived_at,
                waived_by=fee.waived_by,
                waive_reason=fee.waive_reason,
            )
        )

    async def fees(
        self,
        tenant_id: UUID,
        *,
        contact_id: UUID | None,
        kind: FeeKind | None,
        status: FeeStatus | None,
        limit: int,
        offset: int,
    ) -> tuple[builtins.list[Fee], int]:
        where = [FeeRow.tenant_id == tenant_id]
        if contact_id is not None:
            where.append(FeeRow.contact_id == contact_id)
        if kind is not None:
            where.append(FeeRow.kind == kind)
        if status is not None:
            where.append(FeeRow.status == status)
        total = await self._session.scalar(select(func.count()).select_from(FeeRow).where(*where))
        rows = await self._session.scalars(
            select(FeeRow)
            .where(*where)
            .order_by(FeeRow.created_at.desc(), FeeRow.id)
            .limit(limit)
            .offset(offset)
        )
        return [_fee(row) for row in rows], int(total or 0)

    async def overdue_invoices(
        self, tenant_id: UUID, *, due_before: date, limit: int
    ) -> builtins.list[OverdueInvoice]:
        """Open patient invoices due on or before the day, with the charges they bill."""
        orders = func.array_agg(ChargeRow.order_id)
        found = await self._session.execute(
            select(
                InvoiceRow.id,
                InvoiceRow.contact_id,
                InvoiceRow.number,
                InvoiceRow.due_on,
                func.array_agg(InvoiceLineRow.charge_id),
                orders,
            )
            .join(
                InvoiceLineRow,
                and_(
                    InvoiceLineRow.invoice_id == InvoiceRow.id,
                    InvoiceLineRow.tenant_id == InvoiceRow.tenant_id,
                ),
            )
            .join(
                ChargeRow,
                and_(
                    ChargeRow.id == InvoiceLineRow.charge_id,
                    ChargeRow.tenant_id == InvoiceRow.tenant_id,
                ),
            )
            .where(
                InvoiceRow.tenant_id == tenant_id,
                InvoiceRow.status == "open",
                InvoiceRow.due_on <= due_before,
            )
            .group_by(InvoiceRow.id, InvoiceRow.contact_id, InvoiceRow.number, InvoiceRow.due_on)
            .order_by(InvoiceRow.due_on, InvoiceRow.id)
            .limit(limit)
        )
        result: list[OverdueInvoice] = []
        for invoice_id, contact_id, number, due_on, charges, order_ids in found.all():
            charge_list = [c for c in cast(list[UUID | None], charges) if c is not None]
            order_list = [o for o in cast(list[UUID | None], order_ids) if o is not None]
            if not charge_list or not order_list:
                continue
            result.append(
                OverdueInvoice(
                    invoice_id=invoice_id,
                    contact_id=contact_id,
                    number=number,
                    due_on=due_on,
                    order_id=sorted(order_list, key=str)[0],
                    charge_ids=tuple(charge_list),
                )
            )
        return result

    async def patient_balance(self, tenant_id: UUID, charge_ids: Sequence[UUID]) -> int:
        if not charge_ids:
            return 0
        found = await self._session.scalar(
            select(func.coalesce(func.sum(LedgerEntryRow.amount_cents), 0)).where(
                LedgerEntryRow.tenant_id == tenant_id,
                LedgerEntryRow.party == "patient",
                LedgerEntryRow.charge_id.in_(list(charge_ids)),
            )
        )
        return int(found or 0)

    # ---- code lists --------------------------------------------------------------------

    async def codes(
        self,
        tenant_id: UUID,
        *,
        kind: CodeKind,
        text: str,
        limit: int,
        offset: int,
    ) -> tuple[builtins.list[AdjustmentCode], int]:
        where = [AdjustmentCodeRow.tenant_id == tenant_id, AdjustmentCodeRow.kind == kind]
        if text:
            like = "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            where.append(
                or_(
                    AdjustmentCodeRow.code.ilike(like, escape="\\"),
                    AdjustmentCodeRow.description.ilike(like, escape="\\"),
                )
            )
        total = await self._session.scalar(
            select(func.count()).select_from(AdjustmentCodeRow).where(*where)
        )
        rows = await self._session.scalars(
            select(AdjustmentCodeRow)
            .where(*where)
            .order_by(func.length(AdjustmentCodeRow.code), AdjustmentCodeRow.code)
            .limit(limit)
            .offset(offset)
        )
        return [_code(row) for row in rows], int(total or 0)

    async def codes_named(
        self, tenant_id: UUID, kind: CodeKind, codes: Sequence[str]
    ) -> dict[str, AdjustmentCode]:
        if not codes:
            return {}
        rows = await self._session.scalars(
            select(AdjustmentCodeRow).where(
                AdjustmentCodeRow.tenant_id == tenant_id,
                AdjustmentCodeRow.kind == kind,
                AdjustmentCodeRow.code.in_(sorted(set(codes))),
            )
        )
        return {row.code: _code(row) for row in rows}

    async def save_codes(self, codes: Sequence[AdjustmentCode]) -> tuple[int, int]:
        added = changed = 0
        for code in codes:
            values: dict[str, Any] = {
                "description": code.description,
                "starts_on": code.starts_on,
                "ends_on": code.ends_on,
                "active": code.active,
                "updated_at": code.updated_at,
                "updated_by": code.updated_by,
            }
            if code.setup is not None:
                values |= {
                    "group_code": code.setup.group_code,
                    "payment_type": code.setup.payment_type,
                    "allowed_cas": list(code.setup.allowed_cas),
                    "default_reason": code.setup.default_reason,
                }
                if code.setup.default_reason:
                    await self._session.execute(
                        update(AdjustmentCodeRow)
                        .where(
                            AdjustmentCodeRow.tenant_id == code.tenant_id,
                            AdjustmentCodeRow.kind == code.kind,
                            AdjustmentCodeRow.code != code.code,
                        )
                        .values(default_reason=False)
                    )
            found = await self._session.execute(
                insert(AdjustmentCodeRow)
                .values(tenant_id=code.tenant_id, kind=code.kind, code=code.code, **values)
                .on_conflict_do_update(index_elements=["tenant_id", "kind", "code"], set_=values)
                .returning(text("(xmax = 0)"))
            )
            if found.scalar_one():
                added += 1
            else:
                changed += 1
        return added, changed

    # ---- EOB files ---------------------------------------------------------------------

    async def add_eob(self, file: EobFile, data: bytes) -> None:
        cipher = await field_cipher(self._session)
        self._session.add(
            EobFileRow(
                id=file.id,
                tenant_id=file.tenant_id,
                name_sealed=cipher.seal(file.name, place(EOB_FILES, "name", file.id)),
                content_type=file.content_type,
                size=file.size,
                page_count=file.page_count,
                status=file.status,
                created_at=file.created_at,
                by_user=file.by_user,
            )
        )
        await self._session.flush()
        self._session.add(
            EobContentRow(
                file_id=file.id,
                tenant_id=file.tenant_id,
                sealed=cipher.seal_bytes(data, place(EOB_CONTENT, "content", file.id)),
            )
        )
        await self._session.flush()

    async def eob(self, tenant_id: UUID, file_id: UUID) -> EobFile | None:
        row = await self._session.scalar(
            select(EobFileRow)
            .where(EobFileRow.tenant_id == tenant_id, EobFileRow.id == file_id)
            .execution_options(populate_existing=True)
        )
        return _eob(row, await field_cipher(self._session)) if row is not None else None

    async def save_eob(self, file: EobFile) -> None:
        cipher = await field_cipher(self._session)
        await self._session.execute(
            update(EobFileRow)
            .where(EobFileRow.tenant_id == file.tenant_id, EobFileRow.id == file.id)
            .values(
                status=file.status,
                draft_sealed=(
                    cipher.seal(draft_json(file.draft), place(EOB_FILES, "draft", file.id))
                    if file.draft is not None
                    else None
                ),
                read_at=file.read_at,
                remittance_id=file.remittance_id,
                posted_at=file.posted_at,
                posted_by=file.posted_by,
                reason=file.reason,
            )
        )

    async def eobs(
        self, tenant_id: UUID, *, status: EobStatus | None, limit: int, offset: int
    ) -> tuple[builtins.list[EobFile], int]:
        where = [EobFileRow.tenant_id == tenant_id]
        if status is not None:
            where.append(EobFileRow.status == status)
        total = await self._session.scalar(
            select(func.count()).select_from(EobFileRow).where(*where)
        )
        rows = await self._session.scalars(
            select(EobFileRow)
            .where(*where)
            .order_by(EobFileRow.created_at.desc(), EobFileRow.id)
            .limit(limit)
            .offset(offset)
        )
        cipher = await field_cipher(self._session)
        return [_eob(row, cipher) for row in rows], int(total or 0)

    async def eob_content(self, tenant_id: UUID, file_id: UUID) -> bytes | None:
        row = await self._session.scalar(
            select(EobContentRow).where(
                EobContentRow.tenant_id == tenant_id, EobContentRow.file_id == file_id
            )
        )
        if row is None:
            return None
        cipher = await field_cipher(self._session)
        return cipher.open_bytes(bytes(row.sealed), place(EOB_CONTENT, "content", file_id))

    # ---- receipt files -----------------------------------------------------------------

    async def record_exists(self, tenant_id: UUID, kind: ReceiptRecord, record_id: UUID) -> bool:
        table = {"remittance": RemittanceRow, "payment": PaymentRow, "deposit": DepositRow}[kind]
        found = await self._session.scalar(
            select(func.count())
            .select_from(table)
            .where(table.tenant_id == tenant_id, table.id == record_id)
        )
        return bool(found)

    async def add_receipt(self, file: ReceiptFile, data: bytes) -> None:
        cipher = await field_cipher(self._session)
        self._session.add(
            ReceiptFileRow(
                id=file.id,
                tenant_id=file.tenant_id,
                record_kind=file.record_kind,
                record_id=file.record_id,
                name_sealed=cipher.seal(file.name, place(RECEIPT_FILES, "name", file.id)),
                content_type=file.content_type,
                size=file.size,
                at=file.at,
                by_user=file.by_user,
            )
        )
        await self._session.flush()
        self._session.add(
            ReceiptContentRow(
                file_id=file.id,
                tenant_id=file.tenant_id,
                sealed=cipher.seal_bytes(data, place(RECEIPT_CONTENT, "content", file.id)),
            )
        )
        await self._session.flush()

    async def receipt(self, tenant_id: UUID, file_id: UUID) -> ReceiptFile | None:
        row = await self._session.scalar(
            select(ReceiptFileRow)
            .where(ReceiptFileRow.tenant_id == tenant_id, ReceiptFileRow.id == file_id)
            .execution_options(populate_existing=True)
        )
        return _receipt(row, await field_cipher(self._session)) if row is not None else None

    async def save_receipt(self, file: ReceiptFile) -> None:
        await self._session.execute(
            update(ReceiptFileRow)
            .where(ReceiptFileRow.tenant_id == file.tenant_id, ReceiptFileRow.id == file.id)
            .values(
                removed_at=file.removed_at,
                removed_by=file.removed_by,
                remove_reason=file.remove_reason,
            )
        )

    async def receipts(
        self, tenant_id: UUID, kind: ReceiptRecord, record_id: UUID
    ) -> builtins.list[ReceiptFile]:
        rows = await self._session.scalars(
            select(ReceiptFileRow)
            .where(
                ReceiptFileRow.tenant_id == tenant_id,
                ReceiptFileRow.record_kind == kind,
                ReceiptFileRow.record_id == record_id,
            )
            .order_by(ReceiptFileRow.at, ReceiptFileRow.id)
        )
        cipher = await field_cipher(self._session)
        return [_receipt(row, cipher) for row in rows]

    async def receipt_content(self, tenant_id: UUID, file_id: UUID) -> bytes | None:
        row = await self._session.scalar(
            select(ReceiptContentRow).where(
                ReceiptContentRow.tenant_id == tenant_id, ReceiptContentRow.file_id == file_id
            )
        )
        if row is None:
            return None
        cipher = await field_cipher(self._session)
        return cipher.open_bytes(bytes(row.sealed), place(RECEIPT_CONTENT, "content", file_id))

    # ---- clinical answers --------------------------------------------------------------

    async def clinical(self, tenant_id: UUID, claim_id: UUID) -> ClinicalFields | None:
        row = await self._session.scalar(
            select(ClaimClinicalRow)
            .where(ClaimClinicalRow.tenant_id == tenant_id, ClaimClinicalRow.claim_id == claim_id)
            .execution_options(populate_existing=True)
        )
        if row is None:
            return None
        cipher = await field_cipher(self._session)
        body = json.loads(cipher.open(bytes(row.sealed), place(CLINICAL, "fields", claim_id)))
        return clinical_of(
            tenant_id,
            claim_id,
            cast(dict[str, object], body),
            updated_at=row.updated_at,
            updated_by=row.updated_by,
        )

    async def save_clinical(self, fields: ClinicalFields) -> None:
        cipher = await field_cipher(self._session)
        sealed = cipher.seal(
            json.dumps(clinical_body(fields)), place(CLINICAL, "fields", fields.claim_id)
        )
        values: dict[str, Any] = {
            "sealed": sealed,
            "updated_at": fields.updated_at,
            "updated_by": fields.updated_by,
        }
        await self._session.execute(
            insert(ClaimClinicalRow)
            .values(claim_id=fields.claim_id, tenant_id=fields.tenant_id, **values)
            .on_conflict_do_update(index_elements=["claim_id"], set_=values)
        )

    # ---- the summary -------------------------------------------------------------------

    async def summary(self, tenant_id: UUID, today: date) -> builtins.list[SummaryBucket]:
        """Counts and amounts per bucket, read in a handful of grouped queries."""
        params = {"tenant": tenant_id, "today": today}
        claims = {
            str(status): (int(count), int(amount))
            for status, count, amount in (
                await self._session.execute(
                    text(
                        "SELECT status, count(*), coalesce(sum(total_cents), 0) "
                        "FROM public.billing_claims WHERE tenant_id = :tenant GROUP BY status"
                    ),
                    params,
                )
            ).all()
        }
        buckets = [
            SummaryBucket(
                key=f"claims_{status}",
                label=label,
                group="Claims",
                count=claims.get(status, (0, 0))[0],
                amount_cents=claims.get(status, (0, 0))[1],
                link=f"/app/claims?status={status}",
            )
            for status, label in _CLAIM_BUCKETS
        ]

        async def one(sql: str) -> tuple[int, int]:
            row = (await self._session.execute(text(sql), params)).one()
            return int(row[0] or 0), int(row[1] or 0)

        unbilled = await one(
            "SELECT count(*), coalesce(sum(amount_cents), 0) FROM public.billing_charges "
            "WHERE tenant_id = :tenant AND status = 'open' AND party = 'insurance'"
        )
        waiting = await one(
            "SELECT count(*), coalesce(sum(total_cents), 0) FROM public.billing_remittances "
            "WHERE tenant_id = :tenant AND status IN ('received', 'partly_posted')"
        )
        unmatched = await one(
            "SELECT count(*), coalesce(sum(paid_cents), 0) FROM public.billing_remittance_lines "
            "WHERE tenant_id = :tenant AND status = 'unmatched'"
        )
        eobs = await one(
            "SELECT count(*), 0 FROM public.billing_eob_files "
            "WHERE tenant_id = :tenant AND status IN ('uploaded', 'read')"
        )
        owing = await one(
            "SELECT count(*), coalesce(sum(owed), 0) FROM ("
            " SELECT contact_id, sum(amount_cents) AS owed FROM public.billing_ledger"
            " WHERE tenant_id = :tenant AND party = 'patient' GROUP BY contact_id"
            ") balances WHERE owed > 0"
        )
        overdue = await one(
            "SELECT count(*), coalesce(sum(total_cents), 0) FROM public.billing_patient_invoices "
            "WHERE tenant_id = :tenant AND status = 'open' AND due_on < :today"
        )
        deposits = await one(
            "SELECT count(*), 0 FROM public.billing_deposits "
            "WHERE tenant_id = :tenant AND status = 'open'"
        )
        fees = await one(
            "SELECT count(*), coalesce(sum(amount_cents), 0) FROM public.billing_fees "
            "WHERE tenant_id = :tenant AND status = 'active' "
            "AND created_at >= date_trunc('month', CAST(:today AS date))"
        )
        buckets.extend(
            [
                SummaryBucket(
                    "charges_unbilled", "Charges not yet on a claim", "Charges", *unbilled
                ),
                SummaryBucket(
                    "remittances_waiting",
                    "Remittances waiting to post",
                    "Payments",
                    *waiting,
                    link="/app/remittances",
                ),
                SummaryBucket(
                    "remittance_lines_unmatched",
                    "Remittance lines matching no claim",
                    "Payments",
                    *unmatched,
                    link="/app/remittances",
                ),
                SummaryBucket(
                    "eobs_waiting",
                    "EOB documents waiting for a person",
                    "Payments",
                    *eobs,
                    link="/app/remittances?tab=eobs",
                ),
                SummaryBucket(
                    "deposits_open",
                    "Deposits still open",
                    "Payments",
                    *deposits,
                    link="/app/remittances?tab=deposits",
                ),
                SummaryBucket(
                    "patients_owing",
                    "Patients who owe a balance",
                    "Patients",
                    *owing,
                    link="/app/accounts",
                ),
                SummaryBucket(
                    "invoices_overdue",
                    "Patient invoices past due",
                    "Patients",
                    *overdue,
                    link="/app/accounts",
                ),
                SummaryBucket("fees_this_month", "Fees charged this month", "Patients", *fees),
            ]
        )
        return buckets
