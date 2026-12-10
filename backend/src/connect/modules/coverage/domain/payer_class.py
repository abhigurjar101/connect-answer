"""A payer's class (GF1): Medicare, Medicare replacement, Medicaid, Medicaid replacement,
commercial or another class the organization keeps in its `payer_class` list.

The class is the organization's own data: a code on the payer and, when a plan of the
payer is of another class (a Medicare Advantage plan sold by a commercial payer), a code on
the plan. Rules read it as the shared scope key `payer_class` and as the fact `payer.class`.

Which class an order's payer has (`payer_class_of`), first that applies:

1. the plan's own class, when the policy's plan is one of the payer's and has one;
2. the payer's own class;
3. a default read from what the payer record already says, so a list kept before classes
   needs no work: a payer whose other details name the additional classification `MA`
   (Medicare Advantage) is `medicare_replacement`, `MCD` (managed Medicaid) is
   `medicaid_replacement`; a payer marked Medicare is `medicare`;
4. none: not known. A rule that names a class never treats "not known" as a match; a
   person reviews it.

No payer's or plan's name decides a class: only codes a person set or the record's flags.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from connect.platform.common.errors import ValidationError

if TYPE_CHECKING:
    # `payers` cleans a payer's class with this module's `clean_payer_class`.
    from connect.modules.coverage.domain.payers import Payer
    from connect.modules.coverage.domain.plans import PayerPlan

PAYER_CLASS_LIST = "payer_class"
"""Coverage's list of payer classes (`lists.py`), which the organization may change."""

STARTING_CLASSES = (
    "medicare=Medicare; medicare_replacement=Medicare replacement (Medicare Advantage); "
    "medicaid=Medicaid; medicaid_replacement=Medicaid replacement (managed Medicaid); "
    "commercial=Commercial; other=Other"
)
"""The list's starting values. An organization adds, renames or switches off its own."""

MEDICARE = "medicare"
MEDICARE_REPLACEMENT = "medicare_replacement"
MEDICAID_REPLACEMENT = "medicaid_replacement"

DERIVED_FROM_CLASSIFICATION: dict[str, str] = {
    "MA": MEDICARE_REPLACEMENT,
    "MCD": MEDICAID_REPLACEMENT,
}
"""Codes of coverage's `insurance_classification` list (the payer detail
`additional_classification`) that give a default class."""

_CODE = re.compile(r"^[a-z][a-z0-9_]{0,39}$")

ClassSource = Literal["plan", "payer", "derived", ""]


@dataclass(frozen=True, slots=True)
class PayerClassFound:
    code: str
    """The class, or empty when not known."""
    source: ClassSource
    """Where it came from: the plan, the payer, a default from the payer record, or none."""


def clean_payer_class(value: str) -> str:
    """A class as it is kept: a code of the `payer_class` list, lower case, `_` for spaces.
    Empty: no class of its own."""
    code = re.sub(r"[\s\-]+", "_", value.strip().lower())
    if not code:
        return ""
    if not _CODE.match(code):
        raise ValidationError(
            "a payer class is a code of your payer class list: lowercase letters, digits"
            " and _, such as medicare_replacement"
        )
    return code


def derived_class(payer: Payer) -> str:
    """The default class from what the payer record already says, or empty."""
    classification = str(payer.details.get("additional_classification") or "").strip().upper()
    if classification in DERIVED_FROM_CLASSIFICATION:
        return DERIVED_FROM_CLASSIFICATION[classification]
    return MEDICARE if payer.medicare else ""


def payer_class_of(payer: Payer | None, plan: PayerPlan | None = None) -> PayerClassFound:
    """The class of a payer (and of its plan, when the policy names one of the payer's)."""
    if plan is not None and plan.payer_class and (payer is None or plan.payer_id == payer.payer_id):
        return PayerClassFound(plan.payer_class, "plan")
    if payer is None:
        return PayerClassFound("", "")
    if payer.payer_class:
        return PayerClassFound(payer.payer_class, "payer")
    derived = derived_class(payer)
    return PayerClassFound(derived, "derived" if derived else "")
