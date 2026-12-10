"""The insurance verification note: a fixed, plain-text record of one eligibility check, in
the shape a biller writes on an order after checking a patient's benefits.

Code writes it from the check alone; no model is involved. Every line of the template is
always there. A value the payer did not give is written "Not given by the payer": it is
never left blank and never guessed. A patient estimate is code's own arithmetic, so when
there is none it says why instead.

The note is patient data (the plan, the benefits, the last four characters of the member
ID). It is kept only as a sealed order note. It carries no patient name, birth date or
diagnosis, and the member ID is masked.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from uuid import UUID

from connect.modules.coverage.domain.answer import Amount, NormalisedAnswer
from connect.modules.coverage.domain.checks import Check
from connect.modules.coverage.domain.document import (
    SELF,
    CoverageDocument,
    Entry,
    Plan,
    cents_of,
    decimal_of,
)
from connect.modules.coverage.domain.notes import NoteFlag
from connect.modules.coverage.domain.verdict import EQUIPMENT_TYPES, LineVerdict, Money

NOTE_KIND = "insurance_verification"
"""The kind of order note the verification note is kept as."""
NOTE_LABEL = "Insurance verification"
NOT_GIVEN = "Not given by the payer"
MAX_NOTE = 4000
"""An order note holds at most this many characters."""
EDIT_ROOM = 160
"""Room kept at the end of a note for the "Edited by" line."""
MAX_TEXT = MAX_NOTE - EDIT_ROOM
"""The most a generated or edited note may be before the "Edited by" line."""
CHECK_LINE = "Eligibility check in Connect Answer:"
"""The line that ties a saved note to its check (the check's first eight characters)."""
EDITED_LINE = "Edited by"
CUT_LINE = "The rest is on the eligibility check in Connect Answer."

_HOW: dict[str, str] = {
    "availity": "Availity (electronic eligibility check)",
    "availity-extend": "Availity (electronic eligibility check)",
    "fake": "Local stand-in (simulated: no payer was asked)",
}
_MANUAL_HOW: dict[str, str] = {
    "phone": "By phone",
    "portal": "Payer portal",
    "fax": "By fax",
    "other": "Another way",
}
_SERVICE: dict[str, str] = {
    "12": "Equipment purchase (12)",
    "18": "Equipment rental (18)",
    "DM": "Durable medical equipment (DM)",
}
_FLAG: dict[NoteFlag, str] = {
    "after_deductible": "After deductible",
    "deductible_waived": "Deductible waived",
    "authorization_required": "Authorization required",
    "authorization_vendor": "Authorization through a named vendor",
    "authorization_not_required": "No authorization required",
    "referral_required": "Referral required",
    "waived": "Waived when",
    "not_covered": "Not covered",
    "participating": "Participating",
    "not_participating": "Not participating",
    "participation_unknown": "Participation unknown",
    "no_other_coverage": "No other coverage",
}
_RELATIONSHIP: dict[str, str] = {
    SELF: "Self",
    "01": "Spouse",
    "19": "Child",
    "G8": "Other relationship",
}
_WAITING = frozenset({"requested", "queued", "in_progress"})
_NO_ANSWER = frozenset({"payer_error", "needs_person", "waiting_for_details", "cancelled"})


def masked_member_id(member_id: str) -> str:
    """A member ID as screens outside the order show it: only its last four characters,
    like a card "ending in 1234". Empty when there is none."""
    text = "".join(member_id.split())
    if not text:
        return ""
    if len(text) <= 4:
        return "on file"
    return f"ending in {text[-4:]}"


def check_marker(check_id: UUID) -> str:
    """The line in a saved note that names its check."""
    return f"{CHECK_LINE} {str(check_id)[:8]}"


def edited_line(by: str, at: datetime) -> str:
    return f"{EDITED_LINE} {by or 'a team member'} on {_when(at)}, before it was saved."


def is_edited(text: str) -> bool:
    return any(line.startswith(f"{EDITED_LINE} ") for line in text.splitlines())


def edited_by(text: str) -> str:
    """Who edited a saved note, as its last "Edited by" line names them. Empty when none."""
    for line in reversed(text.splitlines()):
        if line.startswith(f"{EDITED_LINE} "):
            rest = line[len(EDITED_LINE) + 1 :]
            return rest.split(" on ", 1)[0].strip()
    return ""


# ---- words --------------------------------------------------------------------------------


def _when(at: datetime) -> str:
    return f"{at:%m/%d/%Y} at {at:%H:%M} UTC"


def _day(text: str) -> str:
    """An ISO day as MM/DD/YYYY; anything else as given."""
    value = text.strip()[:10]
    if len(value) == 10 and value[4] == "-" and value[7] == "-":
        return f"{value[5:7]}/{value[8:10]}/{value[:4]}"
    return text.strip()


def _money(cents: int | None) -> str:
    return NOT_GIVEN if cents is None else f"${cents / 100:,.2f}"


def _yes_no(value: bool | None) -> str:
    return NOT_GIVEN if value is None else ("Yes" if value else "No")


def _certainty(value: str) -> str:
    return {"yes": "Yes", "no": "No"}.get(value, f"Unknown ({NOT_GIVEN.lower()})")


def _percent(text: str) -> str:
    number = decimal_of(text)
    if number is None or not 0 <= number <= 100:
        return text or NOT_GIVEN
    shown = (number * 100 if number <= 1 else number).normalize()
    return f"{shown:f}%" if shown == shown.to_integral_value() else f"{shown}%"


def _clip(text: str, most: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= most else f"{text[: most - 3].rstrip()}..."


# ---- the parts ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Figure:
    total: int | None
    met: int | None
    remaining: int | None


def _figures(check: Check) -> dict[tuple[str, str, str], _Figure]:
    """Deductible and out-of-pocket by (kind, level, network), network `in`, `out` or
    `any`. From the business answers when there are any, else from the short answer."""
    found: dict[tuple[str, str, str], _Figure] = {}
    money: Sequence[Money] = check.verdict.money if check.verdict is not None else ()
    for m in money:
        found.setdefault(
            (m.kind, m.level, m.network), _Figure(m.total_cents, m.met_cents, m.remaining_cents)
        )
    if not found and check.answer is not None:
        for a in check.answer.amounts:
            found.setdefault(_amount_key(a), _amount_figure(a))
    return found


def _amount_key(amount: Amount) -> tuple[str, str, str]:
    network = amount.network if amount.network in ("in", "out") else "any"
    return (amount.kind, amount.level or "individual", network)


def _amount_figure(amount: Amount) -> _Figure:
    total = amount.total_cents.value if amount.total_cents else None
    remaining = amount.remaining_cents.value if amount.remaining_cents else None
    met = max(0, total - remaining) if total is not None and remaining is not None else None
    return _Figure(total, met, remaining)


def _money_lines(figures: dict[tuple[str, str, str], _Figure], kind: str) -> list[str]:
    networks = {network for (k, _level, network) in figures if k == kind}
    split = bool(networks & {"in", "out"}) or not networks
    lines: list[str] = []
    for level in ("individual", "family"):
        wanted = [("in", "in network"), ("out", "out of network")] if split else []
        if "any" in networks or not split:
            wanted.append(("any", "no network split"))
        for network, words in wanted:
            figure = figures.get((kind, level, network))
            label = f"{level.capitalize()}, {words}"
            if figure is None:
                lines.append(f"{label}: {NOT_GIVEN}")
                continue
            lines.append(
                f"{label}: total {_money(figure.total)}; met {_money(figure.met)}; "
                f"remaining {_money(figure.remaining)}"
            )
    return lines


def _entry_value(entry: Entry) -> str:
    if entry.group == "coinsurance":
        return f"coinsurance {_percent(entry.amount)}"
    cents = cents_of(entry.amount) if entry.amount else None
    return f"copay {_money(cents)}" if cents is not None else f"copay {entry.amount or NOT_GIVEN}"


def _cost_lines(check: Check, plan: Plan | None) -> list[str]:
    """Co-payment and co-insurance for the equipment service types asked (or, when none was
    asked, every equipment type the payer answered for), as the payer gave them."""
    asked = [code for code in check.service_types if code in EQUIPMENT_TYPES]
    if plan is None:
        answer = check.answer
        copay = answer.copay_cents.value if answer and answer.copay_cents else None
        coins = answer.coinsurance_percent.value if answer and answer.coinsurance_percent else None
        shown = f"{Decimal(str(coins)).normalize():f}%" if coins is not None else NOT_GIVEN
        return [f"Equipment: copay {_money(copay)}; coinsurance {shown}"]
    codes = asked or [code for code in EQUIPMENT_TYPES if plan.benefits_for(code)]
    if not codes:
        return [f"Equipment: {NOT_GIVEN}"]
    lines: list[str] = []
    for code in codes:
        seen: list[str] = []
        for benefit in plan.benefits_for(code):
            for entry in benefit.entries:
                if entry.group not in ("copay", "coinsurance"):
                    continue
                network = {"in": "in network", "out": "out of network"}.get(
                    entry.network, "no network split"
                )
                words = f"{network}: {_entry_value(entry)}"
                if entry.notes:
                    words += f" ({_clip(entry.notes[0], 60)})"
                if words not in seen:
                    seen.append(words)
        label = _SERVICE.get(code, code)
        if not seen:
            lines.append(f"{label}: {NOT_GIVEN}")
        lines += [f"{label}, {words}" for words in seen[:6]]
    return lines


def _estimate(line: LineVerdict) -> str:
    numbers = [e.patient_cents for e in line.estimates if e.patient_cents is not None]
    if not numbers:
        why = next((e.unknown for e in line.estimates if e.unknown), "")
        return f"not worked out{f' ({_clip(why, 80)})' if why else ''}"
    low, high = min(numbers), max(numbers)
    if low == high:
        return _money(low)
    return f"{_money(low)} to {_money(high)} (network not known)"


def _line_words(line: LineVerdict) -> str:
    mode = {"purchase": "purchase", "rental": "rental"}.get(line.mode, "purchase or rental")
    authorization = _certainty(line.authorization)
    if line.authorization == "yes" and line.vendor is not None:
        vendor = line.vendor.name + (f", {line.vendor.phone}" if line.vendor.phone else "")
        authorization += f" (through {_clip(vendor, 80)})"
    return (
        f"{line.code} ({mode}, quantity {line.quantity}): covered {_certainty(line.covered)}; "
        f"authorization needed {authorization}; patient estimate {_estimate(line)}"
    )


def _relationship(document: CoverageDocument | None) -> str:
    if document is None:
        return NOT_GIVEN
    patient = document.patient
    if patient.relationship_code in _RELATIONSHIP:
        return _RELATIONSHIP[patient.relationship_code]
    if patient.relationship:
        return _clip(patient.relationship, 60)
    subscriber = document.subscriber
    if subscriber.relationship_code == SELF and not patient.member_id:
        return "Self"
    return NOT_GIVEN


def _term(check: Check, plan: Plan | None, answer: NormalisedAnswer | None) -> str:
    if answer is not None and answer.coverage_end is not None:
        return _day(answer.coverage_end.value)
    if plan is not None and any(end.startswith("9999") for _w, _s, end, _n in plan.dates.ranges()):
        return "No end date (open-ended)"
    return NOT_GIVEN


def _other_lines(check: Check) -> list[str]:
    verdict = check.verdict
    answer = check.answer
    named = [p.label for p in answer.other_insurance] if answer is not None else []
    if answer is not None and answer.replacing_plan is not None:
        named.insert(0, f"{answer.replacing_plan.label} (replaces the plan asked)")
    if named:
        return [f"Yes: {_clip(name, 120)}" for name in named]
    if verdict is None or verdict.manual:
        return [NOT_GIVEN]
    if verdict.other_coverage is None:
        return ["The payer flagged other coverage but named no other payer"]
    return ["Yes" if verdict.other_coverage else "None found"]


def _flag_lines(check: Check) -> list[str]:
    if check.verdict is None:
        return []
    lines: list[str] = []
    for reading in check.verdict.readings:
        if not reading.flags:
            continue
        flags = ", ".join(_FLAG.get(flag, flag) for flag in reading.flags)
        lines.append(f'{flags}: "{_clip(reading.text, 160)}"')
    return lines


def _result(check: Check) -> str:
    if check.state in _WAITING:
        return "The payer has not answered yet"
    if check.state == "rejected":
        if check.note.startswith("The payer"):
            return "Member not found: the payer rejected the request"
        return "Not sent to the payer: the request was refused as sent"
    if check.state in _NO_ANSWER or check.answer is None:
        return "The payer did not answer"
    if check.answer.coverage == "unknown":
        return "Member not found: the payer gave no coverage for this member"
    return "Coverage active" if check.answer.coverage == "active" else "Coverage not active"


# ---- the note ------------------------------------------------------------------------------


def verification_note(check: Check, *, payer_name: str = "", checked_by: str = "") -> str:
    """The verification note for a check, in the fixed template. `payer_name` is the
    client's name for the payer, used when the answer names none; `checked_by` is the
    team member or person who checked (the person who recorded a manual result, the person
    who asked, or the AI employee)."""
    answer = check.answer
    document = check.document
    picked = document.plan(check.service_types) if document is not None else None
    plan = picked[1] if picked is not None else None
    answered = check.state == "complete" and answer is not None and answer.coverage != "unknown"
    at = check.completed_at or check.updated_at
    manual = check.manual
    if manual is not None:
        how = _MANUAL_HOW.get(manual.how, manual.how)
        if manual.spoke_to:
            how += f" (spoke to {_clip(manual.spoke_to, 80)})"
    else:
        how = _HOW.get(check.source, check.source or NOT_GIVEN)
    reference = (manual.reference if manual else "") or check.reference
    reference = reference or (answer.reference if answer else "")

    def given(value: str) -> str:
        return _clip(value, 120) if value else NOT_GIVEN

    payer = ""
    if document is not None:
        payer = document.payer.response_name or document.payer.name
    lines: list[str] = [
        "INSURANCE VERIFICATION",
        f"Checked: {_when(at)}",
        f"How: {how}",
        f"Payer reference: {given(reference)}",
        f"Checked by: {checked_by or 'Connect Answer eligibility check'}",
        check_marker(check.id),
        f"Date of service: {check.service_date:%m/%d/%Y}",
        f"Result: {_result(check)}",
    ]
    if check.simulated:
        lines.append("Simulated: a stand-in answered, not the payer. Do not bill from this note.")
    if not answered and check.note:
        lines.append(f"Why: {_clip(check.note, 200)}")
    lines += [
        "",
        "PLAN",
        f"Payer: {given(payer or payer_name or check.payer_id)}",
        f"Plan name: {given(answer.plan_name.value if answer and answer.plan_name else '')}",
        f"Plan type: {given(answer.plan_type.value if answer and answer.plan_type else '')}",
        f"Group number: "
        f"{given(answer.group_number.value if answer and answer.group_number else '')}",
        f"Member ID: {masked_member_id(check.member.member_id) or NOT_GIVEN}",
        f"Subscriber relationship: {_relationship(document)}",
        "",
        "COVERAGE",
    ]
    active = None if not answered or answer is None else answer.coverage == "active"
    start = answer.coverage_start.value if answer and answer.coverage_start else ""
    in_network = check.verdict.certainty("in_network") if check.verdict else "unknown"
    if in_network == "unknown" and answer is not None and answer.in_network is not None:
        in_network = "yes" if answer.in_network.value else "no"
    lines += [
        f"Coverage active: {_yes_no(active)}",
        f"Effective date: {_day(start) if start else NOT_GIVEN}",
        f"Term date: {_term(check, plan, answer) if answered else NOT_GIVEN}",
        f"In network: {_certainty(in_network) if answered else NOT_GIVEN}",
    ]
    figures = _figures(check) if answered else {}
    lines += ["", "DEDUCTIBLE", *_money_lines(figures, "deductible")]
    lines += ["", "OUT OF POCKET", *_money_lines(figures, "out_of_pocket")]
    costs = _cost_lines(check, plan) if answered else [f"Equipment: {NOT_GIVEN}"]
    lines += ["", "COPAY AND COINSURANCE (EQUIPMENT)", *costs]
    verdict_lines = check.verdict.lines if check.verdict is not None and answered else ()
    lines += ["", "ITEMS"]
    lines += [_line_words(line) for line in verdict_lines] or [
        "No items were checked line by line" if answered else NOT_GIVEN
    ]
    lines += ["", "OTHER COVERAGE", *(_other_lines(check) if answered else [NOT_GIVEN])]
    flags = _flag_lines(check) if answered else []
    lines += ["", "PAYER NOTES READ AS FLAGS", *(flags or ["None"])]
    still = list(check.verdict.what_to_check) if check.verdict is not None and answered else []
    if still:
        lines += ["", "STILL TO CHECK", *(_clip(words, 200) for words in still)]
    return _fitted(lines)


def _fitted(lines: list[str]) -> str:
    """The note within an order note's size, the cut said in its last line."""
    text = "\n".join(lines)
    if len(text) <= MAX_TEXT:
        return text
    kept: list[str] = []
    room = MAX_TEXT - len(CUT_LINE) - 2
    for line in lines:
        if len("\n".join([*kept, line])) > room:
            break
        kept.append(line)
    return "\n".join([*kept, "", CUT_LINE])
