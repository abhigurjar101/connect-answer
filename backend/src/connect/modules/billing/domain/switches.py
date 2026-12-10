"""Billing's safety switches (wave 3, t_0103): changes to what billing does today that an
organization turns on itself, after a preview of what would change.

Every switch is off for every organization. Switching one on needs the preview's count, so a
person saw what would change; every change is written to the audit log.

- `deductible_unknown`: a share estimate whose deductible left (or co-insurance, when the
  payer's rule uses it) the payer did not give reads "unknown" instead of a figure. Off: a
  missing input counts as nothing owed, as before.
- `proof_before_claim`: a delivered order is charged and claimed only once its delivery has
  proof (the signed delivery ticket or the carrier's proof, or a captured signature). Off:
  the delivery being recorded is enough, as before.
- `route_enforced`: a claim the routing matrix routed to paper, the payer's portal or a
  specialized invoice is never sent electronically; the person is told which way to send
  it. Off: the route is only recorded, as before.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal, get_args
from uuid import UUID

from connect.platform.common.errors import ValidationError

SwitchName = Literal["deductible_unknown", "proof_before_claim", "route_enforced"]
SWITCH_NAMES: tuple[SwitchName, ...] = get_args(SwitchName)
SWITCH_LABEL: dict[SwitchName, str] = {
    "deductible_unknown": "A missing deductible makes the share estimate unknown",
    "proof_before_claim": "Proof of delivery before charging and claiming",
    "route_enforced": "Claims go out only by their recorded route",
}
SWITCH_EFFECT: dict[SwitchName, str] = {
    "deductible_unknown": "These kept share estimates would now read unknown",
    "proof_before_claim": "These delivered orders, not yet claimed, would now wait for proof",
    "route_enforced": "These ready claims would now be held from electronic sending",
}
PREVIEW_LIMIT = 500
"""At most this many records are looked at by a preview."""

PROOF_MISSING = (
    "the order's delivery has no proof: attach the signed delivery ticket or the carrier's "
    "proof, or capture the signature, first"
)


def switch_name(value: object) -> SwitchName:
    for name in SWITCH_NAMES:
        if name == value:
            return name
    raise ValidationError("that is not one of billing's switches")


@dataclass(frozen=True, slots=True)
class BillingSwitches:
    tenant_id: UUID
    deductible_unknown: bool = False
    proof_before_claim: bool = False
    route_enforced: bool = False
    updated_at: datetime | None = None
    updated_by: UUID | None = None

    def on(self, name: SwitchName) -> bool:
        return bool(getattr(self, name))


@dataclass(frozen=True, slots=True)
class AffectedRecord:
    """One record that would change if the switch were on."""

    record_type: str
    """share_estimate, order or billing_claim."""
    record_id: UUID
    label: str
    reason: str


@dataclass(frozen=True, slots=True)
class SwitchPreview:
    name: SwitchName
    affected: tuple[AffectedRecord, ...]
    scanned: int
    limited: bool
    """More records were there than a preview looks at."""

    @property
    def effect(self) -> str:
        return SWITCH_EFFECT[self.name]
