"""The business answers code reads from a payer's whole answer, with synthetic answers in
the neutral document's shape: covered on the day, the payer to bill, each item covered or
not, what is needed before delivery with the vendor's phone, the deductible merged across
buckets, the payer's line chosen by notes (or left to a person), the network, identity
against the patient, notes into flags, and the client's own tables. Every person, payer,
vendor and number is invented."""

from __future__ import annotations

from dataclasses import replace
from datetime import date

import pytest

from connect.modules.coverage.domain.document import document_of
from connect.modules.coverage.domain.notes import NoteRule, clean_rules, read_note
from connect.modules.coverage.domain.verdict import (
    OrderLine,
    Verdict,
    VerdictInput,
    VerdictRules,
    category_of,
    estimate_asks,
    figure,
    mode_of,
    money_of,
    read_verdict,
    scored,
    service_types_for,
)
from connect.modules.coverage.domain.verdict import (
    clean_rules as clean_verdict_rules,
)
from connect.modules.coverage.tests.check_fakes import entry, neutral_document
from connect.platform.common.errors import ValidationError

DAY = date(2026, 11, 27)
SENT = {
    "member_id": "SYN0001234",
    "first_name": "Testa",
    "last_name": "Sampleton",
    "birth_date": "1970-01-01",
}
DM = "plans[0].benefits[0]"


def verdict(
    data: dict[str, object],
    *,
    lines: tuple[OrderLine, ...] = (),
    types: tuple[str, ...] = ("DM",),
    rules: VerdictRules | None = None,
    sent: dict[str, str] | None = None,
) -> Verdict:
    document = document_of(data)
    assert document is not None
    return read_verdict(
        VerdictInput(
            document=document,
            service_date=DAY,
            service_types=types,
            sent=sent or SENT,
            asked_payer_id="SYN01",
            asked_payer_name="Synthetic Health Plan",
            lines=lines,
            rules=rules or VerdictRules(),
        )
    )


def three_lines() -> tuple[dict[str, object], ...]:
    """One DM bucket with three co-insurance lines told apart only by notes."""
    return (
        entry("status", "in", f"{DM}.statusDetails.inNetwork[0]", status_code="1"),
        entry(
            "coinsurance",
            "in",
            f"{DM}.amounts.coInsurance.inNetwork[0]",
            amount="0",
            units="Percent",
            authorization_required=False,
            notes=["DIABETIC SUPPLIES"],
        ),
        entry(
            "coinsurance",
            "in",
            f"{DM}.amounts.coInsurance.inNetwork[1]",
            amount=".3",
            units="Percent",
            authorization_required=True,
            notes=["MOTORIZED WHEELCHAIRS", "AUTHORIZATION REQUIRED VIA EXAMPLE MOBILITY REVIEW"],
            contacts=[
                {
                    "type_code": "VN",
                    "name": "Example Mobility Review",
                    "phones": ["555-0142"],
                    "where": f"{DM}.amounts.coInsurance.inNetwork[1].contacts[0]",
                }
            ],
        ),
        entry(
            "coinsurance",
            "in",
            f"{DM}.amounts.coInsurance.inNetwork[2]",
            amount=".2",
            units="Percent",
            authorization_required=False,
            notes=["ALL OTHER DME", "AFTER DEDUCTIBLE"],
        ),
        entry(
            "deductible",
            "in",
            f"{DM}.amounts.deductibles.inNetwork[0]",
            total="1000",
            remaining="250",
            level="individual",
        ),
    )


