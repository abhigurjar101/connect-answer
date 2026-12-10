"""GF1: the shared scope keys (payer class, the patient's home state and county, the delivery
type) and the patient facts behind them. A set naming none of them ranks and fits exactly as
before; a key narrows only where the order has that value; a value not known is never a
match, and a custom check then needs a person. All names and codes are invented."""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any
from uuid import UUID

import pytest

from connect.modules.rules.application.service import RuleService
from connect.modules.rules.domain.custom import CUSTOM_SCOPE, FIELDS, judge
from connect.modules.rules.domain.effective import OrderScope
from connect.modules.rules.domain.rules import Actor, RuleKind, clean_lookup, clean_scope
from connect.modules.rules.domain.scope_keys import (
    SHARED_SCOPE_KEYS,
    age_on,
    clean_shared,
    county_key,
    service_day,
    shared_facts,
    shared_fit,
    unknown_keys,
    with_shared,
)
from connect.modules.rules.tests.fakes import SAMPLE, MemoryRuleStore
from connect.platform.common.errors import ValidationError

TENANT = UUID("11111111-1111-4111-8111-111111111111")
OTHER = UUID("22222222-2222-4222-8222-222222222222")
USER = UUID("33333333-3333-4333-8333-333333333333")
NOW = datetime(2026, 12, 9, 9, tzinfo=UTC)
PERSON = Actor.person(USER)

SHARED = RuleKind(
    owner="sample",
    key="shared_limits",
    label="Sample limits with the shared keys",
    scope_keys=with_shared(("item_code", "payer_id", "region")),
    validate=SAMPLE.validate,
    clean_value=SAMPLE.clean_value,
)


class Rig:
    def __init__(self) -> None:
        self.store = MemoryRuleStore()
        self.service = RuleService(self.store, (SAMPLE, SHARED), now=lambda: NOW)

    async def approved(
        self,
        scope: dict[str, str],
        limit: int,
        *,
        kind: str = "shared_limits",
        tenant: UUID = TENANT,
    ) -> UUID:
        made = await self.service.draft(tenant, PERSON, "sample", kind, scope, {"limit": limit})
        return (await self.service.approve(tenant, PERSON, made.id)).id

    async def pick(self, kind: str = "shared_limits", /, **lookup: str) -> UUID | None:
        found = await self.service.resolve(TENANT, "sample", kind, lookup)
        return found.id if found is not None else None


def test_the_shared_keys_come_after_a_kinds_own_and_are_never_repeated() -> None:
    assert with_shared(("item_code", "payer_id")) == ("item_code", "payer_id", *SHARED_SCOPE_KEYS)
    assert with_shared(("payer_class", "hcpcs")) == (
        "payer_class",
        "hcpcs",
        "patient_state",
        "patient_county",
        "delivery_type",
    )
    # The custom checks' own keys stay first, in their order.
    assert CUSTOM_SCOPE[:7] == (
        "check",
        "hcpcs",
        "payer_id",
        "order_type",
        "plan_id",
        "contract_id",
        "branch_id",
    )
    assert CUSTOM_SCOPE[7:] == SHARED_SCOPE_KEYS


def test_a_set_names_a_shared_value_the_same_way_for_every_kind() -> None:
    assert clean_scope(
        SHARED,
        {
            "payer_class": " Medicare Replacement ",
            "patient_state": "tx",
            "patient_county": "Harris  County",
            "delivery_type": "Pickup",
        },
    ) == {
        "payer_class": "medicare_replacement",
        "patient_state": "TX",
        "patient_county": "harris",
        "delivery_type": "pickup",
    }
    assert county_key("St. Mary Parish") == "st. mary"
    for key, value in (
        ("payer_class", "9 lives"),
        ("patient_state", "Texas"),
        ("delivery_type", "drone"),
    ):
        with pytest.raises(ValidationError):
            clean_scope(SHARED, {key: value})
        with pytest.raises(ValidationError):
            clean_shared(key, value)
    # A lookup never refuses: a value it cannot read is simply not known.
    assert clean_lookup(SHARED, {"payer_class": "9 lives", "patient_state": "tx"}) == {
        "patient_state": "TX"
    }
    # A kind that did not opt in still refuses the keys.
    with pytest.raises(ValidationError):
        clean_scope(SAMPLE, {"payer_class": "medicare"})


def test_a_shared_key_fits_only_the_same_value_and_an_unknown_one_is_never_a_match() -> None:
    wanted = {"payer_class": "medicaid", "patient_state": "TX"}
    assert shared_fit({}, {}) == "fits"
    assert shared_fit({"item_code": "E0601"}, {}) == "fits"
    assert shared_fit(wanted, {"payer_class": "Medicaid", "patient_state": "tx"}) == "fits"
    assert shared_fit(wanted, {"payer_class": "commercial", "patient_state": "TX"}) == "no"
    # Another value wins over a missing one: the set cannot apply whatever is found later.
    assert shared_fit(wanted, {"payer_class": "commercial"}) == "no"
    assert shared_fit(wanted, {"payer_class": "medicaid"}) == "unknown"
    assert unknown_keys(wanted, {"payer_class": "medicaid"}) == ("patient_state",)


async def test_a_set_naming_no_shared_key_ranks_exactly_as_before() -> None:
    rig = Rig()
    # The same sets in the old kind and in one with the shared keys appended.
    for kind in ("limits", "shared_limits"):
        everyone = await rig.approved({}, 1, kind=kind)
        by_payer = await rig.approved({"payer_id": "P1"}, 2, kind=kind)
        by_item = await rig.approved({"item_code": "E0601"}, 3, kind=kind)
        both = await rig.approved({"item_code": "E0601", "payer_id": "P1"}, 4, kind=kind)
        lookup = {"payer_class": "medicare", "patient_state": "TX"}
        assert await rig.pick(kind, item_code="E0601", payer_id="P1", **lookup) == both
        assert await rig.pick(kind, item_code="E0601", payer_id="P2", **lookup) == by_item
        assert await rig.pick(kind, item_code="A7030", payer_id="P1", **lookup) == by_payer
        assert await rig.pick(kind, item_code="A7030") == everyone


