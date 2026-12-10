# pyright: reportPrivateUsage=false
"""Quality: accuracy per field, learning from corrections, audits at Automatic, the Shadow
comparison and sales opportunities. Synthetic data only."""

from __future__ import annotations

import random
from collections.abc import Mapping
from dataclasses import replace
from datetime import datetime, timedelta
from uuid import UUID, uuid4

import pytest

from connect.ai.evaluations.intake_golden import CPAP_ORDER, from_stored
from connect.ai.evaluations.intake_reading import evaluate
from connect.modules.intake.application.desk import Actor
from connect.modules.intake.application.learning import ReaderHint, approved_hints, hinted
from connect.modules.intake.application.quality import OpportunityDesk, QualityDesk
from connect.modules.intake.domain.case import (
    Activity,
    Case,
    Choice,
    ReadValue,
    RuleCheck,
    RuleMark,
)
from connect.modules.intake.domain.confidence import StepConfidence
from connect.modules.intake.domain.fields import CATALOG
from connect.modules.intake.domain.golden import TextLine, TextPage, anonymise, leftovers, stored
from connect.modules.intake.domain.opportunities import PatientFacts, find
from connect.modules.intake.domain.orders import Document, Order, OrderItem
from connect.modules.intake.domain.oversight import (
    MIN_AUDITED,
    AuditResult,
    at_automatic,
    label_suggestions,
    member_audits,
    rule_suggestions,
    sampled,
    shadow_cases,
    shadow_report,
)
from connect.modules.intake.domain.quality import (
    FieldCheck,
    accuracy,
    edited,
    label_before,
    method_of,
)
from connect.modules.intake.domain.rules import Coverage
from connect.modules.intake.domain.workflow import Settings
from connect.modules.intake.tests.fakes import NOW, TENANT, USER, World, all_at
from connect.modules.intake.tests.learning_fakes import MemoryLearning
from connect.platform.common.errors import ConflictError, PermissionDeniedError, ValidationError
from connect.platform.messaging.business_events import OutboxBusinessEvents

ADMIN = Actor(USER, administrator=True)
MEMBER = Actor(USER, administrator=False)
CASE = UUID(int=900)
FAX = UUID(int=901)


def _check(
    name: str,
    right: bool,
    *,
    level: str | None = "high",
    days: float = 0,
    label: str = "",
    case_id: UUID | None = None,
    fax_id: UUID | None = FAX,
) -> FieldCheck:
    return FieldCheck(
        id=uuid4(),
        tenant_id=TENANT,
        case_id=case_id or uuid4(),
        at=NOW - timedelta(days=days),
        field=name,
        document="prescription",
        method="both",
        level=level,  # type: ignore[arg-type]
        right=right,
        source="review",
        fax_id=fax_id,
        label=label,
    )


# ---- accuracy ------------------------------------------------------------------------


def test_accuracy_with_no_checks_is_empty_and_has_no_percent() -> None:
    report = accuracy([], NOW - timedelta(days=30), NOW)
    assert (report.overall.checked, report.overall.right, report.overall.percent) == (0, 0, None)
    assert report.by_field == () and report.by_level == ()


def test_accuracy_counts_right_and_wrong_per_field_level_and_period() -> None:
    checks = [
        _check("member_id", True),
        _check("member_id", False, level="medium"),
        _check("member_id", True),
        _check("patient_dob", True),
        _check("patient_dob", False, days=40),  # Outside the period.
    ]
    report = accuracy(checks, NOW - timedelta(days=30), NOW + timedelta(seconds=1))
    assert (report.overall.checked, report.overall.right) == (4, 3)
    assert report.overall.percent == 75.0
    member = next(row for row in report.by_field if row.key == "member_id")
    assert (member.checked, member.right, member.wrong, member.percent) == (3, 2, 1, 66.7)
    levels = {row.key: (row.checked, row.right) for row in report.by_level}
    assert levels == {"high": (3, 3), "medium": (1, 0)}
    assert [row.key for row in report.by_document] == ["prescription"]


# ---- checks from a person's edit -----------------------------------------------------


