"""Claim line narratives and modifier proposals (workstream 15): off by default and then
nothing changes; templates fill in only recorded facts and name what is missing; built-in
RR/NU/UE and rule-made KX/GA/GZ each come with a reason; a person accepts in `suggest`; only
`auto` applies, and only to a draft claim; the scrub warns; the claim file sends the accepted
narrative. All names, serials and numbers are invented."""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from typing import Any
from uuid import uuid4

import pytest

from connect.modules.billing.application.coding import ClaimCodingService
from connect.modules.billing.application.edi import EdiDetails
from connect.modules.billing.application.ports import ClaimLineNotes
from connect.modules.billing.domain.claims import Claim
from connect.modules.billing.domain.coding import (
    MODIFIER_RULES,
    NARRATIVE_RULES,
    CodingFacts,
    FoundEquipment,
    LineContext,
    clean_modifier_rules,
    clean_narrative_rules,
    denial_kind,
    parse_modifier_rules,
    parse_narrative_rules,
    propose,
    render,
    starter_modifiers,
    starter_narratives,
)
from connect.modules.billing.domain.orders import OrderLine
from connect.modules.billing.domain.scrub import BY_KEY
from connect.modules.billing.tests.coding_fakes import (
    KnownCodingRules,
    KnownHistory,
    MemoryCodingStore,
)
from connect.modules.billing.tests.fakes import TENANT, USER
from connect.modules.billing.tests.test_claims import TODAY, Rig
from connect.platform.common.errors import ConflictError, ValidationError

NARRATIVES: dict[str, Any] = {
    "templates": [
        {
            "key": "owned",
            "label": "Owned base equipment",
            "text": "PT OWNS {base_code} SN {base_serial} ACQ {base_acquired}",
            "when": {"situations": ["existing_owner"]},
        }
    ],
    "required": True,
}
MODIFIERS: dict[str, Any] = {
    "rules": [
        {
            "modifier": "KX",
            "reason": "Documentation recorded as met.",
            "when": {"facts": {"documentation_met": "yes"}},
        }
    ]
}


def line(**kw: Any) -> LineContext:
    base: dict[str, Any] = {"line_id": uuid4(), "number": 1, "code": "A7030"}
    base.update(kw)
    return LineContext(**base)


def owned(**kw: Any) -> CodingFacts:
    base: dict[str, Any] = {
        "tenant_id": TENANT,
        "order_id": uuid4(),
        "situation": "existing_owner",
        "base_code": "E0601",
        "base_serial": "SN-TEST-1",
        "base_acquired_on": date(2023, 4, 2),
    }
    base.update(kw)
    return CodingFacts(**base)


# ---- the domain ---------------------------------------------------------------------------


def test_a_template_fills_in_only_recorded_facts_and_names_the_missing_ones() -> None:
    rules = parse_narrative_rules(NARRATIVES)
    text = rules.templates[0].text
    assert render(text, line(facts=owned())) == ("PT OWNS E0601 SN SN-TEST-1 ACQ 04/02/2023", ())
    period = owned(base_acquired_on=None, base_acquired_period="about 2019")
    assert render(text, line(facts=period))[0].endswith("ACQ ABOUT 2019")
    assert render(text, line(facts=owned(base_serial=""))) == ("", ("base_serial",))
    # A situation the template is not for proposes nothing.
    found = propose(line(facts=owned(situation="new_setup")), rules, None)
    assert found.narrative is None and found.narrative_required


def test_built_in_modifiers_follow_the_line_and_rules_need_known_facts() -> None:
    assert [p.modifier for p in propose(line(price_type="RENT"), None, None).modifiers] == ["RR"]
    assert propose(line(price_type="RENT", modifiers=("KH",)), None, None).modifiers == ()
    new = propose(line(price_type="PUR", facts=owned(item_condition="new")), None, None)
    assert [p.modifier for p in new.modifiers] == ["NU"]
    unknown = propose(line(price_type="PUR"), None, None)
    assert unknown.modifiers == () and unknown.missing == ("item_condition",)
    rules = parse_modifier_rules(MODIFIERS)
    met = propose(line(facts=owned(documentation_met="yes")), None, rules)
    assert [(p.modifier, p.source, p.reason) for p in met.modifiers] == [
        ("KX", "rule", "Documentation recorded as met.")
    ]
    not_known = propose(line(facts=owned()), None, rules)
    assert not_known.modifiers == () and not_known.missing == ("documentation_met",)
    assert propose(line(facts=owned(documentation_met="no")), None, rules).modifiers == ()


