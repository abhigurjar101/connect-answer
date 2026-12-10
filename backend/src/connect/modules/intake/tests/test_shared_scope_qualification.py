"""GF1 in Intake: the client's own qualification sets may name a payer class, the patient's
home state or county, or a delivery type. A set naming none ranks as before; a named key
narrows; a value not known is a question for a person, never a pass. RMS Golden Rule 12
(a 5-year PAP replacement for Medicare and Medicare replacement needs a stated reason) is
configuration, not code. The process sees `payer.class` and the patient facts beside
`payer.type`. Invented payer names and data only."""

from __future__ import annotations

from dataclasses import replace
from uuid import UUID

from connect.modules.intake.domain.orders import OrderItem
from connect.modules.intake.domain.process import FACT_BY_KEY, Condition, holds
from connect.modules.intake.domain.rules import (
    RULE_KINDS,
    Facts,
    Requirement,
    RuleSet,
    qualify,
    rule_scope,
    rules_for,
    unsure_for,
)
from connect.modules.intake.tests.fakes import CPAP_FAX, RULES_CPAP, World

PRESCRIPTION = Requirement("document", "prescription", "A signed prescription")
REASON = Requirement(
    "finding", "replacement_reason", "Broken beyond repair or motor life expectancy met"
)
FIRST_PAGE = CPAP_FAX.split("\f")[0]


def _set(n: int, *conditions: tuple[str, str], source: str = "client", **more: object) -> RuleSet:
    return RuleSet(
        UUID(int=n),
        source,  # type: ignore[arg-type]
        "E0601",
        str(more.get("payer_id", "")),
        int(str(more.get("version", 1))),
        tuple(more.get("requirements", (PRESCRIPTION,))),  # type: ignore[arg-type]
        order_types=tuple(more.get("order_types", ())),  # type: ignore[arg-type]
        conditions=conditions,
    )


def _facts(*findings: str) -> Facts:
    return Facts(
        documents=frozenset({"prescription"}),
        fields=frozenset(),
        findings=frozenset(findings),
        signed_date="2026-12-01",
        order_date="2026-12-01",
    )


def test_only_the_clients_own_kind_takes_the_shared_keys() -> None:
    base, client = (kind for kind in RULE_KINDS)
    assert base.key == "qualification_base" and client.key == "qualification_client"
    # Q10 is not decided: the base rules keep applying to every payer, exactly as today.
    assert "payer_class" not in base.scope_keys
    assert client.scope_keys[:3] == ("item_code", "payer_id", "plan_id")
    assert client.scope_keys[3:] == (
        "payer_class",
        "patient_state",
        "patient_county",
        "delivery_type",
    )
    medicare = _set(5, ("payer_class", "medicare"), payer_id="ACME1")
    assert rule_scope(medicare)["payer_class"] == "medicare"


def test_sets_naming_no_shared_key_are_chosen_as_before() -> None:
    base = _set(1, source="medicare")
    every = _set(2)
    acme = _set(3, payer_id="ACME1")
    known = {"payer_class": "commercial", "patient_state": "TX"}
    for given in (None, known):
        assert rules_for("E0601", "ACME1", [base, every, acme], known=given) == (base, acme)
        assert rules_for("E0601", "BETA1", [base, every, acme], known=given) == (base, every)
        assert unsure_for("E0601", "ACME1", [base, every, acme], known=given) == ()


def test_each_shared_key_narrows_and_more_keys_win_just_before_the_version() -> None:
    every = _set(1, version=4)
    medicaid = _set(2, ("payer_class", "medicaid"))
    texas = _set(3, ("payer_class", "medicaid"), ("patient_state", "TX"))
    county = _set(4, ("patient_county", "sample"))
    pickup = _set(5, ("delivery_type", "pickup"))
    sets = [every, medicaid, texas, county, pickup]

    def pick(**known: str) -> RuleSet:
        (found,) = rules_for("E0601", "P1", sets, known=known)
        return found

    assert pick(payer_class="medicaid", patient_state="TX") == texas
    assert pick(payer_class="medicaid", patient_state="OK") == medicaid
    assert pick(payer_class="commercial", patient_state="TX") == every
    assert pick(payer_class="commercial", patient_county="Sample County") == county
    assert pick(payer_class="commercial", delivery_type="pickup") == pickup
    # A payer's own set still wins over any class, as payer_id ranks before them.
    acme = _set(6, payer_id="P1")
    assert rules_for("E0601", "P1", [*sets, acme], known={"payer_class": "medicaid"}) == (acme,)


