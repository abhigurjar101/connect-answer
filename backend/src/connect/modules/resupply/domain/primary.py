"""The contact's primary mask and tubing: which item of the program is their current mask
and tubing, with the product and its size.

A program may hold several masks (full face, nasal, pillows) and several tubings (standard,
heated); their items carry the role `mask` or `tubing`. An enrolment's primary for a role
names one of those items, with the product the contact uses and its size. While it is set,
the enrolment's cycles take only that item of the role, and the cycle's line carries the
product and size, so the order is made for what the contact really uses. A person changes
it; every change is a history line that is never changed.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, get_args
from uuid import UUID

from connect.modules.resupply.domain.programs import ProgramItem, clean_code
from connect.platform.common.errors import ValidationError

PrimaryRole = Literal["mask", "tubing"]
PRIMARY_ROLES: tuple[PrimaryRole, ...] = get_args(PrimaryRole)
PRIMARY_ROLE_LABEL: dict[PrimaryRole, str] = {"mask": "Mask", "tubing": "Tubing"}
MAX_PRODUCT = 120
MAX_SIZE = 40


def primary_role_of(value: str) -> PrimaryRole:
    for role in PRIMARY_ROLES:
        if role == value:
            return role
    raise ValidationError(f"{value[:20]} is not mask or tubing")


@dataclass(frozen=True, slots=True)
class PrimaryLine:
    """The contact's current item of one role."""

    role: PrimaryRole
    code: str
    product: str = ""
    """The product the contact uses, in the client's words (the maker's name or number)."""
    size: str = ""
    set_at: datetime | None = None
    set_by: UUID | None = None

    @property
    def text(self) -> str:
        """`AirFit N20, medium`, or empty."""
        return ", ".join(p for p in (self.product, self.size) if p)


@dataclass(frozen=True, slots=True)
class PrimaryChange:
    """One change of a primary. Only ever added."""

    id: UUID
    tenant_id: UUID
    enrolment_id: UUID
    role: PrimaryRole
    at: datetime
    before: PrimaryLine | None = None
    after: PrimaryLine | None = None
    """None when the primary was cleared."""
    by_user: UUID | None = None
    reason: str = ""


def _words(value: str, what: str, limit: int) -> str:
    text = " ".join(value.split())
    if len(text) > limit:
        raise ValidationError(f"{what} is at most {limit} characters")
    return text


def clean_primary(
    role: PrimaryRole,
    code: str,
    *,
    product: str,
    size: str,
    items: Sequence[ProgramItem],
    codes: Sequence[str],
) -> PrimaryLine:
    """The primary, cleaned: its code is one of the enrolment's items and, when the program
    marks items of the role, one of those."""
    cleaned = clean_code(code)
    if cleaned not in codes:
        raise ValidationError(f"{cleaned} is not an item of this enrolment")
    of_role = [i.code for i in items if i.role == role]
    if of_role and cleaned not in of_role:
        label = PRIMARY_ROLE_LABEL[role].lower()
        raise ValidationError(f"{cleaned} is not a {label} of the program ({', '.join(of_role)})")
    return PrimaryLine(
        role=role,
        code=cleaned,
        product=_words(product, "the product", MAX_PRODUCT),
        size=_words(size, "the size", MAX_SIZE),
    )


def chosen_items(items: Sequence[ProgramItem], primary: Sequence[PrimaryLine]) -> list[ProgramItem]:
    """The items a cycle takes: of a role with a primary, only the primary's item; every
    other item as it is."""
    chosen = {line.role: line.code for line in primary}
    return [i for i in items if not i.role or i.role not in chosen or chosen[i.role] == i.code]


def product_of(primary: Sequence[PrimaryLine], code: str) -> str:
    """The product and size the primary names for this item, or empty."""
    return next((line.text for line in primary if line.code == code), "")