def test_conflicting_modifiers_and_a_full_line_are_never_complete() -> None:
    both = parse_modifier_rules(
        {
            "rules": [
                {"modifier": "GA", "reason": "ABN on file."},
                {"modifier": "GZ", "reason": "No ABN."},
            ]
        }
    )
    found = propose(line(), None, both)
    assert all(not p.complete and "cannot sit with" in p.conflict for p in found.modifiers)
    full = propose(line(price_type="RENT", modifiers=("AA", "BB", "CC", "DD")), None, None)
    assert full.modifiers[0].conflict.startswith("the line already has 4")


def test_rule_bodies_are_checked_and_the_starters_are_valid_unreviewed_drafts() -> None:
    with pytest.raises(ValidationError, match="not a fact a template can use"):
        clean_narrative_rules({"templates": [{"key": "x", "label": "X", "text": "{dob}"}]})
    with pytest.raises(ValidationError, match="not a modifier"):
        clean_modifier_rules({"rules": [{"modifier": "KXX", "reason": "r"}]})
    with pytest.raises(ValidationError, match="not a fact a rule can test"):
        clean_modifier_rules(
            {"rules": [{"modifier": "KX", "reason": "r", "when": {"facts": {"x": "yes"}}}]}
        )
    assert clean_narrative_rules(starter_narratives())["starter"] is True
    assert clean_modifier_rules(starter_modifiers())["starter"] is True
    assert denial_kind("CO-4") == "modifier" and denial_kind("CO-16") == "narrative"
    assert denial_kind("CO-197") == ""
    assert BY_KEY["line_narrative"].severity == BY_KEY["line_modifiers"].severity == "warning"


# ---- the service, wired into claims -------------------------------------------------------


class CodingRig(Rig):
    def __init__(self) -> None:
        super().__init__()
        self.coding_store = MemoryCodingStore()
        self.coding_rules = KnownCodingRules()
        self.history = KnownHistory()
        self.coding = ClaimCodingService(
            self.coding_store,
            self.store,
            orders=self.orders,
            rules=self.coding_rules,
            fee_notes=None,
            history=self.history,
            work=self.work,
            now=lambda: self.clock,
        )
        self.claims._coding = self.coding  # pyright: ignore[reportPrivateUsage]

    async def claim(self, *, facts: CodingFacts | None = None, price_type: str = "RENT") -> Claim:
        await self.prices()
        self.policy()
        item = OrderLine(
            uuid4(), "E0601" if price_type == "RENT" else "A7030", price_type=price_type
        )
        order = self.order(item)
        if facts is not None:
            await self.coding_store.save_facts(replace(facts, order_id=order.id))
        await self.claims.charge_order(TENANT, order.id, by=USER)
        made = await self.claims.create_claims(TENANT, order.id, by=USER)
        return made[0]


async def test_off_by_default_nothing_is_proposed_checked_or_changed() -> None:
    rig = CodingRig()
    rig.coding_rules.approve(NARRATIVE_RULES, NARRATIVES)
    claim = await rig.claim(facts=owned(), price_type="PUR")
    assert (await rig.coding.settings(TENANT)).mode == "off"
    assert rig.coding_store.kept == []
    findings = await rig.claims.scrub(TENANT, claim.id)
    assert not [f for f in findings if f.key in ("line_narrative", "line_modifiers")]
    assert await rig.coding.line_narratives(TENANT, claim.id) == {}
    # The preview still reads, and writes nothing.
    view = await rig.coding.claim_view(TENANT, claim.id)
    assert view.mode == "off" and view.lines[0].proposals.narrative is not None
    assert rig.coding_store.kept == []


