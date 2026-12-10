"""The claim scrub: a registry of named checks a claim must pass before it is sent.

The checks are fixed in code. An error blocks the claim from being made ready and sent; a
warning is shown and does not block. A client may make a check a warning, an error or
switch it off for every claim (billing's settings), and per payer with a rule set of the
kind `claim_scrub`, owned by billing and kept by `rules`, which a person approves. The
payer's rule set wins over the client's settings, which win over the check's own
severity.

Every check reports every line that fails, not only the first.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Literal, cast, get_args
from uuid import UUID

from connect.modules.billing.domain.claims import (
    MAX_DIAGNOSES,
    RENTAL_MODIFIERS,
    Claim,
    ClaimLine,
    ScrubFinding,
    npi_valid,
)
from connect.modules.billing.domain.coding import MAX_NOTE, LineCheck
from connect.modules.billing.domain.pricing import RENTAL
from connect.platform.common.errors import ValidationError

Severity = Literal["error", "warning"]
Setting = Literal["error", "warning", "off"]
SETTINGS: tuple[Setting, ...] = get_args(Setting)


@dataclass(frozen=True, slots=True)
class Check:
    key: str
    label: str
    severity: Severity = "error"


REGISTRY: tuple[Check, ...] = (
    Check("lines_present", "The claim has at least one line"),
    Check("payer_present", "The claim names a payer and a policy"),
    Check("policy_in_force", "The policy is in force on every service date"),
    Check("subscriber_id_present", "The policy has the subscriber's member id"),
    Check("subscriber_named", "The subscriber is named when the patient is not the subscriber"),
    Check("diagnosis_present", "The claim has at least one diagnosis"),
    Check("diagnoses_at_most_12", "The claim has at most 12 diagnoses"),
    Check("diagnosis_pointer", "Every line points to one to four of the claim's diagnoses"),
    Check("billing_npi_present", "The billing branch has an NPI"),
    Check("billing_npi_valid", "The billing branch's NPI passes its check digit"),
    Check("tax_id_present", "The billing branch has a tax id"),
    Check("taxonomy_present", "The billing branch has a taxonomy code", "warning"),
    Check(
        "billing_address_complete",
        "The billing branch's address is whole, with a nine-digit ZIP code",
        "warning",
    ),
    Check("prescriber_present", "The ordering doctor is named with an NPI"),
    Check("prescriber_npi_valid", "The ordering doctor's NPI passes its check digit"),
    Check("service_date_not_future", "No service date is in the future"),
    Check("amount_positive", "Every line has a charge above zero"),
    Check("units_positive", "Every line has units above zero"),
    Check(
        "duplicate_line",
        "No line is billed twice (same code, modifiers and dates) on this or another live claim",
    ),
    Check(
        "authorization_valid",
        "A line that needs an authorization names one that is approved and in force",
    ),
    Check("authorization_units", "No line uses more units than its authorization has left"),
    Check("paperwork_valid", "The paperwork the order needs is received, signed and valid"),
    Check("max_units", "No line has more units than the fee schedule allows", "warning"),
    Check("original_claim_named", "A corrected or void claim names the claim it replaces"),
    Check("rental_modifier", "A rental line carries a rental modifier", "warning"),
    Check(
        "line_narrative",
        "A line whose payer needs a narrative has one, built from recorded facts",
        "warning",
    ),
    Check(
        "line_modifiers",
        "Every modifier proposed for a line is on it or set aside by a person",
        "warning",
    ),
)
BY_KEY: dict[str, Check] = {check.key: check for check in REGISTRY}

SCRUB_RULES = "claim_scrub"
"""The kind of rule set, owned by billing, that sets the scrub checks per payer."""
SCRUB_SCOPE = ("payer_id",)
SCRUB_RULES_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["checks"],
    "properties": {
        "checks": {
            "type": "object",
            "propertyNames": {"enum": [c.key for c in REGISTRY]},
            "additionalProperties": {"enum": list(SETTINGS)},
        }
    },
}


def setting_of(value: object) -> Setting:
    for setting in SETTINGS:
        if setting == value:
            return setting
    raise ValidationError(f"{value} is not a check setting: use error, warning or off")


def clean_check_settings(values: Mapping[str, object]) -> dict[str, Setting]:
    cleaned: dict[str, Setting] = {}
    for key, value in values.items():
        if key not in BY_KEY:
            raise ValidationError(f"{key} is not a claim check")
        cleaned[key] = setting_of(value)
    return cleaned


MAX_WORDING = 300


def clean_check_wording(values: Mapping[str, object]) -> dict[str, str]:
    """An organization's own wording of its checks: plain text, one line, at most 300
    characters. An empty wording goes back to the built-in label."""
    cleaned: dict[str, str] = {}
    for key, value in values.items():
        if key not in BY_KEY:
            raise ValidationError(f"{key} is not a claim check")
        text = " ".join(str(value or "").split())
        if len(text) > MAX_WORDING:
            raise ValidationError(f"the wording of a check is at most {MAX_WORDING} characters")
        if text and text != BY_KEY[key].label:
            cleaned[key] = text
    return cleaned


def clean_scrub_rules(body: Mapping[str, Any]) -> dict[str, Any]:
    """The body of a `claim_scrub` rule set: per check, error, warning or off."""
    checks = body.get("checks")
    if not isinstance(checks, dict) or not checks:
        raise ValidationError("name at least one check and its setting")
    return {"checks": clean_check_settings(cast(dict[str, object], checks))}


def chosen(client: Mapping[str, str], payer: Mapping[str, Any] | None) -> dict[str, Setting]:
    """Each check's setting: the payer's rule set, else the client's, else its own."""
    found: dict[str, Setting] = {check.key: check.severity for check in REGISTRY}
    found.update(clean_check_settings(client))
    if payer is not None:
        found.update(clean_check_settings(cast(dict[str, object], payer.get("checks") or {})))
    return found


