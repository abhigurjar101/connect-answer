"""The 837 claim file: professional (005010X222A1) and institutional (005010X223A2),
written from the public implementation guides' loop structure.

    1000A submitter (NM1*41, PER)    1000B receiver (NM1*40)
    2000A billing provider HL 20     PRV*BI, NM1*85 with NPI, N3/N4, REF*EI, PER
    2000B subscriber HL 22           SBR, NM1*IL, N3/N4 and DMG (when the patient), NM1*PR
    2000C patient HL 23              PAT, NM1*QC, N3/N4, DMG (only when not the subscriber)
    2300 claim                       CLM, DTP, REF*F8, REF*G1, NTE, HI
    2310 provider                    NM1*DN referring (837P), NM1*71 attending (837I)
    2400 service line                LX, SV1 (837P) or SV2 (837I), DTP*472, REF*G1, NTE

Nothing here logs: a claim file is full of patient data.
"""

from __future__ import annotations

from collections.abc import Sequence

from connect.integrations.ports import (
    ClaimDetails,
    ClaimPerson,
    EdiEnvelope,
    OutgoingClaim,
    OutgoingClaimLine,
    PostalAddress,
)
from connect.integrations.x12.syntax import (
    SegmentWriter,
    amount,
    ccyymmdd,
    write_interchange,
)

PROFESSIONAL = "005010X222A1"
INSTITUTIONAL = "005010X223A2"
_FREQUENCY = {"original": "1", "corrected": "7", "void": "8"}
_DIAGNOSES_PER_HI = 12


def _diagnosis(code: str) -> str:
    return code.replace(".", "").strip().upper()


def _address(writer: SegmentWriter, address: PostalAddress | None) -> None:
    if address is None:
        return
    writer.add("N3", address.line1, address.line2)
    writer.add("N4", address.city, address.state, address.postal_code.replace("-", ""))


def _demographics(writer: SegmentWriter, person: ClaimPerson) -> None:
    if person.birth_date is None:
        return
    gender = person.gender.upper() if person.gender.upper() in ("M", "F") else "U"
    writer.add("DMG", "D8", ccyymmdd(person.birth_date), gender)


def _person_name(
    writer: SegmentWriter, code: str, person: ClaimPerson, *, qualifier: str = "", ident: str = ""
) -> None:
    writer.add(
        "NM1",
        code,
        "1",
        person.last_name,
        person.first_name,
        person.middle_name,
        "",
        "",
        qualifier if ident else "",
        ident,
    )


def _form(claims: Sequence[OutgoingClaim]) -> str:
    if not claims:
        raise ValueError("A claim file needs at least one claim.")
    forms: set[str] = set()
    for claim in claims:
        if claim.details is None:
            raise ValueError("Every claim in a claim file needs its details.")
        forms.add(claim.details.form)
    if len(forms) > 1:
        raise ValueError("Professional and institutional claims go in separate files.")
    return forms.pop()


def _billing_key(claim: OutgoingClaim, details: ClaimDetails) -> tuple[str, ...]:
    address = details.billing_address
    return (
        claim.billing_npi,
        claim.billing_tax_id,
        claim.billing_name,
        details.billing_taxonomy,
        details.billing_phone,
        address.line1,
        address.line2,
        address.city,
        address.state,
        address.postal_code,
    )


def _shared_authorization(claim: OutgoingClaim) -> str:
    """The prior authorization every line shares, sent once on the claim (2300 REF*G1)."""
    found = {line.authorization_number for line in claim.lines}
    if len(found) == 1:
        return found.pop()
    return ""


def _diagnoses(writer: SegmentWriter, codes: Sequence[str], *, institutional: bool) -> None:
    cleaned = [_diagnosis(code) for code in codes if code.strip()]
    if not cleaned:
        return
    if institutional:
        writer.add("HI", ("ABK", cleaned[0]))
        others = cleaned[1:]
        for start in range(0, len(others), _DIAGNOSES_PER_HI):
            chunk = others[start : start + _DIAGNOSES_PER_HI]
            writer.add("HI", *[("ABF", code) for code in chunk])
        return
    first = cleaned[:_DIAGNOSES_PER_HI]
    writer.add("HI", *[("ABK" if index == 0 else "ABF", code) for index, code in enumerate(first)])


