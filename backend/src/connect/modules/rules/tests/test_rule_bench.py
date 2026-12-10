"""GF4, the rule test bench, with rule sets and cases kept in memory: a version is tried alone,
with the versions live today and as if it were live; what changes is shown; the scope keys
matched, not known and different are listed; nothing is written unless a run is kept; a
golden case made from an order keeps only what the rule reads, with no names; two
organizations never see each other's rules or cases. All names, payers and codes are
invented."""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest

from connect.modules.rules.application.bench import RuleBenchService
from connect.modules.rules.application.bench_ports import PastOrder
from connect.modules.rules.application.service import RuleService
from connect.modules.rules.domain.bench import (
    BenchCase,
    CaseFacts,
    Reading,
    Sources,
    as_live,
    explain_fit,
    scrubbed,
)
from connect.modules.rules.domain.bench_cases import (
    clean_facts,
    facts_json,
    facts_of,
    from_order,
)
from connect.modules.rules.domain.custom import CUSTOM_RULE_KIND
from connect.modules.rules.domain.rules import Actor
from connect.modules.rules.tests.bench_fakes import MemoryBenchStore, MemoryFeed, MemoryPastOrders
from connect.modules.rules.tests.fakes import SAMPLE, MemoryRuleStore
from connect.platform.common.errors import NotFoundError, ValidationError

TENANT = UUID("11111111-1111-4111-8111-111111111111")
OTHER = UUID("22222222-2222-4222-8222-222222222222")
USER = UUID("33333333-3333-4333-8333-333333333333")
NOW = datetime(2026, 12, 9, 9, tzinfo=UTC)
PERSON = Actor.person(USER)
CGM = "A9276"


def _quantity(compare: str, value: int, key: str) -> dict[str, Any]:
    return {
        "key": key,
        "label": key.replace("_", " "),
        "stage": 4,
        "severity": "error",
        "block": {
            "type": "number_calc",
            "terms": ["order.item_quantity_total"],
            "calc": "sum",
            "compare": compare,
            "value": value,
        },
    }


class Rig:
    def __init__(self) -> None:
        self.rules_store = MemoryRuleStore()
        self.rules = RuleService(self.rules_store, (SAMPLE, CUSTOM_RULE_KIND), now=lambda: NOW)
        self.store = MemoryBenchStore()
        self.past = MemoryPastOrders()
        self.feed = MemoryFeed({})
        self.bench = RuleBenchService(
            self.rules,
            self.store,
            past=self.past,
            feeds=(self.feed,),
            now=lambda: NOW,
            shift=lambda: -100,
        )

    async def custom(
        self, scope: dict[str, str], body: dict[str, Any], *, approve: bool, tenant: UUID = TENANT
    ) -> UUID:
        scope = {"check": body["key"], **scope}
        made = await self.rules.draft(tenant, PERSON, "rules", "custom_check", scope, body)
        if approve:
            await self.rules.approve(tenant, PERSON, made.id)
        return made.id

    async def golden(
        self, name: str, facts: dict[str, Any], expected: dict[str, str] | None = None, **more: Any
    ) -> UUID:
        made = await self.bench.add_case(
            more.pop("tenant", TENANT), USER, name=name, facts=facts, expected=expected, **more
        )
        return made.id

    def rows(self, run: Any, case: str) -> list[Any]:
        return [r for r in run.rows if r.label == case]


def _cgm(quantity: int, payer_class: str = "") -> dict[str, Any]:
    scope = {"payer_id": "ACME1", "order_type": "CP"}
    if payer_class:
        scope["payer_class"] = payer_class
    return {
        "scope": scope,
        "items": [CGM],
        "values": {"order.item_quantity_total": quantity},
    }


