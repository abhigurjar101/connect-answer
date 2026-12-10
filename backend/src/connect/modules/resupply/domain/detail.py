"""A resupply order's detail: what a person sets on a cycle before its draft order is made.

The old resupply order screens set the owner, the assignee and the order's detail (STAT,
the billing date, the ordering doctor, the rendering provider, the facility, two marketing
people, the place of service, up to four diagnoses, the patient's financial responsibility)
and a price line per product (manufacturer, charge, allowed, a reference, special price,
self pay). The cycle keeps them (t_0084) until its draft order is made; the order then
carries the owner, the assignee, the ordering doctor, the charges and self pay, and the
rest stays readable on the cycle.

Doctors, the rendering provider and the facility are entries of `directory`, named by id
only; the marketing people are members of the organization.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Literal
from uuid import UUID

from connect.platform.common.errors import ValidationError

Network = Literal["", "in", "out"]
NETWORKS: tuple[Network, ...] = ("", "in", "out")
NETWORK_LABEL: dict[str, str] = {"": "", "in": "In network", "out": "Out of network"}

MAX_DIAGNOSES = 4
MAX_LINES = 40
MAX_TEXT = 120
MAX_CENTS = 100_000_000
_ICD10 = re.compile(r"^[A-Z][0-9][0-9A-Z](\.?[0-9A-Z]{1,4})?$")
_POS = re.compile(r"^[0-9]{2}$")
_NPI = re.compile(r"^[0-9]{10}$")


@dataclass(frozen=True, slots=True)
class PriceLine:
    """The price of one product of the order, as a person set it."""

    code: str
    manufacturer: str = ""
    charge_cents: int | None = None
    allowed_cents: int | None = None
    reference: str = ""
    special_price: bool = False
    self_pay: bool = False


@dataclass(frozen=True, slots=True)
class OrderDetail:
    stat: bool = False
    billing_on: date | None = None
    prescriber_id: UUID | None = None
    """The ordering doctor, a person of `directory`."""
    prescriber_name: str = ""
    prescriber_npi: str = ""
    rendering_id: UUID | None = None
    facility_id: UUID | None = None
    marketing_id: UUID | None = None
    secondary_marketing_id: UUID | None = None
    place_of_service: str = ""
    """The two-digit CMS place of service code, such as 12 (home)."""
    diagnoses: tuple[str, ...] = ()
    patient_resp: str = ""
    """The patient's financial responsibility, in words or as a share (such as 20%)."""
    network: Network = ""
    lines: tuple[PriceLine, ...] = field(default_factory=tuple)

    def line(self, code: str) -> PriceLine | None:
        return next((line for line in self.lines if line.code == code), None)

    @property
    def self_pay(self) -> bool:
        """Every priced line is self pay (and at least one is)."""
        return bool(self.lines) and all(line.self_pay for line in self.lines)


def _text(value: str, what: str, limit: int = MAX_TEXT) -> str:
    text = " ".join(value.split())
    if len(text) > limit:
        raise ValidationError(f"{what} is at most {limit} characters")
    return text


def _cents(value: int | None, what: str) -> int | None:
    if value is None:
        return None
    if value < 0 or value > MAX_CENTS:
        raise ValidationError(f"{what} must be between 0 and 1,000,000 dollars")
    return value


def clean_diagnosis(code: str) -> str:
    text = code.strip().upper()
    if not _ICD10.match(text):
        raise ValidationError(f"{code} is not an ICD-10 code")
    return text


