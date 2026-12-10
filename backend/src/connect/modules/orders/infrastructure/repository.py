"""A client's orders, their items, status history and check settings in the tenant's
database.

Moved from Intake's store in wave 1, step 8. The medical part is sealed, bound to
"intake_orders", where orders were first sealed, so every order sealed before the move
opens unchanged. Before the move it kept each item's diagnoses and notes as a list, in the
items' order; an order saved since keeps them by item id. An order saved before Intake
sealed anything keeps them, and its details, in the plain columns `items_before_seal` and
`details_before_seal`; its next save seals them and empties those columns.
"""

from __future__ import annotations

import builtins
import json
from collections.abc import Mapping, Sequence
from typing import Any, cast
from uuid import UUID

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.orders.application.ports import OrderFilter
from connect.modules.orders.domain.checks import CheckSetting, CheckSettings, severity_of
from connect.modules.orders.domain.orders import (
    Item,
    MedicalLine,
    MedicalPart,
    Order,
    OrderSource,
    StatusMove,
    approval_of,
    made_from_of,
    purpose_of,
    status_of,
)
from connect.modules.orders.domain.paperwork import PaperMedical
from connect.modules.orders.infrastructure.models import (
    CheckSettingsRow,
    OrderCounterRow,
    OrderItemRow,
    OrderPolicyRow,
    OrderRow,
    StatusMoveRow,
)
from connect.platform.persistence.field_keys import field_cipher
from connect.platform.security.field_crypto import FieldCipher, place

_SEALED_AT = "intake_orders"
"""Where orders were first sealed. Kept so that every order sealed before the move opens."""
_SEALED_AS = "private"

_PREFIX = "ORD"
"""The order number series, which carries on from Intake's (t_0025)."""