def _service_date(writer: SegmentWriter, line: OutgoingClaimLine) -> None:
    if line.service_to != line.service_from:
        writer.add(
            "DTP", "472", "RD8", f"{ccyymmdd(line.service_from)}-{ccyymmdd(line.service_to)}"
        )
    else:
        writer.add("DTP", "472", "D8", ccyymmdd(line.service_from))


def _procedure(line: OutgoingClaimLine) -> tuple[str, ...]:
    return ("HC", line.code.strip().upper(), *[m.strip().upper() for m in line.modifiers[:4]])


def _claim(
    writer: SegmentWriter, claim: OutgoingClaim, details: ClaimDetails, *, institutional: bool
) -> None:
    frequency = _FREQUENCY[claim.frequency]
    if institutional:
        bill = details.type_of_bill.strip()
        if len(bill) not in (3, 4) or not bill.isdigit():
            raise ValueError("An institutional claim needs its type of bill (such as 0331).")
        facility = bill[-3:-1]
        writer.add(
            "CLM",
            claim.claim_number,
            amount(claim.total_cents),
            "",
            "",
            (facility, "A", frequency),
            "",
            "A",
            "Y",
            "Y",
        )
        first = min(line.service_from for line in claim.lines)
        last = max(line.service_to for line in claim.lines)
        writer.add("DTP", "434", "RD8", f"{ccyymmdd(first)}-{ccyymmdd(last)}")
        if details.admission_date is not None:
            writer.add("DTP", "435", "D8", ccyymmdd(details.admission_date))
    else:
        writer.add(
            "CLM",
            claim.claim_number,
            amount(claim.total_cents),
            "",
            "",
            (details.place_of_service, "B", frequency),
            "Y",
            "A",
            "Y",
            "Y",
        )
        if details.onset_date is not None:
            writer.add("DTP", "431", "D8", ccyymmdd(details.onset_date))
        if details.last_seen_date is not None:
            writer.add("DTP", "304", "D8", ccyymmdd(details.last_seen_date))
    for paperwork in details.paperwork[:10]:
        if paperwork.sent_by == "AA" or not paperwork.control.strip():
            writer.add("PWK", paperwork.report_type, paperwork.sent_by)
        else:
            writer.add(
                "PWK", paperwork.report_type, paperwork.sent_by, "", "", "AC", paperwork.control
            )
    if claim.frequency != "original" and claim.original_reference.strip():
        writer.add("REF", "F8", claim.original_reference)
    shared = _shared_authorization(claim)
    if institutional and not shared:
        shared = next(
            (line.authorization_number for line in claim.lines if line.authorization_number), ""
        )
    if shared:
        writer.add("REF", "G1", shared)
    if details.note.strip():
        writer.add("NTE", "ADD", details.note[:80])
    _diagnoses(writer, claim.diagnoses, institutional=institutional)
    # The doctor is a person by name (NM102 1): without the name the loop is left out.
    if claim.prescriber_npi.strip() and details.referring is not None:
        _person_name(
            writer,
            "71" if institutional else "DN",
            details.referring,
            qualifier="XX",
            ident=claim.prescriber_npi,
        )
    for line in claim.lines:
        writer.add("LX", str(line.number))
        if institutional:
            if not line.revenue_code.strip():
                raise ValueError("Every institutional claim line needs its revenue code.")
            writer.add(
                "SV2",
                line.revenue_code,
                _procedure(line),
                amount(line.amount_cents),
                "UN",
                str(line.units),
            )
        else:
            pointers = tuple(str(pointer) for pointer in (line.diagnosis_pointers or (1,))[:4])
            writer.add(
                "SV1",
                _procedure(line),
                amount(line.amount_cents),
                "UN",
                str(line.units),
                "",
                "",
                pointers if claim.diagnoses else (),
            )
        _service_date(writer, line)
        if not institutional and line.authorization_number and not shared:
            writer.add("REF", "G1", line.authorization_number)
        if not institutional and line.note.strip():
            writer.add("NTE", "ADD", line.note[:80])