@dataclass(frozen=True, slots=True)
class AuthFacts:
    """An authorization of the order, asked of `coverage`."""

    id: UUID
    number: str
    status: str
    starts: str = ""
    ends: str = ""
    remaining: Mapping[str, int | None] = field(default_factory=dict[str, int | None])
    """Units left per billing code; None when the approved units are not known."""

    def covers(self, code: str, day: date) -> bool:
        iso = day.isoformat()
        return (
            self.status == "approved"
            and code in self.remaining
            and not (self.starts and self.starts > iso)
            and not (self.ends and self.ends < iso)
        )


@dataclass(frozen=True, slots=True)
class BranchIdentity:
    """The billing branch, asked of `tenants`. The tax id itself never leaves `tenants`
    here: only whether one is kept."""

    branch_id: UUID
    name: str
    npi: str = ""
    tax_id_given: bool = False
    taxonomy: str = ""
    address_whole: bool = False
    zip_nine: bool = False


@dataclass(frozen=True, slots=True)
class ScrubFacts:
    today: date
    policy_in_force: bool | None = None
    """None: the claim names no policy."""
    member_id_given: bool = False
    subscriber_given: bool = True
    branch: BranchIdentity | None = None
    authorizations: tuple[AuthFacts, ...] = ()
    needs_authorization: frozenset[UUID] = frozenset()
    """The lines (by id) whose fee schedule line needs an authorization."""
    max_units: Mapping[UUID, int] = field(default_factory=dict[UUID, int])
    price_types: Mapping[UUID, str] = field(default_factory=dict[UUID, str])
    paperwork_missing: tuple[str, ...] | None = None
    """None: the order's paperwork could not be asked."""
    elsewhere: frozenset[tuple[str, tuple[str, ...], date, date]] = frozenset()
    """The (code, modifiers, from, to) already billed on another live claim of the same
    payer level."""
    coding: Mapping[UUID, LineCheck] | None = None
    """Per line, its narrative and modifier proposals (`coding`). None: the organization's
    narratives and modifiers are off, and the two checks find nothing."""


def _line_key(line: ClaimLine) -> tuple[str, tuple[str, ...], date, date]:
    return (line.code, tuple(sorted(line.modifiers)), line.service_from, line.service_to)


