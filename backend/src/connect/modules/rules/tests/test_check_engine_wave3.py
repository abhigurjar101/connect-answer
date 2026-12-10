"""Wave 3 of the check engine (master prompt v4, sections 4B, 5 and 7B): one result
vocabulary, check runs with pinned versions, re-evaluation that only reports, event and
schedule triggers, the full check definition, plan and branch scope, templates, select all
eligible, dependencies, impact, a custom check from words, policy checks as review only,
conflicts at approval, restore, roll back and end dates, and what applies. All names, codes
and people are invented."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest

from connect.modules.rules.application.checks import CheckStudioService
from connect.modules.rules.application.runs import CheckRunService
from connect.modules.rules.application.service import RuleService
from connect.modules.rules.application.words import ModelCheckWriter
from connect.modules.rules.domain.approval import (
    COMPARISONS,
    conflicts_of,
    every_conflict,
)
from connect.modules.rules.domain.catalog import BY_KEY, CATALOG, mandatory_order_checks
from connect.modules.rules.domain.custom import (
    CUSTOM_RULE_KIND,
    FIELDS,
    clean_custom_check,
    runs_on_event,
    runs_on_schedule,
)
from connect.modules.rules.domain.definitions import catalog_definition, custom_definition
from connect.modules.rules.domain.dependencies import (
    STARTER_DEPENDENCIES,
    dependencies_of,
    dependency_notes,
    dependents_of,
)
from connect.modules.rules.domain.effective import OrderScope
from connect.modules.rules.domain.results import ENGINE_WORDS, RESULTS, result_of
from connect.modules.rules.domain.rules import Actor, RuleKind, current_versions
from connect.modules.rules.domain.runs import RunLine, affected, trends
from connect.modules.rules.domain.stages import StageFacts
from connect.modules.rules.domain.studio import clean_scope
from connect.modules.rules.domain.templates import NEEDS_REVIEW, TEMPLATES, known_suggestions
from connect.modules.rules.infrastructure.local_writer import LocalCheckWriter
from connect.modules.rules.tests.checks_fakes import (
    CLAIM_SCRUB_KIND,
    PAYER_CHECKS_KIND,
    FakeAudit,
    FakeOrders,
    FakeQueue,
    MemoryOrderChecks,
    MemoryScrub,
    MemoryStudioStore,
    _any,  # pyright: ignore[reportPrivateUsage]
)
from connect.modules.rules.tests.fakes import MemoryRuleStore
from connect.modules.rules.tests.run_fakes import (
    FakeChecking,
    FakeFailures,
    FakeInbox,
    FakePolicies,
    FakeWriter,
    MemoryRunStore,
    ScriptedModel,
)
from connect.platform.common.errors import ConflictError, ValidationError

TENANT = UUID("11111111-1111-4111-8111-111111111111")
USER = UUID("33333333-3333-4333-8333-333333333333")
ORDER = UUID("55555555-5555-4555-8555-555555555555")
OTHER = UUID("66666666-6666-4666-8666-666666666666")
NOW = datetime(2026, 12, 7, 9, tzinfo=UTC)
PERSON = Actor.person(USER)

POLICY_KIND = RuleKind(
    owner="knowledge",
    key="policy_checks",
    label="Policy checks",
    scope_keys=("payer_id", "hcpcs", "jurisdiction"),
    validate=_any,
)
"""Stands in for the knowledge module's kind (rules imports no other module)."""

ORDER_CHECK = next(c for c in CATALOG if c.impl.kind == "order_check" and c.impl.available)


def _scope(order_id: UUID, payer: str, **extra: Any) -> OrderScope:
    return OrderScope(
        order_id=str(order_id),
        order_type="RENT",
        payer_id=payer,
        hcpcs=("E0601",),
        self_pay=False,
        status="open",
        **extra,
    )