def test_notes_become_flags_and_keep_their_words() -> None:
    vendor = read_note("AUTHORIZATION REQUIRED VIA EXAMPLE MOBILITY REVIEW AT 555-0142", "n1")
    assert vendor.has("authorization_required") and vendor.has("authorization_vendor")
    assert vendor.detail("authorization_vendor") == "EXAMPLE MOBILITY REVIEW"
    assert vendor.text.startswith("AUTHORIZATION") and vendor.where == "n1"
    assert read_note("No prior authorization required", "n").flags == (
        "authorization_not_required",
    )
    assert read_note("AFTER DEDUCTIBLE", "n").has("after_deductible")
    assert read_note("COPAY IS WAIVED IF ADMITTED", "n").detail("waived") == "IF ADMITTED"
    assert read_note("SELECTED PROVIDER IS PARTICIPATING IN THIS NETWORK", "n").has("participating")
    unknown = read_note("We are unable to determine your participation status", "n")
    assert unknown.flags == ("participation_unknown",)
    assert read_note("MEMBER CONFIRMED NO OTHER COVERAGE", "n").has("no_other_coverage")
    assert read_note("ORTHOTICS NOT COVERED", "n").has("not_covered")
    # A note no pattern reads is kept as a note and flags nothing.
    assert read_note("SEE PLAN DOCUMENTS FOR DETAILS", "n").flags == ()
    # The organization's own patterns add to the defaults.
    own = clean_rules([NoteRule("after_deductible", r"\bDED FIRST\b")])
    assert read_note("DED FIRST", "n", own).has("after_deductible")
    with pytest.raises(ValidationError):
        clean_rules([NoteRule("after_deductible", "(unclosed")])


def test_a_plan_with_no_network_split_merges_totals_and_what_is_left() -> None:
    data = neutral_document(
        service_types=("DM",),
        entries=(
            entry(
                "status",
                "not_applicable",
                f"{DM}.statusDetails.notApplicableNetwork[0]",
                status_code="1",
            ),
            entry(
                "deductible",
                "not_applicable",
                f"{DM}.d.na[0]",
                amount="1500",
                amount_period="Calendar Year",
                amount_period_code="23",
                level="individual",
            ),
            entry(
                "deductible",
                "not_applicable",
                f"{DM}.d.na[1]",
                amount="1100",
                amount_period="Year to Date",
                amount_period_code="24",
                level="individual",
            ),
            entry(
                "deductible",
                "none",
                f"{DM}.d.none[0]",
                amount="400",
                amount_period="Remaining",
                amount_period_code="29",
                level="individual",
            ),
            entry(
                "deductible",
                "none",
                f"{DM}.d.none[1]",
                amount="2500",
                amount_period="Remaining",
                amount_period_code="29",
                level="family",
            ),
            entry(
                "coinsurance",
                "not_applicable",
                f"{DM}.c.na[0]",
                amount=".2",
                units="Percent",
                authorization_required=False,
                notes=["AFTER DEDUCTIBLE"],
            ),
        ),
    )
    found = verdict(data, lines=(OrderLine("a", "E0601", "rental", allowed_cents=10000),))
    individual = figure(found.money, "deductible", "in")
    assert individual is not None and individual.network == "any"
    assert (individual.total_cents, individual.remaining_cents, individual.met_cents) == (
        150000,
        40000,
        110000,
    )
    family = figure(found.money, "deductible", "in", "family")
    assert family is not None and family.remaining_cents == 250000
    assert found.certainty("in_network") == "yes"
    (line,) = found.lines
    assert line.terms[0].network == "any" and line.terms[0].coinsurance_percent == 20
    assert line.terms[0].deductible_applies
    ((ask, why),) = estimate_asks(found)
    assert ask is not None and ask.deductible_remaining_cents == 40000 and why == {}


