"""Intake's referral and document options in the tenant's database (t_0101): the options
row, what was noticed on each fax, receipt confirmations and the retention job's record."""

from __future__ import annotations

import builtins
from collections.abc import Sequence
from datetime import datetime
from typing import cast
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.intake.application.engine import Engine
from connect.modules.intake.application.ports import Rules
from connect.modules.intake.application.referral_ports import RetentionRun, TextLayer
from connect.modules.intake.application.referrals import RuleNpiLookup
from connect.modules.intake.domain.document_flags import DocumentFlags, flags_json, flags_of
from connect.modules.intake.domain.options import IntakeOptions, options_json, options_of
from connect.modules.intake.domain.receipts import Receipt, ReceiptState
from connect.modules.intake.infrastructure.models import IntakeCaseRow, IntakeFaxRow
from connect.modules.intake.infrastructure.page_cleanup import PillowPageCleaner
from connect.modules.intake.infrastructure.referral_models import (
    IntakeFaxFlagsRow,
    IntakeOptionsRow,
    IntakeReceiptRow,
    IntakeRetentionItemRow,
    IntakeRetentionRunRow,
)


class SqlOptions:
    """The `OptionsStore` port."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, tenant_id: UUID) -> IntakeOptions | None:
        row = await self._session.get(IntakeOptionsRow, tenant_id)
        if row is None:
            return None
        return options_of(row.data, updated_at=row.updated_at, updated_by=row.updated_by)

    async def save(
        self, tenant_id: UUID, options: IntakeOptions, *, at: datetime, by: UUID | None
    ) -> None:
        values = {"data": options_json(options), "updated_at": at, "updated_by": by}
        await self._session.execute(
            insert(IntakeOptionsRow)
            .values(tenant_id=tenant_id, created_at=at, **values)
            .on_conflict_do_update(index_elements=["tenant_id"], set_=values)
        )


class SqlFlags:
    """The `FlagStore` port."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, tenant_id: UUID, fax_id: UUID) -> DocumentFlags | None:
        row = await self._session.get(IntakeFaxFlagsRow, fax_id)
        if row is None or row.tenant_id != tenant_id:
            return None
        return flags_of(row.fax_id, row.data)

    async def many(self, tenant_id: UUID, fax_ids: Sequence[UUID]) -> dict[UUID, DocumentFlags]:
        if not fax_ids:
            return {}
        rows = await self._session.scalars(
            select(IntakeFaxFlagsRow).where(
                IntakeFaxFlagsRow.tenant_id == tenant_id,
                IntakeFaxFlagsRow.fax_id.in_(list(fax_ids)),
            )
        )
        return {row.fax_id: flags_of(row.fax_id, row.data) for row in rows}

    async def save(self, tenant_id: UUID, flags: DocumentFlags, *, at: datetime) -> None:
        values = {"data": flags_json(flags), "urgent": flags.urgent, "updated_at": at}
        await self._session.execute(
            insert(IntakeFaxFlagsRow)
            .values(fax_id=flags.fax_id, tenant_id=tenant_id, created_at=at, **values)
            .on_conflict_do_update(index_elements=["fax_id"], set_=values)
        )


def _receipt(row: IntakeReceiptRow) -> Receipt:
    return Receipt(
        id=row.id,
        tenant_id=row.tenant_id,
        fax_id=row.fax_id,
        to_number=row.to_number,
        words=row.words,
        reference=row.reference,
        created_at=row.created_at,
        state=cast(ReceiptState, row.state),
        sender_label=row.sender_label,
        decided_at=row.decided_at,
        decided_by=row.decided_by,
        sent_reference=row.sent_reference,
        problem=row.problem,
    )