def clean_detail(detail: OrderDetail, codes: Sequence[str]) -> OrderDetail:
    """The detail checked and tidied: price lines only for the cycle's items (one each),
    ICD-10 diagnoses (at most four, no repeats), a two-digit place of service, a ten-digit
    NPI."""
    diagnoses: list[str] = []
    for code in detail.diagnoses:
        if not code.strip():
            continue
        clean = clean_diagnosis(code)
        if clean not in diagnoses:
            diagnoses.append(clean)
    if len(diagnoses) > MAX_DIAGNOSES:
        raise ValidationError(f"at most {MAX_DIAGNOSES} diagnoses")
    place = detail.place_of_service.strip()
    if place and not _POS.match(place):
        raise ValidationError("the place of service is a two-digit code")
    npi = detail.prescriber_npi.strip()
    if npi and not _NPI.match(npi):
        raise ValidationError("an NPI is ten digits")
    if detail.network not in NETWORKS:
        raise ValidationError("the network is in or out")
    if len(detail.lines) > MAX_LINES:
        raise ValidationError(f"at most {MAX_LINES} price lines")
    known = set(codes)
    lines: dict[str, PriceLine] = {}
    for line in detail.lines:
        if line.code not in known:
            raise ValidationError(f"{line.code} is not a product of this order")
        if line.code in lines:
            raise ValidationError(f"{line.code} is priced twice")
        lines[line.code] = PriceLine(
            code=line.code,
            manufacturer=_text(line.manufacturer, "the manufacturer"),
            charge_cents=_cents(line.charge_cents, "the charge"),
            allowed_cents=_cents(line.allowed_cents, "the allowed amount"),
            reference=_text(line.reference, "the reference", 60),
            special_price=line.special_price,
            self_pay=line.self_pay,
        )
    if detail.marketing_id is not None and detail.marketing_id == detail.secondary_marketing_id:
        raise ValidationError("the secondary marketing person is not the primary one")
    return OrderDetail(
        stat=detail.stat,
        billing_on=detail.billing_on,
        prescriber_id=detail.prescriber_id,
        prescriber_name=_text(detail.prescriber_name, "the doctor's name"),
        prescriber_npi=npi,
        rendering_id=detail.rendering_id,
        facility_id=detail.facility_id,
        marketing_id=detail.marketing_id,
        secondary_marketing_id=detail.secondary_marketing_id,
        place_of_service=place,
        diagnoses=tuple(diagnoses),
        patient_resp=_text(detail.patient_resp, "the patient's responsibility", 40),
        network=detail.network,
        lines=tuple(lines[code] for code in codes if code in lines),
    )


# ---- stored as JSON (t_0084) -------------------------------------------------------------


def _uuid(value: Any) -> UUID | None:
    try:
        return UUID(str(value)) if value else None
    except ValueError:
        return None


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def detail_to_json(detail: OrderDetail) -> dict[str, Any]:
    def uid(value: UUID | None) -> str | None:
        return str(value) if value else None

    return {
        "stat": detail.stat,
        "billing_on": detail.billing_on.isoformat() if detail.billing_on else None,
        "prescriber_id": uid(detail.prescriber_id),
        "prescriber_name": detail.prescriber_name,
        "prescriber_npi": detail.prescriber_npi,
        "rendering_id": uid(detail.rendering_id),
        "facility_id": uid(detail.facility_id),
        "marketing_id": uid(detail.marketing_id),
        "secondary_marketing_id": uid(detail.secondary_marketing_id),
        "place_of_service": detail.place_of_service,
        "diagnoses": list(detail.diagnoses),
        "patient_resp": detail.patient_resp,
        "network": detail.network,
        "lines": [
            {
                "code": line.code,
                "manufacturer": line.manufacturer,
                "charge_cents": line.charge_cents,
                "allowed_cents": line.allowed_cents,
                "reference": line.reference,
                "special_price": line.special_price,
                "self_pay": line.self_pay,
            }
            for line in detail.lines
        ],
    }


def detail_from_json(value: Mapping[str, Any] | None) -> OrderDetail:
    """The stored detail; anything unreadable is left out rather than refused."""
    if not value:
        return OrderDetail()
    billing = value.get("billing_on")
    try:
        billing_on = date.fromisoformat(billing) if isinstance(billing, str) and billing else None
    except ValueError:
        billing_on = None
    network = value.get("network")
    lines = value.get("lines")
    return OrderDetail(
        stat=bool(value.get("stat")),
        billing_on=billing_on,
        prescriber_id=_uuid(value.get("prescriber_id")),
        prescriber_name=str(value.get("prescriber_name") or ""),
        prescriber_npi=str(value.get("prescriber_npi") or ""),
        rendering_id=_uuid(value.get("rendering_id")),
        facility_id=_uuid(value.get("facility_id")),
        marketing_id=_uuid(value.get("marketing_id")),
        secondary_marketing_id=_uuid(value.get("secondary_marketing_id")),
        place_of_service=str(value.get("place_of_service") or ""),
        diagnoses=tuple(str(d) for d in value.get("diagnoses") or () if d),
        patient_resp=str(value.get("patient_resp") or ""),
        network="in" if network == "in" else "out" if network == "out" else "",
        lines=tuple(
            PriceLine(
                code=str(line.get("code") or ""),
                manufacturer=str(line.get("manufacturer") or ""),
                charge_cents=_int(line.get("charge_cents")),
                allowed_cents=_int(line.get("allowed_cents")),
                reference=str(line.get("reference") or ""),
                special_price=bool(line.get("special_price")),
                self_pay=bool(line.get("self_pay")),
            )
            for line in (lines if isinstance(lines, list) else [])
            if isinstance(line, Mapping) and line.get("code")
        ),
    )
