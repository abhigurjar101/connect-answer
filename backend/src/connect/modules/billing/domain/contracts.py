"""Contracts with payers, and the billing readiness list (t_0095).

A contract is with one payer (by the payer's id in coverage), optionally for one of its
plans (by the plan's code), one billing entity or one branch. It has numbered versions: a
renegotiated contract is a new version of the same family, with its own dates. A version
names the document it is written in (a document's id) and the fee schedule it prices with.
A restricted contract's terms and document are shown only to people who may see contract
rates (`billing.contracts.rates`); everyone who sees billing sees that it exists and its
dates. Contracts never change what an item is priced at: the fee schedules do that.

The readiness list is read only. It names what stands between a payer and a clean claim:
no contract in force, an expired one, a code ordered that no schedule prices, a payer with
no eligibility route or no claim route. It never stops anything.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from typing import Literal, get_args
from uuid import UUID

from connect.platform.common.errors import ValidationError

MAX_NAME = 200
MAX_TERMS = 4000
MAX_NOTES = 2000
EXPIRING_DAYS = 60
"""A contract that ends within this many days is listed as expiring."""

ContractState = Literal["upcoming", "in_force", "expired", "inactive"]
CONTRACT_STATES: tuple[ContractState, ...] = get_args(ContractState)


@dataclass(frozen=True, slots=True)
class Contract:
    id: UUID
    tenant_id: UUID
    family_id: UUID
    """Every version of one contract shares it."""
    version: int
    payer_id: str
    name: str
    effective_from: date
    created_at: datetime
    updated_at: datetime
    effective_to: date | None = None
    """The last day it applies. None: until replaced."""
    plan_id: str = ""
    """The payer's plan (its code) it is for. Empty: every plan."""
    billing_entity_id: str = ""
    branch_id: UUID | None = None
    document_id: UUID | None = None
    """The document the contract is written in, kept by `documents`."""
    fee_schedule_id: UUID | None = None
    restricted: bool = False
    terms: str = ""
    """The rate terms in words (for example "120% of the Medicare allowable"). Restricted
    contracts show them only with `billing.contracts.rates`."""
    notes: str = ""
    active: bool = True
    created_by: UUID | None = None
    updated_by: UUID | None = None
    priority: int | None = None
    """Which contract governs when two overlap and the organization's precedence is
    `priority` (t_0107): the lowest number wins. Unused otherwise."""

    def state_on(self, day: date) -> ContractState:
        if not self.active:
            return "inactive"
        if day < self.effective_from:
            return "upcoming"
        if self.effective_to is not None and day > self.effective_to:
            return "expired"
        return "in_force"

    def covers(self, day: date) -> bool:
        return self.state_on(day) == "in_force"

    def masked(self) -> Contract:
        """What someone who may not see contract rates sees of a restricted contract."""
        if not self.restricted:
            return self
        return replace(self, terms="", document_id=None)


def _text(value: str, limit: int, what: str) -> str:
    text = value.strip()
    if len(text) > limit:
        raise ValidationError(f"{what} is at most {limit} characters")
    return text


def clean_contract(contract: Contract) -> Contract:
    name = " ".join(contract.name.split())
    if not name:
        raise ValidationError("give the contract a name")
    if not contract.payer_id.strip():
        raise ValidationError("a contract is with one of your payers")
    if contract.effective_to is not None and contract.effective_to < contract.effective_from:
        raise ValidationError("a contract ends on or after the day it starts")
    if contract.version < 1:
        raise ValidationError("a version is 1 or more")
    if contract.priority is not None and not 1 <= contract.priority <= 999:
        raise ValidationError("a contract's priority is 1 to 999")
    return replace(
        contract,
        name=_text(name, MAX_NAME, "a name"),
        payer_id=contract.payer_id.strip(),
        plan_id=" ".join(contract.plan_id.split()).upper(),
        billing_entity_id=contract.billing_entity_id.strip(),
        terms=_text(contract.terms, MAX_TERMS, "the terms"),
        notes=_text(contract.notes, MAX_NOTES, "the notes"),
    )


def newest_versions(contracts: Iterable[Contract]) -> list[Contract]:
    """The newest version of each family."""
    found: dict[UUID, Contract] = {}
    for contract in contracts:
        kept = found.get(contract.family_id)
        if kept is None or contract.version > kept.version:
            found[contract.family_id] = contract
    return list(found.values())


