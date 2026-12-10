"""The Check Studio, the safety switches, the starter pack and an order's effective
configuration, against ports in memory. Covers the master prompt's acceptance tests that
belong here (14A): a payer override against the default, conflicting scopes, a mandatory
failure despite a high score (see `test_check_catalog.py`), an expired configuration, and
no sending during a simulation. All names and codes are invented."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

import pytest

from connect.modules.rules.application.checks import CheckStudioService
from connect.modules.rules.application.service import RuleService
from connect.modules.rules.domain.custom import CUSTOM_RULE_KIND
from connect.modules.rules.domain.effective import ConfigLine, OrderScope, Was
from connect.modules.rules.domain.rules import Actor
from connect.modules.rules.domain.stages import StageFacts
from connect.modules.rules.domain.studio import Switches, clean_scope
from connect.modules.rules.tests.checks_fakes import (
    CLAIM_SCRUB_KIND,
    PAYER_CHECKS_KIND,
    QUALIFICATION_KIND,
    SHARE_KIND,
    FakeAudit,
    FakeOrders,
    FakeQueue,
    MemoryOrderChecks,
    MemoryScrub,
    MemoryStudioStore,
)
from connect.modules.rules.tests.fakes import MemoryRuleStore
from connect.platform.common.errors import ConflictError, ValidationError

TENANT = UUID("11111111-1111-4111-8111-111111111111")
USER = UUID("33333333-3333-4333-8333-333333333333")
ORDER = UUID("55555555-5555-4555-8555-555555555555")
SECOND = UUID("55555555-5555-4555-8555-555555555556")
NOW = datetime(2026, 12, 6, 9, tzinfo=UTC)
PERSON = Actor.person(USER)
EVERY = clean_scope("all")


class Rig:
    def __init__(self, *, legacy: bool = False) -> None:
        self.store = MemoryStudioStore()
        self.rule_store = MemoryRuleStore()
        self.rules = RuleService(
            self.rule_store,
            (PAYER_CHECKS_KIND, CLAIM_SCRUB_KIND, QUALIFICATION_KIND, SHARE_KIND, CUSTOM_RULE_KIND),
            now=lambda: NOW,
        )
        self.orders = MemoryOrderChecks()
        self.scrub = MemoryScrub()
        self.facts = FakeOrders()
        self.queue = FakeQueue()
        self.audit = FakeAudit()
        self.facts.scopes[ORDER] = OrderScope(
            order_id=str(ORDER),
            order_type="RENT",
            payer_id="P1",
            hcpcs=("E0601",),
            self_pay=False,
            status="open",
        )
        self.facts.facts[ORDER] = StageFacts(order_status="open", has_items=True)
        # What orders' merge says with the lock on: the mandatory check runs as an error.
        self.facts.lines[ORDER] = [
            ConfigLine(
                "order_check", "authorization_present", "error", "mandatory lock", locked=True
            )
        ]
        if legacy:
            self.store.kept[TENANT] = Switches(
                tenant_id=TENANT, mandatory_lock=False, payer_adds=False, kept=True
            )
        self.studio = CheckStudioService(
            self.store,
            self.rules,
            orders=self.orders,
            scrub=self.scrub,
            facts=self.facts,
            queue=self.queue,
            audit=self.audit,
            now=lambda: NOW,
        )

    async def approved(
        self, owner: str, kind: str, scope: dict[str, str], body: dict[str, object]
    ) -> UUID:
        made = await self.rules.draft(TENANT, PERSON, owner, kind, scope, body)
        return (await self.rules.approve(TENANT, PERSON, made.id)).id


# ---- the safety switches ---------------------------------------------------------------


async def test_a_new_organization_has_both_switches_on_and_an_old_one_keeps_today() -> None:
    assert (await Rig().studio.switches(TENANT)).mandatory_lock
    old = await Rig(legacy=True).studio.switches(TENANT)
    assert not old.mandatory_lock and not old.payer_adds and old.kept


async def test_switching_on_needs_the_preview_and_is_audited() -> None:
    rig = Rig(legacy=True)
    rig.facts.scopes[SECOND] = rig.facts.scopes[ORDER]
    rig.facts.stops[SECOND] = ("authorization_present",)
    with pytest.raises(ValidationError):
        await rig.studio.set_switches(
            TENANT, USER, mandatory_lock=True, payer_adds=False, previewed=None
        )
    preview = await rig.studio.preview_switches(TENANT, mandatory_lock=True, payer_adds=False)
    assert [a.order_id for a in preview.affected] == [SECOND] and preview.scanned == 2
    with pytest.raises(ConflictError):
        await rig.studio.set_switches(
            TENANT, USER, mandatory_lock=True, payer_adds=False, previewed=0
        )
    saved = await rig.studio.set_switches(
        TENANT, USER, mandatory_lock=True, payer_adds=False, previewed=1
    )
    assert saved.mandatory_lock and not saved.payer_adds
    assert [e.action for e in rig.audit.entries] == ["rules.checks.safety_switched"]
    assert rig.audit.entries[0].detail["was_lock"] is False
    assert rig.store.history[-1].action == "switched"


# ---- the Studio ------------------------------------------------------------------------


async def test_the_studio_writes_the_existing_order_check_settings() -> None:
    rig = Rig()
    await rig.studio.set_check(TENANT, USER, "s2.hcpcs", EVERY, "error")
    await rig.studio.set_check(
        TENANT, USER, "s6.schedule", clean_scope("order_type", order_type="RENT"), "warning"
    )
    assert rig.orders.rows[("", "done")] == (("items_present", "error", ()),)
    assert rig.orders.rows[("RENT", "done")] == (("delivery_scheduled", "warning", ()),)
    await rig.studio.set_check(TENANT, USER, "s2.hcpcs", EVERY, "off")
    assert rig.orders.rows[("", "done")] == ()
    rows = await rig.studio.catalog(TENANT, text="delivery scheduled")
    assert rows[0].scoped == 1


async def test_a_locked_mandatory_check_cannot_be_lowered_unless_the_lock_is_off() -> None:
    rig = Rig()
    for key in ("s5.auth_resolved", "s4.auth_status"):
        with pytest.raises(ConflictError):
            await rig.studio.set_check(TENANT, USER, key, EVERY, "warning")
    await rig.studio.set_check(TENANT, USER, "s5.auth_resolved", EVERY, "error")
    # Another status than completion is not locked.
    await rig.studio.set_check(
        TENANT, USER, "s5.auth_resolved", clean_scope("all", status="on_hold"), "warning"
    )
    legacy = Rig(legacy=True)
    await legacy.studio.set_check(TENANT, USER, "s5.auth_resolved", EVERY, "warning")
    assert legacy.orders.rows[("", "done")] == (("authorization_present", "warning", ()),)


async def test_a_payer_scope_is_a_draft_for_the_approver_and_an_item_code_is_kept_here() -> None:
    rig = Rig()
    result = await rig.studio.set_check(
        TENANT,
        USER,
        "s3.medicare_ordering_enrollment",
        clean_scope("payer", payer_id="P1"),
        "error",
    )
    assert result.rule_set_id is not None
    draft = await rig.rules.existing(TENANT, result.rule_set_id)
    assert draft.state == "draft" and draft.scope == {"payer_id": "P1"}
    assert draft.body == {
        "statuses": {"done": [{"key": "prescriber_pecos", "severity": "error", "kinds": []}]}
    }
    await rig.studio.set_check(
        TENANT,
        USER,
        "s3.diagnosis_product_compatibility",
        clean_scope("hcpcs", hcpcs="e0601"),
        "warning",
    )
    [choice] = await rig.store.choices(TENANT)
    assert (choice.hcpcs, choice.order_check, choice.severity) == (
        "E0601",
        "diagnoses_allowed",
        "warning",
    )


async def test_claim_checks_go_to_billing_settings_or_a_payer_draft() -> None:
    rig = Rig()
    await rig.studio.set_check(TENANT, USER, "s7.modifiers", EVERY, "error")
    assert rig.scrub.checks == {"rental_modifier": "error"}
    with pytest.raises(ValidationError):
        await rig.studio.set_check(
            TENANT, USER, "s7.modifiers", clean_scope("order_type", order_type="RENT"), "error"
        )
    with pytest.raises(ValidationError):
        await rig.studio.set_check(TENANT, USER, "s7.modifiers", EVERY, "information")
    made = await rig.studio.set_check(
        TENANT, USER, "s7.modifiers", clean_scope("payer", payer_id="P1"), "off"
    )
    assert made.rule_set_id is not None


async def test_built_in_and_missing_checks_are_shown_only() -> None:
    rig = Rig()
    with pytest.raises(ValidationError):
        await rig.studio.set_check(TENANT, USER, "s1.document_type", EVERY, "error")
    with pytest.raises(ValidationError):
        await rig.studio.set_check(TENANT, USER, "s2.duplicate_patients", EVERY, "warning")


async def test_clone_copies_a_setting_to_another_scope() -> None:
    rig = Rig()
    await rig.studio.set_check(TENANT, USER, "s2.hcpcs", EVERY, "warning")
    await rig.studio.clone(
        TENANT, USER, "s2.hcpcs", EVERY, clean_scope("order_type", order_type="RENT")
    )
    assert rig.orders.rows[("RENT", "done")] == (("items_present", "warning", ()),)
    assert rig.store.history[-1].action == "cloned"


async def test_the_starter_pack_is_a_draft_until_the_approver_reviews_it() -> None:
    rig = Rig()
    assert (await rig.studio.switches(TENANT)).starter == "needs_review"
    with pytest.raises(ConflictError):
        await rig.studio.restore(TENANT, USER, "s2.hcpcs")
    changes = await rig.studio.starter_preview(TENANT)
    assert ("s5.auth_resolved", "authorization_present", "error") in changes
    assert all(sev == "warning" for key, _, sev in changes if key != "s5.auth_resolved")
    assert not rig.orders.rows
    saved = await rig.studio.review_starter(TENANT, USER, apply=True)
    assert saved.starter == "reviewed" and saved.reviewed_by == USER
    applied = dict((k, s) for k, s, _ in rig.orders.rows[("", "done")])
    assert applied["authorization_present"] == "error" and applied["items_present"] == "warning"
    assert "documents_present" not in applied
    assert rig.audit.entries[-1].action == "rules.checks.starter_reviewed"
    await rig.studio.set_check(TENANT, USER, "s2.hcpcs", EVERY, "error")
    await rig.studio.restore(TENANT, USER, "s2.hcpcs")
    assert dict((k, s) for k, s, _ in rig.orders.rows[("", "done")])["items_present"] == "warning"


# ---- an order's effective configuration ------------------------------------------------


async def test_a_payer_override_against_the_default_is_shown_with_its_source() -> None:
    rig = Rig()
    rig.facts.lines[ORDER] = [
        ConfigLine(
            "order_check", "policy_present", "warning", "payer", (Was("every order type", "error"),)
        ),
        ConfigLine("order_check", "items_present", "error", "every order type"),
    ]
    found = await rig.studio.effective(TENANT, ORDER)
    rows = {r.key: r for r in found.checks}
    active = rows["s3.active_coverage"]
    assert active.source == "payer" and active.severity == "warning" and not active.blocking
    assert active.overrode == (Was("every order type", "error"),)
    assert "replacing error from every order type" in active.why
    assert rows["s2.hcpcs"].blocking
    assert rows["s2.duplicate_patients"].why.startswith("not available yet")
    assert rows["s1.document_type"].severity == "built in"


async def test_conflicting_scopes_raise_one_needs_you_item() -> None:
    rig = Rig()
    await rig.approved("sample", "share", {"payer_id": "P1"}, {"x": 1})
    await rig.approved("sample", "share", {"order_type": "RENT"}, {"x": 2})
    await rig.approved("intake", "qualification_client", {"item_code": "E0601"}, {"r": 1})
    await rig.approved(
        "intake", "qualification_client", {"item_code": "E0601", "payer_id": "P1"}, {"r": 2}
    )
    found = await rig.studio.effective(TENANT, ORDER)
    ties = [c for c in found.conflicts if c.kind == "tie"]
    assert len(ties) == 1 and "Sample share" in ties[0].summary
    qualification = next(r for r in found.rules if r.kind == "qualification_client")
    # More specific wins, the general one is shown as overridden, not as a conflict.
    assert qualification.chosen is not None and qualification.chosen.scope == {
        "item_code": "E0601",
        "payer_id": "P1",
    }
    assert [r.scope for r in qualification.overridden] == [{"item_code": "E0601"}]
    assert found.raised == 1 and len(rig.queue.raised) == 1
    again = await rig.studio.effective(TENANT, ORDER)
    assert again.raised == 0 and len(rig.queue.raised) == 1


async def test_a_mandatory_check_not_blocking_with_the_lock_off_is_a_conflict() -> None:
    rig = Rig(legacy=True)
    rig.facts.lines[ORDER] = [
        ConfigLine("order_check", "authorization_present", "warning", "order type")
    ]
    found = await rig.studio.effective(TENANT, ORDER)
    kinds = {c.kind for c in found.conflicts}
    assert "mandatory_not_blocking" in kinds
    auth = next(r for r in found.checks if r.key == "s5.auth_resolved")
    assert "lock is off" in auth.why and not auth.blocking


async def test_an_expired_payer_configuration_is_listed_and_never_used() -> None:
    rig = Rig()
    old = await rig.approved("orders", "payer_checks", {"payer_id": "P1"}, {"statuses": {}})
    await rig.rules.retire(TENANT, PERSON, old, reason="the contract ended")
    found = await rig.studio.effective(TENANT, ORDER)
    payer = next(r for r in found.rules if r.kind == "payer_checks")
    assert payer.chosen is None and [e.id for e in payer.expired] == [str(old)]


async def test_a_custom_check_applies_only_once_approved() -> None:
    rig = Rig()
    rig.facts.field_values[ORDER] = {"order.item_quantity_total": 5.0}
    made = await rig.studio.draft_custom(
        TENANT,
        USER,
        {
            "key": "at_most_three",
            "label": "At most three units",
            "stage": 3,
            "severity": "warning",
            "block": {
                "type": "number_calc",
                "terms": ["order.item_quantity_total"],
                "compare": "at_most",
                "value": 3,
            },
        },
        {"hcpcs": "e0601"},
    )
    assert made.state == "draft" and made.scope == {"check": "at_most_three", "hcpcs": "E0601"}
    assert (await rig.studio.effective(TENANT, ORDER)).custom == ()
    await rig.rules.approve(TENANT, PERSON, made.id)
    [result] = (await rig.studio.effective(TENANT, ORDER)).custom
    assert result.outcome == "fail" and result.key == "at_most_three"
    copy = await rig.studio.clone_custom(TENANT, USER, made.id, "at_most_three_rent", "")
    assert copy.state == "draft" and copy.body["cloned_from"] == "at_most_three"


async def test_a_simulation_writes_raises_and_sends_nothing() -> None:
    rig = Rig()
    await rig.approved("sample", "share", {"payer_id": "P1"}, {"x": 1})
    draft = await rig.rules.draft(
        TENANT, PERSON, "sample", "share", {"payer_id": "P1", "order_type": "RENT"}, {"x": 9}
    )
    before_rows = dict(rig.rule_store.rows)
    found = await rig.studio.simulate(TENANT, ORDER, draft.id)
    assert found.changes and found.after is not None and found.after.chosen is not None
    assert found.after.chosen.id == str(draft.id)
    assert rig.queue.raised == [] and rig.audit.entries == [] and rig.store.history == []
    assert rig.rule_store.rows == before_rows
    assert (await rig.rules.existing(TENANT, draft.id)).state == "draft"
