"""The patient's share split by order line: the deductible used up line by line, the
co-insurance on each line's rest, the co-payment once, the out-of-pocket cap in turn, and
the lines adding up to the whole estimate. All numbers are invented."""

from __future__ import annotations

import pytest

from connect.modules.billing.domain.pricing import (
    ShareRule,
    line_shares,
    patient_share,
    share_inputs,
)


@pytest.mark.parametrize(
    ("rule", "deductible", "coinsurance", "copay", "cap"),
    [
        (ShareRule(), 30000, 20.0, 1500, None),
        (ShareRule(), 5000, 20.0, None, 9000),
        (ShareRule(copay="only"), None, None, 2500, None),
        (ShareRule(deductible=False), 30000, 33.33, 0, None),
        (ShareRule(out_of_pocket_cap=False), 0, 15.0, 999, 100),
    ],
)
def test_the_lines_add_up_to_the_whole_estimate(
    rule: ShareRule,
    deductible: int | None,
    coinsurance: float | None,
    copay: int | None,
    cap: int | None,
) -> None:
    lines = [("E0601", 25000), ("A7030", 1999), ("A7035", 3001)]
    inputs = share_inputs(
        sum(cents for _code, cents in lines),
        deductible_remaining_cents=deductible,
        coinsurance_percent=coinsurance,
        copay_cents=copay,
        out_of_pocket_remaining_cents=cap,
    )
    whole = patient_share(inputs, rule)
    split = line_shares(lines, inputs, rule, whole)
    assert [s.code for s in split] == ["E0601", "A7030", "A7035"]
    assert sum(s.patient_cents for s in split) == whole.patient_cents
    assert sum(s.payer_cents for s in split) == whole.payer_cents
    for share, (_code, allowed) in zip(split, lines, strict=True):
        assert share.allowed_cents == allowed
        assert 0 <= share.patient_cents <= allowed
        assert share.patient_cents + share.payer_cents == allowed


def test_the_deductible_is_used_up_in_line_order() -> None:
    lines = [("E0601", 20000), ("A7030", 10000)]
    inputs = share_inputs(
        30000,
        deductible_remaining_cents=25000,
        coinsurance_percent=20,
        copay_cents=None,
        out_of_pocket_remaining_cents=None,
    )
    rule = ShareRule()
    first, second = line_shares(lines, inputs, rule, patient_share(inputs, rule))
    assert (first.deductible_cents, first.coinsurance_cents) == (20000, 0)
    assert (second.deductible_cents, second.coinsurance_cents) == (5000, 1000)
