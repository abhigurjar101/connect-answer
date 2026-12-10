"""Order type setup in the tenant's database (t_0079). An order's device setting values are
sealed, bound to "orders_device_values"."""

from __future__ import annotations

import builtins
import json
from collections.abc import Sequence
from datetime import datetime
from typing import Any, cast
from uuid import UUID

from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.orders.domain.order_types import (
    AiConfig,
    AutoMove,
    DefaultLine,
    DeviceField,
    DeviceValues,
    OrderTypeRecord,
    TypeCode,
    TypeMessage,
    TypePackage,
    TypeSetup,
    TypeTemplate,
    ai_config_kind_of,
    delivery_type_of,
    diagnosis_rule_of,
    event_of,
    field_kind_of,
    ship_signature_of,
)
from connect.modules.orders.domain.orders import status_of
from connect.modules.orders.infrastructure.type_models import (
    AutoMoveRow,
    DeviceFieldRow,
    DeviceValuesRow,
    OrderTypeRow,
    TypeCodeRow,
    TypeDiagnosisRow,
    TypeLineRow,
    TypeMessageRow,
    TypeTemplateRow,
)
from connect.platform.persistence.field_keys import field_cipher
from connect.platform.security.field_crypto import place

_VALUES_AT = "orders_device_values"
_VALUES_AS = "values"


def _packages(value: list[Any]) -> tuple[TypePackage, ...]:
    found: list[TypePackage] = []
    for entry in value:
        item = cast(dict[str, Any], entry)
        found.append(
            TypePackage(
                weight_grams=int(item.get("weight_grams", 0)),
                length_mm=int(item.get("length_mm", 0)),
                width_mm=int(item.get("width_mm", 0)),
                height_mm=int(item.get("height_mm", 0)),
            )
        )
    return tuple(found)


def _record(row: OrderTypeRow) -> OrderTypeRecord:
    return OrderTypeRecord(
        tenant_id=row.tenant_id,
        code=row.code,
        description=row.description,
        position=row.position,
        parent_code=row.parent_code,
        delivery_type=delivery_type_of(row.delivery_type),
        diagnosis_rule=diagnosis_rule_of(row.diagnosis_rule),
        packages=_packages(row.packages),
        ship_signature=ship_signature_of(row.ship_signature),
        updated_at=row.updated_at,
        updated_by=row.updated_by,
    )


def _line(row: TypeLineRow) -> DefaultLine:
    return DefaultLine(
        id=row.id,
        tenant_id=row.tenant_id,
        order_type=row.order_type,
        code=row.code,
        quantity=row.quantity,
        branch_id=row.branch_id,
        position=row.position,
        price_type=row.price_type,
        modifiers=tuple(row.modifiers),
        created_at=row.created_at,
        created_by=row.created_by,
        setup_minutes=row.setup_minutes,
        pickup_minutes=row.pickup_minutes,
        exchange_minutes=row.exchange_minutes,
        vendor_product_id=row.vendor_product_id,
        main=row.main,
        paper_default=row.paper_default,
    )


def _template(row: TypeTemplateRow) -> TypeTemplate:
    return TypeTemplate(
        id=row.id,
        tenant_id=row.tenant_id,
        order_type=row.order_type,
        title=row.title,
        document_id=row.document_id,
        document_kind=row.document_kind,
        position=row.position,
        active=row.active,
        created_at=row.created_at,
        created_by=row.created_by,
    )


def _field(row: DeviceFieldRow) -> DeviceField:
    return DeviceField(
        id=row.id,
        tenant_id=row.tenant_id,
        order_type=row.order_type,
        key=row.key,
        label=row.label,
        kind=field_kind_of(row.kind),
        unit=row.unit,
        choices=tuple(row.choices),
        position=row.position,
        active=row.active,
        updated_at=row.updated_at,
        updated_by=row.updated_by,
        default_value=row.default_value,
        required_on_save=row.required_on_save,
        required_on_sign=row.required_on_sign,
    )


def _when(value: object) -> datetime | None:
    return datetime.fromisoformat(value) if isinstance(value, str) and value else None


def _uuid(value: object) -> UUID | None:
    return UUID(value) if isinstance(value, str) and value else None