async def test_a_custom_check_draft_is_tried_alone_before_and_after_with_scope_keys() -> None:
    """Golden Rule 2 as a draft custom check: Medicaid CGM orders hold 30 days (one box)."""
    rig = Rig()
    draft = await rig.custom(
        {"hcpcs": CGM, "payer_class": "medicaid"},
        _quantity("at_most", 1, "cgm_30_days"),
        approve=False,
    )
    await rig.golden("Medicaid, three boxes", _cgm(3, "medicaid"), {"rules/custom_check": "fail"})
    await rig.golden("Medicaid, one box", _cgm(1, "medicaid"), {"rules/custom_check": "pass"})
    await rig.golden("Medicare, three boxes", _cgm(3, "medicare"))
    await rig.golden("No class known", _cgm(3))
    run = await rig.bench.run(TENANT, USER, [draft], Sources(golden=True))

    three = rig.rows(run, "Medicaid, three boxes")[0]
    assert (three.alone.outcome, three.before.outcome, three.after.outcome) == (
        "fail",
        "not_applicable",
        "fail",
    )
    assert three.changed and three.expected_met is True
    assert three.fit.matched == {"hcpcs": CGM, "payer_class": "medicaid"}
    assert three.after.used[0].version == 1
    one = rig.rows(run, "Medicaid, one box")[0]
    assert one.after.outcome == "pass" and one.expected_met is True

    medicare = rig.rows(run, "Medicare, three boxes")[0]
    assert medicare.alone.outcome == "not_applicable"
    assert "payer_class is medicaid, the case has medicare" in medicare.alone.why
    assert medicare.fit.differs == {"payer_class": "medicaid, the case has medicare"}
    assert not medicare.changed

    unknown = rig.rows(run, "No class known")[0]
    # Not known is never a match and never a pass: a person reviews it.
    assert unknown.alone.outcome == "review"
    assert unknown.fit.unknown == ("payer_class",)
    assert run.totals.changed == 3
    assert run.totals.expected_met == 2 and run.totals.expected_missed == 0


async def test_a_new_version_shows_what_changes_against_the_live_one() -> None:
    rig = Rig()
    await rig.custom({"hcpcs": CGM}, _quantity("at_most", 3, "cgm_limit"), approve=True)
    stricter = await rig.custom({"hcpcs": CGM}, _quantity("at_most", 1, "cgm_limit"), approve=False)
    await rig.golden("Two boxes", _cgm(2), {"*": "fail"})
    await rig.golden("One box", _cgm(1))
    run = await rig.bench.run(TENANT, USER, [stricter], Sources(golden=True))
    two = rig.rows(run, "Two boxes")[0]
    assert (two.before.outcome, two.after.outcome, two.changed) == ("pass", "fail", True)
    assert (two.before.used[0].version, two.after.used[0].version) == (1, 2)
    assert two.expected_met is True
    one = rig.rows(run, "One box")[0]
    assert (one.before.outcome, one.after.outcome, one.changed) == ("pass", "pass", False)


async def test_a_kind_without_its_own_judge_shows_which_version_applies() -> None:
    rig = Rig()
    live = await rig.rules.draft(
        TENANT, PERSON, "sample", "limits", {"payer_id": "P1"}, {"limit": 3}
    )
    await rig.rules.approve(TENANT, PERSON, live.id)
    same = await rig.rules.draft(
        TENANT, PERSON, "sample", "limits", {"payer_id": "P1"}, {"limit": 3}
    )
    other = await rig.rules.draft(
        TENANT, PERSON, "sample", "limits", {"payer_id": "P1", "region": "north"}, {"limit": 9}
    )
    await rig.golden("P1 north", {"scope": {"payer_id": "P1", "region": "north"}})
    await rig.golden("P2", {"scope": {"payer_id": "P2"}})
    run = await rig.bench.run(TENANT, USER, [same.id, other.id], Sources(golden=True))
    by = {(r.label, r.target_id): r for r in run.rows}
    unchanged = by[("P1 north", str(same.id))]
    # The same rules as the live version: it applies, nothing changes... except that the
    # second draft, more specific, would apply to this case once live.
    assert unchanged.alone.outcome == "applies"
    narrower = by[("P1 north", str(other.id))]
    assert narrower.before.used[0].version == 1
    assert narrower.after.used[0].scope == {"payer_id": "P1", "region": "north"}
    assert narrower.changed
    p2 = by[("P2", str(same.id))]
    assert (
        p2.alone.outcome == "not_applicable" and "payer_id is P1, the case has P2" in p2.alone.why
    )
    assert p2.before.outcome == "not_applicable" and not p2.changed
    alone = await rig.bench.run(TENANT, USER, [same.id], Sources(golden=True))
    north = next(r for r in alone.rows if r.label == "P1 north")
    assert north.after.outcome == "applies" and not north.changed