class Rig:
    def __init__(self) -> None:
        self.inbox = FakeInbox()
        self.rules = RuleService(
            MemoryRuleStore(),
            (CUSTOM_RULE_KIND, PAYER_CHECKS_KIND, CLAIM_SCRUB_KIND, POLICY_KIND),
            now=lambda: NOW,
            inbox=self.inbox,
        )
        self.facts = FakeOrders()
        self.facts.scopes[ORDER] = _scope(ORDER, "P1", plan_id="GOLD1", branch_id="north")
        self.facts.scopes[OTHER] = _scope(OTHER, "P2")
        for order in (ORDER, OTHER):
            self.facts.facts[order] = StageFacts(order_status="open", has_items=True)
        self.store = MemoryStudioStore()
        self.studio = CheckStudioService(
            self.store,
            self.rules,
            orders=MemoryOrderChecks(),
            scrub=MemoryScrub(),
            facts=self.facts,
            queue=FakeQueue(),
            audit=FakeAudit(),
            levels=self.store,
            now=lambda: NOW,
            writer=LocalCheckWriter(),
        )
        self.checking = FakeChecking()
        self.policies = FakePolicies()
        self.failures = FakeFailures()
        self.runs_store = MemoryRunStore()
        self.runs = CheckRunService(
            self.runs_store,
            self.studio,
            self.rules,
            self.checking,
            policies=self.policies,
            failures=self.failures,
            now=lambda: NOW,
        )

    async def custom(self, body: dict[str, Any], scope: dict[str, str] | None = None) -> Any:
        made = await self.studio.draft_custom(TENANT, USER, body, scope or {})
        return await self.rules.approve(TENANT, PERSON, made.id)


def _line(key: str, result: str, severity: str = "warning") -> RunLine:
    own = {"pass": "passed", "fail": "failed", "review": "needs_review"}.get(result, result)
    return RunLine(key, key, "order_check", result, severity, own)  # type: ignore[arg-type]


# ---- C0419: one result vocabulary ---------------------------------------------------------


def test_every_engine_maps_its_own_words_to_one_vocabulary_without_changing_them() -> None:
    assert RESULTS == ("pass", "fail", "review", "not_applicable", "not_run")
    for engine, words in ENGINE_WORDS.items():
        for word, shared in words.items():
            assert result_of(engine, word) == shared
            assert shared in RESULTS
    assert result_of("order_check", "passed") == "pass"
    assert result_of("order_check", "skipped") == "not_applicable"
    assert result_of("order_check", "failed", "not connected") == "not_run"
    assert result_of("order_check", "failed", "the policy is missing") == "fail"
    assert result_of("intake", "needs_review") == "review"
    assert result_of("policy", "unknown") == "review"
    assert result_of("scrub", "off") == "not_run"
    with pytest.raises(ValidationError):
        result_of("order_check", "maybe")


# ---- C0151 / C0128: runs keep the versions in force ----------------------------------------


async def test_a_run_keeps_rule_set_setting_fee_and_route_versions() -> None:
    rig = Rig()
    lines = [_line(ORDER_CHECK.impl.key, "fail", "error")]
    run = await rig.runs.record(TENANT, ORDER, "completion", lines, status="done", by=USER)
    assert run.pins.rule_sets[0].version == 2
    assert run.pins.settings["order_checks"].startswith("every type@")
    assert run.pins.fee["contract_version"] == "3"
    assert run.pins.route == {"id": "route-1", "version": "4"}
    claim = await rig.runs.record(TENANT, ORDER, "claim", (), claim_id=uuid4())
    assert claim.trigger == "claim" and claim.pins.fee["fee_schedule_id"] == "fee-1"
    kept = await rig.runs.order_runs(TENANT, ORDER)
    assert {r.trigger for r in kept} == {"completion", "claim"}
    assert run.counts["fail"] == 1


# ---- C0152 / C0253: re-evaluation reports only ---------------------------------------------


async def test_reevaluation_lists_what_fails_now_and_changes_no_order() -> None:
    rig = Rig()
    rig.checking.by_order[ORDER] = [_line("a_check", "fail", "error"), _line("b", "review")]
    rig.checking.by_order[OTHER] = [_line("a_check", "fail", "error")]
    before = dict(rig.facts.scopes)
    job = await rig.runs.reevaluate(
        TENANT, USER, reason="payer P1 rules changed", scope={"payer_id": "P1"}
    )
    assert job.state == "done"
    assert job.scanned == 1
    assert [o.order_id for o in job.orders] == [ORDER]
    assert job.orders[0].blocking == ("a_check",)
    assert job.orders[0].review == ("b",)
    assert rig.facts.scopes == before
    assert OTHER not in rig.checking.read
    runs = await rig.runs.order_runs(TENANT, ORDER)
    assert runs[0].trigger == "reevaluation" and runs[0].reevaluation_id == job.id
    assert (await rig.runs.reevaluation(TENANT, job.id)).orders == job.orders
    assert [j.id for j in await rig.runs.reevaluations(TENANT)] == [job.id]
    assert rig.store.history[-1].action == "reevaluated"


