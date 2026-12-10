"""Which of the client's branches an order is billed under: the one nearest the patient.

Code decides, from the patient's zip code and state and each branch's address. The order
of methods is fixed:

1. Distance: when the zip area table (`zip_places.ZIP3_CENTROIDS`) knows the patient's
   zip and at least one branch's, the nearest branch, in miles between the middles of the
   zip areas.
2. The same zip code.
3. The same first three digits of the zip code (the same mail area).
4. The same state.
5. The default branch for billing.

A branch with no zip code and no state is never suggested by place. A tie at a step
(two branches in the same zip, say) goes to the default branch when it is one of them,
else to a person. A person may always choose another branch or keep the default.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from connect.modules.intake.domain.zip_places import ZIP3_CENTROIDS

BranchMethod = Literal["distance", "same_zip", "same_zip3", "same_state", "default", "none"]

METHOD_LABEL: dict[BranchMethod, str] = {
    "distance": "Nearest branch",
    "same_zip": "Same zip code",
    "same_zip3": "Same zip area",
    "same_state": "Same state",
    "default": "Default branch",
    "none": "No branch",
}


@dataclass(frozen=True, slots=True)
class BranchOffice:
    """One of the client's branches, as far as choosing one needs. Business data only."""

    id: UUID
    name: str
    zip: str = ""
    state: str = ""
    city: str = ""
    active: bool = True
    default: bool = False
    """The organization's default branch for billing."""

    @property
    def has_address(self) -> bool:
        return bool(zip5(self.zip) or self.state.strip())


@dataclass(frozen=True, slots=True)
class BranchSuggestion:
    branch: BranchOffice | None
    method: BranchMethod
    reason: str
    """Plain words for the screen, such as "Nearest branch: 6.8 mi from the patient's zip"."""
    miles: float | None = None
    tied: tuple[UUID, ...] = ()
    """Branches equally good at the step that decided, when a person must choose."""


def zip5(value: str) -> str:
    digits = "".join(character for character in value if character.isdigit())
    return digits[:5] if len(digits) >= 5 else ""


def miles_between(one: tuple[float, float], two: tuple[float, float]) -> float:
    """Great-circle distance in miles."""
    lat1, lon1 = map(math.radians, one)
    lat2, lon2 = map(math.radians, two)
    half = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    )
    return 3958.8 * 2 * math.asin(math.sqrt(half))


def _pick(
    found: Sequence[BranchOffice], method: BranchMethod, reason: str, miles: float | None = None
) -> BranchSuggestion:
    if len(found) == 1:
        return BranchSuggestion(found[0], method, reason, miles)
    default = next((branch for branch in found if branch.default), None)
    if default is not None:
        return BranchSuggestion(default, method, f"{reason} The default branch is one of them.")
    return BranchSuggestion(
        None,
        method,
        f"{len(found)} branches fit equally ({METHOD_LABEL[method].lower()}). Choose one.",
        miles,
        tuple(branch.id for branch in found),
    )


def suggest_branch(
    branches: Sequence[BranchOffice],
    *,
    patient_zip: str,
    patient_state: str,
    centroids: Mapping[str, tuple[float, float]] = ZIP3_CENTROIDS,
) -> BranchSuggestion:
    """The branch for an order, and why. Only active branches count."""
    active = [branch for branch in branches if branch.active]
    default = next((branch for branch in active if branch.default), None)
    if not active:
        return BranchSuggestion(None, "none", "Your organization has no active branch.")
    if len(active) == 1:
        only = active[0]
        return BranchSuggestion(only, "default", "Your organization has one branch.")
    placed = [branch for branch in active if branch.has_address]
    patient = zip5(patient_zip)
    state = patient_state.strip().upper()
    if patient and patient[:3] in centroids:
        home = centroids[patient[:3]]
        measured = [
            (round(miles_between(home, centroids[zip5(b.zip)[:3]]), 1), b)
            for b in placed
            if zip5(b.zip) and zip5(b.zip)[:3] in centroids
        ]
        if measured:
            nearest = min(miles for miles, _branch in measured)
            closest = [branch for miles, branch in measured if miles == nearest]
            # Branches in the same zip area measure the same: the patient's own zip wins.
            if len(closest) > 1 and patient:
                closest = [b for b in closest if zip5(b.zip) == patient] or closest
            return _pick(
                closest,
                "distance",
                f"Nearest branch: {nearest:g} mi from the patient's zip.",
                nearest,
            )
    if patient:
        same = [branch for branch in placed if zip5(branch.zip) == patient]
        if same:
            return _pick(same, "same_zip", "Same zip code as the patient.")
        area = [branch for branch in placed if zip5(branch.zip)[:3] == patient[:3]]
        if area:
            return _pick(area, "same_zip3", "Same zip area as the patient (first three digits).")
    if state:
        in_state = [branch for branch in placed if branch.state.strip().upper() == state]
        if in_state:
            return _pick(in_state, "same_state", "Same state as the patient.")
    if default is not None:
        why = (
            "No branch is near the patient's address, so the default branch is used."
            if patient or state
            else "The patient's zip code and state are not known, so the default branch is used."
        )
        return BranchSuggestion(default, "default", why)
    return BranchSuggestion(
        None,
        "none",
        "No branch could be worked out from the patient's address, and no branch is the "
        "default for billing. Choose one.",
        tied=tuple(branch.id for branch in active),
    )
