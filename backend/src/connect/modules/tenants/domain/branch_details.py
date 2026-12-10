"""The plainer details of a branch office: the old Branch Office page's values that carry no
rule beyond being well formed (t_0086).

They are stored together, one `details` value per branch, so a later field is not another
column. The bank account number is not here: it is sealed in its own column, like the tax id.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field, fields
from datetime import datetime
from typing import Any
from uuid import UUID

from connect.modules.tenants.domain.organization import (
    Address,
    clean_address,
    clean_npi,
    clean_taxonomy_code,
)
from connect.platform.common.errors import ValidationError

_DIGITS = re.compile(r"\D")
# A CLIA number: two digits, the letter D, seven digits (05D0123456).
_CLIA = re.compile(r"^\d{2}D\d{7}$")

TAX_ID_TYPES: dict[str, str] = {"ein": "EIN", "ssn": "SSN"}
CONTACT_METHODS: dict[str, str] = {"phone": "Phone", "fax": "Fax", "email": "Email", "mail": "Mail"}
CONTRACT_TYPES: dict[str, str] = {
    "contracted": "Contracted",
    "non_contracted": "Non-Contracted",
    "in_network": "In Network",
    "out_of_network": "Out of Network",
}
PAYMENT_PROVIDERS: dict[str, str] = {"run_payments": "Run Payments", "fluidpay": "FluidPay"}
MAX_TICKET_TEMPLATES = 20


def _text(value: str, limit: int) -> str:
    return " ".join(value.split())[:limit]


def _choice(value: str, allowed: Mapping[str, str], what: str) -> str:
    code = value.strip()
    if code and code not in allowed:
        raise ValidationError(f"choose {what} from the list")
    return code


def _phone(value: str, what: str) -> str:
    if not value.strip():
        return ""
    digits = _DIGITS.sub("", value)
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    if len(digits) != 10:
        raise ValidationError(f"{what} needs a 10-digit number")
    return digits


def _email(value: str) -> str:
    text = value.strip()
    if text and ("@" not in text or " " in text or len(text) > 125):
        raise ValidationError("enter a valid email address")
    return text


def clean_clia(value: str, what: str) -> str:
    code = value.strip().upper()
    if code and not _CLIA.fullmatch(code):
        raise ValidationError(f"{what} is ten characters like 05D0123456")
    return code


def clean_bank_account(value: str) -> str:
    """A bank account number: 4 to 17 digits. Empty removes it."""
    if not value.strip():
        return ""
    digits = _DIGITS.sub("", value)
    if not 4 <= len(digits) <= 17:
        raise ValidationError("a bank account number is 4 to 17 digits")
    return digits


@dataclass(frozen=True, slots=True)
class TicketTemplate:
    """A delivery ticket template the branch prints with: the organization's order form
    wording for one order type (empty: the wording for every type)."""

    id: UUID
    order_type: str
    created_at: datetime
    created_by: UUID | None = None
    active: bool = True


@dataclass(frozen=True, slots=True)
class BranchDetails:
    """What a branch keeps beyond its columns."""

    in_house: bool = False
    default_npi: bool = False
    """The branch whose NPI is used when a record names none. At most one branch."""
    default_branch: bool = False
    """The branch new records start with. At most one branch."""
    company: str = ""
    alias_name: str = ""
    tax_id_type: str = ""
    """From `TAX_ID_TYPES`."""
    branch_no: str = ""
    dba: str = ""
    """The trade name the branch does business as."""
    legacy_reference: str = ""
    bank_name: str = ""
    performing_clia: str = ""
    reporting_clia: str = ""
    fee_schedule_id: UUID | None = None
    facility_contract_type: str = ""
    """From `CONTRACT_TYPES`."""
    physician_first_name: str = ""
    physician_last_name: str = ""
    facility_name_box32: str = ""
    """The service facility name printed in box 32 of the claim form."""
    rendering_npi: str = ""
    shared_taxonomy_24j: str = ""
    payment_provider: str = ""
    """From `PAYMENT_PROVIDERS`."""
    notes: str = ""
    preferred_contact_method: str = ""
    """From `CONTACT_METHODS`."""
    alternate_phone: str = ""
    fax: str = ""
    email: str = ""
    pay_to: Address = field(default_factory=Address)
    """Where payers send payment. Empty: the billing address."""
    ticket_templates: tuple[TicketTemplate, ...] = ()


def clean_branch_details(details: BranchDetails) -> BranchDetails:
    return BranchDetails(
        in_house=details.in_house,
        default_npi=details.default_npi,
        default_branch=details.default_branch,
        company=_text(details.company, 200),
        alias_name=_text(details.alias_name, 120),
        tax_id_type=_choice(details.tax_id_type, TAX_ID_TYPES, "the tax id type"),
        branch_no=_text(details.branch_no, 40),
        dba=_text(details.dba, 200),
        legacy_reference=_text(details.legacy_reference, 60),
        bank_name=_text(details.bank_name, 120),
        performing_clia=clean_clia(details.performing_clia, "the performing facility CLIA"),
        reporting_clia=clean_clia(details.reporting_clia, "the reporting facility CLIA"),
        fee_schedule_id=details.fee_schedule_id,
        facility_contract_type=_choice(
            details.facility_contract_type, CONTRACT_TYPES, "the facility contract type"
        ),
        physician_first_name=_text(details.physician_first_name, 60),
        physician_last_name=_text(details.physician_last_name, 60),
        facility_name_box32=_text(details.facility_name_box32, 120),
        rendering_npi=clean_npi(details.rendering_npi),
        shared_taxonomy_24j=clean_taxonomy_code(details.shared_taxonomy_24j),
        payment_provider=_choice(
            details.payment_provider, PAYMENT_PROVIDERS, "the payment provider"
        ),
        notes=details.notes.strip()[:2000],
        preferred_contact_method=_choice(
            details.preferred_contact_method, CONTACT_METHODS, "the preferred contact method"
        ),
        alternate_phone=_phone(details.alternate_phone, "the alternate phone"),
        fax=_phone(details.fax, "the fax"),
        email=_email(details.email),
        pay_to=clean_address(details.pay_to),
        ticket_templates=details.ticket_templates,
    )


def clean_ticket_order_type(value: str) -> str:
    return _text(value, 20)


def _uuid(value: object) -> UUID | None:
    try:
        return UUID(str(value)) if value else None
    except ValueError:
        return None


def _datetime(value: object) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value)) if value else None
    except ValueError:
        return None


def _templates(value: object) -> tuple[TicketTemplate, ...]:
    if not isinstance(value, list):
        return ()
    found: list[TicketTemplate] = []
    for entry in value:  # type: ignore[reportUnknownVariableType]
        if not isinstance(entry, Mapping):
            continue
        item: Mapping[str, Any] = entry  # type: ignore[assignment]
        key = _uuid(item.get("id"))
        at = _datetime(item.get("created_at"))
        if key is None or at is None:
            continue
        found.append(
            TicketTemplate(
                id=key,
                order_type=str(item.get("order_type", "")),
                created_at=at,
                created_by=_uuid(item.get("created_by")),
                active=bool(item.get("active", True)),
            )
        )
    return tuple(found)


def branch_details_of(value: object) -> BranchDetails:
    """The details as stored, unknown keys dropped."""
    if not isinstance(value, Mapping):
        return BranchDetails()
    stored_value: Mapping[str, Any] = value  # type: ignore[assignment]
    names = {item.name for item in fields(BranchDetails)}
    found: dict[str, Any] = {k: v for k, v in stored_value.items() if k in names}
    found["fee_schedule_id"] = _uuid(found.get("fee_schedule_id"))
    pay_to = found.get("pay_to")
    found["pay_to"] = (
        Address(**{k: str(v) for k, v in pay_to.items() if k in {f.name for f in fields(Address)}})  # type: ignore[reportUnknownVariableType]
        if isinstance(pay_to, Mapping)
        else Address()
    )
    found["ticket_templates"] = _templates(found.get("ticket_templates"))
    return BranchDetails(**found)


def stored_branch_details(details: BranchDetails) -> dict[str, Any]:
    """The details as kept in the database: plain JSON values."""
    values: dict[str, Any] = {}
    for item in fields(details):
        value = getattr(details, item.name)
        if isinstance(value, UUID):
            value = str(value)
        elif isinstance(value, Address):
            value = {f.name: getattr(value, f.name) for f in fields(value)}
        elif item.name == "ticket_templates":
            value = [
                {
                    "id": str(entry.id),
                    "order_type": entry.order_type,
                    "created_at": entry.created_at.isoformat(),
                    "created_by": str(entry.created_by) if entry.created_by else None,
                    "active": entry.active,
                }
                for entry in details.ticket_templates
            ]
        values[item.name] = value
    return values
