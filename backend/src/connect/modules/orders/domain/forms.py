"""Order forms: the papers printed from an order (delivery and pickup tickets, the advance
notice of non-coverage, the assignment of benefits, consents, the client's own order form
and a barcode label), their wording per order type, and the forms an order needs.

A form is printed as a PDF from the order and filed on it as a document of `documents`.
Each kind has built-in wording; a client may write its own per order type, or once for
every type, and say whether the form is required and whether it takes a signature. A
required form counts when it is on the order and, if it takes a signature, signed.

Signing is done on a screen with the contact (or their representative) there: they type
their name and may draw a signature. The signed copy is the printed form with a signature
page added that names the SHA-256 of the form as printed, so the record proves what was
signed. The unsigned copy is kept, deactivated. A printed form is never changed: a newer
print of the same kind replaces an unsigned one, and a signed one stays until a person
voids it.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, get_args
from uuid import UUID

from connect.modules.orders.domain.orders import Order, OrderPurpose
from connect.platform.common.errors import ValidationError

FormKind = Literal[
    "delivery_ticket",
    "pickup_ticket",
    "abn",
    "aob",
    "consent",
    "order_form",
    "barcode_label",
]
FORM_KINDS: tuple[FormKind, ...] = get_args(FormKind)

FORM_LABEL: dict[FormKind, str] = {
    "delivery_ticket": "Delivery ticket",
    "pickup_ticket": "Pickup ticket",
    "abn": "Advance notice of non-coverage (ABN)",
    "aob": "Assignment of benefits",
    "consent": "Consent",
    "order_form": "Order form",
    "barcode_label": "Barcode label",
}

FOR_PURPOSES: dict[FormKind, frozenset[OrderPurpose]] = {
    "delivery_ticket": frozenset({"delivery", "exchange"}),
    "pickup_ticket": frozenset({"pickup", "exchange"}),
    "abn": frozenset({"delivery", "exchange"}),
    "aob": frozenset({"delivery", "exchange"}),
    "consent": frozenset({"delivery", "pickup", "exchange"}),
    "order_form": frozenset({"delivery", "pickup", "exchange"}),
    "barcode_label": frozenset({"delivery", "pickup", "exchange"}),
}
"""The orders each kind is for: a pickup order has no delivery ticket."""

UNSIGNED: frozenset[FormKind] = frozenset({"barcode_label"})
"""Kinds that never take a signature."""

DOCUMENT_KIND: dict[FormKind, str] = {
    "delivery_ticket": "DT",
    "pickup_ticket": "PT",
    "abn": "ABN",
    "aob": "AOB",
    "consent": "CONS",
    "order_form": "OFRM",
    "barcode_label": "LBL",
}
"""The document kind (a code of the `document_type` list) each form is filed as, unless
the client's wording names another."""

SIGNED_DOCUMENT_KIND: dict[FormKind, str] = {"delivery_ticket": "CD"}
"""A signed delivery ticket is filed as a completed delivery ticket."""

DEFAULT_WORDING: dict[FormKind, str] = {
    "delivery_ticket": (
        "I received the items listed above from {organization} in good working order. "
        "I was shown how to use and care for them, and I was given the instructions and "
        "the warranty information. I know whom to call with a question or a problem: "
        "{organization_phone}."
    ),
    "pickup_ticket": (
        "{organization} picked up the items listed above on the date below. The condition "
        "of each item is noted on this ticket."
    ),
    "abn": (
        "Your insurance may not pay for the items listed above. We expect it may not pay "
        "because they may not be found medically necessary or may not be covered for you. "
        "The estimated cost is shown for each item.\n"
        "Choose one option and sign below.\n"
        "Option 1: I want the items. Bill my insurance for a decision. If it does not pay, "
        "I am responsible for payment, and I can appeal.\n"
        "Option 2: I want the items, but do not bill my insurance. I pay now and cannot "
        "appeal.\n"
        "Option 3: I do not want the items. I am not responsible for payment, and I "
        "cannot appeal.\n"
        "Questions: {organization_phone}."
    ),
    "aob": (
        "I assign to {organization} the insurance benefits payable for the items and "
        "services on this order, and I ask my insurance to pay {organization} directly. I "
        "allow {organization} to share the information my insurance needs to decide and "
        "pay the claim. I understand I remain responsible for any amount my insurance does "
        "not pay, as the law and my plan allow."
    ),
    "consent": (
        "I agree to receive the items and services on this order from {organization}, and "
        "I agree that {organization} may share my information with my doctors and my "
        "insurance as needed to provide and bill for them. I may withdraw this consent in "
        "writing at any time, except for anything already done."
    ),
    "order_form": (
        "This is the order for the items listed above. Please check the details and sign below."
    ),
    "barcode_label": "",
}
"""Built-in wording, used when the client has written none for the order type."""