def _case(*values: ReadValue) -> Case:
    return Case(
        id=CASE,
        tenant_id=TENANT,
        fax_id=FAX,
        number="IN-000900",
        part=1,
        kind="new_order",
        documents=(Document("prescription", (1,)),),
        stage="review",
        state="needs_person",
        created_at=NOW,
        updated_at=NOW,
        values=values,
    )


AGREED = "Both readings gave this value and it is on the page."


def test_a_correction_is_wrong_a_kept_value_is_right_and_a_typed_one_is_not_counted() -> None:
    before = _case(
        ReadValue("member_id", "ZZT0001234", "ZZT-000-1234", "ai", 1, "x", why=AGREED),
        ReadValue("patient_dob", "1957-03-04", "03/04/1957", "ai", 1, "x", confidence="medium"),
    )
    after = _case(
        ReadValue("member_id", "ZZT0009999", "ZZT0009999", "person", was="high", changed=True),
        ReadValue("patient_dob", "1957-03-04", "03/04/1957", "person", was="medium"),
        ReadValue("patient_phone", "5550100142", "5550100142", "person"),
    )
    asked = (Choice("patient_dob", "Date of birth", confidence="medium", seen=("1957-03-04",)),)
    drafts = {draft.field: draft for draft in edited(before, after, asked)}
    assert set(drafts) == {"member_id", "patient_dob"}
    assert drafts["member_id"].right is False
    assert drafts["member_id"].method == "both" and drafts["member_id"].document == "prescription"
    assert drafts["member_id"].before == ("ZZT-000-1234",)
    assert drafts["patient_dob"].right is True


def test_a_field_a_person_already_set_is_not_counted_again() -> None:
    before = _case(ReadValue("member_id", "A1", "A1", "person", was="high", changed=True))
    after = _case(ReadValue("member_id", "B2", "B2", "person", was="high", changed=True))
    assert edited(before, after) == ()


def test_the_method_comes_from_the_reason_code_wrote() -> None:
    assert method_of(ReadValue("x", "1", "1", "ai", 1, "q", why=AGREED)) == "both"
    assert method_of(ReadValue("x", "1", "1", "ai", 0, "")) == "directory"


def test_the_label_is_the_words_in_front_of_the_value_with_no_numbers() -> None:
    lines = ["Patient: Testa Sampleton", "Policy #: ZZT-000-1234   Group 7"]
    assert label_before(lines, "identifier", "ZZT0001234", "ZZT0001234") == "Policy #"
    assert label_before(lines, "identifier", "NOPE99", "NOPE99") == ""
    assert label_before(["12 34 ZZT1"], "identifier", "ZZT1", "ZZT1") == ""


# ---- suggestions ---------------------------------------------------------------------


def test_a_label_suggestion_needs_n_corrections_from_one_sender() -> None:
    senders = {FAX: "office@clinic.example", UUID(int=902): "other@else.example"}
    two = [_check("member_id", False, label="Policy #") for _ in range(2)]
    assert label_suggestions(two, senders, 3) == ()
    three = [*two, _check("member_id", False, label="policy #")]
    found = label_suggestions(three, senders, 3)
    assert len(found) == 1 and found[0].sender == "clinic.example" and found[0].count == 3
    assert "Policy #" in found[0].text
    # Right values, another sender and no label do not count.
    noise = [
        _check("member_id", True, label="Policy #"),
        _check("member_id", False, label="Policy #", fax_id=UUID(int=902)),
        _check("member_id", False),
    ]
    assert label_suggestions([*two, *noise], senders, 3) == ()


def test_a_rule_suggestion_needs_n_cases_marked_against_intake() -> None:
    check = RuleCheck("question", "pap_ahi", "AHI 15 or more", ("E0601",), False, "fail")

    def marked(n: int) -> Case:
        return replace(
            _case(),
            id=UUID(int=1000 + n),
            checks=(check,),
            rule_marks=(RuleMark(check.id, True, "seen in the study", USER, NOW),),
        )

    assert rule_suggestions([marked(1), marked(2)], 3) == ()
    found = rule_suggestions([marked(1), marked(2), marked(3)], 3)
    assert len(found) == 1 and found[0].met_by_people == 3 and found[0].hcpcs == "E0601"