async def test_suggest_keeps_proposals_a_person_accepts_or_sets_aside() -> None:
    rig = CodingRig()
    await rig.coding.save_mode(TENANT, USER, "suggest")
    rig.coding_rules.approve(NARRATIVE_RULES, NARRATIVES)
    rig.coding_rules.approve(MODIFIER_RULES, MODIFIERS)
    claim = await rig.claim(
        facts=owned(documentation_met="yes", item_condition="new"), price_type="PUR"
    )
    kept = rig.coding_store.kept
    assert sorted((p.kind, p.modifier) for p in kept) == [
        ("modifier", "KX"),
        ("modifier", "NU"),
        ("narrative", ""),
    ]
    # Nothing on the line changed on its own.
    assert (await rig.store.lines(TENANT, claim.id))[0].modifiers == ()
    findings = await rig.claims.scrub(TENANT, claim.id)
    keys = sorted(f.key for f in findings if f.key.startswith("line_"))
    assert keys == ["line_modifiers", "line_modifiers", "line_narrative"]
    assert all(f.severity == "warning" for f in findings if f.key.startswith("line_"))

    by_modifier = {p.modifier: p for p in kept if p.kind == "modifier"}
    narrative = next(p for p in kept if p.kind == "narrative")
    await rig.coding.accept(TENANT, USER, claim.id, by_modifier["KX"].id)
    await rig.coding.accept(TENANT, USER, claim.id, narrative.id)
    with pytest.raises(ValidationError, match="say why"):
        await rig.coding.dismiss(TENANT, USER, claim.id, by_modifier["NU"].id, " ")
    await rig.coding.dismiss(TENANT, USER, claim.id, by_modifier["NU"].id, "Payer does not take NU")
    with pytest.raises(ConflictError, match="already decided"):
        await rig.coding.accept(TENANT, USER, claim.id, by_modifier["KX"].id)

    assert (await rig.store.lines(TENANT, claim.id))[0].modifiers == ("KX",)
    sent = await rig.coding.line_narratives(TENANT, claim.id)
    assert list(sent.values()) == ["PT OWNS E0601 SN SN-TEST-1 ACQ 04/02/2023"]
    findings = await rig.claims.scrub(TENANT, claim.id)
    assert not [f for f in findings if f.key.startswith("line_")]
    # Refreshing again proposes nothing new: decided proposals stay decided.
    await rig.coding.refresh(TENANT, claim.id, by=USER)
    assert len(rig.coding_store.kept) == 3


async def test_a_missing_fact_proposes_nothing_and_raises_one_task() -> None:
    rig = CodingRig()
    await rig.coding.save_mode(TENANT, USER, "suggest")
    rig.coding_rules.approve(NARRATIVE_RULES, NARRATIVES)
    claim = await rig.claim(facts=owned(base_serial=""), price_type="PUR")
    narrative = next(p for p in rig.coding_store.kept if p.kind == "narrative")
    assert narrative.narrative == "" and narrative.missing == ("base_serial",)
    with pytest.raises(ConflictError, match="not complete"):
        await rig.coding.accept(TENANT, USER, claim.id, narrative.id)
    assert [i[0] for i in rig.work.items] == ["billing_coding_facts"]
    findings = await rig.claims.scrub(TENANT, claim.id)
    detail = next(f.detail for f in findings if f.key == "line_narrative")
    assert "not recorded: base_serial" in detail
    await rig.coding.refresh(TENANT, claim.id, by=USER)
    assert len(rig.work.items) == 1


async def test_auto_applies_complete_proposals_to_a_draft_claim_only() -> None:
    rig = CodingRig()
    rig.coding_rules.approve(NARRATIVE_RULES, NARRATIVES)
    claim = await rig.claim(facts=owned(), price_type="PUR")
    preview = await rig.coding.preview_mode(TENANT, "auto")
    assert (preview.draft_claims, preview.would_change) == (1, 1)
    assert rig.coding_store.kept == []  # the preview wrote nothing
    await rig.coding.save_mode(TENANT, USER, "auto")
    result = await rig.claims.mark_ready(TENANT, USER, claim.id)
    applied = [p for p in rig.coding_store.kept if p.status == "applied"]
    assert [p.kind for p in applied] == ["narrative"] and applied[0].decided_how == "auto"
    assert await rig.coding.line_narratives(TENANT, claim.id)
    assert result.moved
    # A claim that is not a draft is never changed on its own.
    with pytest.raises(ConflictError, match="draft"):
        await rig.coding.clear_narrative(TENANT, USER, claim.id, result.view.lines[0].id)


async def test_order_preview_found_history_and_facts() -> None:
    rig = CodingRig()
    await rig.prices()
    order = rig.order(OrderLine(uuid4(), "A7030", price_type="PUR"))
    rig.history.found.append(FoundEquipment(uuid4(), "ORD-0", "E0601", "SN-OLD", TODAY))
    saved = await rig.coding.save_facts(
        TENANT, USER, owned(order_id=order.id, base_serial="  SN-OLD ", item_condition="new")
    )
    assert saved.base_serial == "SN-OLD" and saved.updated_by == USER
    with pytest.raises(ValidationError, match="future"):
        await rig.coding.save_facts(
            TENANT, USER, owned(order_id=order.id, base_acquired_on=date(2999, 1, 1))
        )
    view = await rig.coding.order_view(TENANT, order.id)
    assert [f.serial for f in view.found] == ["SN-OLD"]
    assert [p.modifier for p in view.lines[0].proposals.modifiers] == ["NU"]


def test_the_claim_file_reads_accepted_narratives_through_edi_details() -> None:
    class Accepted:
        async def line_narratives(self, tenant_id: object, claim_id: object) -> dict[Any, str]:
            return {}

    details = EdiDetails(object(), object(), object(), accepted=Accepted())  # type: ignore[arg-type]
    assert isinstance(details, ClaimLineNotes)