MAX_TITLE = 120
MAX_WORDING = 6000
MAX_NAME = 120
MAX_RELATION = 60
MAX_DRAWING_BYTES = 300 * 1024
MAX_VOID_REASON = 500
PLACEHOLDERS = ("{organization}", "{organization_phone}")

FormStatus = Literal["printed", "signed", "void"]


@dataclass(frozen=True, slots=True)
class FormTemplate:
    """A client's wording for one kind of form, for one order type (empty: every type)."""

    tenant_id: UUID
    order_type: str
    kind: FormKind
    title: str
    wording: str
    required: bool = False
    signature: bool = True
    """The form has a signature box and can be signed on screen."""
    document_kind: str = ""
    """The document kind to file it as. Empty: `DOCUMENT_KIND` of the form."""
    updated_at: datetime | None = None
    updated_by: UUID | None = None

    @property
    def filed_as(self) -> str:
        return self.document_kind or DOCUMENT_KIND[self.kind]


def built_in(tenant_id: UUID, kind: FormKind) -> FormTemplate:
    return FormTemplate(
        tenant_id=tenant_id,
        order_type="",
        kind=kind,
        title=FORM_LABEL[kind],
        wording=DEFAULT_WORDING[kind],
        signature=kind not in UNSIGNED,
    )


def template_for(
    templates: Sequence[FormTemplate], tenant_id: UUID, order_type: str, kind: FormKind
) -> FormTemplate:
    """The client's wording for the order type, else for every type, else the built-in."""
    own = next((t for t in templates if t.kind == kind and t.order_type == order_type), None)
    if own is None and order_type:
        own = next((t for t in templates if t.kind == kind and t.order_type == ""), None)
    return own or built_in(tenant_id, kind)


@dataclass(frozen=True, slots=True)
class OrderForm:
    """One form printed from an order. Its PDF is a document of `documents`."""

    id: UUID
    tenant_id: UUID
    order_id: UUID
    kind: FormKind
    title: str
    document_id: UUID
    """The form as printed."""
    printed_sha256: str
    printed_at: datetime
    printed_by: UUID | None
    status: FormStatus = "printed"
    signed_document_id: UUID | None = None
    """The signed copy: the form with its signature page."""
    signed_at: datetime | None = None
    signer_name: str = ""
    signer_relation: str = ""
    """Who signed, in their relation to the contact: self, spouse, guardian..."""
    witnessed_by: UUID | None = None
    """The person of the organization at the screen when it was signed."""
    drawn: bool = False
    """A signature was drawn as well as the name typed."""
    voided_at: datetime | None = None
    voided_by: UUID | None = None
    void_reason: str = ""

    @property
    def current_document_id(self) -> UUID:
        return self.signed_document_id or self.document_id


@dataclass(frozen=True, slots=True)
class Person:
    """The contact as a form prints them, asked of `contacts`."""

    name: str
    birth_date: str = ""
    phone: str = ""
    address: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Organization:
    """Who prints the form, asked of `tenants`: the branch when the order has one."""

    name: str
    phone: str = ""
    address: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class SheetLine:
    code: str
    quantity: int
    charge_cents: int | None = None
    price_type: str = ""
    modifiers: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class SheetPolicy:
    rank: str
    payer: str
    plan: str = ""


@dataclass(frozen=True, slots=True)
class Sheet:
    """Everything one printed form shows."""

    kind: FormKind
    title: str
    organization: Organization
    order_number: str
    printed_on: str
    """ISO date."""
    person: Person
    order_type: str = ""
    order_date: str = ""
    needed_date: str = ""
    prescriber: str = ""
    purpose: OrderPurpose = "delivery"
    lines: tuple[SheetLine, ...] = ()
    policies: tuple[SheetPolicy, ...] = ()
    self_pay: bool = False
    wording: str = ""
    signature: bool = True