# ---- audits --------------------------------------------------------------------------


def _done(n: int, *, shadow: bool = False) -> Case:
    return replace(
        _case(ReadValue("member_id", "ZZT0001234", "ZZT0001234", "ai", 1, "x", why=AGREED)),
        id=UUID(int=2000 + n),
        state="done",
        stage="done",
        shadow=shadow,
        steps=(
            StepConfidence("read", "high", "read twice"),
            StepConfidence("eligibility", "confirmed", "a person"),
        ),
    )


def test_audit_sampling_is_the_same_for_the_same_seed_and_order() -> None:
    ids = [UUID(int=n) for n in range(2000)]
    first = [i for i in ids if sampled(i, 5, "seed")]
    again = [i for i in ids if sampled(i, 5, "seed")]
    other = [i for i in ids if sampled(i, 5, "another")]
    assert first == again and first != other
    assert 50 <= len(first) <= 150  # About 5%.
    assert not sampled(ids[0], 0, "seed") and sampled(ids[0], 100, "seed")
    rng = random.Random(f"seed:{ids[0]}")
    assert sampled(ids[0], 5, "seed") == (rng.random() * 100 < 5)


def test_only_members_who_did_a_stage_themselves_at_automatic_count() -> None:
    settings = Settings(autonomy=all_at("automatic"))
    assert at_automatic(_done(1), settings) == ("order_processor",)
    assert at_automatic(_done(1, shadow=True), settings) == ()
    approved = replace(_done(1), marks=frozenset({"approved:read"}))
    assert at_automatic(approved, settings) == ()
    assert at_automatic(_done(1), Settings(autonomy=all_at("suggest"))) == ()


def test_a_member_below_the_floor_is_warned_only_with_enough_audits() -> None:
    settings = Settings(autonomy=all_at("automatic"))
    wrong = AuditResult(CASE, ("order_processor",), (), ("member_id",))
    good = AuditResult(CASE, ("order_processor",), (), ())
    few = {m.member: m for m in member_audits([wrong, good], settings, 95)}
    assert few["order_processor"].audited == 2 and not few["order_processor"].warning
    many = {m.member: m for m in member_audits([wrong, good, good], settings, 95)}
    assert MIN_AUDITED == 3
    assert many["order_processor"].warning and many["order_processor"].percent == 66.7
    at_suggest = Settings(autonomy=all_at("suggest"))
    assert not {m.member: m for m in member_audits([wrong] * 3, at_suggest, 95)}[
        "order_processor"
    ].warning


# ---- the Shadow comparison -------------------------------------------------------------


def test_shadow_agreement_per_step_with_disagreements_listed() -> None:
    settings = Settings(autonomy=all_at("shadow"))
    agreed = replace(
        _done(1),
        shadow=True,
        values=(
            ReadValue("member_id", "A1", "A1", "person", was="high", changed=False),
            ReadValue("patient_dob", "1957-03-04", "x", "person", was="high", changed=True),
        ),
    )
    line = Activity(uuid4(), TENANT, agreed.id, NOW, "order_processor", "shadow", "Shadow: x")
    in_shadow = shadow_cases([agreed], [line])
    rows = {(r.member, r.stage): r for r in shadow_report([agreed], in_shadow, settings)}
    read = rows[("order_processor", "read")]
    assert (read.compared, read.agreed, read.percent, read.ready) == (2, 1, 50.0, "")
    assert [d.what for d in read.disagreements] == ["Date of birth"]
    assert rows[("eligibility_checker", "eligibility")].compared == 0


def test_shadow_ready_is_a_suggestion_with_its_numbers() -> None:
    settings = Settings(autonomy=all_at("shadow"))
    cases = [
        replace(
            _done(n),
            shadow=True,
            values=(ReadValue("member_id", "A1", "A1", "person", was="high"),),
        )
        for n in range(20)
    ]
    rows = shadow_report(cases, shadow_cases(cases, []), settings)
    read = next(r for r in rows if r.stage == "read")
    assert read.ready == "Ready for Suggest" and "20 of 20" in read.basis