def _judge(
    key: str, claim: Claim, lines: Sequence[ClaimLine], facts: ScrubFacts
) -> list[tuple[str, int | None]]:
    """The failures of one check: a detail and the line number, or None for the claim."""
    fails: list[tuple[str, int | None]] = []
    branch = facts.branch
    match key:
        case "lines_present":
            if not lines:
                fails.append(("no line on the claim", None))
        case "payer_present":
            if not claim.payer_id or claim.policy_id is None:
                fails.append(("no payer or policy", None))
        case "policy_in_force":
            if facts.policy_in_force is False:
                fails.append(("the policy is not in force on a service date", None))
        case "subscriber_id_present":
            if claim.policy_id is not None and not facts.member_id_given:
                fails.append(("the policy has no member id", None))
        case "subscriber_named":
            if not facts.subscriber_given:
                fails.append(("the subscriber is not named", None))
        case "diagnosis_present":
            if not claim.diagnoses:
                fails.append(("no diagnosis", None))
        case "diagnoses_at_most_12":
            if len(claim.diagnoses) > MAX_DIAGNOSES:
                fails.append((f"{len(claim.diagnoses)} diagnoses", None))
        case "diagnosis_pointer":
            for line in lines:
                bad = [p for p in line.diagnosis_pointers if not 1 <= p <= len(claim.diagnoses)]
                if not line.diagnosis_pointers or bad or len(line.diagnosis_pointers) > 4:
                    fails.append((f"{line.code} points to no diagnosis of the claim", line.number))
        case "billing_npi_present":
            if branch is None or not branch.npi:
                fails.append(("no billing branch NPI", None))
        case "billing_npi_valid":
            if branch is not None and branch.npi and not npi_valid(branch.npi):
                fails.append((f"{branch.npi} fails its check digit", None))
        case "tax_id_present":
            if branch is None or not branch.tax_id_given:
                fails.append(("no tax id", None))
        case "taxonomy_present":
            if branch is None or not branch.taxonomy:
                fails.append(("no taxonomy code", None))
        case "billing_address_complete":
            if branch is None or not branch.address_whole or not branch.zip_nine:
                fails.append(("the billing address or its nine-digit ZIP is missing", None))
        case "prescriber_present":
            if not claim.prescriber_name or not claim.prescriber_npi:
                fails.append(("the ordering doctor or the NPI is missing", None))
        case "prescriber_npi_valid":
            if claim.prescriber_npi and not npi_valid(claim.prescriber_npi):
                fails.append((f"{claim.prescriber_npi} fails its check digit", None))
        case "service_date_not_future":
            for line in lines:
                if line.service_from > facts.today:
                    fails.append((f"{line.code} is dated in the future", line.number))
        case "amount_positive":
            for line in lines:
                if line.amount_cents <= 0:
                    fails.append((f"{line.code} has no charge", line.number))
        case "units_positive":
            for line in lines:
                if line.units <= 0:
                    fails.append((f"{line.code} has no units", line.number))
        case "duplicate_line":
            seen: set[tuple[str, tuple[str, ...], date, date]] = set()
            for line in lines:
                found = _line_key(line)
                if found in seen or found in facts.elsewhere:
                    fails.append((f"{line.code} is billed twice for these dates", line.number))
                seen.add(found)
        case "authorization_valid":
            for line in lines:
                if line.id not in facts.needs_authorization:
                    continue
                auth = next(
                    (a for a in facts.authorizations if a.id == line.authorization_id), None
                )
                if auth is None or not line.authorization_number:
                    fails.append((f"{line.code} names no authorization", line.number))
                elif not (
                    auth.covers(line.code, line.service_from)
                    and auth.covers(line.code, line.service_to)
                ):
                    fails.append(
                        (
                            f"{line.code}: the authorization is not approved for these dates",
                            line.number,
                        )
                    )
        case "authorization_units":
            for line in lines:
                if line.authorization_id is None or line.units_used:
                    continue
                auth = next(
                    (a for a in facts.authorizations if a.id == line.authorization_id), None
                )
                left = auth.remaining.get(line.code) if auth is not None else None
                if left is not None and line.units > left:
                    fails.append(
                        (
                            f"{line.code}: {line.units} units, {left} left on the authorization",
                            line.number,
                        )
                    )
        case "paperwork_valid":
            if facts.paperwork_missing is None:
                fails.append(("the paperwork could not be checked", None))
            elif facts.paperwork_missing:
                fails.append((f"missing: {', '.join(facts.paperwork_missing)}", None))
        case "max_units":
            for line in lines:
                limit = facts.max_units.get(line.id, 0)
                if limit and line.units > limit:
                    fails.append((f"{line.code}: {line.units} units, at most {limit}", line.number))
        case "original_claim_named":
            if claim.frequency != "original" and claim.original_claim_id is None:
                fails.append(("no original claim named", None))
        case "rental_modifier":
            for line in lines:
                if facts.price_types.get(line.id) == RENTAL and not (
                    set(line.modifiers) & RENTAL_MODIFIERS
                ):
                    fails.append((f"{line.code} is a rental with no rental modifier", line.number))
        case "line_narrative":
            for line in lines:
                found = (facts.coding or {}).get(line.id)
                if found is None:
                    continue
                if found.narrative_too_long:
                    fails.append(
                        (f"{line.code}: the narrative is over {MAX_NOTE} characters", line.number)
                    )
                elif found.narrative_required and not found.narrative_present:
                    lacking = (
                        f" (not recorded: {', '.join(found.narrative_missing)})"
                        if found.narrative_missing
                        else ""
                    )
                    fails.append((f"{line.code} has no narrative{lacking}", line.number))
        case "line_modifiers":
            for line in lines:
                found = (facts.coding or {}).get(line.id)
                for modifier, reason in found.open_modifiers if found is not None else ():
                    fails.append((f"{line.code}: {modifier} proposed. {reason}", line.number))
        case _:
            pass
    return fails


def scrub(
    claim: Claim,
    lines: Sequence[ClaimLine],
    facts: ScrubFacts,
    settings: Mapping[str, Setting],
    wording: Mapping[str, str] | None = None,
) -> tuple[ScrubFinding, ...]:
    """Every failure of every check that is switched on, at its chosen severity, worded
    as the organization words it (else the built-in label)."""
    found: list[ScrubFinding] = []
    words = wording or {}
    for check in REGISTRY:
        setting = settings.get(check.key, check.severity)
        if setting == "off":
            continue
        label = words.get(check.key) or check.label
        for detail, line in _judge(check.key, claim, lines, facts):
            found.append(ScrubFinding(check.key, label, setting, detail, line))
    return tuple(found)


def blocking(findings: Sequence[ScrubFinding]) -> tuple[ScrubFinding, ...]:
    return tuple(f for f in findings if f.severity == "error")
