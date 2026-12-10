"""The plainer details of a location: the old Warehouse page's values beyond its code, name,
branch and delivery address (t_0086). Kept together, one `details` value per location."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field, fields
from datetime import date
from typing import Any
from uuid import UUID

from connect.platform.common.errors import ValidationError

_DIGITS = re.compile(r"\D")
_STATE = re.compile(r"^[A-Z]{2}$")
_ZIP = re.compile(r"^\d{5}(-\d{4})?$")
MAX_REORDER_ALERT = 1_000_000


def _text(value: str, limit: int) -> str:
    return " ".join(value.split())[:limit]


def _phone(value: str, what: str) -> str:
    if not value.strip():
        return ""
    digits = _DIGITS.sub("", value)
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    if len(digits) != 10:
        raise ValidationError(f"{what} needs a 10-digit number")
    return digits


@dataclass(frozen=True, slots=True)
class BillingAddress:
    company: str = ""
    line1: str = ""
    line2: str = ""
    city: str = ""
    region: str = ""
    postal_code: str = ""


@dataclass(frozen=True, slots=True)
class Permit:
    """A permit the location holds to keep or hand out equipment (an oxygen or a pharmacy
    permit, a business license)."""

    number: str = ""
    kind: str = ""
    authority: str = ""
    issued_on: date | None = None
    expires_on: date | None = None


@dataclass(frozen=True, slots=True)
class LocationDetails:
    servicing_location_id: UUID | None = None
    """The warehouse that restocks this one, such as a vehicle's home warehouse."""
    auto_purchase: bool = False
    """Stock below the alert is ordered for it automatically."""
    reorder_alert: int | None = None
    """The quantity on hand that raises a reorder alert; None: no alert."""
    description: str = ""
    contact_last_name: str = ""
    mobile: str = ""
    permit: Permit = field(default_factory=Permit)
    billing: BillingAddress = field(default_factory=BillingAddress)


def clean_location_details(details: LocationDetails, *, own_id: UUID | None) -> LocationDetails:
    alert = details.reorder_alert
    if alert is not None and (isinstance(alert, bool) or not 0 <= alert <= MAX_REORDER_ALERT):
        raise ValidationError(f"a reorder alert is 0 to {MAX_REORDER_ALERT}, or none")
    if own_id is not None and details.servicing_location_id == own_id:
        raise ValidationError("a location cannot be its own servicing warehouse")
    permit = details.permit
    if permit.issued_on and permit.expires_on and permit.expires_on < permit.issued_on:
        raise ValidationError("the permit expires before it is issued")
    billing = details.billing
    region = billing.region.strip().upper()
    if region and not _STATE.fullmatch(region):
        raise ValidationError("enter the billing state as two letters, such as VA")
    postal = billing.postal_code.strip()
    if postal and not _ZIP.fullmatch(postal):
        raise ValidationError("enter the billing ZIP like 22030 or 22030-1234")
    return LocationDetails(
        servicing_location_id=details.servicing_location_id,
        auto_purchase=details.auto_purchase,
        reorder_alert=alert,
        description=details.description.strip()[:2000],
        contact_last_name=_text(details.contact_last_name, 60),
        mobile=_phone(details.mobile, "the mobile"),
        permit=Permit(
            number=_text(permit.number, 60),
            kind=_text(permit.kind, 60),
            authority=_text(permit.authority, 120),
            issued_on=permit.issued_on,
            expires_on=permit.expires_on,
        ),
        billing=BillingAddress(
            company=_text(billing.company, 200),
            line1=_text(billing.line1, 120),
            line2=_text(billing.line2, 120),
            city=_text(billing.city, 60),
            region=region,
            postal_code=postal,
        ),
    )


def _uuid(value: object) -> UUID | None:
    try:
        return UUID(str(value)) if value else None
    except ValueError:
        return None


def _date(value: object) -> date | None:
    try:
        return date.fromisoformat(str(value)) if value else None
    except ValueError:
        return None


def _pick(kind: type[Any], value: object) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        return {}
    stored: Mapping[str, Any] = value  # type: ignore[assignment]
    names = {item.name for item in fields(kind)}
    return {key: item for key, item in stored.items() if key in names}


def location_details_of(value: object) -> LocationDetails:
    """The details as stored, unknown keys dropped."""
    found = _pick(LocationDetails, value)
    found["servicing_location_id"] = _uuid(found.get("servicing_location_id"))
    alert = found.get("reorder_alert")
    found["reorder_alert"] = (
        alert if isinstance(alert, int) and not isinstance(alert, bool) else None
    )
    permit = _pick(Permit, found.get("permit"))
    permit["issued_on"] = _date(permit.get("issued_on"))
    permit["expires_on"] = _date(permit.get("expires_on"))
    found["permit"] = Permit(**permit)
    found["billing"] = BillingAddress(
        **{k: str(v) for k, v in _pick(BillingAddress, found.get("billing")).items()}
    )
    return LocationDetails(**found)


def stored_location_details(details: LocationDetails) -> dict[str, Any]:
    permit = details.permit
    return {
        "servicing_location_id": (
            str(details.servicing_location_id) if details.servicing_location_id else None
        ),
        "auto_purchase": details.auto_purchase,
        "reorder_alert": details.reorder_alert,
        "description": details.description,
        "contact_last_name": details.contact_last_name,
        "mobile": details.mobile,
        "permit": {
            "number": permit.number,
            "kind": permit.kind,
            "authority": permit.authority,
            "issued_on": permit.issued_on.isoformat() if permit.issued_on else None,
            "expires_on": permit.expires_on.isoformat() if permit.expires_on else None,
        },
        "billing": {
            item.name: getattr(details.billing, item.name) for item in fields(BillingAddress)
        },
    }