# ---- anonymised test cases -------------------------------------------------------------


def _pages(*lines: str) -> tuple[TextPage, ...]:
    return (TextPage(1, tuple(TextLine(text, (0.1, 0.1, 0.9, 0.2)) for text in lines)),)


def test_anonymising_removes_every_patient_identifier_and_keeps_the_layout() -> None:
    case = _case(
        ReadValue("patient_first_name", "testa", "Testa", "ai"),
        ReadValue("patient_last_name", "sampleton", "Sampleton", "ai"),
        ReadValue("patient_dob", "1957-03-04", "03/04/1957", "ai"),
        ReadValue("patient_phone", "5550100142", "(555) 010-0142", "ai"),
        ReadValue("member_id", "ZZT0009999", "ZZT0009999", "person", was="high", changed=True),
        ReadValue("patient_address", "12 example street", "12 Example Street", "ai"),
        ReadValue("hcpcs_codes", "E0601", "E0601", "ai"),
        ReadValue("physician_npi", "1999999984", "1999999984", "ai"),
    )
    pages = _pages(
        "Patient: TESTA SAMPLETON   DOB: 03/04/1957",
        "Phone: (555) 010-0142   SSN 123456789",
        "Policy #: ZZT-000-9999",
        "Address: 12 Example Street",
        "HCPCS E0601   NPI 1999999984   email testa@mail.example",
        "Dear Testa,",
    )
    made = anonymise(case, pages)
    text = "\n".join(line.text for line in made.pages[0].lines)
    for secret in (
        "Testa",
        "TESTA",
        "Sampleton",
        "03/04/1957",
        "010-0142",
        "ZZT-000-9999",
        "123456789",
        "12 Example Street",
        "testa@mail.example",
    ):
        assert secret.casefold() not in text.casefold(), secret
    assert leftovers(case, made.pages) == set()
    # The layout and the labels stay, and so do the codes and the doctor's NPI.
    assert [line.text.split(":")[0] for line in made.pages[0].lines][:4] == [
        "Patient",
        "Phone",
        "Policy #",
        "Address",
    ]
    assert "E0601" in text and "1999999984" in text
    assert made.expected["hcpcs_codes"] == ("E0601",)
    assert made.expected["member_id"] != ("ZZT0009999",)
    # The new member ID and date of birth are on the page, so the case can be scored.
    assert made.expected["member_id"][0] in text.replace("-", "")
    case_out = stored(made)
    golden = from_stored(case_out)
    assert golden.expected["patient_dob"][0] != "1957-03-04"
    assert len(golden.document.pages[0].lines) == 6


def test_the_golden_harness_loads_a_stored_case() -> None:
    lines = tuple(line.text for line in CPAP_ORDER.case.document.pages[0].lines)
    data = {
        "name": "x",
        "pages": [{"n": 1, "l": [[text, 0.1, 0.1, 0.9, 0.2] for text in lines]}],
        "expected": {"member_id": ["ZZT0001234"]},
    }
    golden = from_stored(data)
    assert golden.expected == {"member_id": ("ZZT0001234",)}
    report = evaluate([golden], lambda _case: _empty_reading(), CATALOG)
    assert report.count("missed") == 1


def _empty_reading():
    from connect.modules.intake.domain.extraction import Reading, reconcile

    return Reading(tuple(reconcile(spec, (), ()) for spec in CATALOG), ())


# ---- reader hints --------------------------------------------------------------------


def test_an_approved_hint_is_given_to_the_readers_only_for_its_sender() -> None:
    hints = [ReaderHint("member_id", "clinic.example", "Policy #")]
    specs = hinted(CATALOG, hints, "fax@clinic.example")
    member = next(spec for spec in specs if spec.name == "member_id")
    assert "'Policy #'" in member.description
    untouched = hinted(CATALOG, hints, "fax@other.example")
    assert untouched == tuple(CATALOG)


