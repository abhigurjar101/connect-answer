"""Which Medicare DME contractor (DME MAC) serves a beneficiary, by the state they live in.

Medicare splits durable medical equipment claims into four jurisdictions. Noridian serves
A and D; CGS serves B and C. A Same or Similar look-up goes to that contractor's portal:
Noridian Medicare Portal for A and D, myCGS for B and C. The table is CMS's published map
of DME MAC jurisdictions; check it when CMS re-awards a contract.
"""

from __future__ import annotations

from typing import Literal

Jurisdiction = Literal["A", "B", "C", "D"]
Contractor = Literal["noridian", "mycgs"]

_BY_JURISDICTION: dict[Jurisdiction, tuple[str, ...]] = {
    "A": ("CT", "DC", "DE", "MA", "MD", "ME", "NH", "NJ", "NY", "PA", "RI", "VT"),
    "B": ("IL", "IN", "KY", "MI", "MN", "OH", "WI"),
    "C": (
        "AL",
        "AR",
        "CO",
        "FL",
        "GA",
        "LA",
        "MS",
        "NC",
        "NM",
        "OK",
        "PR",
        "SC",
        "TN",
        "TX",
        "VA",
        "VI",
        "WV",
    ),
    "D": (
        "AK",
        "AS",
        "AZ",
        "CA",
        "GU",
        "HI",
        "IA",
        "ID",
        "KS",
        "MO",
        "MP",
        "MT",
        "ND",
        "NE",
        "NV",
        "OR",
        "SD",
        "UT",
        "WA",
        "WY",
    ),
}

JURISDICTION_OF_STATE: dict[str, Jurisdiction] = {
    state: jurisdiction for jurisdiction, states in _BY_JURISDICTION.items() for state in states
}
"""Two-letter state (or territory) code to its DME MAC jurisdiction."""

CONTRACTOR_OF: dict[Jurisdiction, Contractor] = {
    "A": "noridian",
    "B": "mycgs",
    "C": "mycgs",
    "D": "noridian",
}
CONTRACTOR_LABEL: dict[Contractor, str] = {
    "noridian": "Noridian Medicare Portal",
    "mycgs": "myCGS",
}


def jurisdiction_of(state: str) -> Jurisdiction | None:
    """The jurisdiction for a two-letter state code, or None when it is not one we know."""
    return JURISDICTION_OF_STATE.get(state.strip().upper())


def contractor_of(state: str) -> Contractor | None:
    """The portal for a beneficiary's state: `noridian` (A and D) or `mycgs` (B and C)."""
    jurisdiction = jurisdiction_of(state)
    return CONTRACTOR_OF[jurisdiction] if jurisdiction is not None else None
