"""Order forms: the client's wording per order type, printing a form from an order as a
PDF filed on the order through `documents`, signing it on a screen, voiding it, and what
the order forms check reads.

Printing reads the order, its insurance, the contact (from `contacts`) and the
organization or the order's branch (from `tenants`) at that moment. A new print of a kind
replaces an unsigned print of the same kind (its document is deactivated); a signed form
stays until a person voids it. A cancelled order prints nothing.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime
from uuid import UUID, uuid4

from connect.modules.orders.application.ports import (
    FormFacts,
    FormFiles,
    FormPrinter,
    FormStore,
    InsuranceStore,
    ListSource,
    OrderStore,
)
from connect.modules.orders.domain.checks import ANY_TYPE
from connect.modules.orders.domain.forms import (
    MAX_VOID_REASON,
    SIGNED_DOCUMENT_KIND,
    FormKind,
    FormTemplate,
    OrderForm,
    Sheet,
    SheetLine,
    SheetPolicy,
    SignaturePage,
    clean_template,
    fill,
    kinds_for,
    missing,
    required_kinds,
    signer,
    template_for,
)
from connect.modules.orders.domain.insurance import RANK_LABEL
from connect.modules.orders.domain.orders import Order
from connect.modules.reference.domain.lists import allows, label_of
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError
from connect.platform.common.time import utcnow


@dataclass(frozen=True, slots=True)
class FormNeed:
    """One kind of form for an order: its wording in force, and the forms printed of it."""

    template: FormTemplate
    forms: tuple[OrderForm, ...]
    """Oldest first, void ones included."""

    @property
    def done(self) -> bool:
        live = [form for form in self.forms if form.status != "void"]
        if not live:
            return False
        return not self.template.signature or any(form.status == "signed" for form in live)


class OrderFormService:
    def __init__(
        self,
        store: FormStore,
        orders: OrderStore,
        lists: ListSource,
        *,
        printer: FormPrinter,
        files: FormFiles,
        facts: FormFacts,
        insurance: InsuranceStore | None = None,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._store = store
        self._orders = orders
        self._lists = lists
        self._printer = printer
        self._files = files
        self._facts = facts
        # The policies the order bills, printed on the form. None: none is printed.
        self._insurance = insurance
        self._now = now
        self._new_id = new_id

    async def _order(self, tenant_id: UUID, order_id: UUID) -> Order:
        found = await self._orders.get(tenant_id, order_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that order is not in your records")
        return found

    # ---- wording per order type ------------------------------------------------------------

    async def templates(self, tenant_id: UUID) -> list[FormTemplate]:
        return await self._store.templates(tenant_id)

    async def save_template(
        self,
        tenant_id: UUID,
        by: UUID,
        order_type: str,
        kind: FormKind,
        *,
        title: str,
        wording: str,
        required: bool,
        signature: bool,
        document_kind: str,
    ) -> FormTemplate:
        """The client's wording for one kind of form for an order type (empty: every type
        without its own)."""
        code = order_type.strip()
        if code != ANY_TYPE and not allows(
            await self._lists.current(tenant_id), "order_type", code
        ):
            raise ValidationError("choose the order type from the list")
        template = clean_template(
            tenant_id,
            code,
            kind,
            title=title,
            wording=wording,
            required=required,
            signature=signature,
            document_kind=document_kind,
            at=self._now(),
            by=by,
        )
        await self._store.save_template(template)
        return template

    async def remove_template(self, tenant_id: UUID, order_type: str, kind: FormKind) -> None:
        """The order type uses the wording for every type again, else the built-in."""
        if not await self._store.remove_template(tenant_id, order_type.strip(), kind):
            raise NotFoundError("there is no wording of that kind for that order type")

    # ---- an order's forms ----------------------------------------------------------------

    async def needs(self, tenant_id: UUID, order_id: UUID) -> list[FormNeed]:
        """Every kind of form that fits the order, with its wording in force and the forms
        printed of it."""
        order = await self._order(tenant_id, order_id)
        templates = await self._store.templates(tenant_id)
        forms = await self._store.of_order(tenant_id, order_id)
        return [
            FormNeed(
                template=template_for(templates, tenant_id, order.order_type, kind),
                forms=tuple(form for form in forms if form.kind == kind),
            )
            for kind in kinds_for(order)
        ]

    async def of_order(self, tenant_id: UUID, order_id: UUID) -> list[OrderForm]:
        await self._order(tenant_id, order_id)
        return await self._store.of_order(tenant_id, order_id)

    async def missing(self, order: Order) -> tuple[str, ...]:
        """What the order forms check reads: the required forms not printed or not signed."""
        templates = await self._store.templates(order.tenant_id)
        if not required_kinds(order, templates):
            return ()
        return missing(order, templates, await self._store.of_order(order.tenant_id, order.id))

    async def _sheet(self, order: Order, template: FormTemplate) -> Sheet:
        person = await self._facts.person(order.tenant_id, order.contact_id)
        if person is None:
            raise ConflictError("the order's contact is not in your records")
        organization = await self._facts.organization(order.tenant_id, order.branch_id)
        policies = (
            await self._insurance.of_order(order.tenant_id, order.id)
            if self._insurance is not None and not order.self_pay
            else []
        )
        lists = await self._lists.current(order.tenant_id)
        return Sheet(
            kind=template.kind,
            title=template.title,
            organization=organization,
            order_number=order.number,
            printed_on=self._now().date().isoformat(),
            person=person,
            order_type=label_of(lists, "order_type", order.order_type) if order.order_type else "",
            order_date=order.order_date,
            needed_date=order.needed_date,
            prescriber=" ".join(
                part
                for part in (
                    order.prescriber_name,
                    f"(NPI {order.prescriber_npi})" if order.prescriber_npi else "",
                )
                if part
            ),
            purpose=order.purpose,
            lines=tuple(
                SheetLine(
                    code=item.code,
                    quantity=item.quantity,
                    charge_cents=item.charge_cents,
                    price_type=label_of(lists, "price_type", item.price_type)
                    if item.price_type
                    else "",
                    modifiers=item.modifiers,
                )
                for item in order.items
            ),
            policies=tuple(
                SheetPolicy(
                    RANK_LABEL.get(p.rank, str(p.rank)), p.payer_name or p.payer_id, p.plan_name
                )
                for p in policies
            ),
            self_pay=order.self_pay,
            wording=fill(template.wording, organization),
            signature=template.signature,
        )

    async def print_form(
        self, tenant_id: UUID, by: UUID, order_id: UUID, kind: FormKind
    ) -> OrderForm:
        """Print a form from the order now and file it on the order. An unsigned print of
        the same kind is replaced."""
        order = await self._order(tenant_id, order_id)
        if order.status == "cancelled":
            raise ConflictError("a cancelled order prints no forms")
        if kind not in kinds_for(order):
            raise ValidationError("that form is not for this kind of order")
        templates = await self._store.templates(tenant_id)
        template = template_for(templates, tenant_id, order.order_type, kind)
        data = self._printer.pdf(await self._sheet(order, template))
        title = f"{template.title} - {order.number}"
        document_id = await self._files.keep(
            tenant_id, order.id, template.filed_as, title, data, by=by
        )
        now = self._now()
        for earlier in await self._store.of_order(tenant_id, order_id):
            if earlier.kind == kind and earlier.status == "printed":
                await self._store.save(
                    replace(
                        earlier,
                        status="void",
                        voided_at=now,
                        voided_by=by,
                        void_reason="Replaced by a newer print",
                    )
                )
                await self._files.retire(tenant_id, earlier.document_id)
        form = OrderForm(
            id=self._new_id(),
            tenant_id=tenant_id,
            order_id=order.id,
            kind=kind,
            title=template.title,
            document_id=document_id,
            printed_sha256=hashlib.sha256(data).hexdigest(),
            printed_at=now,
            printed_by=by,
        )
        await self._store.add(form)
        return form

    async def _form(self, tenant_id: UUID, order_id: UUID, form_id: UUID) -> OrderForm:
        found = await self._store.lock(tenant_id, form_id)
        if found is None or found.tenant_id != tenant_id or found.order_id != order_id:
            raise NotFoundError("that form is not on this order")
        return found

    async def sign(
        self,
        tenant_id: UUID,
        by: UUID,
        order_id: UUID,
        form_id: UUID,
        *,
        name: str,
        relation: str,
        drawing: bytes,
        witness: str,
    ) -> OrderForm:
        """The contact, or someone for them, signs a printed form on the screen of the
        person `by`. The signed copy is filed on the order; the unsigned one is kept,
        deactivated."""
        order = await self._order(tenant_id, order_id)
        if order.status == "cancelled":
            raise ConflictError("a cancelled order's forms are not signed")
        form = await self._form(tenant_id, order_id, form_id)
        if form.status != "printed":
            raise ConflictError(
                "this form is signed already" if form.status == "signed" else "this form is void"
            )
        templates = await self._store.templates(tenant_id)
        template = template_for(templates, tenant_id, order.order_type, form.kind)
        if not template.signature:
            raise ConflictError("this form takes no signature")
        typed, kin, drawn = signer(name, relation, drawing)
        printed = await self._files.read(tenant_id, form.document_id)
        if hashlib.sha256(printed).hexdigest() != form.printed_sha256:
            raise ConflictError("the printed form changed since it was printed: print it again")
        now = self._now()
        data = self._printer.signed(
            printed,
            SignaturePage(
                form_title=form.title,
                order_number=order.number,
                printed_sha256=form.printed_sha256,
                signer_name=typed,
                signer_relation=kin,
                signed_at=now,
                witness=" ".join(witness.split()) or "A team member",
                drawing=drawn,
            ),
        )
        signed_id = await self._files.keep(
            tenant_id,
            order.id,
            SIGNED_DOCUMENT_KIND.get(form.kind, template.filed_as),
            f"{form.title} - {order.number} (signed)",
            data,
            by=by,
        )
        await self._files.retire(tenant_id, form.document_id)
        signed = replace(
            form,
            status="signed",
            signed_document_id=signed_id,
            signed_at=now,
            signer_name=typed,
            signer_relation=kin,
            witnessed_by=by,
            drawn=bool(drawn),
        )
        await self._store.save(signed)
        return signed

    async def void(
        self, tenant_id: UUID, by: UUID, order_id: UUID, form_id: UUID, reason: str
    ) -> OrderForm:
        """A person voids a form, signed or not, with a reason. Its documents are kept,
        deactivated."""
        await self._order(tenant_id, order_id)
        form = await self._form(tenant_id, order_id, form_id)
        if form.status == "void":
            raise ConflictError("this form is void already")
        cleaned = " ".join(reason.split())
        if not cleaned:
            raise ValidationError("say why the form is void")
        if len(cleaned) > MAX_VOID_REASON:
            raise ValidationError(f"the reason can be at most {MAX_VOID_REASON} characters")
        await self._files.retire(tenant_id, form.current_document_id)
        voided = replace(
            form, status="void", voided_at=self._now(), voided_by=by, void_reason=cleaned
        )
        await self._store.save(voided)
        return voided
