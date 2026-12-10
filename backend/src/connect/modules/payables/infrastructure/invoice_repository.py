"""`InvoiceStore` on the tenant's database.

A file's name and content, every note and an adjustment's words are sealed, bound to
their table and row. Notes and adjustments are only ever added; the database refuses a
change (t_0080).
"""

from __future__ import annotations

import builtins
from collections.abc import Sequence
from datetime import date
from typing import cast
from uuid import UUID

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.payables.domain.invoices import (
    Adjustment,
    FileStatus,
    InvoiceFile,
    InvoicePage,
    InvoiceRules,
    Note,
    NoteKind,
    OrderLink,
    PageStatus,
)
from connect.modules.payables.infrastructure.invoice_models import (
    AdjustmentRow,
    InvoiceContentRow,
    InvoiceFileRow,
    InvoicePageRow,
    InvoiceRulesRow,
    NoteRow,
    OrderLinkRow,
)
from connect.modules.payables.infrastructure.models import BillRow
from connect.platform.common.errors import ConflictError
from connect.platform.persistence.base import Base
from connect.platform.persistence.field_keys import field_cipher
from connect.platform.security.field_crypto import FieldCipher, place

FILES = "payables_invoice_files"
CONTENT = "payables_invoice_content"
NOTES = "payables_notes"
ADJUSTMENTS = "payables_bill_adjustments"


def _file(row: InvoiceFileRow, cipher: FieldCipher) -> InvoiceFile:
    return InvoiceFile(
        id=row.id,
        tenant_id=row.tenant_id,
        name=cipher.open(bytes(row.name_sealed), place(FILES, "name", row.id)),
        content_type=row.content_type,
        size=row.size,
        page_count=row.page_count,
        status=cast(FileStatus, row.status),
        created_at=row.created_at,
        updated_at=row.updated_at,
        vendor_id=row.vendor_id,
        by_user=row.by_user,
        reason=row.reason,
    )


def _page(row: InvoicePageRow) -> InvoicePage:
    return InvoicePage(
        file_id=row.file_id,
        number=row.number,
        status=cast(PageStatus, row.status),
        bill_id=row.bill_id,
        reason=row.reason,
        by_user=row.by_user,
        updated_at=row.updated_at,
    )


class SqlInvoiceStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def _add(self, *rows: Base) -> None:
        await self._session.flush()
        try:
            async with self._session.begin_nested():
                self._session.add_all(rows)
                await self._session.flush()
        except IntegrityError as error:
            if "payables_order_links_once" in str(error.orig):
                raise ConflictError("that line is already linked to this order") from error
            raise

    # ---- files and pages -------------------------------------------------------------

    async def add_file(self, file: InvoiceFile, data: bytes, pages: int) -> None:
        cipher = await field_cipher(self._session)
        await self._add(
            InvoiceFileRow(
                id=file.id,
                tenant_id=file.tenant_id,
                name_sealed=cipher.seal(file.name, place(FILES, "name", file.id)),
                content_type=file.content_type,
                size=file.size,
                page_count=file.page_count,
                status=file.status,
                vendor_id=file.vendor_id,
                by_user=file.by_user,
                reason=file.reason,
                created_at=file.created_at,
                updated_at=file.updated_at,
            )
        )
        await self._add(
            InvoiceContentRow(
                file_id=file.id,
                tenant_id=file.tenant_id,
                sealed=cipher.seal_bytes(data, place(CONTENT, "content", file.id)),
            ),
            *(
                InvoicePageRow(
                    file_id=file.id, number=n, tenant_id=file.tenant_id, status="waiting"
                )
                for n in range(1, pages + 1)
            ),
        )

    async def file(self, tenant_id: UUID, file_id: UUID) -> InvoiceFile | None:
        row = await self._session.scalar(
            select(InvoiceFileRow).where(
                InvoiceFileRow.tenant_id == tenant_id, InvoiceFileRow.id == file_id
            )
        )
        return _file(row, await field_cipher(self._session)) if row is not None else None

    async def save_file(self, file: InvoiceFile) -> None:
        await self._session.execute(
            update(InvoiceFileRow)
            .where(InvoiceFileRow.tenant_id == file.tenant_id, InvoiceFileRow.id == file.id)
            .values(
                status=file.status,
                vendor_id=file.vendor_id,
                reason=file.reason,
                updated_at=file.updated_at,
            )
        )

    async def files(
        self,
        tenant_id: UUID,
        *,
        status: FileStatus | None,
        vendor_id: UUID | None,
        limit: int,
        offset: int,
    ) -> tuple[builtins.list[InvoiceFile], int]:
        where = [InvoiceFileRow.tenant_id == tenant_id]
        if status is not None:
            where.append(InvoiceFileRow.status == status)
        if vendor_id is not None:
            where.append(InvoiceFileRow.vendor_id == vendor_id)
        total = await self._session.scalar(
            select(func.count()).select_from(InvoiceFileRow).where(*where)
        )
        rows = (
            await self._session.scalars(
                select(InvoiceFileRow)
                .where(*where)
                .order_by(InvoiceFileRow.created_at.desc(), InvoiceFileRow.id)
                .limit(limit)
                .offset(offset)
            )
        ).all()
        cipher = await field_cipher(self._session)
        return [_file(row, cipher) for row in rows], int(total or 0)

    async def content(self, tenant_id: UUID, file_id: UUID) -> bytes | None:
        row = await self._session.scalar(
            select(InvoiceContentRow).where(
                InvoiceContentRow.tenant_id == tenant_id, InvoiceContentRow.file_id == file_id
            )
        )
        if row is None:
            return None
        cipher = await field_cipher(self._session)
        return cipher.open_bytes(bytes(row.sealed), place(CONTENT, "content", file_id))

    async def pages(self, tenant_id: UUID, file_id: UUID) -> builtins.list[InvoicePage]:
        rows = (
            await self._session.scalars(
                select(InvoicePageRow)
                .where(InvoicePageRow.tenant_id == tenant_id, InvoicePageRow.file_id == file_id)
                .order_by(InvoicePageRow.number)
            )
        ).all()
        return [_page(row) for row in rows]

    async def save_pages(self, tenant_id: UUID, pages: Sequence[InvoicePage]) -> None:
        for page in pages:
            await self._session.execute(
                update(InvoicePageRow)
                .where(
                    InvoicePageRow.tenant_id == tenant_id,
                    InvoicePageRow.file_id == page.file_id,
                    InvoicePageRow.number == page.number,
                )
                .values(
                    status=page.status,
                    bill_id=page.bill_id,
                    reason=page.reason,
                    by_user=page.by_user,
                    updated_at=page.updated_at,
                )
            )

    async def files_of_bill(self, tenant_id: UUID, bill_id: UUID) -> builtins.list[UUID]:
        rows = await self._session.scalars(
            select(InvoicePageRow.file_id)
            .where(InvoicePageRow.tenant_id == tenant_id, InvoicePageRow.bill_id == bill_id)
            .distinct()
        )
        return list(rows.all())

    # ---- notes and adjustments --------------------------------------------------------

    async def add_note(self, note: Note) -> None:
        cipher = await field_cipher(self._session)
        await self._add(
            NoteRow(
                id=note.id,
                tenant_id=note.tenant_id,
                kind=note.kind,
                record_id=note.record_id,
                text_sealed=cipher.seal(note.text, place(NOTES, "text", note.id)),
                at=note.at,
                by_user=note.by_user,
            )
        )

    async def notes(self, tenant_id: UUID, kind: NoteKind, record_id: UUID) -> builtins.list[Note]:
        rows = (
            await self._session.scalars(
                select(NoteRow)
                .where(
                    NoteRow.tenant_id == tenant_id,
                    NoteRow.kind == kind,
                    NoteRow.record_id == record_id,
                )
                .order_by(NoteRow.at.desc(), NoteRow.id)
            )
        ).all()
        cipher = await field_cipher(self._session)
        return [
            Note(
                id=row.id,
                tenant_id=row.tenant_id,
                kind=cast(NoteKind, row.kind),
                record_id=row.record_id,
                text=cipher.open(bytes(row.text_sealed), place(NOTES, "text", row.id)),
                at=row.at,
                by_user=row.by_user,
            )
            for row in rows
        ]

    async def add_adjustment(self, adjustment: Adjustment) -> None:
        cipher = await field_cipher(self._session)
        await self._add(
            AdjustmentRow(
                id=adjustment.id,
                tenant_id=adjustment.tenant_id,
                bill_id=adjustment.bill_id,
                line_id=adjustment.line_id,
                amount=adjustment.amount,
                reason=adjustment.reason,
                note_sealed=cipher.seal(adjustment.note, place(ADJUSTMENTS, "note", adjustment.id))
                if adjustment.note
                else None,
                at=adjustment.at,
                by_user=adjustment.by_user,
            )
        )

    async def adjustments(self, tenant_id: UUID, bill_id: UUID) -> builtins.list[Adjustment]:
        rows = (
            await self._session.scalars(
                select(AdjustmentRow)
                .where(AdjustmentRow.tenant_id == tenant_id, AdjustmentRow.bill_id == bill_id)
                .order_by(AdjustmentRow.at, AdjustmentRow.id)
            )
        ).all()
        cipher = await field_cipher(self._session)
        return [
            Adjustment(
                id=row.id,
                tenant_id=row.tenant_id,
                bill_id=row.bill_id,
                amount=row.amount,
                reason=row.reason,
                at=row.at,
                line_id=row.line_id,
                note=cipher.open(bytes(row.note_sealed), place(ADJUSTMENTS, "note", row.id))
                if row.note_sealed is not None
                else "",
                by_user=row.by_user,
            )
            for row in rows
        ]

    # ---- order links ------------------------------------------------------------------

    async def add_link(self, link: OrderLink) -> None:
        await self._add(
            OrderLinkRow(
                id=link.id,
                tenant_id=link.tenant_id,
                bill_id=link.bill_id,
                bill_line_id=link.bill_line_id,
                order_id=link.order_id,
                order_item_id=link.order_item_id,
                order_number=link.order_number,
                at=link.at,
                by_user=link.by_user,
            )
        )

    async def remove_link(self, tenant_id: UUID, link_id: UUID) -> OrderLink | None:
        row = await self._session.scalar(
            select(OrderLinkRow).where(
                OrderLinkRow.tenant_id == tenant_id, OrderLinkRow.id == link_id
            )
        )
        if row is None:
            return None
        found = _link(row)
        await self._session.execute(
            delete(OrderLinkRow).where(
                OrderLinkRow.tenant_id == tenant_id, OrderLinkRow.id == link_id
            )
        )
        return found

    async def links(self, tenant_id: UUID, bill_id: UUID) -> builtins.list[OrderLink]:
        rows = (
            await self._session.scalars(
                select(OrderLinkRow)
                .where(OrderLinkRow.tenant_id == tenant_id, OrderLinkRow.bill_id == bill_id)
                .order_by(OrderLinkRow.at, OrderLinkRow.id)
            )
        ).all()
        return [_link(row) for row in rows]

    async def links_of(self, tenant_id: UUID, bill_ids: Sequence[UUID]) -> builtins.list[OrderLink]:
        if not bill_ids:
            return []
        rows = (
            await self._session.scalars(
                select(OrderLinkRow)
                .where(
                    OrderLinkRow.tenant_id == tenant_id,
                    OrderLinkRow.bill_id.in_(list(bill_ids)),
                )
                .order_by(OrderLinkRow.at, OrderLinkRow.id)
            )
        ).all()
        return [_link(row) for row in rows]

    # ---- rules and duplicates ---------------------------------------------------------

    async def rules(self, tenant_id: UUID) -> InvoiceRules | None:
        row = await self._session.get(InvoiceRulesRow, tenant_id)
        if row is None:
            return None
        return InvoiceRules(
            tenant_id=row.tenant_id,
            required=frozenset(row.required),
            same_amount_check=row.same_amount_check,
            updated_at=row.updated_at,
            updated_by=row.updated_by,
        )

    async def save_rules(self, rules: InvoiceRules) -> None:
        values = {
            "required": sorted(rules.required),
            "same_amount_check": rules.same_amount_check,
            "updated_at": rules.updated_at,
            "updated_by": rules.updated_by,
        }
        await self._session.execute(
            insert(InvoiceRulesRow)
            .values(tenant_id=rules.tenant_id, **values)
            .on_conflict_do_update(index_elements=[InvoiceRulesRow.tenant_id], set_=values)
        )

    async def same_amount(
        self, tenant_id: UUID, vendor_id: UUID, bill_date: date, total: int
    ) -> builtins.list[str]:
        rows = await self._session.scalars(
            select(BillRow.invoice_number)
            .where(
                BillRow.tenant_id == tenant_id,
                BillRow.vendor_id == vendor_id,
                BillRow.bill_date == bill_date,
                BillRow.total == total,
                BillRow.status != "void",
            )
            .order_by(BillRow.created_at)
            .limit(5)
        )
        return list(rows.all())


def _link(row: OrderLinkRow) -> OrderLink:
    return OrderLink(
        id=row.id,
        tenant_id=row.tenant_id,
        bill_id=row.bill_id,
        bill_line_id=row.bill_line_id,
        order_id=row.order_id,
        at=row.at,
        order_item_id=row.order_item_id,
        order_number=row.order_number,
        by_user=row.by_user,
    )
