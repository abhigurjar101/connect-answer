"""Check templates per product line (master prompt v4, section 5): CGM, CPAP/BiPAP, oxygen,
mobility, beds, enteral, resupply, replacement and repair, recertification and general
DME.

A template names the item codes it is usually for, the catalog checks it suggests (chosen
in the Check Studio by a person, each at the severity the person picks), and starter custom
checks written from the building blocks. Applying a template writes those custom checks as
drafts marked "needs your review", for the organization's approver; nothing applies until
then. The content is a starting point a DME billing and compliance expert must confirm: it
is not a legal or clinical determination, and it is never shipped as approved.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from connect.modules.rules.domain.catalog import BY_KEY
from connect.platform.common.errors import NotFoundError

NEEDS_REVIEW = "Needs your review: a starter from the platform's template"


@dataclass(frozen=True, slots=True)
class Template:
    key: str
    label: str
    description: str
    codes: tuple[str, ...]
    """Item codes (HCPCS) the line usually covers, as examples to scope by."""
    suggested: tuple[str, ...]
    """Catalog check keys a person may switch on for these orders."""
    custom: tuple[Mapping[str, Any], ...] = field(default_factory=tuple[Mapping[str, Any], ...])
    """Starter custom check bodies (building blocks only)."""


def _within(key: str, label: str, left: str, right: str, days: int, stage: int) -> dict[str, Any]:
    return {
        "key": key,
        "label": label,
        "stage": stage,
        "severity": "warning",
        "block": {
            "type": "date_compare",
            "left": left,
            "op": "within_days",
            "right": right,
            "days": days,
        },
        "description": NEEDS_REVIEW,
    }


def _present(key: str, label: str, name: str, stage: int) -> dict[str, Any]:
    return {
        "key": key,
        "label": label,
        "stage": stage,
        "severity": "warning",
        "block": {"type": "field_present", "field": name, "present": True},
        "description": NEEDS_REVIEW,
    }


def _documents(key: str, label: str, kinds: list[str], stage: int) -> dict[str, Any]:
    return {
        "key": key,
        "label": label,
        "stage": stage,
        "severity": "warning",
        "block": {
            "type": "count",
            "of": "documents",
            "codes": kinds,
            "compare": "at_least",
            "value": len(kinds),
        },
        "description": NEEDS_REVIEW,
    }


_COMMON = (
    "s3.active_coverage",
    "s3.prescription_exists",
    "s3.signature",
    "s3.npi",
    "s3.diagnosis_product_compatibility",
    "s5.auth_resolved",
)

TEMPLATES: tuple[Template, ...] = (
    Template(
        "cgm",
        "Continuous glucose monitors (CGM)",
        "Monitors and their supplies: a prescription signed in time, the visit notes and"
        " the item counts.",
        ("E2102", "E2103", "A4239"),
        (*_COMMON, "s3.face_to_face", "s3.clinical_documentation", "s3.resupply_eligibility"),
        (
            _within(
                "cgm_rx_recent",
                "CGM prescription signed within 6 months of the order",
                "intake.signed_date",
                "order.order_date",
                183,
                3,
            ),
            _documents("cgm_notes", "CGM visit notes on file", ["chart_notes"], 3),
        ),
    ),
    Template(
        "cpap_bipap",
        "CPAP and BiPAP",
        "Positive airway pressure devices: the sleep study, the prescription and the"
        " face-to-face visit.",
        ("E0601", "E0470", "E0471"),
        (*_COMMON, "s3.face_to_face", "s3.payer_qualification", "s7.therapy_compliance"),
        (
            _documents("pap_study", "Sleep study on file", ["study"], 3),
            _within(
                "pap_rx_recent",
                "PAP prescription signed within 6 months of the order",
                "intake.signed_date",
                "order.order_date",
                183,
                3,
            ),
        ),
    ),
    Template(
        "oxygen",
        "Oxygen",
        "Home oxygen: the qualifying test, the prescription and the recertification dates.",
        ("E1390", "E0431", "E0439"),
        (*_COMMON, "s3.clinical_documentation", "s3.documentation_dates", "s3.rental_purchase"),
        (
            _documents("oxygen_test", "Qualifying oxygen test on file", ["study"], 3),
            _within(
                "oxygen_rx_recent",
                "Oxygen prescription signed within 30 days of the order",
                "intake.signed_date",
                "order.order_date",
                30,
                3,
            ),
        ),
    ),
    Template(
        "mobility",
        "Mobility (wheelchairs and scooters)",
        "Mobility devices: the face-to-face visit, the home safety check and the authorization.",
        ("K0001", "K0823", "E1161"),
        (*_COMMON, "s3.face_to_face", "s6.safety", "s4.auth_dates"),
        (_documents("mobility_f2f", "Face-to-face notes on file", ["chart_notes"], 3),),
    ),
    Template(
        "beds",
        "Hospital beds and support surfaces",
        "Beds and surfaces: the medical need in the notes and the delivery set-up.",
        ("E0260", "E0277", "E0184"),
        (*_COMMON, "s3.clinical_documentation", "s6.completed_setup", "s6.safety"),
        (_documents("bed_notes", "Notes showing the need for the bed", ["chart_notes"], 3),),
    ),
    Template(
        "enteral",
        "Enteral nutrition",
        "Enteral formula and supplies: the prescription and the item counts each month.",
        ("B4150", "B4035", "B9002"),
        (*_COMMON, "s3.clinical_documentation", "s3.resupply_eligibility"),
        (
            _present(
                "enteral_prescriber",
                "The prescriber's NPI is on the order",
                "order.prescriber_npi",
                2,
            ),
        ),
    ),
    Template(
        "resupply",
        "Resupply",
        "Repeat supplies: the replacement schedule, a recent prescription and the patient's"
        " confirmation.",
        ("A7030", "A7034", "A4604"),
        ("s3.resupply_eligibility", "s3.prescription_exists", "s3.active_coverage"),
        (
            _within(
                "resupply_rx_year",
                "Prescription signed within 12 months of the order",
                "intake.signed_date",
                "order.order_date",
                365,
                3,
            ),
        ),
    ),
    Template(
        "replacement_repair",
        "Replacement and repair",
        "Replacing or repairing equipment the patient owns: the replacement schedule and"
        " the reason.",
        ("E1340", "K0739"),
        ("s3.replacement_eligibility", "s3.active_coverage", "s5.auth_resolved"),
        (
            _present(
                "repair_reason",
                "The order names its type (repair or replacement)",
                "order.order_type",
                2,
            ),
        ),
    ),
    Template(
        "recertification",
        "Recertification",
        "Continued need for rented equipment: new paperwork before the old one expires.",
        ("E1390", "E0601"),
        ("s3.documentation_dates", "s3.clinical_documentation", "s7.rental_periods"),
        (
            _within(
                "recert_rx_recent",
                "Recertification signed within 90 days of the order",
                "intake.signed_date",
                "order.order_date",
                90,
                3,
            ),
        ),
    ),
    Template(
        "general_dme",
        "General DME",
        "Any equipment: the basics every order needs.",
        (),
        (*_COMMON, "s2.hcpcs", "s2.ordering_physician_identity", "s6.proof_of_delivery"),
        (_documents("general_rx", "Prescription on file", ["prescription"], 3),),
    ),
)
BY_TEMPLATE: dict[str, Template] = {t.key: t for t in TEMPLATES}


def template_of(key: str) -> Template:
    found = BY_TEMPLATE.get(key.strip())
    if found is None:
        raise NotFoundError("that template is not in the list")
    return found


def known_suggestions(template: Template) -> tuple[str, ...]:
    """The suggested checks that are in the catalog (a test keeps them all known)."""
    return tuple(k for k in template.suggested if k in BY_KEY)