def write_claims(claims: Sequence[OutgoingClaim], *, envelope: EdiEnvelope) -> str:
    """One 837 for the claims given (ValueError when a claim has no details, when forms are
    mixed or when something the guide requires is missing)."""
    form = _form(claims)
    institutional = form == "institutional"
    version = INSTITUTIONAL if institutional else PROFESSIONAL
    first = claims[0].details
    assert first is not None
    writer = SegmentWriter()
    writer.add("ST", "837", "0001", version)
    stamp = envelope.created_at
    writer.add(
        "BHT", "0019", "00", str(envelope.control_number), stamp.strftime("%Y%m%d"),
        stamp.strftime("%H%M"), "CH",
    )  # fmt: skip
    submitter_id = first.submitter_id or envelope.sender_id
    writer.add(
        "NM1", "41", "2", first.submitter_name or claims[0].billing_name, "", "", "", "", "46",
        submitter_id,
    )  # fmt: skip
    writer.add(
        "PER",
        "IC",
        first.submitter_contact or first.submitter_name or claims[0].billing_name,
        "TE" if first.submitter_phone else "",
        first.submitter_phone,
    )
    writer.add(
        "NM1", "40", "2", envelope.receiver_name or "CLEARINGHOUSE", "", "", "", "", "46",
        envelope.receiver_id,
    )  # fmt: skip
    hl = 0
    billing_hl = 0
    billing_key: tuple[str, ...] | None = None
    for claim in claims:
        details = claim.details
        assert details is not None
        if not claim.lines:
            raise ValueError("Every claim needs at least one line.")
        key = _billing_key(claim, details)
        if key != billing_key:
            hl += 1
            billing_hl = hl
            billing_key = key
            writer.add("HL", str(hl), "", "20", "1")
            if details.billing_taxonomy.strip():
                writer.add("PRV", "BI", "PXC", details.billing_taxonomy)
            writer.add(
                "NM1", "85", "2", claim.billing_name, "", "", "", "", "XX", claim.billing_npi
            )
            _address(writer, details.billing_address)
            writer.add("REF", "EI", claim.billing_tax_id.replace("-", ""))
            if details.billing_phone.strip():
                writer.add("PER", "IC", claim.billing_name, "TE", details.billing_phone)
        self_patient = details.relationship.strip() in ("", "18")
        hl += 1
        subscriber_hl = hl
        writer.add("HL", str(hl), str(billing_hl), "22", "0" if self_patient else "1")
        writer.add(
            "SBR",
            claim.level or "P",
            "18" if self_patient else "",
            details.group_number,
            "",
            "",
            "",
            "",
            "",
            details.claim_filing_code or "CI",
        )
        _person_name(writer, "IL", details.subscriber, qualifier="MI", ident=claim.member_id)
        if self_patient:
            _address(writer, details.subscriber.address or details.patient.address)
            _demographics(writer, details.subscriber)
        payer = details.payer_claim_id or claim.payer_id
        writer.add("NM1", "PR", "2", details.payer_name or payer, "", "", "", "", "PI", payer)
        if not self_patient:
            hl += 1
            writer.add("HL", str(hl), str(subscriber_hl), "23", "0")
            writer.add("PAT", details.relationship)
            _person_name(writer, "QC", details.patient)
            _address(writer, details.patient.address)
            _demographics(writer, details.patient)
        _claim(writer, claim, details, institutional=institutional)
    return write_interchange(envelope, functional_code="HC", transaction=writer)