def _int(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _setup(data: dict[str, Any]) -> TypeSetup:
    configs: list[AiConfig] = []
    for entry in cast(list[Any], data.get("ai_configs") or []):
        item = cast(dict[str, Any], entry)
        configs.append(
            AiConfig(
                id=UUID(str(item["id"])),
                name=str(item.get("name", "")),
                kind=ai_config_kind_of(item.get("kind", "qualification")),
                minimum_percent=_int(item.get("minimum_percent")) or 0,
                rule_url=str(item.get("rule_url", "")),
                active=bool(item.get("active", True)),
                created_at=_when(item.get("created_at")),
                created_by=_uuid(item.get("created_by")),
                updated_at=_when(item.get("updated_at")),
            )
        )
    return TypeSetup(
        tags=tuple(str(t) for t in cast(list[Any], data.get("tags") or [])),
        legacy_id=str(data.get("legacy_id", "")),
        skip_billing_validation=bool(data.get("skip_billing_validation", False)),
        skip_insurance_claim=bool(data.get("skip_insurance_claim", False)),
        resupply_enabled=bool(data.get("resupply_enabled", False)),
        appointment_minutes=_int(data.get("appointment_minutes")),
        declared_value_cents=_int(data.get("declared_value_cents")) or 0,
        pap_enabled=bool(data.get("pap_enabled", False)),
        ft_validation=bool(data.get("ft_validation", False)),
        bucket_type=str(data.get("bucket_type", "")),
        bucket_id=_uuid(data.get("bucket_id")),
        compliance_days=_int(data.get("compliance_days")),
        ai_configs=tuple(configs),
        updated_at=_when(data.get("updated_at")),
        updated_by=_uuid(data.get("updated_by")),
    )


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _setup_data(setup: TypeSetup) -> dict[str, Any]:
    return {
        "tags": list(setup.tags),
        "legacy_id": setup.legacy_id,
        "skip_billing_validation": setup.skip_billing_validation,
        "skip_insurance_claim": setup.skip_insurance_claim,
        "resupply_enabled": setup.resupply_enabled,
        "appointment_minutes": setup.appointment_minutes,
        "declared_value_cents": setup.declared_value_cents,
        "pap_enabled": setup.pap_enabled,
        "ft_validation": setup.ft_validation,
        "bucket_type": setup.bucket_type,
        "bucket_id": str(setup.bucket_id) if setup.bucket_id else None,
        "compliance_days": setup.compliance_days,
        "ai_configs": [
            {
                "id": str(c.id),
                "name": c.name,
                "kind": c.kind,
                "minimum_percent": c.minimum_percent,
                "rule_url": c.rule_url,
                "active": c.active,
                "created_at": _iso(c.created_at),
                "created_by": str(c.created_by) if c.created_by else None,
                "updated_at": _iso(c.updated_at),
            }
            for c in setup.ai_configs
        ],
        "updated_at": _iso(setup.updated_at),
        "updated_by": str(setup.updated_by) if setup.updated_by else None,
    }


def _move(row: AutoMoveRow) -> AutoMove:
    return AutoMove(
        id=row.id,
        tenant_id=row.tenant_id,
        from_status=status_of(row.from_status),
        to_status=status_of(row.to_status),
        checks=tuple(row.checks),
        order_type=row.order_type,
        note=row.note,
        active=row.active,
        created_at=row.created_at,
        created_by=row.created_by,
        updated_at=row.updated_at,
        updated_by=row.updated_by,
    )


class SqlOrderTypeStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # ---- records -----------------------------------------------------------------------------

    async def records(self, tenant_id: UUID) -> builtins.list[OrderTypeRecord]:
        rows = await self._session.scalars(
            select(OrderTypeRow).where(OrderTypeRow.tenant_id == tenant_id)
        )
        return [_record(row) for row in rows]

    async def record(self, tenant_id: UUID, code: str) -> OrderTypeRecord | None:
        row = await self._session.get(OrderTypeRow, (tenant_id, code))
        return _record(row) if row is not None else None

    async def save_record(self, record: OrderTypeRecord) -> None:
        values: dict[str, Any] = {
            "description": record.description,
            "position": record.position,
            "parent_code": record.parent_code,
            "delivery_type": record.delivery_type,
            "diagnosis_rule": record.diagnosis_rule,
            "packages": [
                {
                    "weight_grams": p.weight_grams,
                    "length_mm": p.length_mm,
                    "width_mm": p.width_mm,
                    "height_mm": p.height_mm,
                }
                for p in record.packages
            ],
            "ship_signature": record.ship_signature,
            "updated_at": record.updated_at,
            "updated_by": record.updated_by,
        }
        await self._session.execute(
            insert(OrderTypeRow)
            .values(tenant_id=record.tenant_id, code=record.code, **values)
            .on_conflict_do_update(index_elements=["tenant_id", "code"], set_=values)
        )
        self._session.expire_all()

    async def setup(self, tenant_id: UUID, code: str) -> TypeSetup | None:
        row = await self._session.get(OrderTypeRow, (tenant_id, code))
        return _setup(row.setup) if row is not None and row.setup is not None else None

    async def save_setup(self, tenant_id: UUID, code: str, setup: TypeSetup) -> None:
        data = _setup_data(setup)
        await self._session.execute(
            insert(OrderTypeRow)
            .values(
                tenant_id=tenant_id,
                code=code,
                packages=[],
                setup=data,
                updated_at=setup.updated_at,
                updated_by=setup.updated_by,
            )
            .on_conflict_do_update(index_elements=["tenant_id", "code"], set_={"setup": data})
        )
        self._session.expire_all()

    # ---- default lines -----------------------------------------------------------------------

    async def lines(
        self, tenant_id: UUID, order_type: str | None = None
    ) -> builtins.list[DefaultLine]:
        statement = select(TypeLineRow).where(TypeLineRow.tenant_id == tenant_id)
        if order_type is not None:
            statement = statement.where(TypeLineRow.order_type == order_type)
        rows = await self._session.scalars(statement.order_by(TypeLineRow.position))
        return [_line(row) for row in rows]

    async def replace_lines(
        self, tenant_id: UUID, order_type: str, lines: Sequence[DefaultLine]
    ) -> None:
        await self._session.execute(
            delete(TypeLineRow).where(
                TypeLineRow.tenant_id == tenant_id, TypeLineRow.order_type == order_type
            )
        )
        for line in lines:
            self._session.add(
                TypeLineRow(
                    id=line.id,
                    tenant_id=tenant_id,
                    order_type=order_type,
                    branch_id=line.branch_id,
                    position=line.position,
                    code=line.code,
                    quantity=line.quantity,
                    price_type=line.price_type,
                    modifiers=list(line.modifiers),
                    created_at=line.created_at,
                    created_by=line.created_by,
                    setup_minutes=line.setup_minutes,
                    pickup_minutes=line.pickup_minutes,
                    exchange_minutes=line.exchange_minutes,
                    vendor_product_id=line.vendor_product_id,
                    main=line.main,
                    paper_default=line.paper_default,
                )
            )
        await self._session.flush()

    # ---- diagnoses ---------------------------------------------------------------------------

    async def diagnoses(self, tenant_id: UUID, order_type: str) -> builtins.list[str]:
        rows = await self._session.scalars(
            select(TypeDiagnosisRow.code)
            .where(
                TypeDiagnosisRow.tenant_id == tenant_id, TypeDiagnosisRow.order_type == order_type
            )
            .order_by(TypeDiagnosisRow.position)
        )
        return list(rows)

    async def replace_diagnoses(
        self, tenant_id: UUID, order_type: str, codes: Sequence[str]
    ) -> None:
        await self._session.execute(
            delete(TypeDiagnosisRow).where(
                TypeDiagnosisRow.tenant_id == tenant_id, TypeDiagnosisRow.order_type == order_type
            )
        )
        for position, code in enumerate(codes):
            self._session.add(
                TypeDiagnosisRow(
                    tenant_id=tenant_id, order_type=order_type, code=code, position=position
                )
            )
        await self._session.flush()

    # ---- templates ---------------------------------------------------------------------------

    async def templates(
        self, tenant_id: UUID, order_type: str | None = None
    ) -> builtins.list[TypeTemplate]:
        statement = select(TypeTemplateRow).where(TypeTemplateRow.tenant_id == tenant_id)
        if order_type is not None:
            statement = statement.where(TypeTemplateRow.order_type == order_type)
        rows = await self._session.scalars(statement.order_by(TypeTemplateRow.position))
        return [_template(row) for row in rows]

    async def template(self, tenant_id: UUID, template_id: UUID) -> TypeTemplate | None:
        row = await self._session.scalar(
            select(TypeTemplateRow).where(
                TypeTemplateRow.id == template_id, TypeTemplateRow.tenant_id == tenant_id
            )
        )
        return _template(row) if row is not None else None

    async def save_template(self, template: TypeTemplate) -> None:
        values: dict[str, Any] = {
            "tenant_id": template.tenant_id,
            "order_type": template.order_type,
            "title": template.title,
            "document_kind": template.document_kind,
            "document_id": template.document_id,
            "position": template.position,
            "active": template.active,
            "created_at": template.created_at,
            "created_by": template.created_by,
        }
        await self._session.execute(
            insert(TypeTemplateRow)
            .values(id=template.id, **values)
            .on_conflict_do_update(index_elements=["id"], set_=values)
        )
        self._session.expire_all()

    # ---- messages ----------------------------------------------------------------------------

    async def messages(
        self, tenant_id: UUID, order_type: str | None = None
    ) -> builtins.list[TypeMessage]:
        statement = select(TypeMessageRow).where(TypeMessageRow.tenant_id == tenant_id)
        if order_type is not None:
            statement = statement.where(TypeMessageRow.order_type == order_type)
        rows = await self._session.scalars(statement)
        return [
            TypeMessage(
                tenant_id=row.tenant_id,
                order_type=row.order_type,
                event=event_of(row.event),
                template_key=row.template_key,
                auto_send=row.auto_send,
                updated_at=row.updated_at,
                updated_by=row.updated_by,
            )
            for row in rows
        ]

    async def replace_messages(
        self, tenant_id: UUID, order_type: str, messages: Sequence[TypeMessage]
    ) -> None:
        await self._session.execute(
            delete(TypeMessageRow).where(
                TypeMessageRow.tenant_id == tenant_id, TypeMessageRow.order_type == order_type
            )
        )
        for m in messages:
            self._session.add(
                TypeMessageRow(
                    tenant_id=tenant_id,
                    order_type=order_type,
                    event=m.event,
                    template_key=m.template_key,
                    auto_send=m.auto_send,
                    updated_at=m.updated_at,
                    updated_by=m.updated_by,
                )
            )
        await self._session.flush()

    # ---- outside codes -----------------------------------------------------------------------

    async def codes(self, tenant_id: UUID) -> builtins.list[TypeCode]:
        rows = await self._session.scalars(
            select(TypeCodeRow).where(TypeCodeRow.tenant_id == tenant_id)
        )
        return [
            TypeCode(
                tenant_id=row.tenant_id,
                system=row.system,
                outside_code=row.outside_code,
                order_type=row.order_type,
                updated_at=row.updated_at,
                updated_by=row.updated_by,
            )
            for row in rows
        ]

    async def replace_codes(
        self, tenant_id: UUID, order_type: str, codes: Sequence[TypeCode]
    ) -> None:
        await self._session.execute(
            delete(TypeCodeRow).where(
                TypeCodeRow.tenant_id == tenant_id, TypeCodeRow.order_type == order_type
            )
        )
        for c in codes:
            values = {
                "order_type": order_type,
                "updated_at": c.updated_at,
                "updated_by": c.updated_by,
            }
            await self._session.execute(
                insert(TypeCodeRow)
                .values(tenant_id=tenant_id, system=c.system, outside_code=c.outside_code, **values)
                .on_conflict_do_update(
                    index_elements=["tenant_id", "system", "outside_code"], set_=values
                )
            )

    # ---- device settings ---------------------------------------------------------------------

    async def fields(self, tenant_id: UUID, order_type: str) -> builtins.list[DeviceField]:
        rows = await self._session.scalars(
            select(DeviceFieldRow)
            .where(DeviceFieldRow.tenant_id == tenant_id, DeviceFieldRow.order_type == order_type)
            .order_by(DeviceFieldRow.position)
        )
        return [_field(row) for row in rows]

    async def replace_fields(
        self, tenant_id: UUID, order_type: str, fields: Sequence[DeviceField]
    ) -> None:
        kept = {f.key for f in fields}
        # A field left out stays, switched off and last, so values already saved still show.
        await self._session.execute(
            update(DeviceFieldRow)
            .where(
                DeviceFieldRow.tenant_id == tenant_id,
                DeviceFieldRow.order_type == order_type,
                DeviceFieldRow.key.not_in(kept) if kept else DeviceFieldRow.key.is_not(None),
            )
            .values(active=False, position=1000)
        )
        for f in fields:
            values: dict[str, Any] = {
                "label": f.label,
                "kind": f.kind,
                "unit": f.unit,
                "choices": list(f.choices),
                "position": f.position,
                "active": f.active,
                "updated_at": f.updated_at,
                "updated_by": f.updated_by,
                "default_value": f.default_value,
                "required_on_save": f.required_on_save,
                "required_on_sign": f.required_on_sign,
            }
            await self._session.execute(
                insert(DeviceFieldRow)
                .values(id=f.id, tenant_id=tenant_id, order_type=order_type, key=f.key, **values)
                .on_conflict_do_update(constraint="orders_device_fields_once", set_=values)
            )
        self._session.expire_all()

    async def values(self, tenant_id: UUID, order_id: UUID) -> DeviceValues | None:
        row = await self._session.get(DeviceValuesRow, (tenant_id, order_id))
        if row is None:
            return None
        cipher = await field_cipher(self._session)
        opened = cipher.open(bytes(row.values_sealed), place(_VALUES_AT, _VALUES_AS, order_id))
        found = cast(dict[str, Any], json.loads(opened))
        return DeviceValues(
            tenant_id=row.tenant_id,
            order_id=row.order_id,
            values={str(k): str(v) for k, v in found.items()},
            updated_at=row.updated_at,
            updated_by=row.updated_by,
        )

    async def save_values(self, values: DeviceValues) -> None:
        cipher = await field_cipher(self._session)
        sealed = cipher.seal(
            json.dumps(dict(values.values), sort_keys=True),
            place(_VALUES_AT, _VALUES_AS, values.order_id),
        )
        kept = {
            "values_sealed": sealed,
            "updated_at": values.updated_at,
            "updated_by": values.updated_by,
        }
        await self._session.execute(
            insert(DeviceValuesRow)
            .values(tenant_id=values.tenant_id, order_id=values.order_id, **kept)
            .on_conflict_do_update(index_elements=["tenant_id", "order_id"], set_=kept)
        )
        self._session.expire_all()

    # ---- automatic moves ---------------------------------------------------------------------

    async def auto_moves(self, tenant_id: UUID) -> builtins.list[AutoMove]:
        rows = await self._session.scalars(
            select(AutoMoveRow)
            .where(AutoMoveRow.tenant_id == tenant_id)
            .order_by(AutoMoveRow.order_type, AutoMoveRow.created_at)
        )
        return [_move(row) for row in rows]

    async def save_auto_move(self, move: AutoMove) -> None:
        values: dict[str, Any] = {
            "tenant_id": move.tenant_id,
            "order_type": move.order_type,
            "from_status": move.from_status,
            "to_status": move.to_status,
            "checks": list(move.checks),
            "note": move.note,
            "active": move.active,
            "created_at": move.created_at,
            "created_by": move.created_by,
            "updated_at": move.updated_at,
            "updated_by": move.updated_by,
        }
        await self._session.execute(
            insert(AutoMoveRow)
            .values(id=move.id, **values)
            .on_conflict_do_update(index_elements=["id"], set_=values)
        )
        self._session.expire_all()

    async def remove_auto_move(self, tenant_id: UUID, move_id: UUID) -> bool:
        result = await self._session.execute(
            delete(AutoMoveRow).where(AutoMoveRow.tenant_id == tenant_id, AutoMoveRow.id == move_id)
        )
        return bool(getattr(result, "rowcount", 0))