async def test_trying_writes_nothing_and_keeping_a_run_pins_the_versions() -> None:
    rig = Rig()
    draft = await rig.custom({"hcpcs": CGM}, _quantity("at_most", 1, "cgm_one"), approve=False)
    await rig.golden("Two boxes", _cgm(2))
    rows_before = dict(rig.rules_store.rows)
    lines_before = list(rig.rules_store.lines)
    writes = rig.store.writes
    run = await rig.bench.run(TENANT, USER, [draft], Sources(golden=True))
    assert not run.saved
    assert rig.rules_store.rows == rows_before and rig.rules_store.lines == lines_before
    assert rig.store.writes == writes and rig.store.kept == []
    # The draft is still a draft.
    assert (await rig.rules.existing(TENANT, draft)).state == "draft"

    kept = await rig.bench.run(TENANT, USER, [draft], Sources(golden=True), save=True, note="v1")
    assert kept.saved and rig.store.kept == [kept]
    assert rig.rules_store.rows == rows_before
    pin = kept.targets[0]
    assert (pin.id, pin.version, pin.state, pin.judged_by) == (
        str(draft),
        1,
        "draft",
        "Custom check engine",
    )
    assert len(pin.digest) == 16
    assert [r.id for r in await rig.bench.runs(TENANT)] == [kept.id]
    assert (await rig.bench.saved_run(TENANT, kept.id)).rows == kept.rows


async def test_past_orders_are_read_and_words_from_their_pages_are_not_shown() -> None:
    rig = Rig()
    draft = await rig.custom({"hcpcs": CGM}, _quantity("at_most", 1, "cgm_one"), approve=False)
    order = uuid4()
    rig.past.add(
        TENANT,
        PastOrder(
            order,
            "SO-1001",
            CaseFacts(
                scope={"payer_id": "ACME1"},
                items=(CGM,),
                values={"order.item_quantity_total": 2.0},
            ),
        ),
        status="done",
    )
    rig.past.add(OTHER, PastOrder(uuid4(), "SO-9", CaseFacts(items=(CGM,))), status="done")
    run = await rig.bench.run(
        TENANT, USER, [draft], Sources(golden=False, orders=50, statuses=("done",))
    )
    assert [(r.source, r.label, r.order_id) for r in run.rows] == [("order", "SO-1001", str(order))]
    assert run.rows[0].after.outcome == "fail"
    assert any("Nothing was written" in n for n in run.notes)
    none = await rig.bench.run(
        TENANT, USER, [draft], Sources(golden=False, orders=50, statuses=("open",))
    )
    assert none.rows == ()
    assert scrubbed('The fax says "Testa Sampleton 22".') == 'The fax says "…".'