async def test_a_rule_set_change_reevaluates_the_orders_of_its_scope() -> None:
    rig = Rig()
    made = await rig.rules.draft(
        TENANT, PERSON, "orders", "payer_checks", {"payer_id": "P2"}, {"statuses": {}}
    )
    rig.checking.by_order[OTHER] = [_line("a_check", "fail")]
    job = await rig.runs.reevaluate(TENANT, USER, reason="", rule_set_id=made.id)
    assert job.scope == {"payer_id": "P2"} and job.scanned == 1
    assert job.reason == "a rule or setting changed"


def test_an_order_is_touched_only_when_every_key_of_the_change_fits() -> None:
    order = _scope(ORDER, "P1", plan_id="GOLD1", branch_id="North")
    assert affected({}, order)
    assert affected({"payer_id": "P1", "hcpcs": "e0601", "branch_id": "north"}, order)
    assert not affected({"plan_id": "SILVER"}, order)
    assert not affected({"payer_id": "P2"}, order)


# ---- C0149: event and schedule triggers ----------------------------------------------------


def _signed_check(**extra: Any) -> dict[str, Any]:
    return {
        "key": "signed_recently",
        "label": "Signed within 30 days of the order",
        "stage": 3,
        "block": {
            "type": "date_compare",
            "left": "intake.signed_date",
            "op": "within_days",
            "right": "order.order_date",
            "days": 30,
        },
        **extra,
    }


def test_triggers_time_limit_and_retries_are_optional_and_checked() -> None:
    plain = clean_custom_check(_signed_check())
    assert "triggers" not in plain and "timeout_seconds" not in plain
    body = clean_custom_check(
        _signed_check(
            triggers=[{"event": "order_moved"}, {"schedule": "weekly"}],
            timeout_seconds=20,
            retry=1,
            escalate=True,
        )
    )
    assert runs_on_event(body, "order_moved") and runs_on_schedule(body, "weekly")
    assert not runs_on_event(body, "claim_ready")
    with pytest.raises(ValidationError):
        clean_custom_check(_signed_check(triggers=[{"event": "every_minute"}]))
    with pytest.raises(ValidationError):
        clean_custom_check(_signed_check(timeout_seconds=9999))


async def test_an_event_runs_its_checks_keeps_a_run_and_escalates_once() -> None:
    rig = Rig()
    await rig.custom(_signed_check(triggers=[{"event": "order_moved"}], escalate=True))
    rig.facts.field_values[ORDER] = {
        "intake.signed_date": date(2026, 1, 1),
        "order.order_date": date(2026, 12, 1),
    }
    run = await rig.runs.on_event(TENANT, ORDER, "order_moved")
    assert run is not None and run.trigger == "event" and run.lines[0].result == "fail"
    assert len(rig.failures.raised) == 1
    await rig.runs.on_event(TENANT, ORDER, "order_moved")
    assert len(rig.failures.raised) == 1
    assert await rig.runs.on_event(TENANT, ORDER, "claim_ready") is None


async def test_a_schedule_runs_over_open_orders_and_records_for_review() -> None:
    rig = Rig()
    await rig.custom(_signed_check(triggers=[{"schedule": "weekly"}]), {"payer_id": "P1"})
    assert await rig.runs.run_schedule(TENANT, "daily") == 0
    assert await rig.runs.run_schedule(TENANT, "weekly") == 1
    monday = date(2026, 12, 7)
    assert monday.weekday() == 0
    assert await rig.runs.scheduled(TENANT, monday) == 1
    assert await rig.runs.scheduled(TENANT, monday + timedelta(days=1)) == 0
    assert not rig.failures.raised


# ---- C0147: the full definition ---------------------------------------------------------


def test_every_catalog_check_has_a_full_definition() -> None:
    for check in CATALOG:
        found = catalog_definition(check)
        assert found.key == check.key
        assert found.output_schema["required"] == ["key", "result"]
        assert found.version and found.action and found.escalation
        assert set(found.permissions) == {"see", "change", "approve"}
        assert found.executable == check.impl.available


