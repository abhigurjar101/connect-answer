"""GF1: a payer's class as rules read it. The plan's class first, then the payer's own, then
a default from what the payer record already says; never a hardcoded payer name. Invented
names only."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

import pytest

from connect.modules.coverage.domain.lists import DEFAULT_LISTS
from connect.modules.coverage.domain.payer_class import (
    PAYER_CLASS_LIST,
    clean_payer_class,
    derived_class,
    payer_class_of,
)
from connect.modules.coverage.domain.payers import Payer, clean_payer
from connect.modules.coverage.domain.plans import PayerPlan
from connect.platform.common.errors import ValidationError

TENANT = UUID("11111111-1111-4111-8111-111111111111")
NOW = datetime(2026, 12, 9, 9, tzinfo=UTC)


def _plan(payer_id: str, payer_class: str) -> PayerPlan:
    return PayerPlan(
        id=UUID(int=7),
        tenant_id=TENANT,
        payer_id=payer_id,
        kind="plan",
        code="GOLD 1",
        created_at=NOW,
        updated_at=NOW,
        payer_class=payer_class,
    )


def test_the_class_list_starts_with_the_six_standard_classes() -> None:
    found = next(item for item in DEFAULT_LISTS if item.key == PAYER_CLASS_LIST)
    assert found.owner == "coverage"
    assert [option.code for option in found.options] == [
        "medicare",
        "medicare_replacement",
        "medicaid",
        "medicaid_replacement",
        "commercial",
        "other",
    ]


def test_a_class_is_a_code() -> None:
    assert clean_payer_class(" Medicare Replacement ") == "medicare_replacement"
    assert clean_payer_class("") == ""
    with pytest.raises(ValidationError):
        clean_payer_class("9 lives")
    payer = clean_payer(Payer("ACME1", "Acme Health", payer_class="Commercial"))
    assert payer.payer_class == "commercial"


def test_the_default_comes_from_the_payer_record_never_from_its_name() -> None:
    assert derived_class(Payer("M1", "Anything", medicare=True)) == "medicare"
    assert derived_class(Payer("A1", "Medicare Anything")) == ""
    advantage = Payer("A2", "Anything", details={"additional_classification": "MA"})
    managed = Payer("A3", "Anything", details={"additional_classification": "mcd"})
    assert derived_class(advantage) == "medicare_replacement"
    assert derived_class(managed) == "medicaid_replacement"


def test_the_plans_class_wins_then_the_payers_then_the_default() -> None:
    payer = Payer("ACME1", "Acme Health", medicare=True)
    assert payer_class_of(payer).code == "medicare"
    assert payer_class_of(payer).source == "derived"
    own = Payer("ACME1", "Acme Health", medicare=True, payer_class="commercial")
    assert (payer_class_of(own).code, payer_class_of(own).source) == ("commercial", "payer")
    found = payer_class_of(own, _plan("ACME1", "medicaid_replacement"))
    assert (found.code, found.source) == ("medicaid_replacement", "plan")
    # Another payer's plan is not read; a plan with no class falls back to the payer.
    assert payer_class_of(own, _plan("OTHER", "medicaid")).code == "commercial"
    assert payer_class_of(own, _plan("ACME1", "")).code == "commercial"
    assert (payer_class_of(None).code, payer_class_of(Payer("X", "X")).code) == ("", "")
