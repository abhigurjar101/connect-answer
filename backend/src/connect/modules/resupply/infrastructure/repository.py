"""Programs, enrolments, cycles and their history in the tenant's database.

A cycle's new address and insurance note are sealed, bound to "resupply_cycles". The
database refuses a second live cycle of one enrolment and a second enrolment of a contact
in a program that is not stopped; both are answered as a `ConflictError`.
"""

from __future__ import annotations

import builtins
from collections.abc import Collection, Sequence
from datetime import date, timedelta
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import delete, exists, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.resupply.application.ports import EnrolmentFilter, ResupplyCounts
from connect.modules.resupply.domain.cycles import (
    LIVE,
    Cycle,
    CycleItem,
    CycleMove,
    CycleStatus,
    cycle_status_of,
)
from connect.modules.resupply.domain.detail import detail_from_json, detail_to_json
from connect.modules.resupply.domain.enrolments import (
    Enrolment,
    EnrolmentItem,
    EnrolmentMove,
    EnrolmentStatus,
    enrolment_status_of,
)
from connect.modules.resupply.domain.primary import (
    PrimaryChange,
    PrimaryLine,
    PrimaryRole,
    primary_role_of,
)
from connect.modules.resupply.domain.programs import (
    Program,
    ProgramItem,
    RecordSource,
    item_role_of,
)
from connect.modules.resupply.infrastructure.models import (
    CycleItemRow,
    CycleMoveRow,
    CycleRow,
    EnrolmentItemRow,
    EnrolmentMoveRow,
    EnrolmentRow,
    PrimaryChangeRow,
    PrimaryRow,
    ProgramItemRow,
    ProgramRow,
)
from connect.platform.common.errors import ConflictError
from connect.platform.common.time import utcnow
from connect.platform.persistence.field_keys import field_cipher
from connect.platform.security.field_crypto import FieldCipher, place

SEALED_AT = "resupply_cycles"


def _source(value: str) -> RecordSource:
    return "legacy" if value == "legacy" else "person"


def _like(q: str) -> str:
    escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _program(row: ProgramRow, items: Sequence[ProgramItemRow]) -> Program:
    return Program(
        id=row.id,
        tenant_id=row.tenant_id,
        name=row.name,
        items=tuple(
            ProgramItem(
                code=i.code,
                label=i.label,
                every_days=i.every_days,
                quantity=i.quantity,
                max_quantity=i.max_quantity,
                bundle=i.bundle,
                role=item_role_of(i.role or ""),
            )
            for i in sorted(items, key=lambda i: i.position)
        ),
        created_at=row.created_at,
        updated_at=row.updated_at,
        order_type=row.order_type,
        lead_days=row.lead_days,
        attempts=row.attempts,
        attempt_gap_days=row.attempt_gap_days,
        not_now_days=row.not_now_days,
        requires_policy=row.requires_policy,
        active=row.active,
        created_by=row.created_by,
        updated_by=row.updated_by,
        source=_source(row.source),
        legacy_id=row.legacy_id,
    )


def _primary(row: PrimaryRow) -> PrimaryLine:
    return PrimaryLine(
        role=primary_role_of(row.role),
        code=row.code,
        product=row.product,
        size=row.size,
        set_at=row.set_at,
        set_by=row.set_by,
    )


def _enrolment(
    row: EnrolmentRow,
    items: Sequence[EnrolmentItemRow],
    primary: Sequence[PrimaryRow] = (),
) -> Enrolment:
    return Enrolment(
        id=row.id,
        tenant_id=row.tenant_id,
        program_id=row.program_id,
        contact_id=row.contact_id,
        status=enrolment_status_of(row.status),
        started_on=row.started_on,
        created_at=row.created_at,
        updated_at=row.updated_at,
        items=tuple(
            EnrolmentItem(code=i.code, not_before=i.not_before)
            for i in sorted(items, key=lambda i: i.position)
        ),
        order_id=row.order_id,
        branch_id=row.branch_id,
        status_reason=row.status_reason,
        next_due_on=row.next_due_on,
        created_by=row.created_by,
        updated_by=row.updated_by,
        source=_source(row.source),
        legacy_id=row.legacy_id,
        primary=tuple(_primary(p) for p in sorted(primary, key=lambda p: p.role)),
    )


