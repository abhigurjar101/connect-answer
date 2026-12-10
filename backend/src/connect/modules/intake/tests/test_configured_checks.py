"""GF11: the Configured checks stage (Reliable Medical plan, Phase 1).

Off by default, and then nothing changes; on at Shadow it reports and never stops an order;
on at Suggest or Automatic an open mandatory check stops the order for a person, an advisory
one warns; each finding is one "Needs you" item with its rule reference, evidence and the
recommended action, raised once however often the stage runs; a person's answer resumes the
order. The preview reads the last orders and writes nothing. Synthetic data only."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest

from connect.modules.intake.application.configured_checks import ConfiguredChecksDesk
from connect.modules.intake.application.desk import Actor, path_of
from connect.modules.intake.application.ports import CasePayer
from connect.modules.intake.domain.case import Case, Resolution
from connect.modules.intake.domain.configured_checks import (
    ACCEPT,
    RECHECK,
    SEEN,
    ConfiguredResults,
    ConfiguredRun,
    Finding,
    clean_last,
    decide,
    finding_of,
    item_words,
    run_from,
    run_json,
)
from connect.modules.intake.domain.process import BUILT_IN, stage_order
from connect.modules.intake.domain.ready import clean_order
from connect.modules.intake.domain.workflow import (
    CHECKS_STAGE,
    STAGES,
    Settings,
    next_stage,
)
from connect.modules.intake.tests.fakes import CPAP_FAX, TENANT, USER, World, all_at
from connect.platform.common.errors import PermissionDeniedError, ValidationError

QUIET = frozenset({"same_similar", "authorization", "registration", "schedule", "handover"})
"""Stages switched off so a clean sample order reaches Review straight after the checks."""

GR10 = Finding(
    key="custom.no_portable_on_contract",
    label="No portable concentrator under the state contract",
    severity="error",
    outcome="fail",
    source="Custom check",
    detail="2 items counted, at most 0",
    rule_set_id=UUID(int=0x10),
    rule_version=2,
    rule_name="Golden Rule 10",
    fields=("order.items",),
)
GR11 = Finding(
    key="custom.tank_or_concentrator",
    label="A tank or a concentrator, not both",
    severity="error",
    outcome="fail",
    source="Custom check",
    detail="2 items counted, at most 1",
    rule_set_id=UUID(int=0x11),
    rule_version=1,
    rule_name="Golden Rule 11",
    fields=("order.items",),
)
ADVISORY = Finding(
    key="order.prescriber_present",
    label="The ordering doctor is named",
    severity="warning",
    outcome="fail",
    source="Payer checks",
    detail="no prescriber",
)
INFO = Finding(
    key="order.items_present",
    label="The order has at least one item",
    severity="information",
    outcome="fail",
    source="Order type checks",
)
PASSED = replace(GR11, outcome="pass", detail="")


class FakeChecks:
    """The port, answering what the test sets, and counting how often it was asked."""

    def __init__(self, *findings: Finding) -> None:
        self.findings = tuple(findings)
        self.calls = 0
        self.payers: list[CasePayer | None] = []

    async def run(
        self, tenant_id: UUID, order_id: UUID, *, payer: CasePayer | None = None
    ) -> ConfiguredResults:
        self.calls += 1
        self.payers.append(payer)
        return ConfiguredResults(self.findings)


def _world(*findings: Finding, level: str = "automatic", on: bool = True, **levels: str) -> World:
    world = World(level=level)  # pyright: ignore[reportArgumentType]
    autonomy: dict[str, str] = {**all_at(level)}  # pyright: ignore[reportArgumentType]
    autonomy.update(levels)  # pyright: ignore[reportArgumentType]
    world.set_settings(off=QUIET, configured_checks=on, autonomy=autonomy)
    world.engine.configured_checks = FakeChecks(*findings)
    return world


def _fake(world: World) -> FakeChecks:
    port = world.engine.configured_checks
    assert isinstance(port, FakeChecks)
    return port


def _items(world: World, case: Case, *reasons: str, state: str = "open") -> list[object]:
    return [
        item
        for item in world.store.needs.values()
        if item.case_id == case.id and item.state == state and item.reason in reasons
    ]


def _open(world: World, case: Case, reason: str = "configured_check"):
    found = [
        item
        for item in world.store.needs.values()
        if item.case_id == case.id and item.state == "open" and item.reason == reason
    ]
    return found


# ---- off by default: nothing changes ----------------------------------------------------------


def test_the_stage_is_off_for_every_organization_and_runs_just_before_review() -> None:
    assert Settings().configured_checks is False
    assert STAGES.index(CHECKS_STAGE) == STAGES.index("review") - 1
    assert next_stage("registration", Settings()) == "review"
    assert next_stage("registration", Settings(configured_checks=True)) == CHECKS_STAGE
    # A client's process orders its steps; the stage sits before Review wherever Review is.
    order = stage_order(BUILT_IN)
    assert order[order.index("review") - 1] == CHECKS_STAGE


async def test_off_the_stage_never_asks_and_the_order_moves_exactly_as_before() -> None:
    before = World()
    before.set_settings(off=QUIET)
    plain = await before.one()

    world = _world(GR10, on=False)
    case = await world.one()
    assert _fake(world).calls == 0
    assert (case.stage, case.state, case.reason) == (plain.stage, plain.state, plain.reason)
    assert case.configured_checks is None
    assert [s.stage for s in case.steps] == [s.stage for s in plain.steps]
    assert world.said(case) == before.said(plain)
    assert not _items(world, case, "configured_check", "configured_warning")
    # Not shown on the order's path either.
    assert CHECKS_STAGE not in [step.stage for step in path_of(case, Settings())]
    assert CHECKS_STAGE in [step.stage for step in path_of(case, Settings(configured_checks=True))]


# ---- Shadow reports only ---------------------------------------------------------------------


async def test_on_at_shadow_it_reports_what_would_stop_the_order_and_goes_on() -> None:
    world = _world(GR10, ADVISORY, qualification_checker="shadow")
    case = await world.one()
    assert (case.stage, case.state) == ("done", "done")
    run = case.configured_checks
    assert run is not None and run.act == "report" and run.level == "shadow"
    assert [f.key for f in run.blocking] == [GR10.key]
    assert "would stop" in run.summary
    assert not _items(world, case, "configured_check", "configured_warning")
    assert any(
        line.startswith("Shadow: configured checks:") and "not stopped" in line
        for line in world.said(case)
    )
    # At Shadow the stage's confidence is not rated: it decides nothing.
    assert case.step(CHECKS_STAGE) is None


# ---- Suggest and Automatic: mandatory blocks, advisory warns ----------------------------------


@pytest.mark.parametrize("level", ["suggest", "automatic"])
async def test_on_a_mandatory_failure_stops_the_order_for_a_person(level: str) -> None:
    world = _world(GR10, ADVISORY, INFO, qualification_checker=level)
    case = await world.one()
    assert (case.stage, case.state, case.reason) == (
        CHECKS_STAGE,
        "needs_person",
        "configured_check",
    )
    assert "No portable concentrator" in case.detail
    blocking = _open(world, case)
    assert len(blocking) == 1
    item = blocking[0]
    # The rule reference, the evidence and the recommended action are on the item.
    assert "Custom check 'Golden Rule 10' version 2" in item.detail
    assert "Evidence read: order.items" in item.detail
    assert "Recommended: Correct the order" in item.detail
    assert [c.key for c in item.choices] == [RECHECK, ACCEPT, "close"]
    assert finding_of(c.seen for c in item.choices) == GR10.key
    # The advisory one warns without stopping; information is only recorded.
    warning = _open(world, case, "configured_warning")
    assert len(warning) == 1 and [c.key for c in warning[0].choices] == [SEEN]
    run = case.configured_checks
    assert run is not None and run.act == "stop"
    assert {f.key for f in run.findings} == {GR10.key, ADVISORY.key, INFO.key}


async def test_an_advisory_failure_warns_and_an_automatic_order_stops_at_review() -> None:
    world = _world(ADVISORY)
    case = await world.one()
    # Medium confidence from the warning: Automatic stops at Review for a person.
    assert (case.stage, case.reason) == ("review", "ready_for_review")
    step = case.step(CHECKS_STAGE)
    assert step is not None and step.level == "medium" and "warn" in step.reason
    assert len(_open(world, case, "configured_warning")) == 1


async def test_every_check_passing_lets_the_order_go_on_at_high_confidence() -> None:
    world = _world(PASSED, INFO)
    case = await world.one()
    assert (case.stage, case.state) == ("done", "done")
    step = case.step(CHECKS_STAGE)
    assert step is not None and step.level == "high"
    assert "Configured checks: 1 check: every one passed." in world.said(case)


async def test_a_needs_review_mandatory_check_stops_too_and_names_what_to_fill_in() -> None:
    unknown = replace(GR10, outcome="needs_review", fields=("payer.class",))
    world = _world(unknown)
    case = await world.one()
    assert case.reason == "configured_check"
    (item,) = _open(world, case)
    assert "needs review" in item.detail and "Fill in payer.class" in item.detail


# ---- idempotence and resuming ----------------------------------------------------------------


async def test_running_again_never_raises_the_same_item_twice() -> None:
    world = _world(GR10, GR11, ADVISORY)
    case = await world.one()
    assert len(_open(world, case)) == 2 and len(_open(world, case, "configured_warning")) == 1
    # The order is run again (a pass, a re-check) while nothing changed.
    again = replace(world.case(case), state="running", reason=None)
    await world.store.save_case(again)
    case = await world.engine.advance(TENANT, case.id)
    assert case.reason == "configured_check"
    assert len(_open(world, case)) == 2 and len(_open(world, case, "configured_warning")) == 1
    assert _fake(world).calls == 2


async def test_fixed_check_again_resumes_once_the_rule_is_met() -> None:
    world = _world(GR10, GR11)
    case = await world.one()
    first = next(i for i in _open(world, case) if finding_of(c.seen for c in i.choices) == GR10.key)
    # Not fixed yet: the same finding is raised once more, the other is left as it was.
    case = await world.engine.resolve(TENANT, first.id, Resolution(RECHECK), by=USER)
    assert case.reason == "configured_check"
    assert sorted(finding_of(c.seen for c in i.choices) for i in _open(world, case)) == sorted(
        [GR10.key, GR11.key]
    )
    assert case.configured_checks is not None and case.configured_checks.by_person
    # The order was corrected: both pass now. Their items close and the order goes on.
    _fake(world).findings = (replace(GR10, outcome="pass"), replace(GR11, outcome="pass"))
    item = _open(world, case)[0]
    case = await world.engine.resolve(TENANT, item.id, Resolution(RECHECK), by=USER)
    assert (case.stage, case.state) == ("done", "done")
    assert not _open(world, case)
    assert len(_items(world, case, "configured_check", state="withdrawn")) == 1


async def test_accept_needs_a_reason_and_lets_the_order_go_on() -> None:
    world = _world(GR10)
    case = await world.one()
    (item,) = _open(world, case)
    with pytest.raises(ValidationError):
        await world.engine.resolve(TENANT, item.id, Resolution(ACCEPT), by=USER)
    case = await world.engine.resolve(
        TENANT, item.id, Resolution(ACCEPT, note="Contract amended for this patient"), by=USER
    )
    assert (case.stage, case.state) == ("done", "done")
    assert f"configured_ok:{GR10.key}" in case.marks
    run = case.configured_checks
    assert run is not None and run.accepted == (GR10.key,) and not run.blocking
    step = case.step(CHECKS_STAGE)
    assert step is not None and step.level == "confirmed"
    # The reason is kept as a sealed note on the case, not in the activity.
    assert not any("Contract amended" in line for line in world.said(case))


async def test_seen_on_an_advisory_item_moves_nothing() -> None:
    world = _world(GR10, ADVISORY)
    case = await world.one()
    (warning,) = _open(world, case, "configured_warning")
    after = await world.engine.resolve(TENANT, warning.id, Resolution(SEEN), by=USER)
    assert (after.stage, after.reason) == (CHECKS_STAGE, "configured_check")


async def test_switched_off_while_an_order_waits_its_items_close_and_it_goes_on() -> None:
    world = _world(GR10)
    case = await world.one()
    world.set_settings(configured_checks=False)
    (item,) = _open(world, case)
    case = await world.engine.resolve(TENANT, item.id, Resolution(RECHECK), by=USER)
    assert (case.stage, case.state) == ("done", "done")


# ---- the switch and the preview ------------------------------------------------------------


async def test_only_an_admin_switches_it_on_after_the_preview_and_the_settings_save_keeps_it() -> (
    None
):
    world = _world(GR10, on=False)
    desk = ConfiguredChecksDesk(world.store, world.engine)
    admin, member = Actor(USER, administrator=True), Actor(uuid4(), administrator=False)
    assert (await desk.view(TENANT)).on is False
    with pytest.raises(PermissionDeniedError):
        await desk.switch(TENANT, member, True, previewed=True)
    with pytest.raises(ValidationError):
        await desk.switch(TENANT, admin, True, previewed=False)
    assert (await desk.switch(TENANT, admin, True, previewed=True)).on is True
    # The general settings save never changes it, whatever the form sends.
    agent = world.store.agents[TENANT]
    await world.desk.save_settings(
        TENANT, admin, replace(agent.settings, configured_checks=False), agent.branch
    )
    assert world.store.agents[TENANT].settings.configured_checks is True
    # Switching off needs no preview.
    assert (await desk.switch(TENANT, admin, False, previewed=False)).on is False


async def test_the_preview_reads_the_last_orders_and_writes_nothing() -> None:
    world = _world(on=False)
    first = await world.one()
    world.later(minutes=5)
    other = (
        CPAP_FAX.replace("Testa Sampleton", "Avery Fixture")
        .replace("03/04/1957", "05/06/1961")
        .replace("010-0142", "010-0177")
        .replace("12 Example Street", "40 Sample Road")
        .replace("ZZT0001234", "ZZT0005678")
    )
    second = await world.one(other)
    _fake(world).findings = (GR10, ADVISORY)
    cases = dict(world.store.cases)
    items = dict(world.store.needs)
    said = list(world.store.log)
    desk = ConfiguredChecksDesk(world.store, world.engine)
    preview = await desk.preview(TENANT, 20)
    assert [o.case_number for o in preview.orders] == [second.number, first.number]
    assert preview.would_stop == 2 and preview.clean == 0 and preview.level == "automatic"
    assert [(key, n) for key, _label, _severity, n in preview.fired()] == [
        (GR10.key, 2),
        (ADVISORY.key, 2),
    ]
    # Nothing was written: no case, no item, no activity line.
    assert world.store.cases == cases and world.store.needs == items and world.store.log == said
    assert (await desk.preview(TENANT, 1)).orders[0].case_number == second.number
    assert clean_last(0) == 1 and clean_last(500) == 50


# ---- what the case page and Ready to review show ----------------------------------------------


async def test_the_run_is_kept_on_the_case_and_ready_to_review_shows_it_only_then() -> None:
    world = _world(GR10)
    case = await world.one()
    lines = clean_order(case, None)
    assert lines[-1].key == "configured" and lines[-1].state == "problem"
    plain = await World().one()
    assert "configured" not in [line.key for line in clean_order(plain, None)]
    run = case.configured_checks
    assert run is not None and run_from(run_json(run)) == run


# ---- the domain -------------------------------------------------------------------------------


def test_decide_respects_severity_level_and_acceptance() -> None:
    findings = (GR10, ADVISORY, INFO, PASSED)
    assert decide(findings, "shadow").act == "report"
    stop = decide(findings, "suggest")
    assert stop.act == "stop" and stop.blocking == (GR10,) and stop.warnings == (ADVISORY,)
    accepted = decide(findings, "automatic", {f"configured_ok:{GR10.key}"})
    assert accepted.act == "go" and accepted.accepted == (GR10,)


def test_item_words_carry_the_rule_the_evidence_and_the_action() -> None:
    words = item_words(GR11)
    assert words.startswith("A tank or a concentrator, not both: fail (mandatory check).")
    assert "Rule: Custom check 'Golden Rule 11' version 1." in words
    assert "Found: 2 items counted, at most 1." in words
    assert "Evidence read: order.items." in words
    assert len(item_words(replace(GR11, detail="x" * 2000))) == 1000
    run = ConfiguredRun(datetime(2026, 12, 9, tzinfo=UTC), "suggest", "stop", (GR10, ADVISORY))
    assert run.summary == "2 checks: 1 mandatory stops the order, 1 advisory warns."