async def test_two_organizations_never_see_each_others_rules_or_cases() -> None:
    rig = Rig()
    mine = await rig.custom({"hcpcs": CGM}, _quantity("at_most", 1, "cgm_one"), approve=False)
    theirs = await rig.custom(
        {"hcpcs": CGM}, _quantity("at_most", 5, "cgm_one"), approve=False, tenant=OTHER
    )
    await rig.golden("Mine", _cgm(2))
    await rig.golden("Theirs", _cgm(2), tenant=OTHER)
    with pytest.raises(NotFoundError):
        await rig.bench.run(TENANT, USER, [theirs], Sources(golden=True))
    run = await rig.bench.run(TENANT, USER, [mine], Sources(golden=True))
    assert [r.label for r in run.rows] == ["Mine"]
    kept = await rig.bench.run(TENANT, USER, [mine], Sources(golden=True), save=True)
    with pytest.raises(NotFoundError):
        await rig.bench.saved_run(OTHER, kept.id)
    assert await rig.bench.runs(OTHER) == []
    case = (await rig.bench.cases(TENANT))[0]
    with pytest.raises(NotFoundError):
        await rig.bench.case(OTHER, case.id)


async def test_fed_cases_and_a_cases_kinds_limit_where_it_runs() -> None:
    rig = Rig()
    draft = await rig.custom({"hcpcs": CGM}, _quantity("at_most", 1, "cgm_one"), approve=False)
    rig.feed._cases[TENANT] = [  # pyright: ignore[reportPrivateUsage]
        BenchCase("k1", "knowledge", "Policy case", CaseFacts(), kinds=("knowledge/policy_checks",))
    ]
    await rig.golden("Only for samples", _cgm(2), kinds=["sample/limits"])
    await rig.golden("For every kind", _cgm(2))
    run = await rig.bench.run(TENANT, USER, [draft], Sources(golden=True))
    assert [r.label for r in run.rows] == ["For every kind"]
    assert run.totals.cases == 3
    assert any("policy golden case" in n for n in run.notes)


async def test_a_golden_case_typed_by_a_person_never_holds_a_real_name() -> None:
    rig = Rig()
    with pytest.raises(ValidationError, match="names a person"):
        await rig.golden("Bad", {"values": {"patient.first_name": "Testa"}})
    with pytest.raises(ValidationError, match="names a person"):
        clean_facts({"readings": {"patient_last_name": {"text": "Sampleton"}}})
    with pytest.raises(ValidationError, match="not a kind"):
        await rig.golden("Bad kind", {}, {"orders": "pass"})
    with pytest.raises(ValidationError, match="not a result"):
        await rig.golden("Bad result", {}, {"*": "maybe"})
    ok = await rig.golden(
        "Tokens",
        {
            "values": {
                "patient.first_name": "name-1",
                "documents.prescription.patient_first_name": "name-1",
            },
            "readings": {"finding:ahi": {"text": "22 events/hr", "confidence": "high"}},
        },
    )
    found = await rig.bench.case(TENANT, ok)
    assert facts_of(facts_json(found.facts)) == found.facts
    changed = await rig.bench.change_case(TENANT, USER, ok, {"active": False})
    assert not changed.active
    assert await rig.bench.cases(TENANT, active_only=True) == []