def _cycle(row: CycleRow, items: Sequence[CycleItemRow], cipher: FieldCipher) -> Cycle:
    address = (
        cipher.open(bytes(row.new_address_sealed), place(SEALED_AT, "new_address", row.id))
        if row.new_address_sealed is not None
        else ""
    )
    note = (
        cipher.open(bytes(row.insurance_note_sealed), place(SEALED_AT, "insurance_note", row.id))
        if row.insurance_note_sealed is not None
        else ""
    )
    return Cycle(
        id=row.id,
        tenant_id=row.tenant_id,
        enrolment_id=row.enrolment_id,
        program_id=row.program_id,
        contact_id=row.contact_id,
        status=cycle_status_of(row.status),
        due_on=row.due_on,
        items=tuple(
            CycleItem(
                code=i.code,
                label=i.label,
                eligible_on=i.eligible_on,
                due_on=i.due_on,
                quantity=i.quantity,
                max_quantity=i.max_quantity,
                confirmed_quantity=i.confirmed_quantity,
                product=i.product,
            )
            for i in sorted(items, key=lambda i: i.position)
        ),
        created_at=row.created_at,
        updated_at=row.updated_at,
        branch_id=row.branch_id,
        attempts=row.attempts,
        last_attempt_at=row.last_attempt_at,
        escalated_at=row.escalated_at,
        confirmed_at=row.confirmed_at,
        confirmed_by="person"
        if row.confirmed_by == "person"
        else "contact"
        if row.confirmed_by == "contact"
        else None,
        confirmed_by_user=row.confirmed_by_user,
        confirmed_reference=row.confirmed_reference,
        address_changed=row.address_changed,
        new_address=address,
        insurance_changed=row.insurance_changed,
        insurance_note=note,
        order_id=row.order_id,
        next_on=row.next_on,
        outcome_reason=row.outcome_reason,
        review_reason=row.review_reason,
        source=_source(row.source),
        legacy_id=row.legacy_id,
        owner_id=row.owner_id,
        assignee_id=row.assignee_id,
        detail=detail_from_json(row.order_detail),
    )


def _cycle_values(cycle: Cycle, cipher: FieldCipher) -> dict[str, Any]:
    return {
        "status": cycle.status,
        "due_on": cycle.due_on,
        "branch_id": cycle.branch_id,
        "attempts": cycle.attempts,
        "last_attempt_at": cycle.last_attempt_at,
        "escalated_at": cycle.escalated_at,
        "confirmed_at": cycle.confirmed_at,
        "confirmed_by": cycle.confirmed_by,
        "confirmed_by_user": cycle.confirmed_by_user,
        "confirmed_reference": cycle.confirmed_reference,
        "address_changed": cycle.address_changed,
        "new_address_sealed": cipher.seal(
            cycle.new_address, place(SEALED_AT, "new_address", cycle.id)
        )
        if cycle.new_address
        else None,
        "insurance_changed": cycle.insurance_changed,
        "insurance_note_sealed": cipher.seal(
            cycle.insurance_note, place(SEALED_AT, "insurance_note", cycle.id)
        )
        if cycle.insurance_note
        else None,
        "order_id": cycle.order_id,
        "next_on": cycle.next_on,
        "outcome_reason": cycle.outcome_reason,
        "review_reason": cycle.review_reason,
        "updated_at": cycle.updated_at,
        "owner_id": cycle.owner_id,
        "assignee_id": cycle.assignee_id,
        "order_detail": detail_to_json(cycle.detail),
    }


class SqlResupplyStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def _cipher(self) -> FieldCipher:
        return await field_cipher(self._session)

    async def _guarded(self, *rows: Any, conflict: dict[str, str]) -> None:
        """Add the rows in a savepoint; a unique index the database holds is answered as a
        conflict, and the transaction stays usable."""
        await self._session.flush()
        try:
            async with self._session.begin_nested():
                for row in rows:
                    self._session.add(row)
                    await self._session.flush()
        except IntegrityError as error:
            said = str(error.orig)
            for name, message in conflict.items():
                if name in said:
                    raise ConflictError(message) from error
            raise

    # ---- programs -----------------------------------------------------------------------

    def _program_items(self, program: Program) -> list[ProgramItemRow]:
        return [
            ProgramItemRow(
                program_id=program.id,
                code=item.code,
                tenant_id=program.tenant_id,
                position=index,
                label=item.label,
                every_days=item.every_days,
                quantity=item.quantity,
                max_quantity=item.max_quantity,
                bundle=item.bundle,
                role=item.role,
            )
            for index, item in enumerate(program.items)
        ]

    async def add_program(self, program: Program) -> None:
        self._session.add(
            ProgramRow(
                id=program.id,
                tenant_id=program.tenant_id,
                name=program.name,
                order_type=program.order_type,
                lead_days=program.lead_days,
                attempts=program.attempts,
                attempt_gap_days=program.attempt_gap_days,
                not_now_days=program.not_now_days,
                requires_policy=program.requires_policy,
                active=program.active,
                created_at=program.created_at,
                updated_at=program.updated_at,
                created_by=program.created_by,
                updated_by=program.updated_by,
                source=program.source,
                legacy_id=program.legacy_id,
            )
        )
        await self._session.flush()
        self._session.add_all(self._program_items(program))
        await self._session.flush()

    async def _program_rows(self, rows: Sequence[ProgramRow]) -> list[Program]:
        if not rows:
            return []
        items = list(
            await self._session.scalars(
                select(ProgramItemRow).where(ProgramItemRow.program_id.in_([r.id for r in rows]))
            )
        )
        return [_program(row, [i for i in items if i.program_id == row.id]) for row in rows]

    async def get_program(self, tenant_id: UUID, program_id: UUID) -> Program | None:
        row = await self._session.scalar(
            select(ProgramRow)
            .where(ProgramRow.id == program_id, ProgramRow.tenant_id == tenant_id)
            .execution_options(populate_existing=True)
        )
        if row is None:
            return None
        return (await self._program_rows([row]))[0]

    async def save_program(self, program: Program) -> None:
        await self._session.execute(
            update(ProgramRow)
            .where(ProgramRow.id == program.id, ProgramRow.tenant_id == program.tenant_id)
            .values(
                name=program.name,
                order_type=program.order_type,
                lead_days=program.lead_days,
                attempts=program.attempts,
                attempt_gap_days=program.attempt_gap_days,
                not_now_days=program.not_now_days,
                requires_policy=program.requires_policy,
                active=program.active,
                updated_at=program.updated_at,
                updated_by=program.updated_by,
            )
        )
        await self._session.execute(
            delete(ProgramItemRow).where(ProgramItemRow.program_id == program.id)
        )
        await self._session.flush()
        self._session.add_all(self._program_items(program))
        await self._session.flush()

    async def programs(
        self, tenant_id: UUID, *, q: str, active_only: bool, limit: int, offset: int
    ) -> tuple[builtins.list[Program], int]:
        where: list[Any] = [ProgramRow.tenant_id == tenant_id]
        if active_only:
            where.append(ProgramRow.active.is_(True))
        if q:
            pattern = _like(q)
            where.append(
                or_(
                    ProgramRow.name.ilike(pattern, escape="\\"),
                    exists().where(
                        ProgramItemRow.program_id == ProgramRow.id,
                        or_(
                            ProgramItemRow.code.ilike(pattern, escape="\\"),
                            ProgramItemRow.label.ilike(pattern, escape="\\"),
                        ),
                    ),
                )
            )
        total = await self._session.scalar(
            select(func.count()).select_from(ProgramRow).where(*where)
        )
        rows = list(
            await self._session.scalars(
                select(ProgramRow)
                .where(*where)
                .order_by(ProgramRow.name, ProgramRow.id)
                .limit(limit)
                .offset(offset)
            )
        )
        return await self._program_rows(rows), int(total or 0)

    # ---- enrolments ---------------------------------------------------------------------

    def _enrolment_items(self, enrolment: Enrolment) -> list[EnrolmentItemRow]:
        return [
            EnrolmentItemRow(
                enrolment_id=enrolment.id,
                code=item.code,
                tenant_id=enrolment.tenant_id,
                position=index,
                not_before=item.not_before,
            )
            for index, item in enumerate(enrolment.items)
        ]

    async def add_enrolment(self, enrolment: Enrolment) -> None:
        await self._guarded(
            EnrolmentRow(
                id=enrolment.id,
                tenant_id=enrolment.tenant_id,
                program_id=enrolment.program_id,
                contact_id=enrolment.contact_id,
                order_id=enrolment.order_id,
                branch_id=enrolment.branch_id,
                status=enrolment.status,
                status_reason=enrolment.status_reason,
                started_on=enrolment.started_on,
                next_due_on=enrolment.next_due_on,
                created_at=enrolment.created_at,
                updated_at=enrolment.updated_at,
                created_by=enrolment.created_by,
                updated_by=enrolment.updated_by,
                source=enrolment.source,
                legacy_id=enrolment.legacy_id,
            ),
            *self._enrolment_items(enrolment),
            conflict={
                "resupply_enrolments_one_per_program": "the contact is already enrolled in"
                " this program"
            },
        )

    async def _enrolment_rows(self, rows: Sequence[EnrolmentRow]) -> list[Enrolment]:
        if not rows:
            return []
        items = list(
            await self._session.scalars(
                select(EnrolmentItemRow).where(
                    EnrolmentItemRow.enrolment_id.in_([r.id for r in rows])
                )
            )
        )
        ids = [r.id for r in rows]
        primary = list(
            await self._session.scalars(
                select(PrimaryRow)
                .where(PrimaryRow.enrolment_id.in_(ids))
                .execution_options(populate_existing=True)
            )
        )
        return [
            _enrolment(
                row,
                [i for i in items if i.enrolment_id == row.id],
                [p for p in primary if p.enrolment_id == row.id],
            )
            for row in rows
        ]

    async def get_enrolment(self, tenant_id: UUID, enrolment_id: UUID) -> Enrolment | None:
        row = await self._session.scalar(
            select(EnrolmentRow)
            .where(EnrolmentRow.id == enrolment_id, EnrolmentRow.tenant_id == tenant_id)
            .execution_options(populate_existing=True)
        )
        return (await self._enrolment_rows([row]))[0] if row is not None else None

    async def lock_enrolment(self, tenant_id: UUID, enrolment_id: UUID) -> Enrolment | None:
        row = await self._session.scalar(
            select(EnrolmentRow)
            .where(EnrolmentRow.id == enrolment_id, EnrolmentRow.tenant_id == tenant_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return (await self._enrolment_rows([row]))[0] if row is not None else None

    async def save_enrolment(self, enrolment: Enrolment) -> None:
        await self._session.execute(
            update(EnrolmentRow)
            .where(EnrolmentRow.id == enrolment.id, EnrolmentRow.tenant_id == enrolment.tenant_id)
            .values(
                status=enrolment.status,
                status_reason=enrolment.status_reason,
                branch_id=enrolment.branch_id,
                next_due_on=enrolment.next_due_on,
                updated_at=enrolment.updated_at,
                updated_by=enrolment.updated_by,
            )
        )
        for index, item in enumerate(enrolment.items):
            await self._session.execute(
                update(EnrolmentItemRow)
                .where(
                    EnrolmentItemRow.enrolment_id == enrolment.id,
                    EnrolmentItemRow.code == item.code,
                )
                .values(position=index, not_before=item.not_before)
            )

    async def enrolments(
        self,
        tenant_id: UUID,
        *,
        q: str,
        statuses: Collection[EnrolmentStatus],
        program_id: UUID | None,
        contact_id: UUID | None,
        due_from: date | None,
        due_to: date | None,
        limit: int,
        offset: int,
    ) -> tuple[builtins.list[Enrolment], int]:
        where: list[Any] = [EnrolmentRow.tenant_id == tenant_id]
        if statuses:
            where.append(EnrolmentRow.status.in_(list(statuses)))
        if program_id is not None:
            where.append(EnrolmentRow.program_id == program_id)
        if contact_id is not None:
            where.append(EnrolmentRow.contact_id == contact_id)
        if due_from is not None:
            where.append(EnrolmentRow.next_due_on >= due_from)
        if due_to is not None:
            where.append(EnrolmentRow.next_due_on <= due_to)
        if q:
            pattern = _like(q)
            where.append(
                or_(
                    exists().where(
                        ProgramRow.id == EnrolmentRow.program_id,
                        ProgramRow.name.ilike(pattern, escape="\\"),
                    ),
                    exists().where(
                        EnrolmentItemRow.enrolment_id == EnrolmentRow.id,
                        EnrolmentItemRow.code.ilike(pattern, escape="\\"),
                    ),
                )
            )
        total = await self._session.scalar(
            select(func.count()).select_from(EnrolmentRow).where(*where)
        )
        rows = list(
            await self._session.scalars(
                select(EnrolmentRow)
                .where(*where)
                .order_by(
                    EnrolmentRow.next_due_on.asc().nulls_last(),
                    EnrolmentRow.created_at,
                    EnrolmentRow.id,
                )
                .limit(limit)
                .offset(offset)
            )
        )
        return await self._enrolment_rows(rows), int(total or 0)

    async def active_enrolments(self, tenant_id: UUID) -> builtins.list[Enrolment]:
        rows = list(
            await self._session.scalars(
                select(EnrolmentRow)
                .where(
                    EnrolmentRow.tenant_id == tenant_id,
                    EnrolmentRow.status.in_(["active", "paused"]),
                )
                .order_by(EnrolmentRow.created_at, EnrolmentRow.id)
            )
        )
        return await self._enrolment_rows(rows)

    async def of_order(self, tenant_id: UUID, order_id: UUID) -> builtins.list[Enrolment]:
        rows = list(
            await self._session.scalars(
                select(EnrolmentRow).where(
                    EnrolmentRow.tenant_id == tenant_id, EnrolmentRow.order_id == order_id
                )
            )
        )
        return await self._enrolment_rows(rows)

    async def add_enrolment_move(self, move: EnrolmentMove) -> None:
        self._session.add(
            EnrolmentMoveRow(
                id=move.id,
                tenant_id=move.tenant_id,
                enrolment_id=move.enrolment_id,
                at=move.at,
                from_status=move.from_status,
                to_status=move.to_status,
                origin=move.origin,
                by_user=move.by_user,
                reason=move.reason,
            )
        )
        await self._session.flush()

    async def enrolment_moves(
        self, tenant_id: UUID, enrolment_id: UUID
    ) -> builtins.list[EnrolmentMove]:
        rows = await self._session.scalars(
            select(EnrolmentMoveRow)
            .where(
                EnrolmentMoveRow.tenant_id == tenant_id,
                EnrolmentMoveRow.enrolment_id == enrolment_id,
            )
            .order_by(EnrolmentMoveRow.at, EnrolmentMoveRow.seq)
        )
        return [
            EnrolmentMove(
                id=row.id,
                tenant_id=row.tenant_id,
                enrolment_id=row.enrolment_id,
                from_status=enrolment_status_of(row.from_status) if row.from_status else None,
                to_status=enrolment_status_of(row.to_status),
                at=row.at,
                origin="system" if row.origin == "system" else "person",
                by_user=row.by_user,
                reason=row.reason,
            )
            for row in rows
        ]

    # ---- cycles -------------------------------------------------------------------------

    def _cycle_items(self, cycle: Cycle) -> list[CycleItemRow]:
        return [
            CycleItemRow(
                cycle_id=cycle.id,
                code=item.code,
                tenant_id=cycle.tenant_id,
                position=index,
                label=item.label,
                eligible_on=item.eligible_on,
                due_on=item.due_on,
                quantity=item.quantity,
                max_quantity=item.max_quantity,
                confirmed_quantity=item.confirmed_quantity,
                product=item.product,
            )
            for index, item in enumerate(cycle.items)
        ]

    async def add_cycle(self, cycle: Cycle) -> None:
        cipher = await self._cipher()
        values = _cycle_values(cycle, cipher)
        await self._guarded(
            CycleRow(
                id=cycle.id,
                tenant_id=cycle.tenant_id,
                enrolment_id=cycle.enrolment_id,
                program_id=cycle.program_id,
                contact_id=cycle.contact_id,
                created_at=cycle.created_at,
                source=cycle.source,
                legacy_id=cycle.legacy_id,
                **values,
            ),
            *self._cycle_items(cycle),
            conflict={"resupply_cycles_one_live": "the enrolment already has a cycle in hand"},
        )

    async def _cycle_rows(self, rows: Sequence[CycleRow]) -> list[Cycle]:
        if not rows:
            return []
        cipher = await self._cipher()
        items = list(
            await self._session.scalars(
                select(CycleItemRow).where(CycleItemRow.cycle_id.in_([r.id for r in rows]))
            )
        )
        return [_cycle(row, [i for i in items if i.cycle_id == row.id], cipher) for row in rows]

    async def get_cycle(self, tenant_id: UUID, cycle_id: UUID) -> Cycle | None:
        row = await self._session.scalar(
            select(CycleRow)
            .where(CycleRow.id == cycle_id, CycleRow.tenant_id == tenant_id)
            .execution_options(populate_existing=True)
        )
        return (await self._cycle_rows([row]))[0] if row is not None else None

    async def lock_cycle(self, tenant_id: UUID, cycle_id: UUID) -> Cycle | None:
        row = await self._session.scalar(
            select(CycleRow)
            .where(CycleRow.id == cycle_id, CycleRow.tenant_id == tenant_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return (await self._cycle_rows([row]))[0] if row is not None else None

    async def save_cycle(self, cycle: Cycle) -> None:
        cipher = await self._cipher()
        await self._session.execute(
            update(CycleRow)
            .where(CycleRow.id == cycle.id, CycleRow.tenant_id == cycle.tenant_id)
            .values(**_cycle_values(cycle, cipher))
        )
        kept = set(
            await self._session.scalars(
                select(CycleItemRow.code).where(CycleItemRow.cycle_id == cycle.id)
            )
        )
        for row in self._cycle_items(cycle):
            if row.code not in kept:
                # A product a person added to the cycle (the old "Add Product").
                self._session.add(row)
                continue
            await self._session.execute(
                update(CycleItemRow)
                .where(CycleItemRow.cycle_id == cycle.id, CycleItemRow.code == row.code)
                .values(confirmed_quantity=row.confirmed_quantity)
            )
        await self._session.flush()

    async def cycles(
        self,
        tenant_id: UUID,
        *,
        q: str,
        statuses: Collection[CycleStatus],
        enrolment_id: UUID | None,
        contact_id: UUID | None,
        due_from: date | None,
        due_to: date | None,
        limit: int,
        offset: int,
    ) -> tuple[builtins.list[Cycle], int]:
        where: list[Any] = [CycleRow.tenant_id == tenant_id]
        if statuses:
            where.append(CycleRow.status.in_(list(statuses)))
        if enrolment_id is not None:
            where.append(CycleRow.enrolment_id == enrolment_id)
        if contact_id is not None:
            where.append(CycleRow.contact_id == contact_id)
        if due_from is not None:
            where.append(CycleRow.due_on >= due_from)
        if due_to is not None:
            where.append(CycleRow.due_on <= due_to)
        if q:
            pattern = _like(q)
            where.append(
                or_(
                    exists().where(
                        ProgramRow.id == CycleRow.program_id,
                        ProgramRow.name.ilike(pattern, escape="\\"),
                    ),
                    exists().where(
                        CycleItemRow.cycle_id == CycleRow.id,
                        or_(
                            CycleItemRow.code.ilike(pattern, escape="\\"),
                            CycleItemRow.label.ilike(pattern, escape="\\"),
                        ),
                    ),
                )
            )
        total = await self._session.scalar(select(func.count()).select_from(CycleRow).where(*where))
        rows = list(
            await self._session.scalars(
                select(CycleRow)
                .where(*where)
                .order_by(CycleRow.due_on, CycleRow.created_at, CycleRow.id)
                .limit(limit)
                .offset(offset)
            )
        )
        return await self._cycle_rows(rows), int(total or 0)

    async def live_cycle(self, tenant_id: UUID, enrolment_id: UUID) -> Cycle | None:
        row = await self._session.scalar(
            select(CycleRow).where(
                CycleRow.tenant_id == tenant_id,
                CycleRow.enrolment_id == enrolment_id,
                CycleRow.status.in_(list(LIVE)),
            )
        )
        return (await self._cycle_rows([row]))[0] if row is not None else None

    async def asking(self, tenant_id: UUID) -> builtins.list[Cycle]:
        rows = list(
            await self._session.scalars(
                select(CycleRow)
                .where(CycleRow.tenant_id == tenant_id, CycleRow.status.in_(["open", "asking"]))
                .order_by(CycleRow.due_on, CycleRow.id)
            )
        )
        return await self._cycle_rows(rows)

    async def add_cycle_move(self, move: CycleMove) -> None:
        self._session.add(
            CycleMoveRow(
                id=move.id,
                tenant_id=move.tenant_id,
                cycle_id=move.cycle_id,
                at=move.at,
                from_status=move.from_status,
                to_status=move.to_status,
                origin=move.origin,
                by_user=move.by_user,
                reason=move.reason,
            )
        )
        await self._session.flush()

    async def cycle_moves(self, tenant_id: UUID, cycle_id: UUID) -> builtins.list[CycleMove]:
        rows = await self._session.scalars(
            select(CycleMoveRow)
            .where(CycleMoveRow.tenant_id == tenant_id, CycleMoveRow.cycle_id == cycle_id)
            .order_by(CycleMoveRow.at, CycleMoveRow.seq)
        )
        return [
            CycleMove(
                id=row.id,
                tenant_id=row.tenant_id,
                cycle_id=row.cycle_id,
                from_status=cycle_status_of(row.from_status) if row.from_status else None,
                to_status=cycle_status_of(row.to_status),
                at=row.at,
                origin="person"
                if row.origin == "person"
                else "contact"
                if row.origin == "contact"
                else "system",
                by_user=row.by_user,
                reason=row.reason,
            )
            for row in rows
        ]

    async def counts(self, tenant_id: UUID, today: date) -> ResupplyCounts:
        cycles = await self._session.execute(
            select(CycleRow.status, func.count())
            .where(CycleRow.tenant_id == tenant_id)
            .group_by(CycleRow.status)
        )
        enrolments = await self._session.execute(
            select(EnrolmentRow.status, func.count())
            .where(EnrolmentRow.tenant_id == tenant_id)
            .group_by(EnrolmentRow.status)
        )

        async def due_by(day: date) -> int:
            found = await self._session.scalar(
                select(func.count())
                .select_from(EnrolmentRow)
                .where(
                    EnrolmentRow.tenant_id == tenant_id,
                    EnrolmentRow.status == "active",
                    EnrolmentRow.next_due_on.is_not(None),
                    EnrolmentRow.next_due_on <= day,
                )
            )
            return int(found or 0)

        waiting = await self._session.execute(
            select(
                func.count(),
                func.count().filter(CycleRow.review_reason != ""),
            ).where(
                CycleRow.tenant_id == tenant_id,
                CycleRow.status == "confirmed",
                CycleRow.order_id.is_(None),
            )
        )
        waiting_order, review = waiting.one()
        return ResupplyCounts(
            cycles={str(status): int(count) for status, count in cycles},
            enrolments={str(status): int(count) for status, count in enrolments},
            due_week=await due_by(today + timedelta(days=7)),
            due_month=await due_by(today + timedelta(days=30)),
            waiting_order=int(waiting_order or 0),
            review=int(review or 0),
        )

    # ---- the primary mask and tubing ----------------------------------------------------

    async def save_primary(
        self, tenant_id: UUID, enrolment_id: UUID, role: PrimaryRole, line: PrimaryLine | None
    ) -> None:
        await self._session.execute(
            delete(PrimaryRow).where(
                PrimaryRow.tenant_id == tenant_id,
                PrimaryRow.enrolment_id == enrolment_id,
                PrimaryRow.role == role,
            )
        )
        if line is not None:
            self._session.add(
                PrimaryRow(
                    enrolment_id=enrolment_id,
                    role=role,
                    tenant_id=tenant_id,
                    code=line.code,
                    product=line.product,
                    size=line.size,
                    set_at=line.set_at or utcnow(),
                    set_by=line.set_by,
                )
            )
        await self._session.flush()

    async def add_primary_change(self, change: PrimaryChange) -> None:
        before, after = change.before, change.after
        self._session.add(
            PrimaryChangeRow(
                id=change.id,
                tenant_id=change.tenant_id,
                enrolment_id=change.enrolment_id,
                role=change.role,
                from_code=before.code if before else "",
                from_product=before.product if before else "",
                from_size=before.size if before else "",
                to_code=after.code if after else "",
                to_product=after.product if after else "",
                to_size=after.size if after else "",
                at=change.at,
                by_user=change.by_user,
                reason=change.reason,
            )
        )
        await self._session.flush()

    async def primary_changes(
        self, tenant_id: UUID, enrolment_id: UUID
    ) -> builtins.list[PrimaryChange]:
        rows = await self._session.scalars(
            select(PrimaryChangeRow)
            .where(
                PrimaryChangeRow.tenant_id == tenant_id,
                PrimaryChangeRow.enrolment_id == enrolment_id,
            )
            .order_by(PrimaryChangeRow.at, PrimaryChangeRow.seq)
        )

        def line(role: PrimaryRole, code: str, product: str, size: str) -> PrimaryLine | None:
            return PrimaryLine(role=role, code=code, product=product, size=size) if code else None

        found: builtins.list[PrimaryChange] = []
        for row in rows:
            role = primary_role_of(row.role)
            found.append(
                PrimaryChange(
                    id=row.id,
                    tenant_id=row.tenant_id,
                    enrolment_id=row.enrolment_id,
                    role=role,
                    at=row.at,
                    before=line(role, row.from_code, row.from_product, row.from_size),
                    after=line(role, row.to_code, row.to_product, row.to_size),
                    by_user=row.by_user,
                    reason=row.reason,
                )
            )
        return found

    # ---- an audience from a filter ------------------------------------------------------

    async def matching(
        self, tenant_id: UUID, where: EnrolmentFilter, *, limit: int
    ) -> builtins.list[Enrolment]:
        clauses: list[Any] = [EnrolmentRow.tenant_id == tenant_id]
        if where.statuses:
            clauses.append(EnrolmentRow.status.in_(list(where.statuses)))
        if where.program_id is not None:
            clauses.append(EnrolmentRow.program_id == where.program_id)
        if where.branch_id is not None:
            clauses.append(EnrolmentRow.branch_id == where.branch_id)
        if where.due_from is not None:
            clauses.append(EnrolmentRow.next_due_on >= where.due_from)
        if where.due_to is not None:
            clauses.append(EnrolmentRow.next_due_on <= where.due_to)
        if where.code:
            clauses.append(
                exists().where(
                    EnrolmentItemRow.enrolment_id == EnrolmentRow.id,
                    EnrolmentItemRow.code == where.code,
                )
            )
        if where.q:
            pattern = _like(where.q)
            clauses.append(
                or_(
                    exists().where(
                        ProgramRow.id == EnrolmentRow.program_id,
                        ProgramRow.name.ilike(pattern, escape="\\"),
                    ),
                    exists().where(
                        EnrolmentItemRow.enrolment_id == EnrolmentRow.id,
                        EnrolmentItemRow.code.ilike(pattern, escape="\\"),
                    ),
                )
            )
        rows = list(
            await self._session.scalars(
                select(EnrolmentRow)
                .where(*clauses)
                .order_by(
                    EnrolmentRow.next_due_on.asc().nulls_last(),
                    EnrolmentRow.created_at,
                    EnrolmentRow.id,
                )
                .limit(limit)
            )
        )
        return await self._enrolment_rows(rows)

    async def repoint_contact(self, tenant_id: UUID, from_id: UUID, to_id: UUID) -> None:
        """A program both contacts are enrolled in keeps the kept contact's enrolment; the
        merged one's stops, with a history line, before the rest follow."""
        kept = set(
            await self._session.scalars(
                select(EnrolmentRow.program_id).where(
                    EnrolmentRow.tenant_id == tenant_id,
                    EnrolmentRow.contact_id == to_id,
                    EnrolmentRow.status != "stopped",
                )
            )
        )
        twins = list(
            await self._session.scalars(
                select(EnrolmentRow).where(
                    EnrolmentRow.tenant_id == tenant_id,
                    EnrolmentRow.contact_id == from_id,
                    EnrolmentRow.status != "stopped",
                    EnrolmentRow.program_id.in_(list(kept)),
                )
            )
        )
        now = utcnow()
        reason = "merged into the kept contact, who is enrolled in this program"
        for twin in twins:
            live = await self._session.scalars(
                select(CycleRow).where(
                    CycleRow.tenant_id == tenant_id,
                    CycleRow.enrolment_id == twin.id,
                    CycleRow.status.in_(list(LIVE)),
                )
            )
            for cycle in live:
                self._session.add(
                    CycleMoveRow(
                        id=uuid4(),
                        tenant_id=tenant_id,
                        cycle_id=cycle.id,
                        at=now,
                        from_status=cycle.status,
                        to_status="cancelled",
                        origin="system",
                        reason=reason,
                    )
                )
                cycle.status = "cancelled"
                cycle.outcome_reason = reason
                cycle.updated_at = now
            self._session.add(
                EnrolmentMoveRow(
                    id=uuid4(),
                    tenant_id=tenant_id,
                    enrolment_id=twin.id,
                    at=now,
                    from_status=twin.status,
                    to_status="stopped",
                    origin="system",
                    reason=reason,
                )
            )
            twin.status = "stopped"
            twin.status_reason = reason
            twin.updated_at = now
        await self._session.flush()
        await self._session.execute(
            update(EnrolmentRow)
            .where(EnrolmentRow.tenant_id == tenant_id, EnrolmentRow.contact_id == from_id)
            .values(contact_id=to_id)
        )
        await self._session.execute(
            update(CycleRow)
            .where(CycleRow.tenant_id == tenant_id, CycleRow.contact_id == from_id)
            .values(contact_id=to_id)
        )