# ---- sales opportunities ---------------------------------------------------------------


def _patient(
    *diagnoses: str, ordered: tuple[str, ...] = (), verified: str = "active"
) -> PatientFacts:
    return PatientFacts(
        patient_id=UUID(int=7),
        name="Testa Sampleton",
        diagnoses=diagnoses,
        ordered=frozenset(ordered),
        case_id=CASE,
        payer_id="SHP01",
        payer_name="Sample Health Plan",
        verified=verified,  # type: ignore[arg-type]
    )


def test_opportunities_come_from_the_diagnosis_minus_families_already_ordered() -> None:
    found = find([_patient("E11.9", "G47.33", ordered=("A7030",))])
    families = {item.family for item in found}
    assert families == {"glucose_monitors", "therapeutic_shoes"}  # PAP supplies sold.
    glucose = next(item for item in found if item.family == "glucose_monitors")
    assert glucose.diagnosis == "E11.9" and "E0607" in glucose.codes
    assert "E11.9" in glucose.reason and "L33822" in glucose.reason
    assert glucose.verified == "active"


def test_an_unverified_payer_is_shown_as_not_checked_and_choices_are_honoured() -> None:
    found = find([_patient("J44.9", verified="not_checked")])
    assert {item.family for item in found} == {"oxygen", "nebulizer"}
    assert {item.verified for item in found} == {"not_checked"}
    assert find([_patient("J44.9")], off=["oxygen", "nebulizer"]) == ()
    assert [i.family for i in find([_patient("J44.9")], decided=[f"{UUID(int=7)}:oxygen"])] == [
        "nebulizer"
    ]
    assert find([_patient("I10")]) == ()


# ---- the desks, with the engine --------------------------------------------------------


def _desks(world: World) -> tuple[QualityDesk, MemoryLearning]:
    learning = MemoryLearning()
    world.engine.learning = learning
    desk = QualityDesk(world.store, learning, files=world.files, now=lambda: world.clock)
    return desk, learning


async def test_a_correction_on_the_order_is_recorded_with_its_label() -> None:
    world = World()
    desk, learning = _desks(world)
    case = await world.one()
    fixed = world.engine.with_values(case, {"member_id": "GRP0099"})
    await world.engine.learn_edit(case, fixed, by=USER)
    [check] = learning.field_checks
    assert (check.field, check.right, check.level, check.source) == (
        "member_id",
        False,
        "high",
        "review",
    )
    assert check.label == "Group"  # The words in front of the right value. Sealed when kept.
    report = await desk.accuracy(
        TENANT, world.clock - timedelta(days=1), world.clock + timedelta(1)
    )
    assert report.overall.percent == 0.0


class _Outbox:
    """The tenant's outbox: what Connect Intelligence would be told."""

    def __init__(self) -> None:
        self.rows: list[tuple[str, Mapping[str, object]]] = []

    def append(
        self,
        *,
        tenant_id: UUID | None,
        event_type: str,
        payload: Mapping[str, object],
        occurred_at: datetime,
    ) -> UUID:
        self.rows.append((event_type, payload))
        return uuid4()

    def of(self, event_type: str) -> list[Mapping[str, object]]:
        return [payload for kind, payload in self.rows if kind == event_type]


async def test_intelligence_is_told_of_a_fax_and_an_npi_a_person_corrected() -> None:
    world = World()
    outbox = _Outbox()
    world.engine.events = OutboxBusinessEvents(outbox)
    case = await world.one()
    [fax] = outbox.of("intake.fax_received")
    assert fax["record_type"] == "intake_fax" and fax["outcome"] == "received"
    before = world.engine.with_values(case, {"physician_npi": "1234567890"})
    after = world.engine.with_values(before, {"physician_npi": "1234567893"})
    await world.engine.learn_edit(before, after, by=USER)
    [npi] = outbox.of("intake.npi_corrected")
    assert (npi["code"], npi["subject"], npi["actor_kind"]) == (
        "physician_npi",
        "npi:1234567893",
        "person",
    )
    assert npi["attributes"] == {"was_valid": False, "now_valid": True}
    assert npi["record_id"] == str(case.id)


