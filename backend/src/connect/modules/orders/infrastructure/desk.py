"""The order desk's tables (t_0079) and the order store that keeps the field-level change
history. They live in the tenant's own database. The delivery address chosen for an order
and the order's working details (t_0085) are sealed; a change line never holds the medical
part's words."""

from __future__ import annotations

import builtins
import json
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any, cast
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Identity,
    Integer,
    LargeBinary,
    Text,
    Uuid,
    delete,
    func,
    select,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from connect.modules.orders.application.desk_ports import DeliveryChoice
from connect.modules.orders.domain.desk import (
    Bucket,
    Call,
    Confirmation,
    CustomField,
    DeskSettings,
    FieldChange,
    NoteRule,
    changes_between,
    direction_of,
    filter_json,
    filter_of,
    kind_of,
)
from connect.modules.orders.domain.details import OrderDetails
from connect.modules.orders.domain.orders import Order
from connect.modules.orders.infrastructure.repository import SqlOrderStore
from connect.platform.common.time import utcnow
from connect.platform.persistence.base import Base
from connect.platform.persistence.field_keys import field_cipher
from connect.platform.security.field_crypto import place

_ID = Uuid(as_uuid=True)
_TIME = DateTime(timezone=True)
SEALED_AT = "orders_delivery_choice"
DETAILS_AT = "orders_details"


class BucketRow(Base):
    __tablename__ = "orders_buckets"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    filters: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class FieldChangeRow(Base):
    __tablename__ = "orders_field_changes"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    seq: Mapped[int] = mapped_column(BigInteger, Identity(always=True), nullable=False)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    order_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    by_user: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    by_module: Mapped[str] = mapped_column(Text, nullable=False, default="")
    field: Mapped[str] = mapped_column(Text, nullable=False)
    before: Mapped[str] = mapped_column(Text, nullable=False, default="")
    after: Mapped[str] = mapped_column(Text, nullable=False, default="")


class CallRow(Base):
    __tablename__ = "orders_calls"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    order_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    user_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    started_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    ended_at: Mapped[datetime | None] = mapped_column(_TIME, nullable=True)
    seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    direction: Mapped[str] = mapped_column(Text, nullable=False, default="out")
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")


class ConfirmationRow(Base):
    __tablename__ = "orders_confirmations"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    order_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    channel: Mapped[str] = mapped_column(Text, nullable=False)
    message_id: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    problem: Mapped[str] = mapped_column(Text, nullable=False, default="")
    sent_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    sent_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)


class NoteRuleRow(Base):
    __tablename__ = "orders_note_rules"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    order_type: Mapped[str] = mapped_column(Text, primary_key=True)
    note_type: Mapped[str] = mapped_column(Text, primary_key=True)
    reasons: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, default=list)
    reason_required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class CustomFieldRow(Base):
    __tablename__ = "orders_custom_fields"

    id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(_ID, nullable=False)
    key: Mapped[str] = mapped_column(Text, nullable=False)
    label: Mapped[str] = mapped_column(Text, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    choices: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, default=list)
    order_type: Mapped[str] = mapped_column(Text, nullable=False, default="")
    required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class CustomValueRow(Base):
    __tablename__ = "orders_custom_values"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    order_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    field_key: Mapped[str] = mapped_column(Text, primary_key=True)
    value: Mapped[str] = mapped_column(Text, nullable=False, default="")
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class DeliveryChoiceRow(Base):
    __tablename__ = "orders_delivery_choice"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    order_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    label: Mapped[str] = mapped_column(Text, nullable=False, default="")
    address_sealed: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    chosen_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)
    chosen_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)


class DetailsRow(Base):
    __tablename__ = "orders_details"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    order_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    details_sealed: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


