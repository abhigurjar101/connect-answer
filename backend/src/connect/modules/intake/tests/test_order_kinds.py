"""Replacement and recertification (owner decision P28, wireframe W4): the type decided by
code from the fax's words and the patient's history, a person when signals conflict or are
weak, every place order types are checked, the drafted document lists per order type, adding
them again as new draft versions only, and section A's matrix per type. All data is
invented; no LCD text here is CMS's."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from uuid import UUID

import pytest

from connect.modules.intake.api.checks_routes import CaseChecksModel
from connect.modules.intake.api.qualification_routes import MedicareDraftModel
from connect.modules.intake.api.routes import OrderModel
from connect.modules.intake.application.desk import Actor
from connect.modules.intake.application.qualification_rules import QualificationRules, seed_body
from connect.modules.intake.domain.lcd import LcdCitation
from connect.modules.intake.domain.lcd_seeds import (
    SEED_EDITION,
    SEED_NOTICE,
    SEEDS,
    edition_of,
)
from connect.modules.intake.domain.lists import BY_KEY, Option
from connect.modules.intake.domain.order_checks import ChecksRun, RxResult
from connect.modules.intake.domain.order_type import (
    FAMILIES,
    KIND_LABEL,
    ORDER_KINDS,
    EarlierOrder,
    OrderTypeDecision,
    decide_order_type,
    family_of,
    found_words,
    is_equipment,
    order_type_code,
)
from connect.modules.intake.domain.orders import Order
from connect.modules.intake.domain.rules import (
    KIND_OF_SOURCE,
    ORDER_TYPES,
    RULE_KINDS,
    RULES_OWNER,
    Group,
    Requirement,
    RuleSet,
    clean_order_types,
    for_code,
    leaves,
    rule_body,
    rules_for,
    tree_of,
    validate_requirements,
)
from connect.modules.intake.tests.fakes import CPAP_FAX, TENANT, USER, MemoryStore, World
from connect.modules.rules.application.service import RuleService
from connect.modules.rules.domain.rules import Actor as RuleActor
from connect.modules.rules.tests.fakes import MemoryRuleStore
from connect.platform.common.errors import ValidationError

TODAY = date(2026, 12, 1)
ADMIN = Actor(USER, administrator=True)
BASE = KIND_OF_SOURCE["medicare"]
_NOW = datetime(2026, 12, 1, 9, tzinfo=UTC)


def _had(*codes: str, days: int, rented: bool = False) -> EarlierOrder:
    return EarlierOrder(
        frozenset(codes), TODAY - timedelta(days=days), frozenset(codes) if rented else frozenset()
    )


def _decide(
    codes: list[str],
    earlier: list[EarlierOrder],
    words: str = "",
    *,
    modifiers: tuple[str, ...] = (),
) -> OrderTypeDecision:
    return decide_order_type(codes, earlier, today=TODAY, years=5, words=words, modifiers=modifiers)


# ---- detection: the fax's words with the history ----------------------------------------


def test_every_kind_has_words_and_the_rules_accept_each() -> None:
    assert ORDER_KINDS == ("new_setup", "resupply", "replacement", "recertification")
    assert KIND_LABEL["replacement"] == "Replacement"
    assert ORDER_TYPES == ORDER_KINDS
    assert clean_order_types(["replacement", "recertification"]) == (
        "replacement",
        "recertification",
    )
    with pytest.raises(ValidationError, match="unknown order type"):
        clean_order_types(["rental_forever"])
    # The schema the rules module shows for Intake's kinds names the four.
    for kind in RULE_KINDS:
        assert kind.schema["properties"]["order_types"]["items"]["enum"] == list(ORDER_KINDS)


def test_a_stolen_device_on_file_is_a_replacement() -> None:
    decision = _decide(
        ["E0601"], [_had("E0601", days=900)], "Reason: the CPAP was stolen. Police report."
    )
    assert (decision.kind, decision.needs_person) == ("replacement", False)
    assert decision.reason == (
        'The fax says "stolen" and "police report", and E0601 or the like is already on file '
        "for this patient, so this is a replacement."
    )


def test_the_ra_modifier_and_the_family_make_a_replacement() -> None:
    # A bilevel on file counts for a CPAP: the same family of PAP devices.
    on_file = [_had("E0470", days=400)]
    assert _decide(["E0601"], on_file, modifiers=("RA",)).kind == "replacement"
    assert _decide(["E0601"], on_file, "HCPCS: E0601-RA").kind == "replacement"
    assert family_of("E0601") == family_of("E0471")


def test_replacement_words_with_nothing_on_file_need_a_person() -> None:
    decision = _decide(["E0601"], [], "Replacement CPAP requested.")
    assert decision.needs_person and decision.kind == "new_setup"
    assert decision.reason.endswith("A person decides the order type.")
    assert "no E0601 or the like is on file" in decision.reason


def test_recertification_words_with_a_recent_rental_are_a_recertification() -> None:
    decision = _decide(
        ["E0601"], [_had("E0601", days=80, rented=True)], "PAP recertification, day 85."
    )
    assert (decision.kind, decision.needs_person) == ("recertification", False)
    assert "so this is a recertification" in decision.reason


def test_recertification_words_without_history_or_past_lifetime_need_a_person() -> None:
    none = _decide(["E1390"], [], "Oxygen CMN recertification")
    assert none.needs_person and none.kind == "new_setup"
    old = _decide(["E1390"], [_had("E1390", days=365 * 6)], "Continued coverage")
    assert old.needs_person and "only from more than 5 years ago" in old.reason


def test_conflicting_words_need_a_person() -> None:
    decision = _decide(
        ["E0601"], [_had("E0601", days=60, rented=True)], "Replacement and recertification"
    )
    assert decision.needs_person
    assert decision.kind == "resupply"  # what the older rule gives, kept for the checks
    assert '"replacement" and "recertification"' in decision.reason


def test_history_alone_is_weak_and_needs_a_person() -> None:
    trial = _decide(["E0601"], [_had("E0601", days=75, rented=True)])
    assert trial.needs_person and "rented 75 days ago" in trial.reason
    assert "may be a recertification" in trial.reason
    # Past the first period, a rental on file is a resupply as before.
    later = _decide(["E0601"], [_had("E0601", days=200, rented=True)])
    assert (later.kind, later.needs_person) == ("resupply", False)
    # Bought, not rented: no first period.
    bought = _decide(["E0601"], [_had("E0601", days=75)])
    assert not bought.needs_person
    lifetime = _decide(["K0001"], [_had("K0001", days=365 * 6)])
    assert lifetime.needs_person and lifetime.kind == "new_setup"
    assert "past its reasonable useful lifetime" in lifetime.reason


def test_weak_words_count_only_with_history() -> None:
    assert not _decide(["E0601"], [], "Patient lost 20 lbs.").needs_person
    weak = _decide(["E0601"], [_had("E0601", days=500)], "Device lost on a trip.")
    assert weak.needs_person and "may be a replacement" in weak.reason
    assert _decide(["E0601"], [_had("E0601", days=500)], "Patient lost weight").kind != (
        "replacement"
    )
    assert found_words("Replacements due", ("replacement",)) == ("replacement",)
    assert found_words("recertification", ("recert",)) == ()


def test_supplies_follow_their_own_rule() -> None:
    owned = [_had("E0601", days=300)]
    # Supplies are replaced as a matter of course: a resupply.
    assert _decide(["A7030"], owned, "Replacement cushions").kind == "resupply"
    recert = _decide(["A7030"], owned, "Continued coverage of supplies")
    assert recert.kind == "recertification" and not recert.needs_person
    assert _decide(["A7030"], [], "Recertification").needs_person


def test_the_families_hold_the_equipment_of_each_draft() -> None:
    for seed in SEEDS:
        equipment = [code for code in seed.codes if is_equipment(code)]
        family = family_of(seed.hcpcs)
        assert family in FAMILIES.values(), seed.lcd.id
        assert set(equipment) <= family, seed.lcd.id


def test_the_order_type_code_for_the_new_kinds() -> None:
    assert order_type_code("replacement", BY_KEY["order_type"].options) == "RP"
    assert order_type_code("recertification", BY_KEY["order_type"].options) == "RC"
    own = (Option("REPL", "Replace"), Option("X", "Recert"))
    assert order_type_code("replacement", own) == "REPL"
    assert order_type_code("recertification", own) == "X"
    assert order_type_code("recertification", (Option("UA", "Unassigned"),)) == ""


def test_an_order_made_before_keeps_its_type() -> None:
    order = Order(UUID(int=1), TENANT, UUID(int=2), "ORD-1", (), "open", False, datetime.now(UTC))
    assert order.kind == "resupply"
    assert replace(order, new_setup=True).kind == "new_setup"
    changed = replace(order, extras=replace(order.extras, type_kind="replacement"))
    assert changed.kind == "replacement"
    assert OrderModel.of(changed).order_kind == "replacement"


# ---- the drafted document lists ---------------------------------------------------------


def _documents(seed_index: int, code: str, kind: str) -> list[str]:
    found = for_code(SEEDS[seed_index].root, code, kind)
    assert found is not None
    return [r.key for r in leaves(found) if r.kind == "document"]


def test_every_draft_lists_documents_for_each_order_type_and_is_valid() -> None:
    for seed in SEEDS:
        drafted = seed_body(seed, None)
        assert validate_requirements(drafted) == drafted
        assert drafted["notice"] == SEED_NOTICE
        assert seed.lcd.version is None
        assert edition_of(seed.root) == SEED_EDITION == 2
        for kind in ORDER_KINDS:
            for code in seed.codes:
                found = for_code(seed.root, code, kind)
                assert found is not None and leaves(found), (seed.lcd.id, code, kind)
        replacement = for_code(seed.root, seed.hcpcs, "replacement")
        assert replacement is not None
        keys = {(r.kind, r.key) for r in leaves(replacement)}
        assert ("document", "prescription") in keys and ("document", "chart_notes") in keys
        assert ("document", "other") in keys
        recert = for_code(seed.root, seed.hcpcs, "recertification")
        assert recert is not None
        assert ("document", "prescription") not in {(r.kind, r.key) for r in leaves(recert)}


def test_the_pap_draft_by_order_type() -> None:
    assert _documents(0, "E0601", "new_setup") == ["prescription", "study"]
    assert _documents(0, "E0601", "replacement") == ["prescription", "chart_notes", "other"]
    assert _documents(0, "E0601", "recertification") == ["chart_notes", "study"]
    recert = for_code(SEEDS[0].root, "E0601", "recertification")
    assert recert is not None
    adherence = next(r for r in leaves(recert) if r.key == "pap_recert_adherence")
    assert "4 hours" in adherence.label and "70 percent" in adherence.label
    # The first-coverage criteria are not asked of a replacement: no new sleep test.
    replacement = for_code(SEEDS[0].root, "E0601", "replacement")
    assert replacement is not None
    assert "pap_test_qualified" not in {r.key for r in leaves(replacement)}


def test_the_cgm_refill_and_six_month_visit_are_for_their_codes_only() -> None:
    glucose = SEEDS[4]
    refill = for_code(glucose.root, "A4238", "resupply")
    assert refill is not None and "glucose_refill_request" in {r.key for r in leaves(refill)}
    meter = for_code(glucose.root, "E0607", "resupply")
    assert meter is not None and "glucose_refill_request" not in {r.key for r in leaves(meter)}
    cgm = for_code(glucose.root, "E2102", "recertification")
    assert cgm is not None and "glucose_cgm_six_month_visit" in {r.key for r in leaves(cgm)}


def test_a_set_for_an_order_type_wins_and_scopes_blocks() -> None:
    general = RuleSet(UUID(int=1), "medicare", "E0601", "", 1, (Requirement("document", "x", "X"),))
    tree = Group(
        "all",
        (
            Requirement("document", "prescription", "Order"),
            Group(
                "all",
                (Requirement("document", "other", "Theft report"),),
                order_types=("replacement",),
            ),
        ),
    )
    only = RuleSet(
        UUID(int=2), "medicare", "E0601", "", 1, (), tree=tree, order_types=("replacement",)
    )
    assert rules_for("E0601", "", [general, only], "replacement") == (only,)
    assert rules_for("E0601", "", [general, only], "recertification") == (general,)
    body = rule_body(tree, order_types=("replacement",))
    assert validate_requirements(body)["order_types"] == ["replacement"]
    assert edition_of(tree_of(body)) == 2


# ---- adding the drafts again ------------------------------------------------------------


class Rig:
    def __init__(self) -> None:
        self.store = MemoryStore()
        self.rules = RuleService(MemoryRuleStore(), RULE_KINDS, now=lambda: _NOW)
        self.desk = QualificationRules(self.store, self.rules, now=lambda: _NOW)


def _first_edition(index: int) -> dict[str, object]:
    """What "Add the Medicare drafts" made before 1 December 2026: no order types."""
    seed = SEEDS[index]
    return rule_body(
        Group("all", (Requirement("document", "prescription", "A signed standard written order"),)),
        codes=seed.codes,
        lcd=LcdCitation(seed.lcd.id, None, seed.lcd.title),
        notice=SEED_NOTICE,
    )


async def test_adding_again_makes_new_draft_versions_and_never_changes_an_approved_one() -> None:
    rig = Rig()
    person = RuleActor.person(USER)
    old_pap = await rig.rules.draft(
        TENANT, person, RULES_OWNER, BASE, {"item_code": "E0601"}, _first_edition(0)
    )
    approved = await rig.rules.approve(TENANT, person, old_pap.id)
    old_oxygen = await rig.rules.draft(
        TENANT, person, RULES_OWNER, BASE, {"item_code": "E1390"}, _first_edition(1)
    )
    view = await rig.desk.overview(TENANT)
    newer = {offered.seed.lcd.id: offered.newer for offered in view.offered}
    assert newer["L33718"] and newer["L33797"] and not newer["L33788"]

    added = await rig.desk.add_medicare_drafts(TENANT, ADMIN)
    assert len(added) == len(SEEDS)
    assert {rule_set.state for rule_set in added} == {"draft"}
    pap = next(r for r in added if r.scope == {"item_code": "E0601"})
    oxygen = next(r for r in added if r.scope == {"item_code": "E1390"})
    assert (pap.version, oxygen.version) == (2, 2)
    assert all(edition_of(tree_of(r.body)) == 2 for r in added)
    # The approved first edition is untouched and still the one that applies.
    kept = await rig.rules.get(TENANT, approved.id)
    assert kept is not None and (kept.state, kept.body, kept.version) == (
        "approved",
        approved.body,
        1,
    )
    current = await rig.rules.current(TENANT, RULES_OWNER, BASE)
    assert [r.id for r in current] == [approved.id]
    draft = await rig.rules.get(TENANT, old_oxygen.id)
    assert draft is not None and draft.body == old_oxygen.body
    # Idempotent: nothing more the second time.
    assert await rig.desk.add_medicare_drafts(TENANT, ADMIN) == []
    view = await rig.desk.overview(TENANT)
    assert all(offered.added and not offered.newer for offered in view.offered)
    model = MedicareDraftModel(
        lcd_id="L1",
        lcd_title="",
        name="",
        hcpcs="",
        codes=[],
        added=True,
        order_types=["replacement"],
    )
    assert model.order_types == ["replacement"]


# ---- the engine: the type, the person, and section A -------------------------------------

_SEED_PAP = UUID(int=0x5EED)


def _with_pap_draft(world: World) -> World:
    """Only the drafted PAP set, as if approved, so section A shows its matrix."""
    pap = SEEDS[0]
    world.store.rules = {
        _SEED_PAP: RuleSet(
            _SEED_PAP,
            "medicare",
            pap.hcpcs,
            "",
            2,
            (),
            name="PAP draft",
            tree=pap.root,
            codes=pap.codes,
            lcd=pap.lcd,
            notice=SEED_NOTICE,
        )
    }
    return world


_FIRST_PAGE = CPAP_FAX.split("\f")[0].replace("HCPCS: E0601, E0562", "HCPCS: E0601")
STOLEN = (
    _FIRST_PAGE.replace("Diagnosis:", "Reason: replacement, the CPAP was stolen.\nDiagnosis:")
    + "\fOFFICE VISIT NOTE\nPatient: Testa Sampleton\nUses the CPAP every night.\n"
)
RECERT = (
    _FIRST_PAGE.replace("Diagnosis:", "Reason: PAP recertification after the trial.\nDiagnosis:")
    + "\fOFFICE VISIT NOTE\nPatient: Testa Sampleton\nRe-evaluation on day 60.\n"
)


async def _earlier_order(world: World, days: float, *, rented: bool = False) -> None:
    first = await world.one(_FIRST_PAGE)
    order = world.store.orders[first.order_id]  # pyright: ignore[reportArgumentType]
    items = tuple(
        replace(item, price_type="RENT" if rented else item.price_type) for item in order.items
    )
    await world.store.save_order(replace(order, state="done", items=items))
    world.later(days=days)


async def test_a_fax_for_a_stolen_device_makes_a_replacement_and_section_a_counts_it() -> None:
    world = _with_pap_draft(World())
    await _earlier_order(world, 400)
    case = await world.one(STOLEN.replace("11/02/2026", "12/07/2027"))
    order = world.store.orders[case.order_id]  # pyright: ignore[reportArgumentType]
    assert (order.kind, order.extras.type_review, order.new_setup) == ("replacement", False, False)
    assert order.extras.order_type == "RP"
    assert any(
        f"Order {order.number} created as a replacement." in line for line in world.said(case)
    )
    view = CaseChecksModel.of(world.case(case))
    assert view.run is not None
    assert view.run.matrix == "Replacement x Sample Health Plan x E0601"
    assert view.run.order_type_label == "Replacement"
    assert [d.key for d in view.documents] == ["prescription", "chart_notes", "other"]
    assert view.documents_present == 2  # 2 of 3 present: the theft report is missing


async def test_a_recertification_fax_lists_the_recertification_documents() -> None:
    world = _with_pap_draft(World())
    await _earlier_order(world, 60, rented=True)
    case = await world.one(RECERT.replace("11/02/2026", "01/01/2027"))
    order = world.store.orders[case.order_id]  # pyright: ignore[reportArgumentType]
    assert (order.kind, order.extras.type_review) == ("recertification", False)
    view = CaseChecksModel.of(world.case(case))
    assert view.run is not None and view.run.matrix.startswith("Recertification x ")
    assert [d.key for d in view.documents] == ["chart_notes", "study"]
    assert view.documents_present == 1


async def test_a_type_intake_cannot_decide_stops_for_a_person_who_then_decides() -> None:
    world = _with_pap_draft(World())
    case = await world.one(STOLEN)
    order = world.store.orders[case.order_id]  # pyright: ignore[reportArgumentType]
    assert (order.kind, order.extras.type_review) == ("new_setup", True)
    step = world.case(case).step("order")
    assert step is not None and step.level == "medium"
    assert step.reason.startswith("The order type: ") and "A person decides" in step.reason
    assert any("for now: a person decides its type" in line for line in world.said(case))
    assert OrderModel.of(order).type_review

    base = {
        "physician_npi": order.physician_npi,
        "order_type": order.extras.order_type,
        "order_date": order.order_date,
        "signed_date": order.signed_date,
        "items": [{"hcpcs": i.hcpcs, "diagnoses": list(i.diagnoses)} for i in order.items],
    }
    # Saving without choosing keeps the question open.
    kept = await world.desk.save_order(
        TENANT, ADMIN, case.id, {**base, "new_setup": True, "order_kind": ""}
    )
    assert (kept.kind, kept.extras.type_review, kept.extras.type_by) == (
        "new_setup",
        True,
        "intake",
    )
    chosen = await world.desk.save_order(
        TENANT, ADMIN, case.id, {**base, "order_kind": "replacement"}
    )
    assert (chosen.kind, chosen.new_setup) == ("replacement", False)
    assert (chosen.extras.type_review, chosen.extras.type_by) == (False, "person")
    with pytest.raises(ValidationError, match="unknown order kind"):
        await world.desk.save_order(TENANT, ADMIN, case.id, {**base, "order_kind": "rental"})
    # Only "New setup" sent, as an older screen does: a replacement stays a replacement.
    again = await world.desk.save_order(TENANT, ADMIN, case.id, {**base, "new_setup": False})
    assert again.kind == "replacement"


def test_the_matrix_label_for_each_type() -> None:
    for kind in ORDER_KINDS:
        run = ChecksRun(_NOW, kind, "M1", "Medicare", ("E0601",), (), RxResult(()))
        assert run.matrix == f"{KIND_LABEL[kind]} x Medicare x E0601"
