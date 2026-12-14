"""GF11: the host's adapter for Intake's Configured checks stage, without a database: only
the order checks someone configured are kept, with their source, and a custom result is named
by the approved set whose scope fits the order. Invented payers and codes."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from connect.composition.intake.configured_checks import fits, order_findings, rule_of
from connect.modules.intake.tests.fakes import TENANT
from connect.modules.orders.domain.checks import PAYER_SOURCE, TYPE_SOURCE, Result
from connect.modules.rules.domain.effective import OrderScope
from connect.modules.rules.domain.rules import RuleSet


def test_only_configured_order_checks_are_kept_with_their_source() -> None:
    results = (
        Result("items_present", "Items", "error", "failed", "no item"),
        Result("prescriber_present", "Prescriber", "information", "passed"),
        Result("custom.gr10", "GR10", "error", "failed"),
        Result("list.wopd", "WOPD", "warning", "skipped", "not checked"),
    )
    found = order_findings(results, {"items_present": PAYER_SOURCE, "x": TYPE_SOURCE})
    assert [(f.key, f.source, f.outcome) for f in found] == [
        ("order.items_present", "Payer checks", "fail"),
        ("list.wopd", "Knowledge list", "skipped"),
    ]


def _set(key: str, scope: dict[str, str], version: int = 1) -> RuleSet:
    now = datetime(2026, 12, 9, tzinfo=UTC)
    return RuleSet(
        id=uuid4(),
        tenant_id=TENANT,
        owner="rules",
        kind="custom_check",
        scope={**scope, "check": key},
        version=version,
        state="approved",
        body={"key": key, "label": key},
        created_at=now,
        updated_at=now,
    )


def test_a_custom_result_is_named_by_the_set_whose_scope_fits_the_order() -> None:
    order = OrderScope(
        order_id="1",
        order_type="CP",
        payer_id="FICT01",
        hcpcs=("A9276",),
        self_pay=False,
        status="open",
        payer_class="medicaid",
    )
    medicaid = _set("supply_length", {"hcpcs": "A9276", "payer_class": "medicaid"})
    commercial = _set("supply_length", {"hcpcs": "A9276", "payer_class": "commercial"})
    assert fits(medicaid.scope, order) and not fits(commercial.scope, order)
    assert rule_of("supply_length", [commercial, medicaid], order) == medicaid
    assert rule_of("other", [commercial, medicaid], order) is None
    assert not fits({"payer_id": "FICT02"}, order)
