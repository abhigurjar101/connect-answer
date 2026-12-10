"""Order forms, their wording per order type, and the settings per order type, in the
tenant's database. The signer's name is sealed, bound to "orders_forms"."""

from __future__ import annotations

import builtins
from datetime import datetime
from uuid import UUID

from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.orders.domain.forms import (
    FormTemplate,
    OrderForm,
    kind_of,
    status_of_form,
)
from connect.modules.orders.infrastructure.models import (
    FormTemplateRow,
    OrderFormRow,
    TypeSettingsRow,
)
from connect.platform.persistence.field_keys import field_cipher
from connect.platform.security.field_crypto import place

_SEALED_AT = "orders_forms"
_SEALED_AS = "signer"


def _template(row: FormTemplateRow) -> FormTemplate:
    return FormTemplate(
        tenant_id=row.tenant_id,
        order_type=row.order_type,
        kind=kind_of(row.kind),
        title=row.title,
        wording=row.wording,
        required=row.required,
        signature=row.signature,
        document_kind=row.document_kind,
        updated_at=row.updated_at,
        updated_by=row.updated_by,
    )


class SqlFormStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def templates(self, tenant_id: UUID) -> builtins.list[FormTemplate]:
        rows = await self._session.scalars(
            select(FormTemplateRow)
            .where(FormTemplateRow.tenant_id == tenant_id)
            .order_by(FormTemplateRow.order_type, FormTemplateRow.kind)
        )
        return [_template(row) for row in rows]

    async def save_template(self, template: FormTemplate) -> None:
        values = {
            "title": template.title,
            "wording": template.wording,
            "required": template.required,
            "signature": template.signature,
            "document_kind": template.document_kind,
            "updated_at": template.updated_at,
            "updated_by": template.updated_by,
        }
        await self._session.execute(
            insert(FormTemplateRow)
            .values(
                tenant_id=template.tenant_id,
                order_type=template.order_type,
                kind=template.kind,
                **values,
            )
            .on_conflict_do_update(index_elements=["tenant_id", "order_type", "kind"], set_=values)
        )

    async def remove_template(self, tenant_id: UUID, order_type: str, kind: str) -> bool:
        result = await self._session.execute(
            delete(FormTemplateRow)
            .where(
                FormTemplateRow.tenant_id == tenant_id,
                FormTemplateRow.order_type == order_type,
                FormTemplateRow.kind == kind,
            )
            .returning(FormTemplateRow.kind)
        )
        return result.first() is not None

    async def _form(self, row: OrderFormRow) -> OrderForm:
        name = ""
        if row.signer_sealed is not None:
            cipher = await field_cipher(self._session)
            name = cipher.open(bytes(row.signer_sealed), place(_SEALED_AT, _SEALED_AS, row.id))
        return OrderForm(
            id=row.id,
            tenant_id=row.tenant_id,
            order_id=row.order_id,
            kind=kind_of(row.kind),
            title=row.title,
            document_id=row.document_id,
            printed_sha256=row.printed_sha256,
            printed_at=row.printed_at,
            printed_by=row.printed_by,
            status=status_of_form(row.status),
            signed_document_id=row.signed_document_id,
            signed_at=row.signed_at,
            signer_name=name,
            signer_relation=row.signer_relation,
            witnessed_by=row.witnessed_by,
            drawn=row.drawn,
            voided_at=row.voided_at,
            voided_by=row.voided_by,
            void_reason=row.void_reason,
        )

    async def _values(self, form: OrderForm) -> dict[str, object]:
        sealed: bytes | None = None
        if form.signer_name:
            cipher = await field_cipher(self._session)
            sealed = cipher.seal(form.signer_name, place(_SEALED_AT, _SEALED_AS, form.id))
        return {
            "tenant_id": form.tenant_id,
            "order_id": form.order_id,
            "kind": form.kind,
            "title": form.title,
            "status": form.status,
            "document_id": form.document_id,
            "printed_sha256": form.printed_sha256,
            "printed_at": form.printed_at,
            "printed_by": form.printed_by,
            "signed_document_id": form.signed_document_id,
            "signed_at": form.signed_at,
            "signer_sealed": sealed,
            "signer_relation": form.signer_relation,
            "witnessed_by": form.witnessed_by,
            "drawn": form.drawn,
            "voided_at": form.voided_at,
            "voided_by": form.voided_by,
            "void_reason": form.void_reason,
        }

    async def of_order(self, tenant_id: UUID, order_id: UUID) -> builtins.list[OrderForm]:
        rows = await self._session.scalars(
            select(OrderFormRow)
            .where(OrderFormRow.tenant_id == tenant_id, OrderFormRow.order_id == order_id)
            .order_by(OrderFormRow.printed_at, OrderFormRow.id)
            .execution_options(populate_existing=True)
        )
        return [await self._form(row) for row in rows]

    async def lock(self, tenant_id: UUID, form_id: UUID) -> OrderForm | None:
        row = await self._session.scalar(
            select(OrderFormRow)
            .where(OrderFormRow.id == form_id, OrderFormRow.tenant_id == tenant_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return await self._form(row) if row is not None else None

    async def add(self, form: OrderForm) -> None:
        self._session.add(OrderFormRow(id=form.id, **await self._values(form)))
        await self._session.flush()

    async def save(self, form: OrderForm) -> None:
        await self._session.execute(
            update(OrderFormRow)
            .where(OrderFormRow.id == form.id, OrderFormRow.tenant_id == form.tenant_id)
            .values(**await self._values(form))
        )


class SqlTypeSettings:
    """Which order types need an approval."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def approval_types(self, tenant_id: UUID) -> frozenset[str]:
        rows = await self._session.scalars(
            select(TypeSettingsRow.order_type).where(
                TypeSettingsRow.tenant_id == tenant_id, TypeSettingsRow.approval_required
            )
        )
        return frozenset(rows)

    async def save_approval(
        self, tenant_id: UUID, order_type: str, required: bool, *, by: UUID, at: datetime
    ) -> None:
        values = {"approval_required": required, "updated_at": at, "updated_by": by}
        await self._session.execute(
            insert(TypeSettingsRow)
            .values(tenant_id=tenant_id, order_type=order_type, **values)
            .on_conflict_do_update(index_elements=["tenant_id", "order_type"], set_=values)
        )