def test_a_custom_definition_comes_from_its_body() -> None:
    body = clean_custom_check(
        _signed_check(triggers=[{"event": "claim_ready"}], timeout_seconds=15, escalate=True)
    )
    found = custom_definition(body, {"check": "signed_recently", "payer_id": "P1"}, 3)
    assert found.version == "v3"
    assert ("event", "claim_ready") in [(t.kind, t.value) for t in found.triggers]
    assert found.timeout_seconds == 15 and "Needs you" in found.escalation
    assert found.applicability == "orders of payer_id P1"


# ---- C0148 / C0169: plan, contract and branch scope ------------------------------------------


async def test_a_custom_check_for_a_plan_or_branch_fits_only_those_orders() -> None:
    rig = Rig()
    await rig.custom(_signed_check(), {"plan_id": "gold 1"})
    fits = await rig.studio.custom_fitting(TENANT, rig.facts.scopes[ORDER])
    assert [s.scope.get("plan_id") for s in fits] == ["GOLD1"]
    assert not await rig.studio.custom_fitting(TENANT, rig.facts.scopes[OTHER])
    other = _signed_check(key="branch_check")
    await rig.custom(other, {"branch_id": "NORTH"})
    keys = {s.body["key"] for s in await rig.studio.custom_fitting(TENANT, rig.facts.scopes[ORDER])}
    assert keys == {"signed_recently", "branch_check"}


# ---- C0150 / C0155: templates, eligible, dependencies, impact, monitoring ----------------------


def test_templates_cover_each_product_line_and_their_checks_are_known() -> None:
    assert {t.key for t in TEMPLATES} == {
        "cgm",
        "cpap_bipap",
        "oxygen",
        "mobility",
        "beds",
        "enteral",
        "resupply",
        "replacement_repair",
        "recertification",
        "general_dme",
    }
    for template in TEMPLATES:
        assert known_suggestions(template) == template.suggested
        for body in template.custom:
            cleaned = clean_custom_check(body)
            assert cleaned["severity"] == "warning"
            assert str(cleaned["description"]).startswith(NEEDS_REVIEW)


async def test_applying_a_template_writes_drafts_that_need_review() -> None:
    rig = Rig()
    applied = await rig.studio.apply_template(TENANT, USER, "cpap_bipap", {"payer_id": "P1"})
    assert applied.drafts and all(d.state == "draft" for d in applied.drafts)
    assert all(str(d.body["description"]).startswith(NEEDS_REVIEW) for d in applied.drafts)
    assert not await rig.rules.current(TENANT, "rules", "custom_check")
    assert rig.store.history[-1].action == "template"
    with pytest.raises(Exception, match="template"):
        await rig.studio.apply_template(TENANT, USER, "no_such_line", {})


async def test_select_all_eligible_sets_only_what_may_be_set() -> None:
    rig = Rig()
    process = next(c for c in CATALOG if c.impl.kind == "process")
    lines = await rig.studio.eligible(
        TENANT, [ORDER_CHECK.key, process.key], clean_scope("all"), "warning"
    )
    by_key = {line.key: line for line in lines}
    assert not by_key[process.key].done
    assert by_key[process.key].message


def test_dependencies_are_advice_and_point_at_known_checks() -> None:
    for key, needs in STARTER_DEPENDENCIES.items():
        assert key in BY_KEY and all(n in BY_KEY for n in needs)
    check = BY_KEY["s3.signature"]
    assert "s3.prescription_exists" in dependencies_of(check)
    assert "s3.signature" in dependents_of("s3.prescription_exists")
    notes = dependency_notes(check, "warning", {"s3.prescription_exists": "off"})
    assert notes and all(isinstance(n, str) for n in notes)


async def test_impact_shows_orders_a_level_would_stop_or_release() -> None:
    rig = Rig()
    rig.checking.by_order[ORDER] = [_line(ORDER_CHECK.impl.key, "fail", "warning")]
    rig.checking.by_order[OTHER] = [_line(ORDER_CHECK.impl.key, "fail", "error")]
    up = await rig.runs.impact(TENANT, ORDER_CHECK.key, clean_scope("all"), "error")
    assert up.would_stop == (ORDER,) and up.scanned == 2
    down = await rig.runs.impact(TENANT, ORDER_CHECK.key, clean_scope("all"), "warning")
    assert down.would_release == (OTHER,)
    payer = await rig.runs.impact(
        TENANT, ORDER_CHECK.key, clean_scope("payer", payer_id="P1"), "error"
    )
    assert payer.scanned == 1