class SqlReceipts:
    """The `ReceiptStore` port."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, receipt: Receipt) -> None:
        self._session.add(
            IntakeReceiptRow(
                id=receipt.id,
                tenant_id=receipt.tenant_id,
                fax_id=receipt.fax_id,
                to_number=receipt.to_number,
                words=receipt.words,
                reference=receipt.reference,
                sender_label=receipt.sender_label,
                state=receipt.state,
                created_at=receipt.created_at,
                decided_at=receipt.decided_at,
                decided_by=receipt.decided_by,
                sent_reference=receipt.sent_reference,
                problem=receipt.problem,
            )
        )
        await self._session.flush()

    async def get(self, tenant_id: UUID, receipt_id: UUID) -> Receipt | None:
        row = await self._session.get(IntakeReceiptRow, receipt_id)
        if row is None or row.tenant_id != tenant_id:
            return None
        return _receipt(row)

    async def save(self, receipt: Receipt) -> None:
        row = await self._session.get(IntakeReceiptRow, receipt.id)
        if row is None or row.tenant_id != receipt.tenant_id:
            return
        row.state = receipt.state
        row.decided_at = receipt.decided_at
        row.decided_by = receipt.decided_by
        row.sent_reference = receipt.sent_reference
        row.problem = receipt.problem
        await self._session.flush()

    async def for_fax(self, tenant_id: UUID, fax_id: UUID) -> Receipt | None:
        row = await self._session.scalar(
            select(IntakeReceiptRow).where(
                IntakeReceiptRow.tenant_id == tenant_id, IntakeReceiptRow.fax_id == fax_id
            )
        )
        return _receipt(row) if row is not None else None

    async def listed(
        self, tenant_id: UUID, *, state: str = "", limit: int = 100
    ) -> builtins.list[Receipt]:
        query = select(IntakeReceiptRow).where(IntakeReceiptRow.tenant_id == tenant_id)
        if state:
            query = query.where(IntakeReceiptRow.state == state)
        rows = await self._session.scalars(
            query.order_by(IntakeReceiptRow.created_at.desc()).limit(limit)
        )
        return [_receipt(row) for row in rows]


class SqlRetention:
    """The `RetentionStore` port."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    def _not_done(self, tenant_id: UUID, kind: str, column: object) -> object:
        return (
            ~select(IntakeRetentionItemRow.item_id)
            .where(
                IntakeRetentionItemRow.tenant_id == tenant_id,
                IntakeRetentionItemRow.kind == kind,
                IntakeRetentionItemRow.item_id == column,
            )
            .exists()
        )

    async def old_faxes(self, tenant_id: UUID, before: datetime, limit: int) -> builtins.list[UUID]:
        rows = await self._session.scalars(
            select(IntakeFaxRow.id)
            .where(
                IntakeFaxRow.tenant_id == tenant_id,
                IntakeFaxRow.received_at < before,
                self._not_done(tenant_id, "fax", IntakeFaxRow.id),  # type: ignore[arg-type]
            )
            .order_by(IntakeFaxRow.received_at)
            .limit(limit)
        )
        return list(rows)

    async def old_cases(self, tenant_id: UUID, before: datetime, limit: int) -> builtins.list[UUID]:
        rows = await self._session.scalars(
            select(IntakeCaseRow.id)
            .where(
                IntakeCaseRow.tenant_id == tenant_id,
                IntakeCaseRow.state.in_(("done", "closed")),
                IntakeCaseRow.updated_at < before,
                self._not_done(tenant_id, "order", IntakeCaseRow.id),  # type: ignore[arg-type]
            )
            .order_by(IntakeCaseRow.updated_at)
            .limit(limit)
        )
        return list(rows)

    async def done(self, tenant_id: UUID, kind: str, ids: Sequence[UUID]) -> set[UUID]:
        if not ids:
            return set()
        rows = await self._session.scalars(
            select(IntakeRetentionItemRow.item_id).where(
                IntakeRetentionItemRow.tenant_id == tenant_id,
                IntakeRetentionItemRow.kind == kind,
                IntakeRetentionItemRow.item_id.in_(list(ids)),
            )
        )
        return set(rows)

    async def mark(self, tenant_id: UUID, kind: str, item_id: UUID, run_id: UUID) -> None:
        await self._session.execute(
            insert(IntakeRetentionItemRow)
            .values(
                tenant_id=tenant_id,
                kind=kind,
                item_id=item_id,
                run_id=run_id,
                deleted_at=datetime.now().astimezone(),
            )
            .on_conflict_do_nothing()
        )

    async def add_run(self, run: RetentionRun) -> None:
        self._session.add(
            IntakeRetentionRunRow(
                id=run.id,
                tenant_id=run.tenant_id,
                at=run.at,
                by_user=run.by,
                faxes=run.faxes,
                orders=run.orders,
                fax_days=run.fax_days,
                case_days=run.case_days,
            )
        )
        await self._session.flush()

    async def runs(self, tenant_id: UUID, limit: int = 20) -> builtins.list[RetentionRun]:
        rows = await self._session.scalars(
            select(IntakeRetentionRunRow)
            .where(IntakeRetentionRunRow.tenant_id == tenant_id)
            .order_by(IntakeRetentionRunRow.at.desc())
            .limit(limit)
        )
        return [
            RetentionRun(
                id=row.id,
                tenant_id=row.tenant_id,
                at=row.at,
                by=row.by_user,
                faxes=row.faxes,
                orders=row.orders,
                fax_days=row.fax_days,
                case_days=row.case_days,
            )
            for row in rows
        ]


def wire_referrals(
    engine: Engine, session: AsyncSession, *, rules: Rules, text_layer: TextLayer | None = None
) -> None:
    """Intake's referral and document options on an engine, on the tenant's session: the
    options row, the flags of each fax, receipt drafts, a PDF's own text, the page clean-up
    and the approved NPI lookups. With no options row every option is off."""
    engine.options = SqlOptions(session)
    engine.flags = SqlFlags(session)
    engine.receipts = SqlReceipts(session)
    engine.text_layer = text_layer
    engine.cleaner = PillowPageCleaner()
    engine.npi_rules = RuleNpiLookup(rules)