def overlapping(contract: Contract, others: Sequence[Contract]) -> list[Contract]:
    """Active versions of other families for the same payer, plan, entity and branch whose
    dates overlap: shown as a warning, never refused (a payer may have two)."""
    end = contract.effective_to or date.max
    found: list[Contract] = []
    for other in others:
        if other.family_id == contract.family_id or not other.active:
            continue
        if (other.payer_id, other.plan_id, other.billing_entity_id, other.branch_id) != (
            contract.payer_id,
            contract.plan_id,
            contract.billing_entity_id,
            contract.branch_id,
        ):
            continue
        if other.effective_from <= end and contract.effective_from <= (
            other.effective_to or date.max
        ):
            found.append(other)
    return found


# ---- readiness ----------------------------------------------------------------------------

IssueKind = Literal[
    "missing_contract",
    "expired_contract",
    "expiring_contract",
    "unmapped_code",
    "no_eligibility_route",
    "no_claim_route",
]
ISSUE_KINDS: tuple[IssueKind, ...] = get_args(IssueKind)
ISSUE_LABEL: dict[IssueKind, str] = {
    "missing_contract": "No contract in force",
    "expired_contract": "Contract expired",
    "expiring_contract": "Contract ends soon",
    "unmapped_code": "Code with no price",
    "no_eligibility_route": "No eligibility route",
    "no_claim_route": "No claim route",
}
Severity = Literal["warning", "info"]


@dataclass(frozen=True, slots=True)
class ReadinessPayer:
    """What the readiness list reads of a payer, asked of `coverage`."""

    payer_id: str
    name: str
    active: bool = True
    eligibility_route: bool = False
    """The payer can be asked for eligibility: an eligibility payer id, or a payer the
    eligibility provider's settings name."""
    claims_route: bool = False
    """The payer says where its claims go: a claims id or a claims address."""
    medicare: bool = False


@dataclass(frozen=True, slots=True)
class ReadinessIssue:
    kind: IssueKind
    payer_id: str
    payer_name: str
    words: str
    severity: Severity = "warning"
    code: str = ""
    contract_id: UUID | None = None
    blocker: bool = False
    """Readiness issues are advice: nothing is stopped by one. A blocker is a check that
    stops work and names the rule it rests on (`source_ref`)."""

    @property
    def label(self) -> str:
        return ISSUE_LABEL[self.kind]

    @property
    def source_ref(self) -> str:
        """The record the issue is read from: the contract, else the payer (and the code)."""
        if self.contract_id is not None:
            return f"billing_contract:{self.contract_id}"
        if self.code:
            return f"payer:{self.payer_id}/code:{self.code}"
        return f"payer:{self.payer_id}"


def contract_issues(
    payer: ReadinessPayer, contracts: Sequence[Contract], today: date
) -> list[ReadinessIssue]:
    """A payer with no contract in force: expired (its newest one ended) or missing; one in
    force that ends soon. A Medicare payer is priced from the published schedule and needs
    no contract."""
    if payer.medicare:
        return []
    own = [c for c in contracts if c.payer_id == payer.payer_id and c.active]
    in_force = [c for c in own if c.covers(today)]
    if in_force:
        soon = today + timedelta(days=EXPIRING_DAYS)
        ending = [c for c in in_force if c.effective_to is not None and c.effective_to <= soon]
        later = [c for c in own if c.effective_from > today]
        if ending and not later:
            first = min(ending, key=lambda c: c.effective_to or date.max)
            return [
                ReadinessIssue(
                    "expiring_contract",
                    payer.payer_id,
                    payer.name,
                    f"{first.name} ends on {first.effective_to}; no later version is set up",
                    severity="info",
                    contract_id=first.id,
                )
            ]
        return []
    ended = [c for c in own if c.effective_to is not None and c.effective_to < today]
    if ended:
        last = max(ended, key=lambda c: c.effective_to or date.min)
        return [
            ReadinessIssue(
                "expired_contract",
                payer.payer_id,
                payer.name,
                f"{last.name} ended on {last.effective_to}",
                contract_id=last.id,
            )
        ]
    upcoming = [c for c in own if c.effective_from > today]
    words = (
        f"the next contract starts on {min(c.effective_from for c in upcoming)}"
        if upcoming
        else "no contract is recorded for this payer"
    )
    return [ReadinessIssue("missing_contract", payer.payer_id, payer.name, words)]


def route_issues(payer: ReadinessPayer, *, claim_route: bool) -> list[ReadinessIssue]:
    found: list[ReadinessIssue] = []
    if not payer.eligibility_route:
        found.append(
            ReadinessIssue(
                "no_eligibility_route",
                payer.payer_id,
                payer.name,
                "no eligibility payer id or eligibility provider setting names this payer",
            )
        )
    if not claim_route:
        found.append(
            ReadinessIssue(
                "no_claim_route",
                payer.payer_id,
                payer.name,
                "no claim route row, clearinghouse, claims id or claims address covers this payer",
            )
        )
    return found
