"""The in-house X12 translator: 837P, 837I and 276 written and read back, and hand-written
999, 277CA, 277, 835 and 834 samples read. Made-up people, payers and numbers only."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime
from typing import Any

import pytest

from connect.integrations.ports import (
    ClaimDetails,
    ClaimPerson,
    ClaimStatusRequest,
    EdiEnvelope,
    OutgoingClaim,
    OutgoingClaimLine,
    PostalAddress,
)
from connect.integrations.x12 import X12Translator
from connect.integrations.x12.syntax import amount, cents_of, detect

X12 = X12Translator()
HOME = PostalAddress("1 Sample Lane", "Testville", "TX", "75001")
OFFICE = PostalAddress("9 Example Road", "Testville", "TX", "75002", line2="Suite 5")
SUBSCRIBER = ClaimPerson("SAMPLE", "SAM", birth_date=date(1970, 1, 1), gender="M", address=HOME)
CHILD = ClaimPerson("SAMPLE", "ALEX", birth_date=date(2010, 5, 6), gender="F", address=HOME)
ENVELOPE = EdiEnvelope(
    sender_id="SUBMITTER01",
    receiver_id="CLEARHOUSE",
    control_number=42,
    created_at=datetime(2026, 12, 1, 9, 30, tzinfo=UTC),
    usage="test",
    receiver_name="SAMPLE CLEARINGHOUSE",
)


def _details(**more: Any) -> ClaimDetails:
    values: dict[str, Any] = {
        "patient": SUBSCRIBER,
        "subscriber": SUBSCRIBER,
        "billing_address": OFFICE,
        "billing_taxonomy": "332B00000X",
        "payer_name": "SAMPLE HEALTH PLAN",
        "submitter_id": "SUBMITTER01",
        "submitter_name": "SYNTHETIC DME",
        "submitter_phone": "5550100100",
        **more,
    }
    return ClaimDetails(**values)


def _line(number: int = 1, **more: Any) -> OutgoingClaimLine:
    values: dict[str, Any] = {
        "number": number,
        "code": "E0601",
        "units": 1,
        "service_from": date(2026, 11, 1),
        "service_to": date(2026, 11, 1),
        "amount_cents": 90000,
        "modifiers": ("RR", "KX"),
        "diagnosis_pointers": (1,),
        **more,
    }
    return OutgoingClaimLine(**values)


def _claim(number: str = "CLM-1", **more: Any) -> OutgoingClaim:
    values: dict[str, Any] = {
        "claim_number": number,
        "payer_id": "SYNPAYER",
        "frequency": "original",
        "billing_name": "SYNTHETIC DME",
        "billing_npi": "1234567893",
        "billing_tax_id": "12-3456789",
        "member_id": "SYN000111",
        "patient_reference": "contact-1",
        "lines": (_line(),),
        "total_cents": 90000,
        "diagnoses": ("G47.33",),
        "prescriber_npi": "1987654320",
        "details": _details(referring=ClaimPerson("DOCTOR", "DANA")),
        **more,
    }
    return OutgoingClaim(**values)


def _segments(text: str) -> list[str]:
    return [part for part in text.split("~") if part]


def isa(control: int = 101, sender: str = "CLEARHOUSE", receiver: str = "SUBMITTER01") -> str:
    return (
        f"ISA*00*{' ' * 10}*00*{' ' * 10}*ZZ*{sender:<15}*ZZ*{receiver:<15}"
        f"*261201*1200*^*00501*{control:09d}*0*T*:"
    )


def wrap(kind: str, version: str, body: list[str], *, functional: str = "HC") -> str:
    """Hand-written sample file around transaction segments (counts made right here)."""
    segments = [
        isa(),
        f"GS*{functional}*CLEARHOUSE*SUBMITTER01*20261201*1200*101*X*{version}",
        f"ST*{kind}*0001*{version}",
        *body,
        f"SE*{len(body) + 2}*0001",
        "GE*1*101",
        "IEA*1*000000101",
    ]
    return "~\n".join(segments) + "~\n"


# ---- syntax ----------------------------------------------------------------------------------


def test_amounts_and_delimiters() -> None:
    assert amount(90000) == "900"
    assert amount(12345) == "123.45"
    assert amount(12340) == "123.4"
    assert amount(-500) == "-5"
    assert cents_of("123.4") == 12340
    assert cents_of("-5") == -500
    assert cents_of("abc") is None
    found = detect(isa() + "~GS")
    assert found is not None
    assert (found.element, found.component, found.repetition, found.terminator) == (
        "*",
        ":",
        "^",
        "~",
    )
    assert len(isa()) == 105  # ISA16 is the 105th character; the terminator makes 106


# ---- 837P ------------------------------------------------------------------------------------


def test_a_professional_claim_file_has_the_guides_segments_and_counts() -> None:
    text = X12.write_claims([_claim()], envelope=ENVELOPE)
    segments = _segments(text)
    assert segments[0].startswith("ISA*00*")
    assert len(segments[0]) == 105
    assert segments[0].split("*")[6] == "SUBMITTER01    "
    assert segments[0].split("*")[13] == "000000042"
    assert segments[0].split("*")[15] == "T"
    assert segments[1] == "GS*HC*SUBMITTER01*CLEARHOUSE*20261201*0930*42*X*005010X222A1"
    assert segments[2] == "ST*837*0001*005010X222A1"
    assert segments[3] == "BHT*0019*00*42*20261201*0930*CH"
    assert "NM1*41*2*SYNTHETIC DME*****46*SUBMITTER01" in segments
    assert "NM1*40*2*SAMPLE CLEARINGHOUSE*****46*CLEARHOUSE" in segments
    assert "HL*1**20*1" in segments
    assert "PRV*BI*PXC*332B00000X" in segments
    assert "NM1*85*2*SYNTHETIC DME*****XX*1234567893" in segments
    assert "N3*9 Example Road*Suite 5" in segments
    assert "REF*EI*123456789" in segments
    assert "HL*2*1*22*0" in segments
    assert "SBR*P*18*******CI" in segments
    assert "NM1*IL*1*SAMPLE*SAM****MI*SYN000111" in segments
    assert "DMG*D8*19700101*M" in segments
    assert "NM1*PR*2*SAMPLE HEALTH PLAN*****PI*SYNPAYER" in segments
    assert not any(segment.startswith("PAT") for segment in segments)
    assert "CLM*CLM-1*900***12:B:1*Y*A*Y*Y" in segments
    assert "HI*ABK:G4733" in segments
    assert "NM1*DN*1*DOCTOR*DANA****XX*1987654320" in segments
    assert "LX*1" in segments
    assert "SV1*HC:E0601:RR:KX*900*UN*1***1" in segments
    assert "DTP*472*D8*20261101" in segments
    se = next(segment for segment in segments if segment.startswith("SE*"))
    st_index = segments.index("ST*837*0001*005010X222A1")
    assert se == f"SE*{segments.index(se) - st_index + 1}*0001"
    assert segments[-2:] == ["GE*1*42", "IEA*1*000000042"]


def test_a_dependent_a_range_a_corrected_claim_notes_and_line_authorizations() -> None:
    claim = _claim(
        frequency="corrected",
        original_reference="PAYER-778",
        lines=(
            _line(1, service_to=date(2026, 11, 30), authorization_number="AUTH-1", note="Rental"),
            _line(2, code="A7030", modifiers=(), authorization_number="AUTH-2", amount_cents=0),
        ),
        details=_details(patient=CHILD, relationship="19", note="Corrected units"),
    )
    segments = _segments(X12.write_claims([claim], envelope=ENVELOPE))
    assert "HL*2*1*22*1" in segments
    assert "SBR*P********CI" in segments
    assert "HL*3*2*23*0" in segments
    assert "PAT*19" in segments
    assert "NM1*QC*1*SAMPLE*ALEX" in segments
    assert "DMG*D8*20100506*F" in segments
    assert "CLM*CLM-1*900***12:B:7*Y*A*Y*Y" in segments
    assert "REF*F8*PAYER-778" in segments
    assert "NTE*ADD*Corrected units" in segments
    assert "DTP*472*RD8*20261101-20261130" in segments
    assert "REF*G1*AUTH-1" in segments and "REF*G1*AUTH-2" in segments
    assert "NTE*ADD*Rental" in segments
    assert "SV1*HC:A7030*0*UN*1***1" in segments


def test_a_shared_authorization_goes_on_the_claim_once() -> None:
    claim = _claim(
        lines=(_line(1, authorization_number="AUTH-9"), _line(2, authorization_number="AUTH-9"))
    )
    segments = _segments(X12.write_claims([claim], envelope=ENVELOPE))
    assert segments.count("REF*G1*AUTH-9") == 1
    assert segments.index("REF*G1*AUTH-9") < segments.index("LX*1")


def test_delimiters_in_data_cannot_break_the_file() -> None:
    claim = _claim(details=_details(note="a*b~c:d^e\nf"))
    readout = X12.read(X12.write_claims([claim], envelope=ENVELOPE))
    assert readout.problems == ()
    assert "NTE*ADD*a b c d e f" in _segments(X12.write_claims([claim], envelope=ENVELOPE))


def test_claim_files_round_trip_through_the_reader() -> None:
    claims = [_claim("CLM-1"), _claim("CLM-2", billing_npi="1111111112"), _claim("CLM-3")]
    text = X12.write_claims(claims, envelope=ENVELOPE)
    readout = X12.read(text)
    assert readout.kind == "837P"
    assert readout.claims == 3
    assert readout.control_number == "000000042"
    assert readout.problems == ()
    # A new billing provider loop starts when the provider changes.
    assert sum(1 for segment in _segments(text) if segment.endswith("*20*1")) == 3


def test_claims_without_details_or_of_mixed_forms_are_refused() -> None:
    with pytest.raises(ValueError, match="details"):
        X12.write_claims([_claim(details=None)], envelope=ENVELOPE)
    institutional = _claim("CLM-2", details=_details(form="institutional", type_of_bill="0331"))
    with pytest.raises(ValueError, match="separate"):
        X12.write_claims([_claim(), institutional], envelope=ENVELOPE)
    with pytest.raises(ValueError):
        X12.write_claims([], envelope=ENVELOPE)
    with pytest.raises(ValueError, match="control number"):
        X12.write_claims([_claim()], envelope=replace(ENVELOPE, control_number=0))


# ---- 837I ------------------------------------------------------------------------------------


def test_an_institutional_claim_file() -> None:
    claim = _claim(
        diagnoses=("G47.33", "E66.9", "I10"),
        lines=(
            _line(1, revenue_code="0291", service_to=date(2026, 11, 30), authorization_number="A1"),
        ),
        details=_details(
            form="institutional",
            type_of_bill="0331",
            admission_date=date(2026, 10, 30),
            referring=ClaimPerson("DOCTOR", "DANA"),
        ),
    )
    text = X12.write_claims([claim], envelope=ENVELOPE)
    segments = _segments(text)
    assert "ST*837*0001*005010X223A2" in segments
    assert "CLM*CLM-1*900***33:A:1**A*Y*Y" in segments
    assert "DTP*434*RD8*20261101-20261130" in segments
    assert "DTP*435*D8*20261030" in segments
    assert "REF*G1*A1" in segments
    assert "HI*ABK:G4733" in segments
    assert "HI*ABF:E669*ABF:I10" in segments
    assert "NM1*71*1*DOCTOR*DANA****XX*1987654320" in segments
    assert "SV2*0291*HC:E0601:RR:KX*900*UN*1" in segments
    readout = X12.read(text)
    assert readout.kind == "837I" and readout.claims == 1 and readout.problems == ()


def test_an_institutional_claim_needs_its_type_of_bill_and_revenue_codes() -> None:
    no_bill = _claim(details=_details(form="institutional"))
    with pytest.raises(ValueError, match="type of bill"):
        X12.write_claims([no_bill], envelope=ENVELOPE)
    no_revenue = _claim(details=_details(form="institutional", type_of_bill="0331"))
    with pytest.raises(ValueError, match="revenue code"):
        X12.write_claims([no_revenue], envelope=ENVELOPE)


# ---- 276 -------------------------------------------------------------------------------------


def test_a_status_request_file() -> None:
    request = ClaimStatusRequest(
        claim_number="CLM-1",
        payer_id="SYNPAYER",
        billing_name="SYNTHETIC DME",
        billing_npi="1234567893",
        member_id="SYN000111",
        subscriber=SUBSCRIBER,
        total_cents=90000,
        service_from=date(2026, 11, 1),
        service_to=date(2026, 11, 30),
        payer_claim_number="PAYER-778",
        patient=CHILD,
    )
    text = X12.write_status_requests([request], envelope=ENVELOPE)
    segments = _segments(text)
    assert segments[1].startswith("GS*HR*") and segments[1].endswith("005010X212")
    assert "ST*276*0001*005010X212" in segments
    assert "NM1*PR*2*SYNPAYER*****PI*SYNPAYER" in segments
    assert "NM1*41*2*SYNTHETIC DME*****46*SUBMITTER01" in segments
    assert "NM1*1P*2*SYNTHETIC DME*****XX*1234567893" in segments
    assert "HL*4*3*22*1" in segments
    assert "NM1*QC*1*SAMPLE*ALEX" in segments
    assert "TRN*1*CLM-1" in segments
    assert "REF*1K*PAYER-778" in segments
    assert "AMT*T3*900" in segments
    assert "DTP*472*RD8*20261101-20261130" in segments
    readout = X12.read(text)
    assert readout.kind == "276" and readout.problems == ()


# ---- 999 -------------------------------------------------------------------------------------


def test_a_999_rejection_reads_as_plain_english_without_values() -> None:
    text = wrap(
        "999",
        "005010X231A1",
        [
            "AK1*HC*42*005010X222A1",
            "AK2*837*0001*005010X222A1",
            "IK3*NM1*12*2010BA*8",
            "IK4*9*67*7*SECRETVALUE",
            "IK5*R*5",
            "AK9*R*1*1*0",
        ],
        functional="FA",
    )
    readout = X12.read(text)
    assert readout.kind == "999" and readout.problems == ()
    (ack,) = readout.functional
    assert ack.group_control == "42"
    assert ack.state == "rejected"
    assert ack.transaction_controls == ("0001",)
    joined = " ".join(ack.errors)
    assert "segment NM1 at position 12 (loop 2010BA)" in joined
    assert "element 9 (data element 67): invalid code value (code 7)" in joined
    assert "one or more segments in error" in joined
    assert "SECRETVALUE" not in joined


def test_a_999_acceptance() -> None:
    body = ["AK1*HC*42*005010X222A1", "AK2*837*0001*005010X222A1", "IK5*A", "AK9*A*1*1*1"]
    (ack,) = X12.read(wrap("999", "005010X231A1", body, functional="FA")).functional
    assert ack.state == "accepted" and ack.errors == ()


# ---- 277CA and 277 ---------------------------------------------------------------------------


def test_a_277ca_accepts_one_claim_and_rejects_another() -> None:
    body = [
        "BHT*0085*08*BATCH1*20261202*1200*TH",
        "HL*1**20*1",
        "NM1*AY*2*SAMPLE CLEARINGHOUSE*****46*CLEARHOUSE",
        "TRN*1*BATCH1",
        "DTP*050*D8*20261202",
        "HL*2*1*21*1",
        "NM1*41*2*SYNTHETIC DME*****46*SUBMITTER01",
        "TRN*2*42",
        "STC*A1:19:PR*20261202*WQ*1800",
        "HL*3*2*19*1",
        "NM1*85*2*SYNTHETIC DME*****XX*1234567893",
        "HL*4*3*PT",
        "NM1*QC*1*SAMPLE*SAM****MI*SYN000111",
        "TRN*2*CLM-1",
        "STC*A2:20:PR*20261202*WQ*900",
        "REF*1K*PAYER-1001",
        "DTP*472*D8*20261101",
        "HL*5*3*PT",
        "NM1*QC*1*SAMPLE*ALEX****MI*SYN000222",
        "TRN*2*CLM-2",
        "STC*A7:21:85*20261202*U*900",
        "STC*A7:562:85",
        "DTP*472*D8*20261101",
    ]
    readout = X12.read(wrap("277", "005010X214", body))
    assert readout.kind == "277CA" and readout.problems == ()
    first, second = readout.acknowledgements
    assert (first.claim_number, first.state, first.payer_claim_number) == (
        "CLM-1",
        "accepted",
        "PAYER-1001",
    )
    assert first.at == datetime(2026, 12, 2, tzinfo=UTC)
    assert (second.claim_number, second.state) == ("CLM-2", "rejected")
    assert second.codes == ("A7:21", "A7:562")
    assert "invalid information" in second.message
    assert [(s.claim_number, s.category, s.status_code) for s in readout.statuses] == [
        ("CLM-1", "A2", "20"),
        ("CLM-2", "A7", "21"),
        ("CLM-2", "A7", "562"),
    ]


def test_a_277ca_batch_rejection_is_a_problem() -> None:
    body = ["HL*1**20*1", "HL*2*1*21*0", "TRN*2*42", "STC*A3:24:41*20261202*U*900"]
    readout = X12.read(wrap("277", "005010X214", body))
    assert readout.acknowledgements == ()
    assert any("batch level" in problem for problem in readout.problems)


def test_a_277_status_answer() -> None:
    body = [
        "BHT*0010*08*REQ1*20261203*0800*DG",
        "HL*1**20*1",
        "NM1*PR*2*SAMPLE HEALTH PLAN*****PI*SYNPAYER",
        "HL*2*1*21*1",
        "NM1*41*2*SYNTHETIC DME*****46*SUBMITTER01",
        "HL*3*2*19*1",
        "NM1*1P*2*SYNTHETIC DME*****XX*1234567893",
        "HL*4*3*22*0",
        "NM1*IL*1*SAMPLE*SAM****MI*SYN000111",
        "TRN*2*CLM-1",
        "STC*F1:65*20261201**900*720*20261201**20261201*CHK1",
        "REF*1K*PAYER-1001",
        "REF*EJ*CLM-1",
        "DTP*472*D8*20261101",
        "SVC*HC:E0601*900*720",
        "STC*F1:65*20261201",
    ]
    readout = X12.read(wrap("277", "005010X212", body, functional="HN"))
    assert readout.kind == "277" and readout.acknowledgements == () and readout.problems == ()
    (answer,) = readout.statuses
    assert answer.claim_number == "CLM-1"
    assert (answer.category, answer.status_code) == ("F1", "65")
    assert answer.paid_cents == 72000
    assert answer.payer_claim_number == "PAYER-1001"
    assert answer.at == datetime(2026, 12, 1, tzinfo=UTC)


# ---- 835 -------------------------------------------------------------------------------------

REMIT = [
    "BPR*I*1320*C*ACH*CCP*01*999999999*DA*123456*1512345678**01*888888888*DA*654321*20261205",
    "TRN*1*EFT-7788*1512345678",
    "DTM*405*20261204",
    "N1*PR*SAMPLE HEALTH PLAN",
    "N3*1 Payer Plaza",
    "N4*Testville*TX*75003",
    "REF*2U*SYNPAYER",
    "N1*PE*SYNTHETIC DME*XX*1234567893",
    "LX*1",
    "CLP*CLM-1*1*900*720*180*12*PAYER-1001*12*1",
    "NM1*QC*1*SAMPLE*SAM****MI*SYN000111",
    "DTM*232*20261101",
    "SVC*HC:E0601:RR:KX*900*720**1",
    "DTM*472*20261101",
    "CAS*CO*45*0",
    "CAS*PR*1*100*1*2*80",
    "CLP*CLM-9*22*-500*-500**12*PAYER-0900*12*1",
    "CAS*CO*45*0",
    "SVC*HC:A7030*-500*-500**1",
    "DTM*150*20261001",
    "DTM*151*20261031",
    "CLP*CLM-3*4*300*0**12*PAYER-1003*12*1",
    "CAS*CO*50*300",
    "PLB*1234567893*20261231*L6:INT-1*-2*WO:OVP-1*100",
]


def test_an_835_becomes_a_remittance() -> None:
    readout = X12.read(wrap("835", "005010X221A1", REMIT, functional="HP"))
    assert readout.kind == "835" and readout.problems == ()
    (remit,) = readout.remittances
    assert remit.reference == "EFT-7788:SYNPAYER"
    assert remit.payer_id == "SYNPAYER"
    assert remit.trace_number == "EFT-7788"
    assert remit.paid_on == date(2026, 12, 5)
    assert remit.total_cents == 132000
    paid, reversal, denied = remit.claims
    assert (paid.claim_number, paid.kind, paid.payer_claim_number) == (
        "CLM-1",
        "payment",
        "PAYER-1001",
    )
    assert (paid.billed_cents, paid.paid_cents, paid.status) == (90000, 72000, "1")
    (line,) = paid.lines
    assert (line.code, line.modifiers, line.billed_cents, line.paid_cents) == (
        "E0601",
        ("RR", "KX"),
        90000,
        72000,
    )
    assert line.service_from == date(2026, 11, 1) and line.service_to == date(2026, 11, 1)
    assert [(a.group, a.reason, a.amount_cents) for a in line.adjustments] == [
        ("CO", "45", 0),
        ("PR", "1", 10000),
        ("PR", "2", 8000),
    ]
    assert reversal.kind == "reversal" and reversal.claim_number == "CLM-9"
    assert [(a.group, a.reason) for a in reversal.adjustments] == [("CO", "45")]
    (back,) = reversal.lines
    assert (back.service_from, back.service_to, back.paid_cents) == (
        date(2026, 10, 1),
        date(2026, 10, 31),
        -50000,
    )
    assert denied.lines == () and denied.status == "4"
    assert [(a.group, a.reason, a.amount_cents) for a in denied.adjustments] == [
        ("CO", "50", 30000)
    ]
    assert [(p.code, p.reference, p.amount_cents) for p in remit.provider_adjustments] == [
        ("L6", "INT-1", -200),
        ("WO", "OVP-1", 10000),
    ]


def test_an_835_without_a_trace_is_a_problem() -> None:
    body = [segment for segment in REMIT if not segment.startswith("TRN")]
    readout = X12.read(wrap("835", "005010X221A1", body, functional="HP"))
    assert readout.remittances == ()
    assert any("trace number" in problem for problem in readout.problems)


# ---- 834 -------------------------------------------------------------------------------------


def test_an_834_enrollment() -> None:
    body = [
        "BGN*00*ENR-1*20261201*1200****2",
        "N1*P5*SAMPLE EMPLOYER*FI*999999999",
        "N1*IN*SAMPLE HEALTH PLAN*FI*888888888",
        "INS*Y*18*021*28*A***FT",
        "REF*0F*SYN000111",
        "REF*1L*GRP-77",
        "DTP*356*D8*20260101",
        "NM1*IL*1*SAMPLE*SAM****34*SYN000111",
        "PER*IP**TE*5550100199",
        "N3*1 Sample Lane",
        "N4*Testville*TX*75001",
        "DMG*D8*19700101*M",
        "HD*021**HLT*PLAN-A*EMP",
        "DTP*348*D8*20260101",
        "DTP*349*D8*20261231",
        "INS*N*19*024*07*A",
        "REF*0F*SYN000111",
        "NM1*IL*1*SAMPLE*ALEX",
        "DMG*D8*20100506*F",
        "HD*024**HLT*PLAN-A",
        "DTP*349*D8*20261130",
    ]
    readout = X12.read(wrap("834", "005010X220A1", body, functional="BE"))
    assert readout.kind == "834" and readout.problems == ()
    sam, alex = readout.enrollments
    assert (sam.member_id, sam.last_name, sam.first_name, sam.subscriber) == (
        "SYN000111",
        "SAMPLE",
        "SAM",
        True,
    )
    assert (sam.group_number, sam.plan_code, sam.phone) == ("GRP-77", "PLAN-A", "5550100199")
    assert (sam.coverage_start, sam.coverage_end) == (date(2026, 1, 1), date(2026, 12, 31))
    assert sam.address == HOME
    assert (sam.sponsor_name, sam.payer_name, sam.payer_id) == (
        "SAMPLE EMPLOYER",
        "SAMPLE HEALTH PLAN",
        "888888888",
    )
    assert (alex.subscriber, alex.relationship, alex.maintenance) == (False, "19", "024")
    assert alex.birth_date == date(2010, 5, 6) and alex.gender == "F"
    assert alex.coverage_end == date(2026, 11, 30)


# ---- malformed input -------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "",
        "hello",
        "ISA*00*short~",
        "\x00\x01\x02" * 50,
        isa() + "~GS*HC*A*B*20261201*1200*1*X*005010X222A1~ST*837*0001*005010X222A1~CLM*X",
    ],
)
def test_malformed_input_gives_problems_and_never_raises(text: str) -> None:
    readout = X12.read(text)
    assert readout.problems


def test_wrong_counts_and_newline_terminators_are_seen() -> None:
    bad = wrap("999", "005010X231A1", ["AK1*HC*42", "AK9*A*1*1*1"], functional="FA").replace(
        "SE*4*0001", "SE*9*0001"
    )
    readout = X12.read(bad)
    assert readout.kind == "999"
    assert any("SE says 9" in problem for problem in readout.problems)
    # A newline as segment terminator (ISA16 followed by a line break).
    plain = wrap("999", "005010X231A1", ["AK1*HC*42", "AK9*A*1*1*1"], functional="FA")
    lines = plain.replace("~\n", "\n")
    assert X12.read(lines).functional[0].state == "accepted"


def test_an_unknown_transaction_is_named_in_problems() -> None:
    readout = X12.read(wrap("850", "005010", ["BEG*00*SA*PO1"]))
    assert readout.kind == "unknown"
    assert any("850" in problem for problem in readout.problems)
