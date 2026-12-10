"""Campaigns, calendars and schedulers are optional, never the core (feature audit
2026-12-07, wave 3 verification): no core feature waits for them, and every one of the
core features can be ready with none of them set up."""

from __future__ import annotations

from typing import get_args

from connect.modules.tenants.domain.onboarding import (
    FEATURE_NEEDS,
    FEATURES,
    HealthcareFacts,
    ItemKey,
    SetupCounts,
    build_healthcare,
)

OPTIONAL_WORDS = ("campaign", "calendar", "scheduler", "scheduling", "appointment", "outreach")


def test_no_core_feature_needs_a_campaign_a_calendar_or_a_scheduler() -> None:
    items = get_args(ItemKey)
    assert not [i for i in items if any(word in i for word in OPTIONAL_WORDS)]
    for feature in FEATURES:
        assert not [n for n in FEATURE_NEEDS[feature] if any(w in n for w in OPTIONAL_WORDS)]


def test_every_core_feature_is_ready_with_nothing_optional_set_up() -> None:
    counts = SetupCounts(
        order_types_listed=1,
        order_types_with_items=1,
        doctors=1,
        payers=1,
        fee_schedules=1,
        hcpcs_codes=1,
        icd_codes=1,
    )
    facts = HealthcareFacts(
        medical=True,
        counts=counts,
        users_done=True,
        branch_count=1,
        branch_with_npi=True,
        billing_branch_ready=True,
    )
    found = build_healthcare(facts)
    assert {item.feature for item in found.features} == set(FEATURES)
    assert all(item.ready for item in found.features)