async def test_suggestion_approval_makes_a_hint_the_engine_gives_the_readers() -> None:
    world = World()
    desk, learning = _desks(world)
    await desk.save_settings(TENANT, ADMIN, replace(await desk.settings(TENANT), learn_after=2))
    case = await world.one()
    for _ in range(2):
        other = replace(case, id=uuid4())
        await world.engine.learn_edit(
            other, world.engine.with_values(other, {"member_id": "GRP0099"}), by=USER
        )
    [found] = await desk.suggestions(TENANT)
    assert found.kind == "label" and found.count == 2
    with pytest.raises(PermissionDeniedError):
        await desk.approve_suggestion(TENANT, MEMBER, found.key)
    await desk.approve_suggestion(TENANT, ADMIN, found.key)
    assert await desk.suggestions(TENANT) == []
    assert len(await desk.hints(TENANT)) == 1
    [hint] = await approved_hints(learning, TENANT)
    assert (hint.field, hint.sender, hint.label) == ("member_id", "test", "Group")
    given = hinted(CATALOG, [hint], "test")
    assert "'Group'" in next(spec for spec in given if spec.name == "member_id").description
    with pytest.raises(ConflictError):
        await desk.approve_suggestion(TENANT, ADMIN, found.key)


async def test_an_audit_is_raised_for_a_sampled_order_and_its_result_feeds_the_numbers() -> None:
    world = World()
    desk, learning = _desks(world)
    await desk.save_settings(TENANT, ADMIN, replace(await desk.settings(TENANT), audit_percent=100))
    case = await world.one()
    done = replace(
        case,
        state="done",
        stage="done",
        steps=(StepConfidence("read", "high", "read twice"),),
    )
    await world.store.save_case(done)
    assert await desk.sample_audits(TENANT) == 1
    assert await desk.sample_audits(TENANT) == 0  # Never twice for one order.
    item = next(i for i in world.store.needs.values() if i.reason == "audit_check")
    view = await desk.audit(TENANT, item.id)
    assert view.members == ("order_processor",) and view.fields
    with pytest.raises(ValidationError):
        await desk.record_audit(TENANT, ADMIN, item.id, wrong_fields=["nope"], wrong_members=[])
    await desk.record_audit(TENANT, ADMIN, item.id, wrong_fields=["member_id"], wrong_members=[])
    assert world.store.needs[item.id].state == "resolved"
    audited = [c for c in learning.field_checks if c.source == "audit"]
    assert any(c.field == "member_id" and not c.right for c in audited)
    assert all(c.right for c in audited if c.field != "member_id")
    team = {m.member: m for m in await desk.team(TENANT)}
    assert team["order_processor"].audited == 1 and not team["order_processor"].warning


async def test_an_audit_item_is_not_counted_as_an_order_that_needed_a_person() -> None:
    world = World()
    desk, _learning = _desks(world)
    await desk.save_settings(TENANT, ADMIN, replace(await desk.settings(TENANT), audit_percent=100))
    case = await world.one()
    done = replace(
        case,
        state="done",
        stage="done",
        steps=(StepConfidence("read", "high", "read twice"),),
    )
    await world.store.save_case(done)
    before = (await world.desk.numbers(TENANT)).needed_a_person
    assert await desk.sample_audits(TENANT) == 1
    assert any(i.reason == "audit_check" for i in world.store.needs.values())
    assert (await world.desk.numbers(TENANT)).needed_a_person == before


async def test_moving_back_to_suggest_is_a_persons_click_for_an_admin() -> None:
    world = World()
    desk, _learning = _desks(world)
    with pytest.raises(PermissionDeniedError):
        await desk.move_back(TENANT, MEMBER, "order_processor")
    await desk.move_back(TENANT, ADMIN, "order_processor")
    agent = world.store.agents[TENANT]
    assert agent.settings.level("order_processor") == "suggest"
    assert agent.settings.level("eligibility_checker") == "automatic"
    with pytest.raises(ConflictError):
        await desk.move_back(TENANT, ADMIN, "order_processor")