def _escaped(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _source(value: str) -> OrderSource:
    for source in ("intake", "resupply", "compliance", "legacy"):
        if source == value:
            return source
    return "person"


def _item(row: OrderItemRow) -> Item:
    return Item(
        id=row.id,
        code=row.code,
        quantity=row.quantity,
        charge_cents=row.charge_cents,
        authorization_required=row.authorization_required,
        price_type=row.price_type,
        modifiers=tuple(str(m) for m in row.modifiers),
    )


def _line_of(item: Item, data: Mapping[str, Any]) -> MedicalLine:
    return MedicalLine(
        item_id=item.id,
        diagnoses=tuple(str(code) for code in cast(Sequence[Any], data.get("diagnoses") or ())),
        notes=str(data.get("notes") or ""),
    )


def medical_of(row: OrderRow, items: Sequence[Item], cipher: FieldCipher) -> MedicalPart:
    """The medical part of an order, from any of the three ways it has been kept."""
    if row.medical_sealed is None:
        before = list(row.items_before_seal or [])
        lines = tuple(
            _line_of(item, before[index]) for index, item in enumerate(items) if index < len(before)
        )
        return MedicalPart(lines=lines, details=dict(row.details_before_seal or {}))
    data = cast(
        dict[str, Any],
        json.loads(cipher.open(bytes(row.medical_sealed), place(_SEALED_AT, _SEALED_AS, row.id))),
    )
    details = cast(dict[str, Any], data.get("details") or {})
    if "lines" in data:
        by_item = {
            str(line.get("item")): line for line in cast(list[dict[str, Any]], data["lines"])
        }
        lines = tuple(
            _line_of(item, by_item[str(item.id)]) for item in items if str(item.id) in by_item
        )
        papers = {
            str(key): PaperMedical(
                diagnoses=tuple(str(c) for c in cast(list[Any], value.get("diagnoses") or [])),
                answers={
                    str(q): str(a)
                    for q, a in cast(dict[str, Any], value.get("answers") or {}).items()
                },
            )
            for key, value in cast(dict[str, dict[str, Any]], data.get("papers") or {}).items()
        }
        return MedicalPart(
            lines=lines,
            necessity=str(data.get("necessity") or ""),
            details=details,
            papers=papers,
        )
    # Sealed by Intake before the move: one entry per item, in the items' order.
    listed = cast(list[dict[str, Any]], data.get("items") or [])
    lines = tuple(
        _line_of(item, listed[index]) for index, item in enumerate(items) if index < len(listed)
    )
    return MedicalPart(lines=lines, details=details)


def seal_medical(order: Order, cipher: FieldCipher) -> bytes:
    data = {
        "lines": [
            {"item": str(line.item_id), "diagnoses": list(line.diagnoses), "notes": line.notes}
            for line in order.medical.lines
        ],
        "necessity": order.medical.necessity,
        "details": dict(order.medical.details),
        "papers": {
            key: {"diagnoses": list(paper.diagnoses), "answers": dict(paper.answers)}
            for key, paper in order.medical.papers.items()
        },
    }
    return cipher.seal(json.dumps(data), place(_SEALED_AT, _SEALED_AS, order.id))


def order_of(row: OrderRow, items: Sequence[Item], cipher: FieldCipher) -> Order:
    return Order(
        id=row.id,
        tenant_id=row.tenant_id,
        contact_id=row.contact_id,
        number=row.number,
        status=status_of(row.status),
        created_at=row.created_at,
        updated_at=row.updated_at,
        items=tuple(items),
        order_type=row.order_type,
        branch_id=row.branch_id,
        order_date=row.order_date,
        needed_date=row.needed_date,
        self_pay=row.self_pay,
        prescriber_name=row.prescriber_name,
        prescriber_npi=row.prescriber_npi,
        external_id=row.external_id,
        status_changed_at=row.status_changed_at,
        created_by=row.created_by,
        updated_by=row.updated_by,
        source=_source(row.source),
        legacy_id=row.legacy_id,
        medical=medical_of(row, items, cipher),
        assignee_id=row.assignee_id,
        purpose=purpose_of(row.purpose),
        from_order_id=row.from_order_id,
        made_from=made_from_of(row.made_from),
        split_count=row.split_count,
        approval=approval_of(row.approval),
        approval_by=row.approval_by,
        approval_at=row.approval_at,
        approval_note=row.approval_note,
        owner_id=row.owner_id,
        warehouse_id=row.warehouse_id,
        deleted_at=row.deleted_at,
        deleted_by=row.deleted_by,
        delete_reason=row.delete_reason,
        referring_name=row.referring_name,
        referring_npi=row.referring_npi,
        pcp_name=row.pcp_name,
        pcp_npi=row.pcp_npi,
        contract_id=row.contract_id,
    )


def order_values(order: Order, cipher: FieldCipher) -> dict[str, Any]:
    return {
        "tenant_id": order.tenant_id,
        "contact_id": order.contact_id,
        "number": order.number,
        "status": order.status,
        "order_type": order.order_type,
        "branch_id": order.branch_id,
        "order_date": order.order_date,
        "needed_date": order.needed_date,
        "self_pay": order.self_pay,
        "prescriber_name": order.prescriber_name,
        "prescriber_npi": order.prescriber_npi,
        "external_id": order.external_id,
        "medical_sealed": seal_medical(order, cipher),
        "items_before_seal": [],
        "details_before_seal": {},
        "created_at": order.created_at,
        "updated_at": order.updated_at,
        "status_changed_at": order.status_changed_at,
        "created_by": order.created_by,
        "updated_by": order.updated_by,
        "source": order.source,
        "legacy_id": order.legacy_id,
        "assignee_id": order.assignee_id,
        "purpose": order.purpose,
        "from_order_id": order.from_order_id,
        "made_from": order.made_from,
        "split_count": order.split_count,
        "approval": order.approval,
        "approval_by": order.approval_by,
        "approval_at": order.approval_at,
        "approval_note": order.approval_note,
        "owner_id": order.owner_id,
        "warehouse_id": order.warehouse_id,
        "deleted_at": order.deleted_at,
        "deleted_by": order.deleted_by,
        "delete_reason": order.delete_reason,
        "referring_name": order.referring_name,
        "referring_npi": order.referring_npi,
        "pcp_name": order.pcp_name,
        "pcp_npi": order.pcp_npi,
        "contract_id": order.contract_id,
    }


def _item_values(order: Order, position: int, item: Item) -> dict[str, Any]:
    return {
        "id": item.id,
        "tenant_id": order.tenant_id,
        "order_id": order.id,
        "position": position,
        "code": item.code,
        "quantity": item.quantity,
        "charge_cents": item.charge_cents,
        "authorization_required": item.authorization_required,
        "price_type": item.price_type,
        "modifiers": list(item.modifiers),
        "source": order.source,
    }


def _move(row: StatusMoveRow) -> StatusMove:
    return StatusMove(
        id=row.id,
        tenant_id=row.tenant_id,
        order_id=row.order_id,
        from_status=status_of(row.from_status) if row.from_status else None,
        to_status=status_of(row.to_status),
        at=row.at,
        by_user=row.by_user,
        by_module=row.by_module,
        reason=row.reason,
    )


def _settings(row: CheckSettingsRow) -> CheckSettings:
    return CheckSettings(
        tenant_id=row.tenant_id,
        order_type=row.order_type,
        status=status_of(row.status),
        checks=tuple(
            CheckSetting(
                str(entry["key"]),
                severity_of(entry["severity"]),
                tuple(str(kind) for kind in entry.get("kinds", [])),
            )
            for entry in cast(list[dict[str, Any]], row.checks)
        ),
        updated_at=row.updated_at,
        updated_by=row.updated_by,
    )


class SqlOrderStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def _cipher(self) -> FieldCipher:
        return await field_cipher(self._session)

    async def _orders(self, rows: Sequence[OrderRow]) -> builtins.list[Order]:
        if not rows:
            return []
        ids = [row.id for row in rows]
        item_rows = await self._session.scalars(
            select(OrderItemRow)
            .where(OrderItemRow.tenant_id == rows[0].tenant_id, OrderItemRow.order_id.in_(ids))
            .order_by(OrderItemRow.order_id, OrderItemRow.position)
            .execution_options(populate_existing=True)
        )
        items: dict[UUID, list[Item]] = {}
        for row in item_rows:
            items.setdefault(row.order_id, []).append(_item(row))
        cipher = await self._cipher()
        return [order_of(row, items.get(row.id, []), cipher) for row in rows]

    async def get(self, tenant_id: UUID, order_id: UUID) -> Order | None:
        row = await self._session.scalar(
            select(OrderRow)
            .where(OrderRow.id == order_id, OrderRow.tenant_id == tenant_id)
            .execution_options(populate_existing=True)
        )
        return (await self._orders([row]))[0] if row is not None else None

    async def lock(self, tenant_id: UUID, order_id: UUID) -> Order | None:
        row = await self._session.scalar(
            select(OrderRow)
            .where(OrderRow.id == order_id, OrderRow.tenant_id == tenant_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return (await self._orders([row]))[0] if row is not None else None

    async def get_many(self, tenant_id: UUID, order_ids: Sequence[UUID]) -> builtins.list[Order]:
        if not order_ids:
            return []
        rows = await self._session.scalars(
            select(OrderRow)
            .where(OrderRow.tenant_id == tenant_id, OrderRow.id.in_(list(order_ids)))
            .order_by(OrderRow.created_at, OrderRow.id)
            .execution_options(populate_existing=True)
        )
        return await self._orders(list(rows))

    async def page(
        self, tenant_id: UUID, where: OrderFilter, *, limit: int, offset: int
    ) -> tuple[builtins.list[Order], int]:
        clauses: list[Any] = [OrderRow.tenant_id == tenant_id]
        if where.status is not None:
            clauses.append(OrderRow.status == where.status)
        if where.order_type:
            clauses.append(OrderRow.order_type == where.order_type)
        if where.contact_id is not None:
            clauses.append(OrderRow.contact_id == where.contact_id)
        if where.branch_id is not None:
            clauses.append(OrderRow.branch_id == where.branch_id)
        if where.number:
            clauses.append(OrderRow.number.ilike(f"%{_escaped(where.number)}%", escape="\\"))
        if where.assignee_id is not None:
            clauses.append(OrderRow.assignee_id == where.assignee_id)
        if where.unassigned:
            clauses.append(OrderRow.assignee_id.is_(None))
        if where.approval is not None:
            clauses.append(OrderRow.approval == where.approval)
        if where.from_order_id is not None:
            clauses.append(OrderRow.from_order_id == where.from_order_id)
        if where.owner_id is not None:
            clauses.append(OrderRow.owner_id == where.owner_id)
        if where.warehouse_id is not None:
            clauses.append(OrderRow.warehouse_id == where.warehouse_id)
        if where.statuses:
            clauses.append(OrderRow.status.in_(where.statuses))
        if where.order_types:
            clauses.append(OrderRow.order_type.in_(where.order_types))
        if where.deleted:
            clauses.append(OrderRow.deleted_at.is_not(None))
        else:
            clauses.append(OrderRow.deleted_at.is_(None))
        if where.purpose is not None:
            clauses.append(OrderRow.purpose == where.purpose)
        if where.prescriber:
            like = f"%{_escaped(where.prescriber)}%"
            clauses.append(
                or_(
                    OrderRow.prescriber_name.ilike(like, escape="\\"),
                    OrderRow.prescriber_npi == where.prescriber,
                )
            )
        if where.needed_from:
            clauses.append(OrderRow.needed_date >= where.needed_from)
        if where.needed_to:
            clauses.append(OrderRow.needed_date != "")
            clauses.append(OrderRow.needed_date <= where.needed_to)
        if where.payer_id:
            clauses.append(
                OrderRow.id.in_(
                    select(OrderPolicyRow.order_id).where(
                        OrderPolicyRow.tenant_id == tenant_id,
                        OrderPolicyRow.payer_id == where.payer_id,
                    )
                )
            )
        total = await self._session.scalar(
            select(func.count()).select_from(OrderRow).where(*clauses)
        )
        rows = await self._session.scalars(
            select(OrderRow)
            .where(*clauses)
            .order_by(OrderRow.created_at.desc(), OrderRow.id)
            .limit(limit)
            .offset(offset)
            .execution_options(populate_existing=True)
        )
        return await self._orders(list(rows)), int(total or 0)

    async def of_contact(self, tenant_id: UUID, contact_id: UUID) -> builtins.list[Order]:
        rows = await self._session.scalars(
            select(OrderRow)
            .where(OrderRow.tenant_id == tenant_id, OrderRow.contact_id == contact_id)
            .order_by(OrderRow.created_at, OrderRow.id)
            .execution_options(populate_existing=True)
        )
        return await self._orders(list(rows))

    async def open_with_codes(
        self, tenant_id: UUID, codes: Sequence[str], *, limit: int
    ) -> builtins.list[Order]:
        """Orders open or on hold with an item of one of the codes, oldest first."""
        if not codes:
            return []
        with_code = (
            select(OrderItemRow.order_id)
            .where(OrderItemRow.tenant_id == tenant_id, OrderItemRow.code.in_(list(codes)))
            .distinct()
        )
        rows = await self._session.scalars(
            select(OrderRow)
            .where(
                OrderRow.tenant_id == tenant_id,
                OrderRow.status.in_(("open", "on_hold")),
                OrderRow.id.in_(with_code),
            )
            .order_by(OrderRow.created_at, OrderRow.id)
            .limit(limit)
            .execution_options(populate_existing=True)
        )
        return await self._orders(list(rows))

    async def of_prescriber(
        self, tenant_id: UUID, npi: str, *, limit: int = 500
    ) -> builtins.list[Order]:
        """The orders a doctor prescribed, by NPI, newest first (the doctor portal)."""
        if not npi:
            return []
        rows = await self._session.scalars(
            select(OrderRow)
            .where(OrderRow.tenant_id == tenant_id, OrderRow.prescriber_npi == npi)
            .order_by(OrderRow.created_at.desc(), OrderRow.id)
            .limit(limit)
            .execution_options(populate_existing=True)
        )
        return await self._orders(list(rows))

    async def by_number(self, tenant_id: UUID, number: str) -> Order | None:
        row = await self._session.scalar(
            select(OrderRow)
            .where(OrderRow.tenant_id == tenant_id, OrderRow.number == number)
            .execution_options(populate_existing=True)
        )
        found = await self._orders([row]) if row is not None else []
        return found[0] if found else None

    async def not_cancelled(self, tenant_id: UUID) -> builtins.list[Order]:
        rows = await self._session.scalars(
            select(OrderRow)
            .where(OrderRow.tenant_id == tenant_id, OrderRow.status != "cancelled")
            .order_by(OrderRow.created_at, OrderRow.id)
            .execution_options(populate_existing=True)
        )
        return await self._orders(list(rows))

    async def _write_items(self, order: Order) -> None:
        await self._session.execute(
            delete(OrderItemRow).where(
                OrderItemRow.tenant_id == order.tenant_id, OrderItemRow.order_id == order.id
            )
        )
        if order.items:
            await self._session.execute(
                insert(OrderItemRow).values(
                    [_item_values(order, index, item) for index, item in enumerate(order.items)]
                )
            )

    async def add(self, order: Order) -> None:
        cipher = await self._cipher()
        self._session.add(OrderRow(id=order.id, **order_values(order, cipher)))
        await self._session.flush()
        await self._write_items(order)

    async def save(self, order: Order) -> None:
        cipher = await self._cipher()
        await self._session.execute(
            update(OrderRow)
            .where(OrderRow.id == order.id, OrderRow.tenant_id == order.tenant_id)
            .values(**order_values(order, cipher))
        )
        await self._write_items(order)

    async def add_move(self, move: StatusMove) -> None:
        self._session.add(
            StatusMoveRow(
                id=move.id,
                tenant_id=move.tenant_id,
                order_id=move.order_id,
                from_status=move.from_status,
                to_status=move.to_status,
                at=move.at,
                by_user=move.by_user,
                by_module=move.by_module,
                reason=move.reason,
            )
        )
        await self._session.flush()

    async def moves(self, tenant_id: UUID, order_id: UUID) -> builtins.list[StatusMove]:
        rows = await self._session.scalars(
            select(StatusMoveRow)
            .where(StatusMoveRow.tenant_id == tenant_id, StatusMoveRow.order_id == order_id)
            .order_by(StatusMoveRow.at, StatusMoveRow.id)
        )
        return [_move(row) for row in rows]

    async def next_number(self, tenant_id: UUID) -> str:
        value = await self._session.scalar(
            insert(OrderCounterRow)
            .values(tenant_id=tenant_id, value=1)
            .on_conflict_do_update(
                index_elements=["tenant_id"], set_={"value": OrderCounterRow.value + 1}
            )
            .returning(OrderCounterRow.value)
        )
        return f"{_PREFIX}-{int(value or 1):06d}"

    async def repoint(self, tenant_id: UUID, from_id: UUID, to_id: UUID) -> None:
        await self._session.execute(
            update(OrderRow)
            .where(OrderRow.tenant_id == tenant_id, OrderRow.contact_id == from_id)
            .values(contact_id=to_id)
        )

    async def check_settings(self, tenant_id: UUID) -> builtins.list[CheckSettings]:
        rows = await self._session.scalars(
            select(CheckSettingsRow)
            .where(CheckSettingsRow.tenant_id == tenant_id)
            .order_by(CheckSettingsRow.order_type, CheckSettingsRow.status)
        )
        return [_settings(row) for row in rows]

    async def save_check_settings(self, settings: CheckSettings) -> None:
        values = {
            "checks": [
                {"key": c.key, "severity": c.severity, "kinds": list(c.kinds)}
                for c in settings.checks
            ],
            "updated_at": settings.updated_at,
            "updated_by": settings.updated_by,
        }
        await self._session.execute(
            insert(CheckSettingsRow)
            .values(
                tenant_id=settings.tenant_id,
                order_type=settings.order_type,
                status=settings.status,
                **values,
            )
            .on_conflict_do_update(
                index_elements=["tenant_id", "order_type", "status"], set_=values
            )
        )