def test_the_payers_line_is_chosen_by_the_notes_and_never_the_first_silently() -> None:
    data = neutral_document(service_types=("DM",), entries=three_lines())
    found = verdict(
        data,
        lines=(
            OrderLine("chair", "K0823", "purchase", allowed_cents=500000),
            OrderLine("strips", "A4253", "purchase", allowed_cents=4000),
            OrderLine("cpap", "E0601", "rental", allowed_cents=10000),
        ),
    )
    chair, strips, cpap = found.lines
    assert chair.category == "motorized_wheelchair" and chair.terms[0].coinsurance_percent == 30
    assert chair.authorization == "yes"
    assert chair.vendor is not None and chair.vendor.phone == "555-0142"
    assert chair.vendor.name == "Example Mobility Review"
    assert strips.terms[0].coinsurance_percent == 0 and strips.authorization == "no"
    # Respiratory equipment is named by no line: the payer's line for other equipment.
    assert cpap.terms[0].coinsurance_percent == 20 and cpap.choice == "yes"
    assert "other equipment" in cpap.choice_words
    before = found.answer("before_delivery")
    assert before is not None and before.certainty == "yes" and before.phone == "555-0142"
    assert "Example Mobility Review" in before.value
    # Without a line for other equipment, nothing clearly fits: a person picks.
    two = tuple(e for e in three_lines() if "ALL OTHER DME" not in str(e.get("notes")))
    unclear = verdict(
        neutral_document(service_types=("DM",), entries=two),
        lines=(OrderLine("cpap", "E0601", "rental", allowed_cents=10000),),
    )
    (line,) = unclear.lines
    assert line.choice == "unknown" and len(line.candidates) == 2
    assert unclear.certainty("line_choice") == "unknown"
    assert line.terms[0].unknown.startswith("The payer's lines differ")
    # The client's own keywords can make it clear.
    rules = VerdictRules(
        note_keywords=tuple(
            (name, (*words, "DIABETIC") if name == "respiratory" else words)
            for name, words in VerdictRules().note_keywords
        )
    )
    clear = verdict(
        neutral_document(service_types=("DM",), entries=two),
        lines=(OrderLine("cpap", "E0601", "rental", allowed_cents=10000),),
        rules=rules,
    )
    assert clear.lines[0].choice == "yes"


def test_no_equipment_benefit_is_unknown_never_not_covered() -> None:
    found = verdict(
        neutral_document(service_types=("30",)),
        lines=(OrderLine("a", "E0601", "rental", allowed_cents=10000),),
        types=("30",),
    )
    assert found.lines[0].covered == "unknown"
    assert "no equipment benefit" in found.lines[0].covered_words
    assert found.certainty("items") == "unknown"
    not_covered = verdict(
        neutral_document(
            service_types=("DM",),
            entries=(
                entry("status", "in", f"{DM}.s[0]", status_code="1"),
                entry(
                    "non_covered", "in", f"{DM}.nonCovered.inNetwork[0]", notes=["ORTHOTIC BRACES"]
                ),
                entry("coinsurance", "in", f"{DM}.c[0]", amount=".2", units="Percent"),
            ),
        ),
        lines=(
            OrderLine("brace", "L1832", "purchase", allowed_cents=9000),
            OrderLine("cpap", "E0601", "rental", allowed_cents=10000),
        ),
    )
    brace, cpap = not_covered.lines
    assert brace.covered == "no" and "ORTHOTIC" in brace.covered_words
    assert cpap.covered == "yes"
    assert not_covered.certainty("items") == "no"


def test_covered_on_the_date_follows_status_and_every_date_range() -> None:
    assert verdict(neutral_document()).certainty("covered") == "yes"
    ended = verdict(neutral_document(coverage_end="2026-06-30"))
    assert ended.certainty("covered") == "no"
    assert "ended on 2026-06-30" in (ended.answer("covered") or ended.questions[0]).value
    assert verdict(neutral_document(status_code="6")).certainty("covered") == "no"
    assert verdict({"reference": "X", "plans": []}).certainty("covered") == "unknown"