async def test_a_case_from_an_order_keeps_only_what_the_rule_reads_without_names() -> None:
    rig = Rig()
    body = {
        "key": "names_match",
        "label": "Names match",
        "stage": 3,
        "blocks": [
            {
                "type": "name_match",
                "left": "patient.last_name",
                "right": "documents.prescription.patient_last_name",
            },
            {
                "type": "date_compare",
                "left": "order.order_date",
                "op": "within_days",
                "days": 30,
                "right": "intake.signed_date",
            },
        ],
    }
    draft = await rig.custom({"payer_class": "medicaid"}, body, approve=False)
    order = uuid4()
    rig.past.add(
        TENANT,
        PastOrder(
            order,
            "SO-1002",
            CaseFacts(
                scope={"payer_id": "ACME1", "payer_class": "medicaid", "patient_state": "TX"},
                items=(CGM,),
                values={
                    "patient.last_name": "O'Brien-Smith",
                    "documents.prescription.patient_last_name": "obrien smith",
                    "patient.first_name": "Testa",
                    "patient.dob": date(1950, 1, 2),
                    "order.order_date": date(2026, 11, 20),
                    "intake.signed_date": date(2026, 11, 1),
                    "order.item_quantity_total": 2.0,
                },
                readings={"patient_dob": Reading("01/02/1950", "high")},
            ),
        ),
    )
    case = await rig.bench.case_from_order(
        TENANT, USER, order, [draft], name="From SO-1002", expected={"rules/custom_check": "pass"}
    )
    facts = case.facts
    assert case.origin == "order" and case.source_order_id == order
    assert case.kinds == ("rules/custom_check",)
    # Only what the check reads: no first name, no date of birth, no state.
    assert set(facts.values) == {
        "patient.last_name",
        "documents.prescription.patient_last_name",
        "order.order_date",
        "intake.signed_date",
    }
    assert (
        facts.values["patient.last_name"]
        == facts.values["documents.prescription.patient_last_name"]
    )
    assert facts.values["patient.last_name"] == "name-1"
    assert facts.values["order.order_date"] == "2026-08-12"
    assert facts.values["intake.signed_date"] == "2026-07-24"
    assert facts.scope == {"payer_class": "medicaid"}
    assert facts.readings == {}
    text = str(facts_json(facts))
    for real in ("Brien", "Testa", "1950", "TX"):
        assert real not in text
    # The case gives the same result as the order did.
    run = await rig.bench.run(TENANT, USER, [draft], Sources(golden=True, order_ids=(str(order),)))
    assert {r.source: r.alone.outcome for r in run.rows} == {"golden": "pass", "order": "pass"}
    with pytest.raises(ValidationError, match="keeps the facts"):
        await rig.bench.change_case(TENANT, USER, case.id, {"facts": {}})


def test_from_order_keeps_a_reading_as_yes_no_a_date_or_a_number_only() -> None:
    from connect.modules.rules.domain.bench import Needs

    facts = CaseFacts(
        readings={
            "finding:ahi": Reading("AHI of 22 events/hr per Dr Sampleton", "high"),
            "question:broken": Reading("Yes", "medium"),
            "signed_date": Reading("2026-11-01", "high"),
            "finding:notes": Reading("patient lives with daughter", "high"),
        }
    )
    kept = from_order(
        facts,
        Needs(read=("finding:ahi", "question:broken", "signed_date", "finding:notes")),
        -10,
        date(2026, 12, 9),
    )
    assert {k: r.text for k, r in kept.readings.items()} == {
        "finding:ahi": "22 events/hr",
        "question:broken": "yes",
        "signed_date": "2026-10-22",
    }


def test_explain_fit_names_matched_unknown_and_different_keys() -> None:
    fit = explain_fit(
        CUSTOM_RULE_KIND,
        {"check": "x", "hcpcs": CGM, "payer_id": "P1", "patient_state": "TX"},
        CaseFacts(scope={"payer_id": "P2"}, items=(CGM,)),
    )
    assert fit.matched == {"hcpcs": CGM}
    assert fit.differs == {"payer_id": "P1, the case has P2"}
    assert fit.unknown == ("patient_state",)
    assert not fit.fits


async def test_as_live_makes_a_draft_the_current_version_from_today() -> None:
    rig = Rig()
    draft = await rig.custom({"hcpcs": CGM}, _quantity("at_most", 1, "x_y"), approve=False)
    live = as_live(await rig.rules.existing(TENANT, draft), NOW.date())
    assert (live.state, live.effective_from, live.effective_to) == ("approved", NOW.date(), None)


async def test_too_many_or_no_rule_sets_are_refused() -> None:
    rig = Rig()
    with pytest.raises(ValidationError):
        await rig.bench.run(TENANT, USER, [], Sources())
    with pytest.raises(ValidationError):
        await rig.bench.run(TENANT, USER, [uuid4() for _ in range(11)], Sources())
    draft = await rig.custom({"hcpcs": CGM}, _quantity("at_most", 1, "x_z"), approve=False)
    with pytest.raises(ValidationError, match="status"):
        await rig.bench.run(TENANT, USER, [draft], Sources(statuses=("lost",)))
