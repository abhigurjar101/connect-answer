"""Which DME MAC jurisdiction a patient's state falls in, so policy search can pick the local
coverage policies that apply to an order from the patient's state.

Public CMS information: four DME MAC jurisdictions (A to D); Noridian holds A and D, CGS
holds B and C. CMS re-awards the contracts from time to time, so the map is starter data
marked "needs your review" when a contract changes hands.
"""

from __future__ import annotations

from typing import Final

from connect.platform.common.errors import ValidationError

NEEDS_REVIEW: Final = True
"""Starter data: a person confirms it after each CMS contract award."""

CONTRACTORS: Final[dict[str, str]] = {
    "A": "Noridian",
    "B": "CGS",
    "C": "CGS",
    "D": "Noridian",
}

_STATES: Final[dict[str, str]] = {
    **dict.fromkeys(
        ("CT", "DE", "DC", "ME", "MD", "MA", "NH", "NJ", "NY", "PA", "RI", "VT"), "A"
    ),
    **dict.fromkeys(("IL", "IN", "KY", "MI", "MN", "OH", "WI"), "B"),
    **dict.fromkeys(
        (
            "AL", "AR", "CO", "FL", "GA", "LA", "MS", "NM", "NC", "OK", "PR", "SC", "TN",
            "TX", "VI", "VA", "WV",
        ),
        "C",
    ),
    **dict.fromkeys(
        (
            "AK", "AZ", "CA", "HI", "ID", "IA", "KS", "MO", "MT", "NE", "NV", "ND", "OR",
            "SD", "UT", "WA", "WY", "GU", "AS", "MP",
        ),
        "D",
    ),
}  # fmt: skip


def jurisdiction_of(state: str) -> str:
    """The DME MAC jurisdiction letter of a two-letter state or territory code."""
    code = state.strip().upper()
    found = _STATES.get(code)
    if found is None:
        raise ValidationError("that is not a US state or territory code")
    return found


def jurisdiction_terms(state: str) -> tuple[str, ...]:
    """The words a policy's contractor or jurisdiction text holds when it applies in the
    state's jurisdiction, as MCD exports write them ("DME MAC J-A", "Jurisdiction A")."""
    letter = jurisdiction_of(state)
    return (f"J-{letter}", f"Jurisdiction {letter}", f"DME MAC J{letter}")


def states_of(letter: str) -> tuple[str, ...]:
    return tuple(sorted(s for s, j in _STATES.items() if j == letter.strip().upper()))
