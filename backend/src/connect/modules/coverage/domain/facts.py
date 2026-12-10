"""The business answers of an eligibility check as a stable set of named facts, for workflows,
rules and Intake to use as conditions. A name, once published, keeps its type and meaning;
a new fact is added with a new name and `FACTS_VERSION` goes up."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from connect.modules.coverage.domain.checks import Check
from connect.modules.coverage.domain.verdict import Verdict

FACTS_VERSION = 2
"""2 (t_0095): the family deductible and out-of-pocket, and the totals beside what is left."""
FactType = Literal["yes_no_unknown", "boolean", "integer", "text", "text_list", "date"]


@dataclass(frozen=True, slots=True)
class FactDefinition:
    name: str
    type: FactType
    meaning: str


FACTS: tuple[FactDefinition, ...] = (
    FactDefinition(
        "eligibility.state",
        "text",
        "The check's state: complete, in_progress, needs_person and so on.",
    ),
    FactDefinition(
        "eligibility.decision",
        "text",
        "clear, unclear, manual_needed, manual, accepted or not_usable; empty before an answer.",
    ),
    FactDefinition(
        "eligibility.usable",
        "boolean",
        "The answer may be used: complete and clear, manual or accepted.",
    ),
    FactDefinition(
        "eligibility.confidence",
        "integer",
        "The confidence score, 0 to 100; null before an answer.",
    ),
    FactDefinition("eligibility.covered", "yes_no_unknown", "Covered on the date of service."),
    FactDefinition(
        "eligibility.coverage_end",
        "date",
        "The last day of coverage the payer gave; null for no end or not given.",
    ),
    FactDefinition(
        "eligibility.right_payer", "yes_no_unknown", "The payer asked is the one to bill first."
    ),
    FactDefinition(
        "eligibility.other_coverage",
        "boolean",
        "Another plan covers the patient; null when the payer flags coordination but names none.",
    ),
    FactDefinition(
        "eligibility.payer_order",
        "text_list",
        "The payers in the order code proposes they are billed, for a person to confirm.",
    ),
    FactDefinition(
        "eligibility.items_covered",
        "yes_no_unknown",
        "Every ordered item (or the equipment asked) is covered.",
    ),
    FactDefinition(
        "eligibility.authorization_required",
        "yes_no_unknown",
        "An authorization is needed before delivery for at least one item.",
    ),
    FactDefinition(
        "eligibility.authorization_vendor",
        "text",
        "Who handles the authorization, as the payer's answer names them; empty when none.",
    ),
    FactDefinition(
        "eligibility.authorization_vendor_phone",
        "text",
        "The vendor's phone from the payer's answer; empty when none.",
    ),
    FactDefinition(
        "eligibility.referral_required",
        "yes_no_unknown",
        "A referral is needed for at least one item (yes only when a note says so).",
    ),
    FactDefinition(
        "eligibility.in_network",
        "yes_no_unknown",
        "We are in the plan's network (yes for a plan with no network split).",
    ),
    FactDefinition(
        "eligibility.line_choice_needed",
        "boolean",
        "A person must pick the payer's line for at least one item.",
    ),
    FactDefinition(
        "eligibility.patient_estimate_minor",
        "integer",
        "The patient's estimated amount in cents; null when not known or a range.",
    ),
    FactDefinition(
        "eligibility.patient_estimate_low_minor",
        "integer",
        "The low end of the estimate in cents; null when not known.",
    ),
    FactDefinition(
        "eligibility.patient_estimate_high_minor",
        "integer",
        "The high end of the estimate in cents; null when not known.",
    ),
    FactDefinition(
        "eligibility.deductible_remaining_minor",
        "integer",
        "The individual deductible left in cents, in the network used; null when not given.",
    ),
    FactDefinition(
        "eligibility.out_of_pocket_remaining_minor",
        "integer",
        "The individual out-of-pocket left in cents; null when not given.",
    ),
    FactDefinition(
        "eligibility.deductible_total_minor",
        "integer",
        "The individual deductible in all (the plan's figure) in cents, in the network used;"
        " null when not given, never zero for unknown.",
    ),
    FactDefinition(
        "eligibility.out_of_pocket_total_minor",
        "integer",
        "The individual out-of-pocket maximum in cents, in the network used; null when not given.",
    ),
    FactDefinition(
        "eligibility.family_deductible_remaining_minor",
        "integer",
        "The family deductible left in cents, in the network used; null when not given.",
    ),
    FactDefinition(
        "eligibility.family_deductible_total_minor",
        "integer",
        "The family deductible in all in cents, in the network used; null when not given.",
    ),
    FactDefinition(
        "eligibility.family_out_of_pocket_remaining_minor",
        "integer",
        "The family out-of-pocket left in cents, in the network used; null when not given.",
    ),
    FactDefinition(
        "eligibility.family_out_of_pocket_total_minor",
        "integer",
        "The family out-of-pocket maximum in cents, in the network used; null when not given.",
    ),
    FactDefinition(
        "eligibility.identity_matches",
        "yes_no_unknown",
        "The patient the payer returned matches what was sent.",
    ),
    FactDefinition(
        "eligibility.changed_since_last",
        "boolean",
        "Something changed since the last answer for the same member at the same payer.",
    ),
    FactDefinition(
        "eligibility.changes",
        "text_list",
        "What changed: coverage_ended, coverage_started, plan_changed, deductible_reset, "
        "authorization_now_required.",
    ),
    FactDefinition(
        "eligibility.simulated", "boolean", "The answer came from a stand-in, not a payer's system."
    ),
    FactDefinition(
        "eligibility.checked_at", "date", "When the answer came (ISO date-time); null before."
    ),
)
"""Every fact a check exposes, with its type and meaning."""

FactValue = str | int | bool | list[str] | None


def facts_of(check: Check) -> dict[str, FactValue]:
    """The facts of one check. A value not known is null (or `unknown`)."""
    verdict: Verdict | None = check.verdict

    def certainty(code: str) -> str:
        if verdict is None:
            return "unknown"
        found = next((a for a in verdict.questions if a.code == code), None)
        return found.certainty if found else "unknown"

    vendor = None
    referral = "unknown"
    choice = False
    if verdict is not None:
        vendor = next(
            (line.vendor for line in verdict.lines if line.vendor and line.authorization == "yes"),
            None,
        )
        if any(line.referral == "yes" for line in verdict.lines):
            referral = "yes"
        choice = any(line.choice != "yes" for line in verdict.lines)
    answer = check.answer
    end = answer.coverage_end.value if answer and answer.coverage_end else None
    deductible = None
    out_of_pocket = None
    if verdict is not None:
        network = "out" if certainty("in_network") == "no" else "in"
        for m in verdict.money:
            if m.level != "individual":
                continue
            if m.network in (network, "any"):
                if m.kind == "deductible" and deductible is None:
                    deductible = m.remaining_cents
                if m.kind == "out_of_pocket" and out_of_pocket is None:
                    out_of_pocket = m.remaining_cents
    money = money_figures(verdict, "out" if certainty("in_network") == "no" else "in")
    single = None
    if verdict is not None and not verdict.estimate_range and verdict.patient_low_cents is not None:
        single = verdict.patient_low_cents
    return {
        "eligibility.state": check.state,
        "eligibility.decision": check.decision,
        "eligibility.usable": check.usable,
        "eligibility.confidence": check.confidence,
        "eligibility.covered": certainty("covered"),
        "eligibility.coverage_end": end,
        "eligibility.right_payer": certainty("payer"),
        "eligibility.other_coverage": verdict.other_coverage if verdict else None,
        "eligibility.payer_order": [p.payer for p in verdict.payer_order] if verdict else [],
        "eligibility.items_covered": certainty("items"),
        "eligibility.authorization_required": certainty("before_delivery"),
        "eligibility.authorization_vendor": vendor.name if vendor else "",
        "eligibility.authorization_vendor_phone": vendor.phone if vendor else "",
        "eligibility.referral_required": referral,
        "eligibility.in_network": certainty("in_network"),
        "eligibility.line_choice_needed": choice,
        "eligibility.patient_estimate_minor": single,
        "eligibility.patient_estimate_low_minor": verdict.patient_low_cents if verdict else None,
        "eligibility.patient_estimate_high_minor": verdict.patient_high_cents if verdict else None,
        "eligibility.deductible_remaining_minor": deductible,
        "eligibility.out_of_pocket_remaining_minor": out_of_pocket,
        **money,
        "eligibility.identity_matches": certainty("identity"),
        "eligibility.changed_since_last": bool(check.differences),
        "eligibility.changes": [d.code for d in check.differences],
        "eligibility.simulated": check.simulated,
        "eligibility.checked_at": check.completed_at.isoformat() if check.completed_at else None,
    }


def money_figures(verdict: Verdict | None, network: str) -> dict[str, FactValue]:
    """The deductible and out-of-pocket totals, and the family figures, for the network used
    (t_0095). A figure the payer did not give is null, never zero: unknown stays unknown."""
    found: dict[str, FactValue] = {
        "eligibility.deductible_total_minor": None,
        "eligibility.out_of_pocket_total_minor": None,
        "eligibility.family_deductible_remaining_minor": None,
        "eligibility.family_deductible_total_minor": None,
        "eligibility.family_out_of_pocket_remaining_minor": None,
        "eligibility.family_out_of_pocket_total_minor": None,
    }
    if verdict is None:
        return found
    for m in verdict.money:
        if m.network not in (network, "any") or m.level not in ("individual", "family"):
            continue
        family = "family_" if m.level == "family" else ""
        figures: list[tuple[str, int | None]] = [
            (f"eligibility.{family}{m.kind}_total_minor", m.total_cents)
        ]
        if family:
            figures.append((f"eligibility.{family}{m.kind}_remaining_minor", m.remaining_cents))
        for name, value in figures:
            if found.get(name) is None and value is not None:
                found[name] = value
    return found