@dataclass(frozen=True, slots=True)
class SignaturePage:
    """The page added to a printed form when it is signed."""

    form_title: str
    order_number: str
    printed_sha256: str
    signer_name: str
    signer_relation: str
    signed_at: datetime
    witness: str
    drawing: bytes = b""
    """The drawn signature as a PNG, or empty when only the name was typed."""
    statement: str = field(
        default="By typing my name, and drawing my signature when I did, I sign the form "
        "named above as it was printed."
    )


def kind_of(value: object) -> FormKind:
    for kind in FORM_KINDS:
        if kind == value:
            return kind
    raise ValidationError(f"{str(value)[:40]} is not a kind of order form")


def status_of_form(value: object) -> FormStatus:
    if value == "signed":
        return "signed"
    if value == "void":
        return "void"
    return "printed"


def fill(wording: str, organization: Organization) -> str:
    return wording.replace(
        "{organization_phone}", organization.phone or "the number on file"
    ).replace("{organization}", organization.name or "us")


def clean_template(
    tenant_id: UUID,
    order_type: str,
    kind: FormKind,
    *,
    title: str,
    wording: str,
    required: bool,
    signature: bool,
    document_kind: str,
    at: datetime,
    by: UUID,
) -> FormTemplate:
    cleaned_title = " ".join(title.split()) or FORM_LABEL[kind]
    if len(cleaned_title) > MAX_TITLE:
        raise ValidationError(f"the title can be at most {MAX_TITLE} characters")
    text = wording.replace("\r\n", "\n").strip()
    if len(text) > MAX_WORDING:
        raise ValidationError(f"the wording can be at most {MAX_WORDING} characters")
    if kind in UNSIGNED and signature:
        raise ValidationError("a barcode label is not signed")
    code = document_kind.strip().upper()
    if len(code) > 20:
        raise ValidationError("the document kind is a code of at most 20 characters")
    return FormTemplate(
        tenant_id=tenant_id,
        order_type=order_type.strip(),
        kind=kind,
        title=cleaned_title,
        wording=text,
        required=required,
        signature=signature and kind not in UNSIGNED,
        document_kind=code,
        updated_at=at,
        updated_by=by,
    )


def signer(name: str, relation: str, drawing: bytes) -> tuple[str, str, bytes]:
    """The typed name (two letters at least), the relation and the drawing, checked."""
    cleaned = " ".join(name.split())
    if sum(1 for character in cleaned if character.isalpha()) < 2:
        raise ValidationError("type the full name of the person signing")
    if len(cleaned) > MAX_NAME:
        raise ValidationError(f"keep the name under {MAX_NAME} characters")
    kin = " ".join(relation.split()) or "Self"
    if len(kin) > MAX_RELATION:
        raise ValidationError(f"keep the relation under {MAX_RELATION} characters")
    if len(drawing) > MAX_DRAWING_BYTES:
        raise ValidationError("the drawn signature is too large")
    if drawing and not drawing.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValidationError("the drawn signature must be a PNG picture")
    return cleaned, kin, drawing


def kinds_for(order: Order) -> tuple[FormKind, ...]:
    """The kinds of form that fit the order's purpose."""
    return tuple(kind for kind in FORM_KINDS if order.purpose in FOR_PURPOSES[kind])


def required_kinds(order: Order, templates: Sequence[FormTemplate]) -> tuple[FormTemplate, ...]:
    """The forms the order needs: those whose wording for its type (else for every type)
    is marked required, and that fit its purpose."""
    found = (
        template_for(templates, order.tenant_id, order.order_type, k) for k in kinds_for(order)
    )
    return tuple(template for template in found if template.required)


def missing(
    order: Order, templates: Sequence[FormTemplate], forms: Sequence[OrderForm]
) -> tuple[str, ...]:
    """What the order still needs, in words: a required form not printed, or printed and
    not signed when it takes a signature."""
    gaps: list[str] = []
    live: dict[FormKind, list[OrderForm]] = {}
    for form in forms:
        if form.status != "void":
            live.setdefault(form.kind, []).append(form)
    for template in required_kinds(order, templates):
        have = live.get(template.kind, [])
        if not have:
            gaps.append(f"{template.title} not printed")
        elif template.signature and not any(form.status == "signed" for form in have):
            gaps.append(f"{template.title} not signed")
    return tuple(gaps)
