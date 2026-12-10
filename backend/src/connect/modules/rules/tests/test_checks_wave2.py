"""The wave 2 Check Studio pieces: the new custom check building blocks (field present or
equal, counts, a name match across documents, several blocks joined), the move a custom
check runs on, the revenue review levels and the "setup missing" level, medical
organizations only. All names and codes are invented."""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any
from uuid import UUID

import pytest

from connect.modules.rules.application.checks import CheckStudioService
from connect.modules.rules.application.service import RuleService
from connect.modules.rules.domain.custom import (
    CUSTOM_RULE_KIND,
    clean_custom_check,
    evaluate,
    name_key,
)
from connect.modules.rules.domain.effective import OrderScope
from connect.modules.rules.domain.rules import Actor
from connect.modules.rules.domain.stages import StageFacts
from connect.modules.rules.domain.studio import SETUP_CHECK, clean_scope
from connect.modules.rules.tests.checks_fakes import (
    FakeAudit,
    FakeOrders,
    FakeQueue,
    MemoryOrderChecks,
    MemoryScrub,
    MemoryStudioStore,
)
from connect.modules.rules.tests.fakes import MemoryRuleStore
from connect.platform.common.errors import ValidationError

TENANT = UUID("11111111-1111-4111-8111-111111111111")
USER = UUID("33333333-3333-4333-8333-333333333333")
ORDER = UUID("55555555-5555-4555-8555-555555555555")
NOW = datetime(2026, 12, 6, 9, tzinfo=UTC)
PERSON = Actor.person(USER)


def _check(block: dict[str, object] | None = None, **extra: object) -> dict[str, Any]:
    body: dict[str, object] = {"key": "sample_check", "label": "Sample check", "stage": 3}
    if block is not None:
        body["block"] = block
    return clean_custom_check(body | extra)


# ---- the building blocks -----------------------------------------------------------------


def test_a_name_match_sets_case_accents_punctuation_and_suffixes_aside() -> None:
    assert name_key("O'Brien-Smith, Jr.") == name_key("obrien smith")
    assert name_key("José") == name_key("JOSE")
    assert name_key("Ann B Lee") != name_key("Ann Lee")
    body = _check(
        {
            "type": "name_match",
            "left": "documents.prescription.patient_last_name",
            "right": "patient.last_name",
        }
    )
    same = {
        "documents.prescription.patient_last_name": "SAMPLE-ROE",
        "patient.last_name": "Sample Roe",
    }
    assert evaluate(body, same).outcome == "pass"
    other = same | {"patient.last_name": "Testperson"}
    assert evaluate(body, other).outcome == "fail"
    assert evaluate(body, {"patient.last_name": "Roe"}).outcome == "needs_review"


def test_rx_date_before_delivery_with_two_blocks_joined() -> None:
    body = clean_custom_check(
        {
            "key": "rx_before_delivery",
            "label": "Prescription signed before delivery",
            "stage": 4,
            "severity": "error",
            "join": "all",
            "runs_on": "done",
            "blocks": [
                {"type": "field_present", "field": "documents.prescription.signed_date"},
                {
                    "type": "date_compare",
                    "left": "documents.prescription.signed_date",
                    "op": "on_or_before",
                    "right": "delivery.delivered_on",
                },
            ],
        }
    )
    assert body["runs_on"] == "done" and len(body["blocks"]) == 2
    ok = {
        "documents.prescription.signed_date": date(2026, 11, 1),
        "delivery.delivered_on": date(2026, 11, 3),
    }
    assert evaluate(body, ok).outcome == "pass"
    late = ok | {"documents.prescription.signed_date": date(2026, 11, 5)}
    assert evaluate(body, late).outcome == "fail"
    assert evaluate(body, {"delivery.delivered_on": date(2026, 11, 3)}).outcome == "fail"


def test_any_join_passes_when_one_block_passes() -> None:
    body = clean_custom_check(
        {
            "key": "has_rx_or_cmn",
            "label": "A prescription or a CMN",
            "stage": 2,
            "join": "any",
            "blocks": [
                {
                    "type": "count",
                    "of": "documents",
                    "codes": ["prescription"],
                    "compare": "at_least",
                    "value": 1,
                },
                {
                    "type": "count",
                    "of": "documents",
                    "codes": ["cmn"],
                    "compare": "at_least",
                    "value": 1,
                },
            ],
        }
    )
    assert evaluate(body, {"documents": ("cmn",)}).outcome == "pass"
    assert evaluate(body, {"documents": ("face_sheet",)}).outcome == "fail"
    assert evaluate(body, {}).outcome == "needs_review"


def test_counts_and_field_equals() -> None:
    count = _check(
        {"type": "count", "of": "order.items", "codes": ["a7030"], "compare": "at_most", "value": 1}
    )
    assert count["block"]["codes"] == ["A7030"]
    assert evaluate(count, {"order.items": ("A7030", "A7030")}).outcome == "fail"
    assert evaluate(count, {"order.items": ("A7030", "E0601")}).outcome == "pass"
    equals = _check({"type": "field_equals", "field": "order.order_type", "values": ["RENT"]})
    assert evaluate(equals, {"order.order_type": "RENT"}).outcome == "pass"
    assert evaluate(equals, {"order.order_type": "PUR"}).outcome == "fail"
    present = _check({"type": "field_present", "field": "order.prescriber_npi"})
    assert evaluate(present, {"order.prescriber_npi": None}).outcome == "fail"