def test_a_class_not_known_is_a_question_for_a_person_never_a_pass() -> None:
    every = _set(1)
    medicaid = _set(2, ("payer_class", "medicaid"), requirements=(PRESCRIPTION, REASON))
    item = OrderItem("E0601")
    result = qualify([item], "P1", _facts(), [every, medicaid], known={})
    unsure = [c for c in result.checks if c.requirement.id == "question:scope_payer_class"]
    assert len(unsure) == 1
    assert unsure[0].outcome == "needs_review"
    assert unsure[0].rule_set_id == medicaid.id
    assert not result.qualifies and result.to_review == tuple(unsure)
    # The set that applies meanwhile is the one for every class.
    assert {c.rule_set_id for c in result.checks if c not in unsure} == {every.id}
    # A person who checked it marks it met; the mark is kept like any other.
    marked = qualify(
        [item], "P1", _facts(), [every, medicaid], {"question:scope_payer_class": True}, known={}
    )
    assert marked.qualifies
    # Known and another class: nobody is asked.
    other = qualify([item], "P1", _facts(), [every, medicaid], known={"payer_class": "other"})
    assert other.qualifies and other.to_review == ()
    # Without `known` (every caller before GF1) the same: a value not known.
    assert not qualify([item], "P1", _facts(), [every, medicaid]).qualifies


def test_golden_rule_12_is_two_client_sets_scoped_by_class() -> None:
    """GR12: Medicare and Medicare replacement, PAP replacement: the order note or the
    face-to-face says "broken beyond repair" or "motor life expectancy met". One set per
    class; the payer's names stay configuration."""
    sets = [
        _set(
            n,
            ("payer_class", code),
            order_types=("replacement",),
            requirements=(PRESCRIPTION, REASON),
        )
        for n, code in ((1, "medicare"), (2, "medicare_replacement"))
    ]
    sets.append(_set(3))
    item = OrderItem("E0601")
    for payer_class in ("medicare", "medicare_replacement"):
        known = {"payer_class": payer_class}
        found = qualify([item], "P1", _facts(), sets, order_type="replacement", known=known)
        assert [c.requirement.label for c in found.failed] == [REASON.label]
        met = qualify(
            [item], "P1", _facts("replacement_reason"), sets, order_type="replacement", known=known
        )
        assert met.qualifies
    for payer_class in ("commercial", "medicaid"):
        found = qualify(
            [item],
            "P1",
            _facts(),
            sets,
            order_type="replacement",
            known={"payer_class": payer_class},
        )
        assert found.qualifies
    # A new setup is not a replacement: the rule does not apply.
    new = qualify(
        [item], "P1", _facts(), sets, order_type="new_setup", known={"payer_class": "medicare"}
    )
    assert new.qualifies


def test_the_process_offers_payer_class_and_the_patient_facts_beside_payer_type() -> None:
    assert FACT_BY_KEY["payer.type"].values == ("medicare", "other")
    assert FACT_BY_KEY["payer.class"].values == ()
    assert FACT_BY_KEY["patient.age_years"].type == "integer"
    for key in ("patient.state", "patient.county", "patient.zip"):
        assert FACT_BY_KEY[key].type == "text"
    facts = {"payer.class": "medicare_replacement", "patient.age_years": 17, "patient.state": "TX"}
    assert holds(Condition("payer.class", "is", "medicare_replacement"), facts)
    assert holds(Condition("patient.age_years", "less_than", 18), facts)
    assert not holds(Condition("patient.county", "is", "sample"), facts)
    assert holds(Condition("patient.county", "is_unknown", None), facts)


async def _run(payer_class: str, *conditions: tuple[str, str]) -> list[str]:
    world = World()
    world.payer_list = [
        replace(payer, payer_class=payer_class) if payer.payer_id == "SHP01" else payer
        for payer in world.payer_list
    ]
    if conditions:
        cmn = Requirement("document", "cmn", "A CMN")
        world.store.rules[UUID(int=0x60)] = RuleSet(
            UUID(int=0x60),
            "client",
            "E0601",
            "",
            1,
            (*world.store.rules[RULES_CPAP].requirements, cmn),
            conditions=conditions,
        )
    case = await world.one(FIRST_PAGE)
    return [check.id for check in case.checks]


async def test_the_engine_reads_the_payers_class_for_the_clients_sets() -> None:
    plain = await _run("commercial")
    assert "document:cmn" not in plain
    # The set for the payer's class applies; one for another class does not.
    assert "document:cmn" in await _run("commercial", ("payer_class", "commercial"))
    assert await _run("medicaid", ("payer_class", "commercial")) == plain
    # The patient's state is read from the patient record (the sample patient lives in TX).
    assert "document:cmn" in await _run("", ("patient_state", "TX"))
    # No class set and none to work out: a person is asked.
    unsure = await _run("", ("payer_class", "commercial"))
    assert "question:scope_payer_class" in unsure and "document:cmn" not in unsure