class DeskSettingsRow(Base):
    __tablename__ = "orders_desk_settings"

    tenant_id: Mapped[UUID] = mapped_column(_ID, primary_key=True)
    start_claim_on_completion: Mapped[bool] = mapped_column(Boolean, nullable=False)
    price_new_lines: Mapped[bool] = mapped_column(Boolean, nullable=False)
    system_notes: Mapped[bool] = mapped_column(Boolean, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(_TIME, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(_ID, nullable=True)


def _bucket(row: BucketRow) -> Bucket:
    return Bucket(
        id=row.id,
        tenant_id=row.tenant_id,
        name=row.name,
        filters=filter_of(cast(Mapping[str, object], row.filters or {})),
        position=row.position,
        created_at=row.created_at,
        updated_at=row.updated_at,
        created_by=row.created_by,
        updated_by=row.updated_by,
    )


def _change(row: FieldChangeRow) -> FieldChange:
    return FieldChange(
        id=row.id,
        tenant_id=row.tenant_id,
        order_id=row.order_id,
        at=row.at,
        field=row.field,
        before=row.before,
        after=row.after,
        by_user=row.by_user,
        by_module=row.by_module,
    )


def _call(row: CallRow) -> Call:
    return Call(
        id=row.id,
        tenant_id=row.tenant_id,
        order_id=row.order_id,
        user_id=row.user_id,
        started_at=row.started_at,
        ended_at=row.ended_at,
        seconds=row.seconds,
        direction=direction_of(row.direction),
        note=row.note,
    )


def _field(row: CustomFieldRow) -> CustomField:
    return CustomField(
        id=row.id,
        tenant_id=row.tenant_id,
        key=row.key,
        label=row.label,
        kind=kind_of(row.kind),
        created_at=row.created_at,
        updated_at=row.updated_at,
        choices=tuple(row.choices or ()),
        order_type=row.order_type,
        required=row.required,
        position=row.position,
        active=row.active,
        updated_by=row.updated_by,
    )


class SqlDeskStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # ---- buckets
    async def buckets(self, tenant_id: UUID) -> builtins.list[Bucket]:
        rows = await self._session.scalars(
            select(BucketRow)
            .where(BucketRow.tenant_id == tenant_id)
            .order_by(BucketRow.position, BucketRow.name)
            .execution_options(populate_existing=True)
        )
        return [_bucket(row) for row in rows]

    async def bucket(self, tenant_id: UUID, bucket_id: UUID) -> Bucket | None:
        row = await self._session.get(BucketRow, bucket_id, populate_existing=True)
        return _bucket(row) if row is not None and row.tenant_id == tenant_id else None

    async def save_bucket(self, bucket: Bucket) -> None:
        values = {
            "tenant_id": bucket.tenant_id,
            "name": bucket.name,
            "filters": filter_json(bucket.filters),
            "position": bucket.position,
            "created_by": bucket.created_by,
            "created_at": bucket.created_at,
            "updated_at": bucket.updated_at,
            "updated_by": bucket.updated_by,
        }
        statement = insert(BucketRow).values(id=bucket.id, **values)
        await self._session.execute(
            statement.on_conflict_do_update(
                index_elements=[BucketRow.id],
                set_={k: v for k, v in values.items() if k not in ("created_by", "created_at")},
            )
        )

    async def remove_bucket(self, tenant_id: UUID, bucket_id: UUID) -> None:
        await self._session.execute(
            delete(BucketRow).where(BucketRow.tenant_id == tenant_id, BucketRow.id == bucket_id)
        )

    # ---- change history
    async def add_changes(self, changes: Sequence[FieldChange]) -> None:
        if not changes:
            return
        await self._session.execute(
            insert(FieldChangeRow).values(
                [
                    {
                        "id": c.id,
                        "tenant_id": c.tenant_id,
                        "order_id": c.order_id,
                        "at": c.at,
                        "by_user": c.by_user,
                        "by_module": c.by_module,
                        "field": c.field,
                        "before": c.before[:2000],
                        "after": c.after[:2000],
                    }
                    for c in changes
                ]
            )
        )

    async def changes(
        self, tenant_id: UUID, order_id: UUID, *, limit: int, offset: int
    ) -> tuple[builtins.list[FieldChange], int]:
        where = (FieldChangeRow.tenant_id == tenant_id, FieldChangeRow.order_id == order_id)
        total = await self._session.scalar(
            select(func.count()).select_from(FieldChangeRow).where(*where)
        )
        rows = await self._session.scalars(
            select(FieldChangeRow)
            .where(*where)
            .order_by(FieldChangeRow.at.desc(), FieldChangeRow.seq.desc())
            .limit(limit)
            .offset(offset)
        )
        return [_change(row) for row in rows], int(total or 0)

    # ---- calls
    async def calls(self, tenant_id: UUID, order_id: UUID) -> builtins.list[Call]:
        rows = await self._session.scalars(
            select(CallRow)
            .where(CallRow.tenant_id == tenant_id, CallRow.order_id == order_id)
            .order_by(CallRow.started_at.desc())
            .execution_options(populate_existing=True)
        )
        return [_call(row) for row in rows]

    async def running_call(self, tenant_id: UUID, user_id: UUID) -> Call | None:
        row = await self._session.scalar(
            select(CallRow)
            .where(
                CallRow.tenant_id == tenant_id,
                CallRow.user_id == user_id,
                CallRow.ended_at.is_(None),
            )
            .execution_options(populate_existing=True)
        )
        return _call(row) if row is not None else None

    async def save_call(self, call: Call) -> None:
        values = {
            "tenant_id": call.tenant_id,
            "order_id": call.order_id,
            "user_id": call.user_id,
            "started_at": call.started_at,
            "ended_at": call.ended_at,
            "seconds": call.seconds,
            "direction": call.direction,
            "note": call.note,
        }
        await self._session.execute(
            insert(CallRow)
            .values(id=call.id, **values)
            .on_conflict_do_update(
                index_elements=[CallRow.id],
                set_={"ended_at": call.ended_at, "seconds": call.seconds, "note": call.note},
            )
        )

    # ---- confirmations
    async def confirmations(self, tenant_id: UUID, order_id: UUID) -> builtins.list[Confirmation]:
        rows = await self._session.scalars(
            select(ConfirmationRow)
            .where(ConfirmationRow.tenant_id == tenant_id, ConfirmationRow.order_id == order_id)
            .order_by(ConfirmationRow.sent_at.desc())
        )
        return [
            Confirmation(
                id=row.id,
                tenant_id=row.tenant_id,
                order_id=row.order_id,
                kind=row.kind,
                channel=row.channel,
                status=row.status,
                sent_at=row.sent_at,
                message_id=row.message_id,
                problem=row.problem,
                sent_by=row.sent_by,
            )
            for row in rows
        ]

    async def add_confirmation(self, confirmation: Confirmation) -> None:
        self._session.add(
            ConfirmationRow(
                id=confirmation.id,
                tenant_id=confirmation.tenant_id,
                order_id=confirmation.order_id,
                kind=confirmation.kind,
                channel=confirmation.channel,
                message_id=confirmation.message_id,
                status=confirmation.status,
                problem=confirmation.problem[:500],
                sent_by=confirmation.sent_by,
                sent_at=confirmation.sent_at,
            )
        )
        await self._session.flush()

    # ---- note rules
    async def note_rules(self, tenant_id: UUID) -> builtins.list[NoteRule]:
        rows = await self._session.scalars(
            select(NoteRuleRow)
            .where(NoteRuleRow.tenant_id == tenant_id)
            .order_by(NoteRuleRow.order_type, NoteRuleRow.note_type)
            .execution_options(populate_existing=True)
        )
        return [
            NoteRule(
                tenant_id=row.tenant_id,
                order_type=row.order_type,
                note_type=row.note_type,
                reasons=tuple(row.reasons or ()),
                reason_required=row.reason_required,
                updated_at=row.updated_at,
                updated_by=row.updated_by,
            )
            for row in rows
        ]

    async def replace_note_rules(
        self, tenant_id: UUID, order_type: str, rules: Sequence[NoteRule]
    ) -> None:
        await self._session.execute(
            delete(NoteRuleRow).where(
                NoteRuleRow.tenant_id == tenant_id, NoteRuleRow.order_type == order_type
            )
        )
        if rules:
            await self._session.execute(
                insert(NoteRuleRow).values(
                    [
                        {
                            "tenant_id": tenant_id,
                            "order_type": order_type,
                            "note_type": r.note_type,
                            "reasons": list(r.reasons),
                            "reason_required": r.reason_required,
                            "updated_at": r.updated_at or utcnow(),
                            "updated_by": r.updated_by,
                        }
                        for r in rules
                    ]
                )
            )

    # ---- custom fields
    async def custom_fields(self, tenant_id: UUID) -> builtins.list[CustomField]:
        rows = await self._session.scalars(
            select(CustomFieldRow)
            .where(CustomFieldRow.tenant_id == tenant_id)
            .order_by(CustomFieldRow.position, CustomFieldRow.label)
            .execution_options(populate_existing=True)
        )
        return [_field(row) for row in rows]

    async def save_custom_field(self, field: CustomField) -> None:
        values = {
            "tenant_id": field.tenant_id,
            "key": field.key,
            "label": field.label,
            "kind": field.kind,
            "choices": list(field.choices),
            "order_type": field.order_type,
            "required": field.required,
            "position": field.position,
            "active": field.active,
            "created_at": field.created_at,
            "updated_at": field.updated_at,
            "updated_by": field.updated_by,
        }
        await self._session.execute(
            insert(CustomFieldRow)
            .values(id=field.id, **values)
            .on_conflict_do_update(
                index_elements=[CustomFieldRow.id],
                set_={k: v for k, v in values.items() if k not in ("created_at", "key", "kind")},
            )
        )

    async def custom_values(self, tenant_id: UUID, order_id: UUID) -> dict[str, str]:
        rows = await self._session.scalars(
            select(CustomValueRow)
            .where(CustomValueRow.tenant_id == tenant_id, CustomValueRow.order_id == order_id)
            .execution_options(populate_existing=True)
        )
        return {row.field_key: row.value for row in rows}

    async def save_custom_values(
        self, tenant_id: UUID, order_id: UUID, values: Mapping[str, str], *, by: UUID
    ) -> None:
        if not values:
            return
        now = utcnow()
        statement = insert(CustomValueRow).values(
            [
                {
                    "tenant_id": tenant_id,
                    "order_id": order_id,
                    "field_key": key,
                    "value": value,
                    "updated_at": now,
                    "updated_by": by,
                }
                for key, value in values.items()
            ]
        )
        await self._session.execute(
            statement.on_conflict_do_update(
                index_elements=[
                    CustomValueRow.tenant_id,
                    CustomValueRow.order_id,
                    CustomValueRow.field_key,
                ],
                set_={
                    "value": statement.excluded.value,
                    "updated_at": statement.excluded.updated_at,
                    "updated_by": statement.excluded.updated_by,
                },
            )
        )

    # ---- delivery address
    async def delivery_choice(self, tenant_id: UUID, order_id: UUID) -> DeliveryChoice | None:
        row = await self._session.get(
            DeliveryChoiceRow, (tenant_id, order_id), populate_existing=True
        )
        if row is None:
            return None
        cipher = await field_cipher(self._session)
        return DeliveryChoice(
            order_id=row.order_id,
            label=row.label,
            address=cipher.open(
                bytes(row.address_sealed), place(SEALED_AT, "address", row.order_id)
            ),
            chosen_by=row.chosen_by,
            chosen_at=row.chosen_at,
        )

    async def save_delivery_choice(self, tenant_id: UUID, choice: DeliveryChoice) -> None:
        cipher = await field_cipher(self._session)
        sealed = cipher.seal(choice.address, place(SEALED_AT, "address", choice.order_id))
        statement = insert(DeliveryChoiceRow).values(
            tenant_id=tenant_id,
            order_id=choice.order_id,
            label=choice.label,
            address_sealed=sealed,
            chosen_by=choice.chosen_by,
            chosen_at=choice.chosen_at,
        )
        await self._session.execute(
            statement.on_conflict_do_update(
                index_elements=[DeliveryChoiceRow.tenant_id, DeliveryChoiceRow.order_id],
                set_={
                    "label": choice.label,
                    "address_sealed": sealed,
                    "chosen_by": choice.chosen_by,
                    "chosen_at": choice.chosen_at,
                },
            )
        )

    # ---- working details
    async def details(self, tenant_id: UUID, order_id: UUID) -> OrderDetails:
        row = await self._session.get(DetailsRow, (tenant_id, order_id), populate_existing=True)
        if row is None:
            return OrderDetails(tenant_id, order_id)
        cipher = await field_cipher(self._session)
        found = json.loads(
            cipher.open(bytes(row.details_sealed), place(DETAILS_AT, "details", row.order_id))
        )
        values = {str(k): str(v) for k, v in dict(found.get("values", {})).items()}
        items = {
            str(k): {str(f): str(v) for f, v in dict(fields).items()}
            for k, fields in dict(found.get("items", {})).items()
        }
        return OrderDetails(tenant_id, order_id, values, items, row.updated_at, row.updated_by)

    async def save_details(self, details: OrderDetails) -> None:
        cipher = await field_cipher(self._session)
        plain = json.dumps(
            {
                "values": dict(details.values),
                "items": {k: dict(v) for k, v in details.items.items()},
            }
        )
        sealed = cipher.seal(plain, place(DETAILS_AT, "details", details.order_id))
        values = {
            "details_sealed": sealed,
            "updated_at": details.updated_at or utcnow(),
            "updated_by": details.updated_by,
        }
        await self._session.execute(
            insert(DetailsRow)
            .values(tenant_id=details.tenant_id, order_id=details.order_id, **values)
            .on_conflict_do_update(
                index_elements=[DetailsRow.tenant_id, DetailsRow.order_id], set_=values
            )
        )

    # ---- settings
    async def settings(self, tenant_id: UUID) -> DeskSettings:
        row = await self._session.get(DeskSettingsRow, tenant_id, populate_existing=True)
        if row is None:
            return DeskSettings()
        return DeskSettings(
            start_claim_on_completion=row.start_claim_on_completion,
            price_new_lines=row.price_new_lines,
            system_notes=row.system_notes,
            updated_at=row.updated_at,
            updated_by=row.updated_by,
        )

    async def save_settings(self, tenant_id: UUID, settings: DeskSettings) -> None:
        values = {
            "start_claim_on_completion": settings.start_claim_on_completion,
            "price_new_lines": settings.price_new_lines,
            "system_notes": settings.system_notes,
            "updated_at": settings.updated_at or utcnow(),
            "updated_by": settings.updated_by,
        }
        await self._session.execute(
            insert(DeskSettingsRow)
            .values(tenant_id=tenant_id, **values)
            .on_conflict_do_update(index_elements=[DeskSettingsRow.tenant_id], set_=values)
        )


class AuditedOrderStore(SqlOrderStore):
    """The order store that writes a change line for each field a save changed. Every save
    of an order goes through `save` (a person's change, a module's update, a status move),
    so the history misses none."""

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session)
        self._changes = SqlDeskStore(session)

    async def save(self, order: Order) -> None:
        before = await self.get(order.tenant_id, order.id)
        await super().save(order)
        if before is None:
            return
        await self._changes.add_changes(
            changes_between(before, order, at=order.updated_at or utcnow(), new_id=uuid4)
        )
