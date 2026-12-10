"""Every pointer of the check catalog names a check its owning module registers, and the
names `rules` keeps for other modules (it imports none) are theirs."""

from connect.modules.billing.domain.lists import OWNER as BILLING
from connect.modules.billing.domain.revenue import REVIEW_CHECKS
from connect.modules.billing.domain.scrub import REGISTRY as SCRUB_REGISTRY
from connect.modules.billing.domain.scrub import SCRUB_RULES
from connect.modules.intake.domain.fields import CATALOG as INTAKE_FIELDS
from connect.modules.intake.domain.order_checks import RX_ITEMS
from connect.modules.intake.domain.rules import REQUIREMENT_KINDS
from connect.modules.intake.domain.workflow import STAGES as INTAKE_STAGES
from connect.modules.orders.domain.checks import BY_KEY as ORDER_CHECKS_BY_KEY
from connect.modules.orders.domain.checks import MANDATORY_STATUSES, PAYER_CHECKS
from connect.modules.orders.domain.checks import REGISTRY as ORDER_REGISTRY
from connect.modules.orders.domain.lists import OWNER as ORDERS
from connect.modules.rules.application import checks as studio
from connect.modules.rules.domain.catalog import CATALOG, mandatory_order_checks
from connect.modules.rules.domain.custom import DOCUMENT_FIELDS
from connect.modules.rules.domain.lists import LIST_DEFAULTS
from connect.modules.rules.domain.stages import INTAKE_STAGE_MAP
from connect.modules.rules.domain.studio import (
    DEFAULT_STATUS,
    LEVEL_DEFAULTS,
    NEEDS_KINDS,
    SETUP_CHECK,
)

KNOWN = {
    "order_check": {c.key for c in ORDER_REGISTRY},
    "scrub": {c.key for c in SCRUB_REGISTRY},
    "rx": {key for key, _ in RX_ITEMS},
    "requirement": set(REQUIREMENT_KINDS),
    "intake_stage": set(INTAKE_STAGES),
    "review": set(REVIEW_CHECKS),
    "library": set(LIST_DEFAULTS),
}


def test_every_pointer_names_a_registered_check() -> None:
    for check in CATALOG:
        if check.impl.kind in KNOWN:
            assert check.impl.key in KNOWN[check.impl.kind], check.key


def test_an_order_check_pointed_at_is_available() -> None:
    by_key = {c.key: c for c in ORDER_REGISTRY}
    for check in CATALOG:
        if check.impl.kind == "order_check":
            assert by_key[check.impl.key].available, check.key


def test_the_mandatory_order_checks_agree_in_both_modules() -> None:
    assert mandatory_order_checks() == {c.key for c in ORDER_REGISTRY if c.mandatory}
    assert {c.key for c in ORDER_REGISTRY if c.takes_kinds} == NEEDS_KINDS
    assert frozenset({DEFAULT_STATUS}) == MANDATORY_STATUSES


def test_intakes_stages_and_fields_are_its_own() -> None:
    assert tuple(INTAKE_STAGE_MAP) == INTAKE_STAGES
    names = {spec.name for spec in INTAKE_FIELDS}
    assert set(DOCUMENT_FIELDS) <= names


def test_the_review_and_setup_checks_rules_keeps_are_the_owners() -> None:
    review = {c.impl.key for c in CATALOG if c.impl.kind == "review"}
    assert review == set(REVIEW_CHECKS)
    # Wave 3 adds the list checks (knowledge library lists), whose level rules keeps too.
    assert set(LEVEL_DEFAULTS) == set(REVIEW_CHECKS) | {SETUP_CHECK} | set(LIST_DEFAULTS)
    assert SETUP_CHECK in {c.key for c in ORDER_REGISTRY if c.medical_only}


def test_the_kind_names_rules_keeps_are_the_owners() -> None:
    assert (studio.ORDERS, studio.PAYER_CHECKS) == (ORDERS, PAYER_CHECKS)
    assert (studio.BILLING, studio.CLAIM_SCRUB) == (BILLING, SCRUB_RULES)


def test_the_fulfilment_entries_name_the_checks_that_carry_them_out() -> None:
    mapped = {c.impl.key for c in CATALOG if c.impl.kind == "order_check"}
    assert mapped <= set(ORDER_CHECKS_BY_KEY)
    for key in (
        "stock_held",
        "equipment_matches",
        "address_complete",
        "appointment_confirmed",
        "delivery_proof_present",
        "continued_use_documented",
    ):
        assert key in mapped