async def test_monitoring_counts_results_per_check() -> None:
    rig = Rig()
    await rig.runs.record(TENANT, ORDER, "request", [_line("a", "fail"), _line("b", "pass")])
    await rig.runs.record(TENANT, OTHER, "request", [_line("a", "pass")])
    found, count = await rig.runs.monitoring(TENANT, 30)
    assert count == 2
    assert found[0].key == "a" and found[0].fail_rate == 0.5
    assert trends([]) == []


# ---- C0146: a custom check from words -------------------------------------------------------


async def test_words_become_a_draft_from_the_blocks_only() -> None:
    rig = Rig()
    found = await rig.studio.draft_from_words(
        TENANT, USER, "The prescription is signed within 30 days of the order date", {}
    )
    assert found.rule_set is not None and found.rule_set.state == "draft"
    assert found.body["block"]["type"] == "date_compare"
    assert found.writer == "local"
    code = FakeWriter(
        {"key": "run_code", "label": "x", "stage": 3, "block": {"type": "python", "code": "1"}}
    )
    refused = await rig.studio.draft_from_words(
        TENANT, USER, "Run this code on every order please", {}, writer=code
    )
    assert refused.rule_set is None and refused.problem
    drafts, _ = await rig.rules.page(TENANT, owner="rules", kind="custom_check")
    assert len(drafts) == 1


async def test_the_model_writer_sends_only_words_and_field_names() -> None:
    model = ScriptedModel({"key": "k", "label": "K", "stage": 3})
    writer = ModelCheckWriter(model)  # type: ignore[arg-type]
    answer = await writer.write("The order has a prescriber NPI", FIELDS)
    assert answer["key"] == "k"
    assert "order.prescriber_npi" in model.sent[0]


# ---- C0404 / C0407: policy checks review only, and their conflicts ---------------------------


async def test_approved_policy_checks_are_judged_as_review_only_lines() -> None:
    rig = Rig()
    rig.policies.verdict = "fail"
    await rig.rules.approve_now(
        TENANT,
        PERSON,
        "knowledge",
        "policy_checks",
        {"payer_id": "P1"},
        {"requirements": []},
        name="Sample PAP policy",
    )
    rig.checking.by_order[ORDER] = [_line("a", "pass")]
    lines = await rig.runs.current_lines(TENANT, ORDER)
    policy = [line for line in lines if line.engine == "policy"]
    assert len(policy) == 1 and policy[0].result == "fail"
    assert policy[0].severity == "information"
    assert not await rig.runs.policy_results(TENANT, OTHER)


def _policy(fact: str, op: str, value: object, severity: str = "block") -> dict[str, Any]:
    return {
        "source": {"title": "Sample policy"},
        "requirements": [{"fact": fact, "operator": op, "value": value, "severity": severity}],
    }


async def test_two_approved_policy_sets_that_disagree_are_listed() -> None:
    rig = Rig()
    await rig.rules.approve_now(
        TENANT,
        PERSON,
        "knowledge",
        "policy_checks",
        {"payer_id": "P1"},
        _policy("ahi", "at_least", 15),
    )
    await rig.rules.approve_now(
        TENANT,
        PERSON,
        "knowledge",
        "policy_checks",
        {"hcpcs": "E0601"},
        _policy("ahi", "at_least", 5),
    )
    found = await rig.rules.conflicts(TENANT, "knowledge", "policy_checks")
    kinds = {c.kind for c in found}
    assert "disagrees" in kinds
    preview = await rig.runs.what_applies(TENANT, _scope(uuid4(), "P1"))
    assert len(preview.policies) == 2 and preview.conflicts


# ---- C0171 / C0172: loosening and conflicts at approval --------------------------------------


def _payer(severity: str, key: str = "contact_present") -> dict[str, Any]:
    return {"statuses": {"done": [{"key": key, "severity": severity}]}}