async def test_a_corrected_order_becomes_a_text_only_anonymous_test_case() -> None:
    world = World()
    desk, _learning = _desks(world)
    case = await world.one()
    with pytest.raises(ValidationError):
        await desk.make_golden(TENANT, ADMIN, case.id)
    fixed = world.engine.with_values(case, {"group_number": "GRP0098"})
    await world.store.save_case(fixed)
    item = await desk.make_golden(TENANT, ADMIN, case.id)
    data = item.sealed["case"]
    text = str(data["pages"])
    assert "Sampleton" not in text and "ZZT0001234" not in text and "03/04/1957" not in text
    assert data["text_only"] is True and item.data["text_only"] is True
    assert from_stored(data).expected["hcpcs_codes"] == ("E0601", "E0562")
    with pytest.raises(ConflictError):
        await desk.make_golden(TENANT, ADMIN, case.id)


async def test_the_opportunity_desk_starts_an_empty_order_and_never_messages() -> None:
    world = World()
    desk, learning = _desks(world)
    sales = OpportunityDesk(world.store, learning, world.engine, desk, now=lambda: world.clock)
    case = await world.one()
    assert case.patient_id is not None and case.order_id is not None
    order = world.store.orders[case.order_id]
    world.store.orders[order.id] = replace(
        order, items=(OrderItem("E0601", diagnoses=("E119", "G4733")),)
    )
    listed = await sales.list(TENANT)
    families = {item.family for item in listed.found}
    assert "glucose_monitors" in families and "pap_supplies" in families
    assert listed.patients == 1
    sent = len(world.outbox.sent) if hasattr(world.outbox, "sent") else 0
    with pytest.raises(ValidationError):
        await sales.dismiss(TENANT, ADMIN, listed.found[0].key, " ")
    key = next(i.key for i in listed.found if i.family == "glucose_monitors")
    started = await sales.start(TENANT, ADMIN, key)
    assert started.items == () and started.state == "open"
    assert "sales opportunity" in started.extras.type_reason
    shoes = next(i.key for i in listed.found if i.family == "therapeutic_shoes")
    await sales.dismiss(TENANT, ADMIN, shoes, "Not for this patient")
    left = {item.family for item in (await sales.list(TENANT)).found}
    assert "glucose_monitors" not in left and "therapeutic_shoes" not in left
    assert (len(world.outbox.sent) if hasattr(world.outbox, "sent") else 0) == sent
    payer = (await sales.list(TENANT, payer="NONE")).found
    assert payer == ()


async def test_a_patient_whose_coverage_was_checked_shows_verified() -> None:
    world = World()
    desk, learning = _desks(world)
    sales = OpportunityDesk(world.store, learning, world.engine, desk, now=lambda: world.clock)
    case = await world.one()
    assert case.order_id is not None
    order: Order = world.store.orders[case.order_id]
    world.store.orders[order.id] = replace(order, items=(OrderItem("E0601", diagnoses=("E119",)),))
    await world.store.save_case(
        replace(world.case(case), coverage=Coverage("SHP01", active=False, covered=None))
    )
    found = (await sales.list(TENANT, family="glucose_monitors")).found
    assert [item.verified for item in found] == ["inactive"]


async def test_approving_an_order_at_review_counts_every_kept_field_as_right() -> None:
    from connect.modules.intake.domain.case import Resolution

    world = World(level="suggest")
    _desk, learning = _desks(world)
    case = await world.one()

    async def settle(case: Case, action: str) -> Case:
        item = world.open_item(case)
        return await world.engine.resolve(TENANT, item.id, Resolution(action), by=USER)

    case = await settle(case, "approve")
    world.later(hours=25)
    await world.engine.run_due(TENANT)
    case = await settle(world.case(case), "registered")
    assert case.reason == "ready_for_review"
    assert learning.field_checks == []
    await settle(case, "approve")
    approved = [c for c in learning.field_checks if c.source == "approved"]
    assert approved and all(c.right for c in approved)
    assert len({c.field for c in approved}) == len(approved)
