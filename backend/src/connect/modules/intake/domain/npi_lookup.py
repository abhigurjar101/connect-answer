"""Registry lookup before a doctor request (master prompt v4, 16.17; Connect Intelligence's
"look up the NPI before asking for it").

When the NPI is missing from a prescription, Intake can look the doctor's NPI up first: the
NPI our directory keeps for the doctor, checked as active in the public NPI registry
(NPPES) under the same last name. When it is, nothing is asked of the doctor for the NPI: a
person confirms it on the order instead. A registry value is a lookup, not proof from the
documents, so a payer that needs the NPI written on the prescription still gets a request
when the person says so.

It applies for one doctor when the organization approved a rule set of the kind
`npi_registry_first` scoped to the doctor's NPI (Connect Intelligence prepares that draft
from its suggestion), or for every doctor when the organization switched
`registry_before_doctor` on. Neither exists by default.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from connect.modules.intake.domain.rules import RULES_OWNER
from connect.modules.rules.domain.rules import RuleKind
from connect.platform.common.errors import ValidationError

NPI_LOOKUP_RULES = "npi_registry_first"
NPI_LOOKUP_SCOPE: tuple[str, ...] = ("npi",)
REGISTRY_NPI = "npi:registry:"
"""A case mark: the NPI (after the colon) was found in our directory and is active in the
registry, so a person confirms it instead of a request to the doctor."""
NPI_CONFIRMED = "npi:confirmed:"
"""The case mark (followed by the NPI) of a person's yes to an NPI the registry found for the
doctor: the NPI is not asked of the doctor and the person is not asked again."""
NPI_ASK_DOCTOR = "npi:ask_doctor"
"""The case mark of a person's choice to ask the doctor for the NPI after all."""

NPI_LOOKUP_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "registry_before_doctor": {
            "type": "boolean",
            "description": "Look the NPI up in the registry before asking the doctor for it.",
        }
    },
    "required": ["registry_before_doctor"],
}

_NPI = re.compile(r"^\d{10}$")


def clean_npi_lookup(body: Mapping[str, Any]) -> dict[str, Any]:
    unknown = set(body) - {"registry_before_doctor"}
    if unknown:
        raise ValidationError(f"an NPI lookup rule has no {sorted(unknown)[0]}")
    value = body.get("registry_before_doctor")
    if not isinstance(value, bool):
        raise ValidationError("say whether to look the NPI up before asking the doctor")
    return {"registry_before_doctor": value}


def _clean_scope(key: str, value: str) -> str:
    text = str(value).strip()
    if key == "npi" and not _NPI.match(text):
        raise ValidationError("an NPI is ten digits")
    return text


NPI_LOOKUP_RULE_KIND = RuleKind(
    owner=RULES_OWNER,
    key=NPI_LOOKUP_RULES,
    label="NPI lookup before asking the doctor",
    scope_keys=NPI_LOOKUP_SCOPE,
    validate=clean_npi_lookup,
    required=NPI_LOOKUP_SCOPE,
    schema=NPI_LOOKUP_SCHEMA,
    description="For this doctor's NPI: when it is missing from a prescription, Intake looks"
    " it up in our directory and checks it is active in the public NPI registry before"
    " asking the doctor's office for it; a person confirms it on the order instead. A payer"
    " that needs the NPI on the prescription itself still gets a request when a person says so.",
    clean_value=_clean_scope,
)


def registry_name_agrees(physician: str, last_name: str, organization: str = "") -> bool:
    """The registry's last name (or organization) is among the words of the physician's
    name on the order. Empty on either side: it does not agree."""
    said = {word for word in re.split(r"[^a-z]+", physician.lower()) if word}
    theirs = {word for word in re.split(r"[^a-z]+", (last_name or organization).lower()) if word}
    return bool(said) and bool(theirs) and theirs <= said