def test_the_payer_to_bill() -> None:
    assert verdict(neutral_document()).certainty("payer") == "yes"
    no_other = verdict(
        neutral_document(
            additional_payers=(
                {
                    "notes": ["MEMBER CONFIRMED NO OTHER COVERAGE"],
                    "where": "plans[0].additionalPayers[0]",
                },
            )
        )
    )
    assert no_other.certainty("payer") == "yes" and no_other.other_coverage is False
    other = verdict(
        neutral_document(
            additional_payers=(
                {
                    "name": "Example Secondary Mutual",
                    "payer_id": "SYN02",
                    "where": "plans[0].additionalPayers[0]",
                },
            )
        )
    )
    assert other.certainty("payer") == "unknown" and other.other_coverage is True
    assert [p.kind for p in other.payer_order] == ["asked", "other"]
    supplement = verdict(neutral_document(insurance_type_code="SP"))
    assert supplement.certainty("payer") == "no"
    assert supplement.payer_order[0].payer == "Medicare"
    answered = verdict(neutral_document(responding="SYN77"))
    assert answered.certainty("payer") == "unknown"
    assert answered.payer_order[0].kind == "responding"


def test_identity_is_the_patient_not_the_subscriber_and_proposes_corrections() -> None:
    spouse = neutral_document(
        relationship_code="01",
        subscriber={
            "first_name": "ALEX",
            "last_name": "EXAMPLESON",
            "birth_date": "1968-02-02",
            "member_id": "SYN0001234",
            "where": "subscriber",
        },
    )
    found = verdict(spouse)
    assert found.certainty("identity") == "yes"
    fields = {s.field for s in found.suggestions}
    assert {"subscriber_first_name", "subscriber_last_name", "subscriber_birth_date"} <= fields
    assert all(s.record == "policy" and s.state == "open" for s in found.suggestions)
    differs = verdict(neutral_document(first="Tessa"))
    assert differs.certainty("identity") == "no"
    (suggestion,) = differs.suggestions
    assert (suggestion.field, suggestion.record, suggestion.proposed) == (
        "first_name",
        "contact",
        "Tessa",
    )
    told = verdict(neutral_document(update_your_records=True))
    assert told.certainty("identity") == "no"


def test_the_score_and_what_a_person_checks() -> None:
    found = scored(
        verdict(neutral_document(service_types=("DM",), entries=three_lines()[:1])), fresh=True
    )
    # Items covered (status active), nothing about authorization: required and unknown.
    assert found.certainty("before_delivery") == "unknown"
    assert found.required_unknown()[0].code == "before_delivery"
    assert any("555-0100" in words for words in found.what_to_check)
    assert found.score is not None and found.score < 100


def test_the_job_asks_for_the_right_service_types() -> None:
    rules = VerdictRules()
    assert service_types_for(
        [OrderLine("a", "E0601", "rental"), OrderLine("b", "A4253", "purchase")], rules
    ) == ("30", "DM", "18", "12")
    assert service_types_for([OrderLine("a", "E0601", "")], rules) == ("30", "DM", "12", "18")
    own = replace(rules, service_type_map=(*rules.service_type_map, ("oxygen", ("12", "18"))))
    assert "18" in service_types_for([OrderLine("o", "E1390", "purchase")], own)
    assert category_of("K0823", rules) == "motorized_wheelchair"
    assert category_of("ZZ999", rules) == "other_dme"
    assert category_of("ZZ999", replace(rules, code_categories=(("ZZ*", "oxygen"),))) == "oxygen"
    assert mode_of("Rental") == "rental" and mode_of("purchase") == "purchase"
    assert mode_of("") == ""
    with pytest.raises(ValidationError):
        clean_verdict_rules(replace(rules, required=("covered", "nonsense")))  # pyright: ignore[reportArgumentType]
    with pytest.raises(ValidationError):
        clean_verdict_rules(replace(rules, service_type_map=(("*", ("30; DROP",)),)))


def test_money_with_in_and_out_of_network() -> None:
    data = neutral_document(service_types=("DM",), entries=three_lines())
    document = document_of(data)
    assert document is not None
    money = money_of(document.plans[0].benefits)
    found = figure(money, "deductible", "in")
    assert found is not None and found.remaining_cents == 25000 and found.met_cents == 75000
    assert figure(money, "deductible", "out") is None
