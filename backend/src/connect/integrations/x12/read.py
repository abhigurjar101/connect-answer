"""Readers of the X12 files a clearinghouse sends back, written from the public 005010
implementation guides' structure:

- 999 (005010X231A1): AK1, AK2, IK3, IK4, IK5, AK9 into `FunctionalAck` with plain-English
  error lines (segment, element and code; never the data value IK4 may carry);
- 277CA (005010X214) and 277 (005010X212): claim-level STC with REF*1K and TRN*2 into a
  `ClaimStatusAnswer` per STC, and for a 277CA one `ClaimAcknowledgement` per claim;
- 835 (005010X221A1): BPR, TRN, N1*PR, CLP, CAS, SVC, DTM, PLB into a `Remittance`;
- 834 (005010X220A1): INS, REF, NM1*IL, DMG, N3/N4, PER, HD, DTP, N1*P5, N1*IN into
  `EnrollmentMember`.

A reader never raises: what it cannot read becomes a problem line, without data values.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime

from connect.integrations.ports import (
    AckState,
    ClaimAcknowledgement,
    ClaimStatusAnswer,
    EnrollmentMember,
    FunctionalAck,
    FunctionalState,
    PostalAddress,
    ProviderLevelAdjustment,
    Remittance,
    RemittanceAdjustment,
    RemittanceClaim,
    RemittanceLine,
)
from connect.integrations.x12.syntax import (
    Segment,
    Transaction,
    at_midnight,
    cents_of,
    date_of,
    date_range,
)

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)

# ---- 999 -----------------------------------------------------------------------------------

_SEGMENT_ERRORS = {
    "1": "unrecognized segment",
    "2": "unexpected segment",
    "3": "required segment missing",
    "4": "loop occurs over maximum times",
    "5": "segment exceeds maximum use",
    "6": "segment not in the defined transaction",
    "7": "segment not in proper sequence",
    "8": "segment has data element errors",
    "I4": "segment the guide marks not used is present",
    "I6": "segment the guide requires in this situation is missing",
    "I7": "loop occurs under minimum times",
    "I8": "segment below minimum use",
    "I9": "segment the guide marks not used in this situation is present",
}
_ELEMENT_ERRORS = {
    "1": "required element missing",
    "2": "conditional required element missing",
    "3": "too many elements",
    "4": "element too short",
    "5": "element too long",
    "6": "invalid character in element",
    "7": "invalid code value",
    "8": "invalid date",
    "9": "invalid time",
    "10": "exclusion condition violated",
    "12": "too many repetitions",
    "13": "too many components",
    "I6": "code value not used in this guide",
    "I9": "element the guide requires in this situation is missing",
    "I10": "element the guide marks not used is present",
    "I11": "too few repetitions",
    "I12": "value does not match the guide's pattern",
    "I13": "element the guide marks not used in this situation is present",
}
_TRANSACTION_ERRORS = {
    "1": "transaction not supported",
    "2": "transaction trailer missing",
    "3": "control numbers of ST and SE do not match",
    "4": "segment count does not match SE",
    "5": "one or more segments in error",
    "6": "missing or invalid transaction identifier",
    "7": "missing or invalid control number",
    "23": "duplicate control number",
    "I5": "implementation: one or more segments in error",
    "I6": "implementation guide not supported",
}
_GROUP_ERRORS = {
    "1": "group not supported",
    "2": "group version not supported",
    "3": "group trailer missing",
    "4": "control numbers of GS and GE do not match",
    "5": "transaction count does not match GE",
    "6": "group control number invalid",
    "19": "acknowledgment rejected for errors",
    "23": "duplicate group control number",
}
_GROUP_STATE: dict[str, FunctionalState] = {
    "A": "accepted",
    "E": "accepted_with_errors",
    "P": "partially_accepted",
    "R": "rejected",
    "M": "rejected",
    "W": "rejected",
    "X": "rejected",
}


def _said(table: dict[str, str], code: str) -> str:
    return f"{table.get(code, 'error')} (code {code})" if code else "error"


def read_999(transaction: Transaction, problems: list[str]) -> list[FunctionalAck]:
    found: list[FunctionalAck] = []
    group = ""
    controls: list[str] = []
    errors: list[str] = []
    current = ""
    segment_said = ""
    for segment in transaction.segments:
        tag = segment.id
        if tag == "AK1":
            group = segment.get(2)
            controls = []
            errors = []
        elif tag == "AK2":
            current = segment.get(2)
            controls.append(current)
        elif tag == "IK3":
            loop = segment.get(3)
            segment_said = f"segment {segment.get(1)} at position {segment.get(2)}" + (
                f" (loop {loop})" if loop else ""
            )
            errors.append(
                f"Transaction {current}: {segment_said}: {_said(_SEGMENT_ERRORS, segment.get(4))}."
            )
        elif tag == "IK4":
            where = segment.parts(1)
            position = where[0] if where else ""
            component = f", component {where[1]}" if len(where) > 1 and where[1] else ""
            reference = segment.get(2)
            errors.append(
                f"Transaction {current}: {segment_said or 'a segment'}, element {position}"
                f"{component}" + (f" (data element {reference})" if reference else "")
                + f": {_said(_ELEMENT_ERRORS, segment.get(3))}."
            )  # fmt: skip
        elif tag == "IK5":
            state = segment.get(1)
            if state != "A":
                codes = [segment.get(index) for index in range(2, 7) if segment.get(index)]
                said = "; ".join(_said(_TRANSACTION_ERRORS, code) for code in codes)
                verdict = "accepted with errors" if state == "E" else "rejected"
                errors.append(f"Transaction {current} {verdict}" + (f": {said}." if said else "."))
        elif tag == "AK9":
            state = _GROUP_STATE.get(segment.get(1))
            if state is None:
                problems.append("A 999 group answer has an unknown code.")
                state = "rejected"
            codes = [segment.get(index) for index in range(5, 10) if segment.get(index)]
            for code in codes:
                errors.append(f"Group: {_said(_GROUP_ERRORS, code)}.")
            found.append(
                FunctionalAck(
                    group_control=group,
                    state=state,
                    transaction_controls=tuple(controls),
                    errors=tuple(errors),
                )
            )
    if not found:
        problems.append("The 999 has no group answer (AK9).")
    return found


# ---- 277 and 277CA ---------------------------------------------------------------------------

_ACCEPTED = frozenset({"A1", "A2", "A5"})
_REJECTED = frozenset({"A3", "A4", "A6", "A7", "A8"})
_CATEGORY = {
    "A0": "Forwarded to another entity",
    "A1": "Received",
    "A2": "Accepted into the payer's system",
    "A3": "Returned as unprocessable",
    "A4": "Not found",
    "A5": "Split claim",
    "A6": "Rejected for missing information",
    "A7": "Rejected for invalid information",
    "A8": "Rejected for relational field error",
    "D0": "Data search unsuccessful",
    "E0": "Response not possible: error on the request",
    "E1": "Response not possible: system down",
    "E2": "Information holder not responding",
    "E3": "Correction required",
    "E4": "Trading partner agreement missing",
    "F0": "Finalized",
    "F1": "Finalized: paid",
    "F2": "Finalized: denied",
    "F3": "Finalized: revised",
    "F3F": "Finalized: forwarded",
    "F3N": "Finalized: not forwarded",
    "F4": "Finalized: adjudication complete, no payment forthcoming",
    "P0": "Pending: adjudication or processing",
    "P1": "Pending: in process",
    "P2": "Pending: payer review",
    "P3": "Pending: provider requested information",
    "P4": "Pending: patient requested information",
    "P5": "Pending: payer administrative or system hold",
    "R0": "Requests for additional information: general",
    "R1": "Requests for additional information: entity requests",
    "R3": "Requests for additional information: claim or line",
    "R4": "Requests for additional information: documentation",
    "R5": "Requests for additional information: more specific detail",
    "R6": "Requests for additional information: regulatory",
    "R7": "Requests for additional information: confirm care",
    "R8": "Requests for additional information: coordination of benefits",
    "R11": "Requests for additional information: general requests",
    "R12": "Requests for additional information: specific requests",
    "R13": "Requests for additional information: other",
    "R14": "Requests for additional information: other payer",
    "R15": "Requests for additional information: next steps",
    "R16": "Requests for additional information: entity data",
    "R17": "Requests for additional information: specific data",
}


def category_label(code: str) -> str:
    return _CATEGORY.get(code.upper(), "Status")


@dataclass
class _Stc:
    category: str
    status: str
    entity: str
    at: datetime
    paid_cents: int | None


@dataclass
class _ClaimLoop:
    claim_number: str = ""
    payer_claim_number: str = ""
    account_number: str = ""
    statuses: list[_Stc] = field(default_factory=list[_Stc])


def _stc(segment: Segment, fallback: datetime) -> list[_Stc]:
    """STC01, and STC10 and STC11 when given (more statuses of the same claim)."""
    found: list[_Stc] = []
    stamp = date_of(segment.get(2))
    at = at_midnight(stamp) if stamp else fallback
    paid = cents_of(segment.get(5))
    for index in (1, 10, 11):
        parts = segment.parts(index)
        if not parts or not parts[0]:
            continue
        found.append(
            _Stc(
                category=parts[0].upper(),
                status=parts[1] if len(parts) > 1 else "",
                entity=parts[2] if len(parts) > 2 else "",
                at=at,
                paid_cents=paid if index == 1 else None,
            )
        )
    return found


def read_277(
    transaction: Transaction, problems: list[str], *, acknowledgement: bool, fallback: datetime
) -> tuple[list[ClaimStatusAnswer], list[ClaimAcknowledgement]]:
    """Statuses of claims (HL 22, 23 or PT levels). An STC at the clearinghouse or provider
    level rejecting the whole batch becomes a problem line."""
    loops: list[_ClaimLoop] = []
    level = ""
    current: _ClaimLoop | None = None
    in_service = False
    for segment in transaction.segments:
        tag = segment.id
        if tag == "BHT":
            stamp = date_of(segment.get(4))
            if stamp:
                fallback = at_midnight(stamp)
        elif tag == "HL":
            level = segment.get(3).upper()
            in_service = False
            current = None
            if level in ("22", "23", "PT"):
                current = _ClaimLoop()
                loops.append(current)
        elif tag == "SVC":
            in_service = True
        elif tag == "TRN" and current is not None and not in_service:
            if segment.get(1) in ("2", "1") and not current.claim_number:
                current.claim_number = segment.get(2)
        elif tag == "REF" and current is not None and not in_service:
            qualifier = segment.get(1)
            if qualifier == "1K":
                current.payer_claim_number = segment.get(2)
            elif qualifier == "EJ":
                current.account_number = segment.get(2)
        elif tag == "STC":
            stcs = _stc(segment, fallback)
            if current is not None and not in_service:
                current.statuses.extend(stcs)
            elif current is None:
                rejected = [s for s in stcs if s.category in _REJECTED]
                if rejected:
                    codes = ", ".join(f"{s.category}:{s.status}" for s in rejected)
                    problems.append(
                        f"The {'277CA' if acknowledgement else '277'} rejects at the "
                        f"{'batch' if level in ('20', '21') else 'provider'} level ({codes})."
                    )
    answers: list[ClaimStatusAnswer] = []
    acks: list[ClaimAcknowledgement] = []
    for loop in loops:
        number = loop.claim_number or loop.account_number
        if not number:
            if loop.statuses:
                problems.append("A claim's status has no claim number (TRN or REF*EJ).")
            continue
        for stc in loop.statuses:
            answers.append(
                ClaimStatusAnswer(
                    claim_number=number,
                    category=stc.category,
                    status_code=stc.status,
                    at=stc.at,
                    payer_claim_number=loop.payer_claim_number,
                    paid_cents=stc.paid_cents,
                    entity=stc.entity,
                    message=category_label(stc.category),
                )
            )
        if acknowledgement and loop.statuses:
            rejected = any(stc.category in _REJECTED for stc in loop.statuses)
            accepted = any(stc.category in _ACCEPTED for stc in loop.statuses)
            if not rejected and not accepted:
                continue
            state: AckState = "rejected" if rejected else "accepted"
            codes = tuple(f"{stc.category}:{stc.status}" for stc in loop.statuses)
            first = loop.statuses[0]
            acks.append(
                ClaimAcknowledgement(
                    claim_number=number,
                    state=state,
                    at=first.at,
                    payer_claim_number=loop.payer_claim_number,
                    codes=codes,
                    message="; ".join(
                        dict.fromkeys(category_label(stc.category) for stc in loop.statuses)
                    ),
                )
            )
    return answers, acks


# ---- 835 -------------------------------------------------------------------------------------


def _adjustments(segment: Segment, problems: list[str]) -> list[RemittanceAdjustment]:
    group = segment.get(1)
    found: list[RemittanceAdjustment] = []
    for start in range(2, 20, 3):
        reason = segment.get(start)
        if not reason:
            continue
        cents = cents_of(segment.get(start + 1))
        if cents is None:
            problems.append("An adjustment (CAS) amount is not a number.")
            continue
        found.append(RemittanceAdjustment(group=group, reason=reason, amount_cents=cents))
    return found


@dataclass
class _Line:
    code: str
    modifiers: tuple[str, ...]
    billed: int
    paid: int
    units: int
    service_from: date | None = None
    service_to: date | None = None
    adjustments: list[RemittanceAdjustment] = field(default_factory=list[RemittanceAdjustment])


@dataclass
class _Claim:
    number: str
    status: str
    billed: int | None
    paid: int | None
    payer_number: str
    service_from: date | None = None
    adjustments: list[RemittanceAdjustment] = field(default_factory=list[RemittanceAdjustment])
    lines: list[_Line] = field(default_factory=list[_Line])


def _units(value: str) -> int:
    cents = cents_of(value)
    if cents is None or cents <= 0:
        return 1
    return max(1, round(cents / 100))


def _money(segment: Segment, index: int, problems: list[str], what: str) -> int:
    cents = cents_of(segment.get(index))
    if cents is None:
        if segment.get(index):
            problems.append(f"The {what} is not a number.")
        return 0
    return cents


def read_835(transaction: Transaction, problems: list[str]) -> Remittance | None:
    total = 0
    paid_on: date | None = None
    produced: date | None = None
    trace = ""
    trace_payer = ""
    payer_id = ""
    payer_ref = ""
    in_payer = False
    claims: list[_Claim] = []
    plb: list[ProviderLevelAdjustment] = []
    claim: _Claim | None = None
    line: _Line | None = None
    for segment in transaction.segments:
        tag = segment.id
        if tag == "BPR":
            total = _money(segment, 2, problems, "payment total (BPR)")
            if segment.get(1) == "H":
                total = 0
            paid_on = date_of(segment.get(16))
        elif tag == "TRN" and not trace:
            trace = segment.get(2)
            trace_payer = segment.get(3)
        elif tag == "DTM" and segment.get(1) == "405" and claim is None:
            produced = date_of(segment.get(2))
        elif tag == "N1":
            in_payer = segment.get(1) == "PR"
            if in_payer and segment.get(4):
                payer_id = segment.get(4)
        elif tag == "REF" and in_payer and segment.get(1) == "2U":
            payer_ref = segment.get(2)
        elif tag == "CLP":
            in_payer = False
            line = None
            claim = _Claim(
                number=segment.get(1),
                status=segment.get(2),
                billed=cents_of(segment.get(3)),
                paid=cents_of(segment.get(4)),
                payer_number=segment.get(7),
            )
            claims.append(claim)
        elif tag == "SVC" and claim is not None:
            procedure = segment.parts(1)
            code = procedure[1] if len(procedure) > 1 else procedure[0]
            if not code and segment.get(4):
                code = segment.get(4)
            line = _Line(
                code=code,
                modifiers=tuple(part for part in procedure[2:6] if part),
                billed=_money(segment, 2, problems, "line charge (SVC)"),
                paid=_money(segment, 3, problems, "line payment (SVC)"),
                units=_units(segment.get(5)),
            )
            claim.lines.append(line)
        elif tag == "DTM" and claim is not None:
            qualifier = segment.get(1)
            stamp = date_of(segment.get(2))
            if line is not None:
                if qualifier in ("472", "150"):
                    line.service_from = stamp
                    if qualifier == "472":
                        line.service_to = stamp
                elif qualifier == "151":
                    line.service_to = stamp
            elif qualifier in ("232", "472", "150"):
                claim.service_from = claim.service_from or stamp
        elif tag == "CAS" and claim is not None:
            found = _adjustments(segment, problems)
            (line.adjustments if line is not None else claim.adjustments).extend(found)
        elif tag == "PLB":
            for start in range(3, 15, 2):
                code_parts = segment.parts(start)
                if not code_parts or not code_parts[0]:
                    continue
                cents = cents_of(segment.get(start + 1))
                if cents is None:
                    problems.append("A provider-level adjustment (PLB) amount is not a number.")
                    continue
                plb.append(
                    ProviderLevelAdjustment(
                        code=code_parts[0],
                        amount_cents=cents,
                        reference=code_parts[1] if len(code_parts) > 1 else "",
                    )
                )
    payer = payer_ref or payer_id or trace_payer
    paid = paid_on or produced
    if not trace:
        problems.append("The 835 has no trace number (TRN): it cannot be told apart.")
        return None
    if paid is None:
        problems.append("The 835 has no payment date (BPR16 or DTM*405).")
        return None
    remittance_claims: list[RemittanceClaim] = []
    for found in claims:
        if not found.number:
            problems.append("A claim payment (CLP) has no claim number.")
            continue
        lines = tuple(
            RemittanceLine(
                code=item.code,
                service_from=item.service_from or found.service_from or paid,
                billed_cents=item.billed,
                paid_cents=item.paid,
                modifiers=item.modifiers,
                service_to=item.service_to,
                units=item.units,
                adjustments=tuple(item.adjustments),
            )
            for item in found.lines
        )
        remittance_claims.append(
            RemittanceClaim(
                claim_number=found.number,
                kind="reversal" if found.status == "22" else "payment",
                lines=lines,
                payer_claim_number=found.payer_number,
                adjustments=tuple(found.adjustments),
                billed_cents=found.billed,
                paid_cents=found.paid,
                status=found.status,
            )
        )
    return Remittance(
        reference=f"{trace}:{payer}" if payer else trace,
        payer_id=payer,
        paid_on=paid,
        total_cents=total,
        claims=tuple(remittance_claims),
        trace_number=trace,
        provider_adjustments=tuple(plb),
    )


# ---- 834 -------------------------------------------------------------------------------------


@dataclass
class _Member:
    subscriber: bool
    relationship: str
    maintenance: str
    member_id: str = ""
    last_name: str = ""
    first_name: str = ""
    birth_date: date | None = None
    gender: str = "U"
    group_number: str = ""
    plan_code: str = ""
    coverage_start: date | None = None
    coverage_end: date | None = None
    line1: str = ""
    line2: str = ""
    city: str = ""
    state: str = ""
    postal_code: str = ""
    phone: str = ""
    in_name: bool = False


def read_834(transaction: Transaction, problems: list[str]) -> list[EnrollmentMember]:
    sponsor = ""
    payer_name = ""
    payer_id = ""
    members: list[_Member] = []
    member: _Member | None = None
    for segment in transaction.segments:
        tag = segment.id
        if tag == "N1" and member is None:
            if segment.get(1) == "P5":
                sponsor = segment.get(2)
            elif segment.get(1) == "IN":
                payer_name = segment.get(2)
                payer_id = segment.get(4)
        elif tag == "INS":
            member = _Member(
                subscriber=segment.get(1) == "Y",
                relationship=segment.get(2) or "18",
                maintenance=segment.get(3) or "021",
            )
            members.append(member)
        elif member is None:
            continue
        elif tag == "REF":
            if segment.get(1) == "0F" and not member.member_id:
                member.member_id = segment.get(2)
            elif segment.get(1) == "1L":
                member.group_number = segment.get(2)
        elif tag == "NM1":
            member.in_name = segment.get(1) == "IL"
            if member.in_name:
                member.last_name = segment.get(3)
                member.first_name = segment.get(4)
                if segment.get(9):
                    member.member_id = segment.get(9)
        elif tag == "PER" and member.in_name:
            for start in (3, 5, 7):
                if segment.get(start) in ("TE", "HP", "CP", "WP") and not member.phone:
                    member.phone = segment.get(start + 1)
        elif tag == "N3" and member.in_name:
            member.line1 = segment.get(1)
            member.line2 = segment.get(2)
        elif tag == "N4" and member.in_name:
            member.city = segment.get(1)
            member.state = segment.get(2)
            member.postal_code = segment.get(3)
        elif tag == "DMG" and member.in_name:
            member.birth_date = date_of(segment.get(2))
            gender = segment.get(3).upper()
            member.gender = gender if gender in ("M", "F") else "U"
        elif tag == "HD":
            member.in_name = False
            member.plan_code = segment.get(4) or segment.get(3)
        elif tag == "DTP":
            stamp = date_range(segment.get(2), segment.get(3))
            if segment.get(1) in ("348", "356"):
                member.coverage_start = stamp[0] or member.coverage_start
            elif segment.get(1) in ("349", "357"):
                member.coverage_end = stamp[1] or member.coverage_end
    found: list[EnrollmentMember] = []
    for item in members:
        if not item.member_id or not item.last_name:
            problems.append("An 834 member has no member id or last name.")
            continue
        address = (
            PostalAddress(item.line1, item.city, item.state, item.postal_code, item.line2)
            if item.line1
            else None
        )
        found.append(
            EnrollmentMember(
                member_id=item.member_id,
                last_name=item.last_name,
                first_name=item.first_name,
                birth_date=item.birth_date,
                gender=item.gender,
                maintenance=item.maintenance,
                subscriber=item.subscriber,
                relationship=item.relationship,
                group_number=item.group_number,
                plan_code=item.plan_code,
                coverage_start=item.coverage_start,
                coverage_end=item.coverage_end,
                address=address,
                phone=item.phone,
                sponsor_name=sponsor,
                payer_name=payer_name,
                payer_id=payer_id,
            )
        )
    return found


def fallback_time(created: date | None) -> datetime:
    return at_midnight(created) if created else _EPOCH