async def test_a_specific_set_that_loosens_a_broader_one_is_flagged_on_approval() -> None:
    rig = Rig()
    await rig.rules.approve_now(
        TENANT, PERSON, "orders", "payer_checks", {"payer_id": "P1"}, _payer("error")
    )
    draft = await rig.rules.draft(
        TENANT,
        PERSON,
        "orders",
        "payer_checks",
        {"payer_id": "P1", "order_type": "RENT"},
        _payer("warning"),
    )
    preview = await rig.rules.conflicts_for(TENANT, draft.id)
    assert [c.kind for c in preview] == ["loosens"]
    approved, found = await rig.rules.approve_and_check(TENANT, PERSON, draft.id)
    assert approved.state == "approved"
    assert [c.kind for c in found] == ["loosens"]
    assert len(rig.inbox.raised) == 1


def test_a_mandatory_check_lowered_and_a_tie_are_conflicts() -> None:
    mandatory = sorted(mandatory_order_checks())[0]
    rig_kind = PAYER_CHECKS_KIND
    from connect.modules.rules.domain.rules import RuleSet

    def made(scope: dict[str, str], body: dict[str, Any]) -> RuleSet:
        return RuleSet(
            id=uuid4(),
            tenant_id=TENANT,
            owner="orders",
            kind="payer_checks",
            scope=scope,
            version=1,
            name="",
            state="approved",
            body=body,
            created_at=NOW,
            updated_at=NOW,
            effective_from=NOW.date(),
            approved_at=NOW,
        )

    lowered = made({"payer_id": "P1"}, _payer("warning", mandatory))
    found = conflicts_of(rig_kind, lowered, [], COMPARISONS[("orders", "payer_checks")])
    assert [c.kind for c in found] == ["mandatory_lowered"]
    one = made({"payer_id": "P1"}, _payer("error"))
    two = made({"order_type": "RENT"}, _payer("error"))
    ties = every_conflict(rig_kind, [one, two])
    assert [c.kind for c in ties] == ["tie"]


# ---- C0164 / C0850: restore, roll back, end dates -------------------------------------------


async def test_restore_rollback_and_end_date() -> None:
    rig = Rig()
    first = await rig.rules.approve_now(
        TENANT, PERSON, "billing", "claim_scrub", {"payer_id": "P1"}, {"checks": {"a": "error"}}
    )
    second = await rig.rules.approve_now(
        TENANT, PERSON, "billing", "claim_scrub", {"payer_id": "P1"}, {"checks": {"a": "warning"}}
    )
    back = await rig.rules.rollback(TENANT, PERSON, second.id)
    assert back.state == "draft" and back.version == 3 and back.body == first.body
    current = await rig.rules.current(TENANT, "billing", "claim_scrub")
    assert [s.id for s in current] == [second.id]
    again = await rig.rules.restore(TENANT, PERSON, first.id)
    assert again.state == "draft" and again.body == first.body
    ended = await rig.rules.end(TENANT, PERSON, second.id, NOW.date() + timedelta(days=5))
    assert ended.effective_to == NOW.date() + timedelta(days=5)
    later = current_versions([ended], NOW.date() + timedelta(days=6))
    assert not later
    with pytest.raises(ValidationError):
        await rig.rules.end(TENANT, PERSON, second.id, NOW.date() - timedelta(days=1))
    with pytest.raises(ConflictError):
        await rig.rules.end(TENANT, PERSON, back.id, NOW.date())
    history = [line.action for line in await rig.rules.history(TENANT, second.id)]
    assert "ended" in history


# ---- C0589: what applies --------------------------------------------------------------------


async def test_what_applies_before_an_order_exists() -> None:
    rig = Rig()
    await rig.custom(_signed_check(), {"payer_id": "P1"})
    preview = await rig.runs.what_applies(TENANT, _scope(uuid4(), "P1"))
    assert [s.body["key"] for s in preview.custom] == ["signed_recently"]
    assert preview.checks
    none = await rig.runs.what_applies(TENANT, _scope(uuid4(), "P9"))
    assert not none.custom
    with pytest.raises(ValidationError):
        await rig.runs.what_applies(
            TENANT,
            OrderScope(
                order_id="", order_type="", payer_id="", hcpcs=(), self_pay=True, status="open"
            ),
        )