async def test_each_shared_key_narrows_and_more_keys_win() -> None:
    rig = Rig()
    by_item = await rig.approved({"item_code": "A9276"}, 1)
    medicaid = await rig.approved({"item_code": "A9276", "payer_class": "medicaid"}, 2)
    in_texas = await rig.approved(
        {"item_code": "A9276", "payer_class": "medicaid", "patient_state": "TX"}, 3
    )
    county = await rig.approved({"patient_county": "Sample County"}, 4)
    pickup = await rig.approved({"delivery_type": "pickup"}, 5)

    assert await rig.pick(item_code="A9276", payer_class="medicaid", patient_state="TX") == in_texas
    assert await rig.pick(item_code="A9276", payer_class="medicaid", patient_state="OK") == medicaid
    assert await rig.pick(item_code="A9276", payer_class="commercial") == by_item
    # Not known: the generic lookup does not choose a set naming it.
    assert await rig.pick(item_code="A9276") == by_item
    assert await rig.pick(item_code="X", patient_county="sample") == county
    assert await rig.pick(item_code="X", delivery_type="Pickup") == pickup
    assert await rig.pick(item_code="X", delivery_type="courier") is None
    # A payer's own set still wins over a class: the kind lists payer_id first.
    by_payer = await rig.approved({"item_code": "A9276", "payer_id": "P1"}, 6)
    assert await rig.pick(item_code="A9276", payer_id="P1", payer_class="medicaid") == by_payer


async def test_two_tenants_with_different_classes_get_different_sets() -> None:
    rig = Rig()
    # Both tenants approve the same two sets; each classes payer P1 its own way.
    for tenant in (TENANT, OTHER):
        await rig.approved({"item_code": "A9276"}, 30, tenant=tenant)
        await rig.approved({"item_code": "A9276", "payer_class": "medicare"}, 90, tenant=tenant)
    classes = {TENANT: "medicare", OTHER: "medicaid"}
    limits: dict[UUID, object] = {}
    for tenant, payer_class in classes.items():
        found = await rig.service.resolve(
            tenant,
            "sample",
            "shared_limits",
            {"item_code": "A9276", "payer_id": "P1", "payer_class": payer_class},
        )
        assert found is not None and found.tenant_id == tenant
        limits[tenant] = found.body["limit"]
    assert limits == {TENANT: 90, OTHER: 30}


def test_the_patient_facts_are_worked_out_on_the_service_date() -> None:
    assert age_on(date(1958, 12, 10), date(2026, 12, 9)) == 67
    assert age_on(date(1958, 12, 9), date(2026, 12, 9)) == 68
    assert service_day(delivered=None, needed=date(2026, 12, 20), ordered=date(2026, 12, 1)) == (
        date(2026, 12, 20)
    )
    assert service_day(ordered=date(2026, 12, 1)) == date(2026, 12, 1)
    facts = shared_facts(
        payer_class="Medicare",
        dob="1958-12-10",
        service_date=date(2026, 12, 9),
        state="tx",
        county="Sample County",
        zip_code="75001-1234",
        delivery_type="shipment",
    )
    assert (facts.patient_age_years, facts.patient_zip) == (67, "75001")
    assert facts.scope() == {
        "payer_class": "medicare",
        "patient_state": "TX",
        "patient_county": "sample",
        "delivery_type": "shipment",
    }
    # A date of birth after the service date, or no date: the age is not known.
    assert shared_facts(dob="2030-01-01", service_date=date(2026, 12, 9)).patient_age_years is None
    assert shared_facts(dob="1958-12-10").patient_age_years is None
    assert shared_facts().scope() == {}


def test_the_new_fields_are_offered_to_custom_checks() -> None:
    for name, kind in (
        ("payer.class", "text"),
        ("patient.age_years", "number"),
        ("patient.state", "text"),
        ("patient.county", "text"),
        ("patient.zip", "text"),
        ("delivery.type", "text"),
    ):
        assert FIELDS[name][0] == kind


CHECK: dict[str, Any] = {
    "key": "cgm_quantity",
    "label": "CGM supply quantity",
    "stage": 4,
    "severity": "error",
    "block": {
        "type": "number_calc",
        "terms": ["order.item_quantity_total"],
        "calc": "sum",
        "compare": "at_most",
        "value": 1,
    },
}


def test_a_custom_check_naming_a_class_not_known_needs_a_person_never_a_pass() -> None:
    scope = {"check": "cgm_quantity", "payer_class": "medicaid"}
    values = {"order.item_quantity_total": 1.0}
    assert judge(scope, CHECK, {"payer_class": "medicaid"}, values).outcome == "pass"
    unsure = judge(scope, CHECK, {}, values)
    assert unsure.outcome == "needs_review"
    assert unsure.fields == ("payer.class",)
    assert "payer.class" in unsure.detail
    # A check naming no shared key is judged as before.
    assert judge({"check": "cgm_quantity"}, CHECK, {}, values).outcome == "pass"


def test_an_orders_scope_offers_only_the_shared_values_it_knows() -> None:
    plain = OrderScope("O1", "", "P1", ("A9276",), False, "open")
    order = OrderScope(
        "O1", "", "P1", ("A9276",), False, "open", payer_class="medicaid", patient_state="TX"
    )
    assert order.shared() == {"payer_class": "medicaid", "patient_state": "TX"}
    assert plain.shared() == {}
