"""Organization profile and branches, filled in during onboarding."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from functools import cache
from typing import TYPE_CHECKING
from uuid import UUID
from zoneinfo import available_timezones

from connect.platform.common.errors import ValidationError

if TYPE_CHECKING:
    from connect.modules.tenants.domain.branch_details import BranchDetails

_DIGITS = re.compile(r"\D")
_POSTAL = re.compile(r"^\d{5}(-\d{4})?$")
_STATE = re.compile(r"^[A-Z]{2}$")


@dataclass(frozen=True, slots=True)
class Address:
    line1: str = ""
    line2: str = ""
    city: str = ""
    state: str = ""
    postal_code: str = ""

    @property
    def is_complete(self) -> bool:
        return bool(self.line1 and self.city and self.state and self.postal_code)


@dataclass(frozen=True, slots=True)
class TenantProfile:
    tenant_id: UUID
    legal_name: str = ""
    tax_id: str = ""
    npi: str = ""
    address: Address = Address()
    go_live_date: date | None = None
    updated_at: datetime | None = None
    # How to reach the company (t_0086). Phone and fax are kept as 10 digits.
    phone: str = ""
    fax: str = ""
    email: str = ""
    # Not stored with the profile. The use case fills it in from the organization's type,
    # because what a complete profile needs depends on it.
    medical: bool = True

    @property
    def is_complete(self) -> bool:
        """What we need to know: who the organization is and where. A medical
        organization also gives its Tax ID. A business outside healthcare is not asked
        for a Tax ID or an NPI."""
        if not (self.legal_name and self.address.is_complete):
            return False
        return bool(self.tax_id) or not self.medical


@dataclass(frozen=True, slots=True)
class Branch:
    """An office or facility the organization works from.

    The billing identity (NPI, tax id, PTAN, taxonomy code) is optional and empty for a
    client that does not bill insurance. `tax_id` is sealed in storage and never shown in
    full. At most one branch of a tenant is the default for billing. A branch that records
    may point at is deactivated, not deleted. `legacy_id` and `source` are kept for loading
    the existing product's branches later; nothing writes them yet."""

    id: UUID
    tenant_id: UUID
    name: str
    address: Address
    phone: str
    npi: str
    created_at: datetime
    updated_at: datetime
    tax_id: str = ""
    ptan: str = ""
    taxonomy_code: str = ""
    # An IANA name such as America/New_York. Empty means the organization's own.
    time_zone: str = ""
    default_billing: bool = False
    active: bool = True
    legacy_id: str | None = None
    source: str | None = None
    # Sealed in storage like the tax id, never shown in full (t_0086).
    bank_account: str = ""
    # The old page's plainer values (t_0086). None: nothing kept yet.
    details: BranchDetails | None = None
    # The branch this one reports under, and the days that applies (t_0091). Changed only
    # through its own use case (`set_branch_parent`); saving the branch keeps it.
    parent_branch_id: UUID | None = None
    parent_from: date | None = None
    parent_until: date | None = None

    @property
    def bank_account_last4(self) -> str:
        return self.bank_account[-4:]

    @property
    def tax_id_last4(self) -> str:
        """All of the tax id a screen may show."""
        return _DIGITS.sub("", self.tax_id)[-4:]


def _text(value: str, *, limit: int) -> str:
    return " ".join(value.split())[:limit]


def clean_address(address: Address) -> Address:
    """Trim every part. A part that is filled in must be well formed; empty is allowed,
    because the profile is saved as a draft."""
    state = address.state.strip().upper()
    postal = address.postal_code.strip()
    if state and not _STATE.fullmatch(state):
        raise ValidationError("enter the state as two letters, such as VA")
    if postal and not _POSTAL.fullmatch(postal):
        raise ValidationError("enter a ZIP code like 22030 or 22030-1234")
    return Address(
        line1=_text(address.line1, limit=200),
        line2=_text(address.line2, limit=200),
        city=_text(address.city, limit=100),
        state=state,
        postal_code=postal,
    )


def clean_tax_id(value: str) -> str:
    """A federal EIN: nine digits, stored as 12-3456789. Empty is allowed in a draft."""
    if not value.strip():
        return ""
    digits = _DIGITS.sub("", value)
    if len(digits) != 9:
        raise ValidationError("enter the Tax ID (EIN) as nine digits")
    return f"{digits[:2]}-{digits[2:]}"


def clean_npi(value: str) -> str:
    """A National Provider Identifier: ten digits ending in a valid check digit."""
    if not value.strip():
        return ""
    digits = _DIGITS.sub("", value)
    if len(digits) != 10 or not _npi_check_digit_ok(digits):
        raise ValidationError("enter a valid 10-digit NPI")
    return digits


def _npi_check_digit_ok(digits: str) -> bool:
    # Luhn over the NPI with the 80840 health-industry prefix, as CMS defines it.
    total = 0
    for index, character in enumerate(reversed("80840" + digits)):
        number = int(character)
        if index % 2 == 1:
            number *= 2
            if number > 9:
                number -= 9
        total += number
    return total % 10 == 0


def clean_contact_phone(value: str, what: str) -> str:
    """A US phone or fax number, kept as 10 digits. Empty is allowed."""
    if not value.strip():
        return ""
    digits = _DIGITS.sub("", value)
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    if len(digits) != 10:
        raise ValidationError(f"{what} needs a 10-digit number")
    return digits


def clean_contact_email(value: str) -> str:
    text = value.strip()
    if text and ("@" not in text or " " in text or len(text) > 254):
        raise ValidationError("enter a valid email address")
    return text


def clean_legal_name(value: str) -> str:
    return _text(value, limit=200)


def clean_branch_name(value: str) -> str:
    cleaned = _text(value, limit=120)
    if not cleaned:
        raise ValidationError("enter a name for the branch")
    return cleaned


def clean_branch_phone(value: str) -> str:
    if not value.strip():
        return ""
    digits = _DIGITS.sub("", value)
    if not 10 <= len(digits) <= 15:
        raise ValidationError("enter a valid phone number")
    return f"+1{digits}" if len(digits) == 10 else f"+{digits}"


_PTAN = re.compile(r"^[A-Z0-9]{1,15}$")
# NUCC health care provider taxonomy codes: ten characters, the last one X.
_TAXONOMY = re.compile(r"^[0-9A-Z]{9}X$")


def clean_ptan(value: str) -> str:
    """A Medicare PTAN: letters and digits, at most 15. Empty is allowed."""
    cleaned = value.strip().upper().replace(" ", "").replace("-", "")
    if cleaned and not _PTAN.fullmatch(cleaned):
        raise ValidationError("enter the PTAN as letters and digits, at most 15")
    return cleaned


def clean_taxonomy_code(value: str) -> str:
    """A provider taxonomy code such as 332B00000X. Empty is allowed."""
    cleaned = value.strip().upper()
    if cleaned and not _TAXONOMY.fullmatch(cleaned):
        raise ValidationError("enter the taxonomy code as ten characters ending in X")
    return cleaned


def clean_time_zone(value: str) -> str:
    """An IANA time zone name such as America/Chicago. Empty means the organization's."""
    cleaned = value.strip()
    if not cleaned:
        return ""
    if cleaned not in _time_zones():
        raise ValidationError("choose a time zone such as America/New_York")
    return cleaned


@cache
def _time_zones() -> frozenset[str]:
    return frozenset(available_timezones())


def check_go_live_date(value: date | None, *, today: date) -> date | None:
    if value is not None and value < today:
        raise ValidationError("the go-live date cannot be in the past")
    return value
