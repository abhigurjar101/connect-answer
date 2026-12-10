"""The stored result of an eligibility check: what the payer said about a person's coverage,
when, and how it was asked.

Moved from Intake in wave 1, step 6: Intake kept the coverage it found on each case. The
check itself still goes through the `EligibilityCheck` integration port, run by the module
that asks (Intake); only the result is kept here. Results are a history: each check adds
one and none is changed. A result entered by mistake can be voided, and stays kept.

The payer's whole answer, and for a phone verification who at the payer gave it, are
sealed where they are stored.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, datetime
from typing import Literal
from uuid import UUID

from connect.platform.common.errors import ValidationError

ResultSource = Literal["payer", "phone", "manual", "legacy"]
"""`payer` when the payer's system answered, `phone` when a person called the payer,
`manual` when a person checked another way (a portal) and recorded it on an eligibility
check, `legacy` for a result loaded from the existing product."""
ResultStatus = Literal["active", "inactive"]


@dataclass(frozen=True, slots=True)
class EligibilityResult:
    id: UUID
    tenant_id: UUID
    payer_id: str
    checked_at: datetime
    source: ResultSource
    status: ResultStatus
    """Whether the payer said the coverage is active."""
    contact_id: UUID | None = None
    """The person covered, when known."""
    policy_id: UUID | None = None
    """The policy checked, when the asking module knows it."""
    asked_for_type: str = ""
    asked_for_id: UUID | None = None
    """The record the check was made for, as (type, id) with no key: Intake's case is
    (`intake_case`, its id)."""
    covered: bool | None = None
    """Whether the product is covered. None when the payer did not say."""
    in_network: bool | None = None
    copay_cents: int | None = None
    coinsurance_percent: float | None = None
    deductible_remaining_cents: int | None = None
    out_of_pocket_remaining_cents: int | None = None
    plan_name: str = ""
    reference: str = ""
    raw: str = ""
    """The payer's whole answer as it came. Sealed."""
    recorded_by: UUID | None = None
    """For a phone verification: the person who recorded it."""
    recorded_at: datetime | None = None
    spoke_to: str = ""
    """For a phone verification: who at the payer gave the answer. Sealed."""
    call_reference: str = ""
    call_date: str = ""
    voided: bool = False
    legacy_id: str | None = None
    check_id: UUID | None = None
    """The eligibility check this result came from, when one did (Intake's checks too)."""

    @property
    def active(self) -> bool:
        return self.status == "active"


def clean_phone_result(result: EligibilityResult, today: date) -> EligibilityResult:
    """A phone verification a person records: who they spoke to, the call's reference and
    date (not in the future), and figures that make sense."""
    spoke_to = " ".join(result.spoke_to.split())[:120]
    reference = " ".join(result.call_reference.split())[:80]
    if not spoke_to:
        raise ValidationError("say who you spoke to at the payer")
    if not reference:
        raise ValidationError("give the call's reference number")
    try:
        day = date.fromisoformat(result.call_date.strip())
    except ValueError:
        raise ValidationError("give the date of the call (YYYY-MM-DD)") from None
    if day > today:
        raise ValidationError("the date of the call cannot be in the future")
    for value, what in (
        (result.copay_cents, "the co-payment"),
        (result.deductible_remaining_cents, "the deductible left"),
        (result.out_of_pocket_remaining_cents, "the out of pocket left"),
    ):
        if value is not None and value < 0:
            raise ValidationError(f"{what} cannot be negative")
    percent = result.coinsurance_percent
    if percent is not None and not 0 <= percent <= 100:
        raise ValidationError("the co-insurance must be between 0 and 100 percent")
    return replace(
        result,
        source="phone",
        spoke_to=spoke_to,
        call_reference=reference,
        reference=result.reference.strip()[:80] or reference,
        call_date=day.isoformat(),
        plan_name=result.plan_name.strip()[:200],
        raw="",
    )
