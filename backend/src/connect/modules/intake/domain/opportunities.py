"""Sales opportunities: product families a patient's documented diagnoses support, that
none of the patient's orders has yet.

The drafted Medicare rule sets (`lcd_seeds.py`) list the HCPCS codes of each policy but not
the diagnoses it covers. So this module adds a small table of diagnoses to product families,
kept conservative on purpose: only the plainest links (diabetes to glucose monitors and
therapeutic shoes, obstructive sleep apnea to PAP supplies, COPD to oxygen and nebulizers).
A listed diagnosis is never enough to qualify: each policy asks more, and a person checks.

An opportunity is a suggestion to staff. It is never sent to a patient, and nothing is added
to an order by itself: "Start an order" makes an empty order on hold for a person.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from connect.modules.intake.domain.lcd_seeds import GLUCOSE, NEBULIZER, OXYGEN, PAP

DIABETES = ("E08", "E09", "E10", "E11", "E13")


@dataclass(frozen=True, slots=True)
class Family:
    key: str
    name: str
    codes: tuple[str, ...]
    """The family's HCPCS codes. An order with any of them means the family was sold."""
    diagnoses: tuple[str, ...]
    """ICD-10 code beginnings, without the dot, that this table links to the family."""
    policy_id: str
    policy_title: str


FAMILIES: tuple[Family, ...] = (
    Family(
        "glucose_monitors",
        "Glucose monitors",
        GLUCOSE.codes,
        DIABETES,
        GLUCOSE.lcd.id,
        GLUCOSE.lcd.title,
    ),
    Family(
        "therapeutic_shoes",
        "Therapeutic shoes",
        (
            "A5500",
            "A5501",
            "A5503",
            "A5504",
            "A5505",
            "A5506",
            "A5507",
            "A5508",
            "A5510",
            "A5512",
            "A5513",
            "A5514",
        ),
        DIABETES,
        "L33369",
        "Therapeutic Shoes for Persons with Diabetes",
    ),
    Family(
        "pap_supplies",
        "PAP supplies",
        (
            "A7030",
            "A7031",
            "A7032",
            "A7033",
            "A7034",
            "A7035",
            "A7036",
            "A7037",
            "A7038",
            "A7039",
            "A7044",
            "A7045",
            "A7046",
            "A4604",
            "E0562",
        ),
        ("G4733",),
        PAP.lcd.id,
        PAP.lcd.title,
    ),
    Family("oxygen", "Oxygen", OXYGEN.codes, ("J44",), OXYGEN.lcd.id, OXYGEN.lcd.title),
    Family(
        "nebulizer",
        "Nebulizers",
        NEBULIZER.codes,
        ("J44",),
        NEBULIZER.lcd.id,
        NEBULIZER.lcd.title,
    ),
)
BY_KEY: dict[str, Family] = {family.key: family for family in FAMILIES}

Verified = Literal["active", "inactive", "not_checked"]
VERIFIED_LABEL: dict[Verified, str] = {
    "active": "Verified active",
    "inactive": "Not active at the last check",
    "not_checked": "Not checked",
}


def plain_code(code: str) -> str:
    return "".join(char for char in code.upper() if char.isalnum())


def shown_code(code: str) -> str:
    """An ICD-10 code as people write it: E119 is E11.9."""
    plain = plain_code(code)
    return f"{plain[:3]}.{plain[3:]}" if len(plain) > 3 else plain


@dataclass(frozen=True, slots=True)
class PatientFacts:
    """What the opportunities are worked out from, for one patient."""

    patient_id: UUID
    name: str
    diagnoses: tuple[str, ...]
    """Documented diagnosis codes: on the patient's orders, or confirmed on an order case."""
    ordered: frozenset[str]
    """Every HCPCS code on the patient's orders that are not cancelled."""
    case_id: UUID | None
    """The patient's newest order case, to open."""
    payer_id: str = ""
    payer_name: str = ""
    verified: Verified = "not_checked"


@dataclass(frozen=True, slots=True)
class SalesOpportunity:
    key: str
    patient_id: UUID
    patient_name: str
    case_id: UUID | None
    family: str
    family_name: str
    diagnosis: str
    """The diagnosis that links to the family, written with its dot."""
    codes: tuple[str, ...]
    """The family's HCPCS codes not on any order of this patient."""
    reason: str
    policy_id: str
    policy_title: str
    payer_id: str
    payer_name: str
    verified: Verified


def key_of(patient_id: UUID, family: str) -> str:
    return f"{patient_id}:{family}"


def reason_for(family: Family, diagnosis: str) -> str:
    return (
        f"Our diagnosis table lists {shown_code(diagnosis)} for {family.name.lower()} "
        f"(policy {family.policy_id}). None of this family's HCPCS codes is on an order for "
        "this patient. A person checks the policy's other conditions."
    )


def find(
    patients: Iterable[PatientFacts],
    *,
    off: Iterable[str] = (),
    decided: Iterable[str] = (),
    families: Sequence[Family] = FAMILIES,
) -> tuple[SalesOpportunity, ...]:
    """Each patient's families a documented diagnosis supports and no order has: minus the
    families the client switched off and the ones a person dismissed or started."""
    skipped = set(off)
    done = set(decided)
    found: list[SalesOpportunity] = []
    for patient in patients:
        codes = [plain_code(code) for code in patient.diagnoses if plain_code(code)]
        for family in families:
            if family.key in skipped or key_of(patient.patient_id, family.key) in done:
                continue
            if any(code in patient.ordered for code in family.codes):
                continue
            diagnosis = next((code for code in codes if code.startswith(family.diagnoses)), None)
            if diagnosis is None:
                continue
            found.append(
                SalesOpportunity(
                    key=key_of(patient.patient_id, family.key),
                    patient_id=patient.patient_id,
                    patient_name=patient.name,
                    case_id=patient.case_id,
                    family=family.key,
                    family_name=family.name,
                    diagnosis=shown_code(diagnosis),
                    codes=tuple(code for code in family.codes if code not in patient.ordered),
                    reason=reason_for(family, diagnosis),
                    policy_id=family.policy_id,
                    policy_title=family.policy_title,
                    payer_id=patient.payer_id,
                    payer_name=patient.payer_name,
                    verified=patient.verified,
                )
            )
    return tuple(found)