def test_bad_blocks_are_refused() -> None:
    with pytest.raises(ValidationError):
        _check(
            {
                "type": "count",
                "of": "documents",
                "codes": ["selfie"],
                "compare": "at_most",
                "value": 1,
            }
        )
    with pytest.raises(ValidationError):
        _check({"type": "count", "of": "order.items", "compare": "at_most", "value": 1.5})
    with pytest.raises(ValidationError):
        _check({"type": "name_match", "left": "patient.last_name", "right": "patient.last_name"})
    with pytest.raises(ValidationError):
        _check({"type": "field_present", "field": "patient.ssn"})
    with pytest.raises(ValidationError):
        _check({"type": "field_present", "field": "order.order_type"}, runs_on="shipped")
    with pytest.raises(ValidationError):
        clean_custom_check(
            {
                "key": "too_many",
                "label": "x",
                "stage": 1,
                "blocks": [{"type": "field_present", "field": "today"}] * 9,
            }
        )


def test_a_single_block_check_keeps_its_wave_1_shape() -> None:
    body = _check({"type": "field_present", "field": "today"})
    assert "blocks" not in body and "runs_on" not in body and body["severity"] == "warning"


# ---- the Studio ---------------------------------------------------------------------------


class Rig:
    def __init__(self, *, medical: bool = True, levels: bool = True) -> None:
        self.store = MemoryStudioStore()
        self.rules = RuleService(MemoryRuleStore(), (CUSTOM_RULE_KIND,), now=lambda: NOW)
        self.facts = FakeOrders()
        self.facts.scopes[ORDER] = OrderScope(
            order_id=str(ORDER),
            order_type="RENT",
            payer_id="P1",
            hcpcs=("E0601",),
            self_pay=False,
            status="open",
        )
        self.facts.facts[ORDER] = StageFacts(order_status="open", has_items=True)

        async def is_medical(tenant_id: UUID) -> bool:
            return medical

        self.studio = CheckStudioService(
            self.store,
            self.rules,
            orders=MemoryOrderChecks(),
            scrub=MemoryScrub(),
            facts=self.facts,
            queue=FakeQueue(),
            audit=FakeAudit(),
            levels=self.store if levels else None,
            medical=is_medical,
            now=lambda: NOW,
        )


async def test_review_checks_start_off_and_go_only_to_a_warning_for_everyone() -> None:
    rig = Rig()
    assert (await rig.studio.levels(TENANT))["underpayments"] == "off"
    rows = {r.check.key: r for r in await rig.studio.catalog(TENANT)}
    assert rows["s7.underpayments"].current == "off"
    await rig.studio.set_check(TENANT, USER, "s7.underpayments", clean_scope("all"), "warning")
    assert (await rig.studio.levels(TENANT))["underpayments"] == "warning"
    with pytest.raises(ValidationError):
        await rig.studio.set_check(TENANT, USER, "s7.revenue_leakage", clean_scope("all"), "error")
    with pytest.raises(ValidationError):
        await rig.studio.set_check(
            TENANT,
            USER,
            "s7.revenue_leakage",
            clean_scope("order_type", order_type="RENT"),
            "warning",
        )
    await rig.studio.restore(TENANT, USER, "s7.underpayments")
    assert (await rig.studio.levels(TENANT))["underpayments"] == "off"


async def test_setup_missing_is_a_warning_by_default_and_for_medical_organizations_only() -> None:
    rig = Rig()
    assert await rig.studio.setup_check(TENANT) == (True, "warning")
    await rig.studio.set_setup_check(TENANT, USER, "off")
    assert await rig.studio.setup_check(TENANT) == (True, "off")
    outside = Rig(medical=False)
    assert await outside.studio.setup_check(TENANT) == (False, "off")
    with pytest.raises(ValidationError):
        await outside.studio.set_setup_check(TENANT, USER, "warning")
    assert SETUP_CHECK in await rig.studio.levels(TENANT)


async def test_custom_checks_for_a_move_are_the_approved_ones_that_name_it() -> None:
    rig = Rig()
    rig.facts.field_values[ORDER] = {"order.order_type": "RENT"}
    named = await rig.studio.draft_custom(
        TENANT,
        USER,
        {
            "key": "rent_only",
            "label": "Rental orders only",
            "stage": 3,
            "severity": "error",
            "runs_on": "done",
            "block": {"type": "field_equals", "field": "order.order_type", "values": ["PUR"]},
        },
        {},
    )
    shown = await rig.studio.draft_custom(
        TENANT,
        USER,
        {
            "key": "shown_only",
            "label": "Shown only",
            "stage": 3,
            "block": {"type": "field_present", "field": "order.order_type"},
        },
        {},
    )
    assert await rig.studio.custom_for_move(TENANT, ORDER, "done") == ()  # drafts never run
    await rig.rules.approve(TENANT, PERSON, named.id)
    await rig.rules.approve(TENANT, PERSON, shown.id)
    [moving] = await rig.studio.custom_for_move(TENANT, ORDER, "done")
    assert moving.key == "rent_only" and moving.outcome == "fail" and moving.severity == "error"
    assert await rig.studio.custom_for_move(TENANT, ORDER, "on_hold") == ()
    assert {r.key for r in await rig.studio.custom_for_move(TENANT, ORDER, None)} == {
        "rent_only",
        "shown_only",
    }
