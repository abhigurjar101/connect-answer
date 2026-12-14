"""Wave 3: the names `rules` keeps for the list checks and the payer prescription rules are
the owners' (it imports no other module), and Intake applies a payer's levels to its fixed
prescription checklist only when it is given them."""

from connect.composition.rules.wiring import KINDS
from connect.modules.intake.domain.order_checks import (
    RX_ITEMS,
    WARN_ONLY,
    RxItem,
    RxResult,
    apply_payer_requirements,
    rx_json,
    rx_of,
)
from connect.modules.knowledge.domain.library import SOURCES
from connect.modules.rules.domain.dx_mapping import DIAGNOSIS_MAPPING
from connect.modules.rules.domain.lists import LIST_CHECKS
from connect.modules.rules.domain.rx import DEFAULT_LEVELS, RX_KEY_LABELS, RX_KEYS, RX_REQUIREMENTS


def test_the_prescription_items_are_intakes() -> None:
    assert tuple(key for key, _ in RX_ITEMS) == RX_KEYS
    assert dict(RX_ITEMS) == RX_KEY_LABELS
    assert {k for k, v in DEFAULT_LEVELS.items() if v == "warn"} == set(WARN_ONLY)


def test_each_list_check_reads_a_library_source() -> None:
    for check in LIST_CHECKS:
        assert check.source in SOURCES, check.key
        assert SOURCES[check.source].access == "public"


def test_the_new_rule_kinds_are_registered() -> None:
    names = {(k.owner, k.key) for k in KINDS}
    assert ("rules", RX_REQUIREMENTS) in names
    assert ("rules", DIAGNOSIS_MAPPING) in names


def _result() -> RxResult:
    return RxResult(
        (
            RxItem("patient", "ok", ""),
            RxItem("signature_date", "invalid", "illegible"),
            RxItem("length_of_need", "missing", "not given"),
        )
    )


def test_without_payer_levels_the_fixed_checklist_runs_as_today() -> None:
    fixed = _result()
    assert apply_payer_requirements(fixed, None) is fixed
    assert [i.key for i in fixed.blocking] == ["signature_date"]
    assert [i.key for i in fixed.warnings] == ["length_of_need"]
    assert "levels" not in rx_json(fixed)


def test_a_payers_levels_change_what_blocks_and_are_kept_with_the_run() -> None:
    applied = apply_payer_requirements(
        _result(), {"signature_date": "warn", "length_of_need": "required"}
    )
    assert [i.key for i in applied.blocking] == ["length_of_need"]
    assert [i.key for i in applied.warnings] == ["signature_date"]
    kept = rx_of(rx_json(applied))
    assert kept is not None
    assert [i.key for i in kept.blocking] == ["length_of_need"]
    assert [i.key for i in kept.warnings] == ["signature_date"]
