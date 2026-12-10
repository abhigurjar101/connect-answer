"""Checks against the lists the knowledge library publishes (wave 3, master prompt v4 7).

CMS publishes lists that say something about an item code: the Written Order Prior to
Delivery (WOPD) list, the Required Prior Authorization list and the competitive bidding
product categories and areas. The knowledge library loads them as releases that staff
approve and publish; these checks read the published release only.

Each check is new, so it starts off for every organization and only ever warns (or shows
information): it never blocks a move. Its content needs the organization's DME billing or
compliance reviewer before it is relied on ("needs your review"). The Check Studio keeps
its level (`rules_check_levels`), like the revenue review checks.

`rules` imports no other module: what a list says is passed in by the host.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

WOPD_CHECK = "wopd_list"
PA_CHECK = "pa_list"
CBP_CHECK = "competitive_bidding_list"

LIST_LEVELS: tuple[str, ...] = ("off", "information", "warning")
"""A list check only shows or warns; it never blocks."""


@dataclass(frozen=True, slots=True)
class ListCheck:
    key: str
    label: str
    source: str
    """The knowledge library source whose published release it reads."""
    description: str


LIST_CHECKS: tuple[ListCheck, ...] = (
    ListCheck(
        WOPD_CHECK,
        "Written order before delivery (CMS WOPD list)",
        "cms_wopd_list",
        "An item code on CMS's WOPD list needs a written order signed before the item is"
        " delivered. Warns on completing an order with such an item, so a person confirms the"
        " signed written order is on file.",
    ),
    ListCheck(
        PA_CHECK,
        "Prior authorization list (CMS Required Prior Authorization List)",
        "cms_pa_list",
        "An item code on CMS's Required Prior Authorization List needs a prior authorization"
        " for Medicare. Warns when such an item is not marked as needing an authorization.",
    ),
    ListCheck(
        CBP_CHECK,
        "Competitive bidding area (DMEPOS Competitive Bidding Program)",
        "dmepos_cbp",
        "An item code in a competitive bidding product category, for a patient whose ZIP code"
        " is in a competitive bidding area: only a contract supplier may bill Medicare for it.",
    ),
)
LIST_BY_KEY: dict[str, ListCheck] = {c.key: c for c in LIST_CHECKS}
LIST_DEFAULTS: dict[str, str] = {c.key: "off" for c in LIST_CHECKS}

VerdictState = Literal["passed", "failed", "skipped"]


@dataclass(frozen=True, slots=True)
class ListVerdict:
    state: VerdictState
    detail: str = ""


def _not_published(check: ListCheck) -> ListVerdict:
    return ListVerdict("skipped", f"not checked: the {check.label} is not published yet")


def judge_wopd(codes: Sequence[str], listed: Mapping[str, str] | None) -> ListVerdict:
    """`listed`: the order's codes found on the published WOPD list, with their titles.
    None: no list is published."""
    if listed is None:
        return _not_published(LIST_BY_KEY[WOPD_CHECK])
    found = [code for code in dict.fromkeys(c.strip().upper() for c in codes) if code in listed]
    if not found:
        return ListVerdict("passed", "no item is on the WOPD list")
    return ListVerdict(
        "failed",
        f"on the WOPD list: {', '.join(found)}. Confirm a written order signed before"
        " delivery is on file",
    )


def judge_pa(
    items: Sequence[tuple[str, bool | None]], listed: Mapping[str, str] | None
) -> ListVerdict:
    """`items`: each item's code and whether it is marked as needing an authorization."""
    if listed is None:
        return _not_published(LIST_BY_KEY[PA_CHECK])
    unmarked = [
        code.strip().upper()
        for code, required in items
        if code.strip().upper() in listed and not required
    ]
    unmarked = list(dict.fromkeys(unmarked))
    if not unmarked:
        return ListVerdict("passed", "every listed item is marked as needing an authorization")
    return ListVerdict(
        "failed",
        f"on CMS's prior authorization list but not marked as needing one: {', '.join(unmarked)}",
    )


def judge_cbp(
    codes: Sequence[str],
    zip_code: str,
    categories: Mapping[str, str] | None,
    area: str | None,
) -> ListVerdict:
    """`categories`: the order's codes found in a product category, with the category.
    `area`: the competitive bidding area of the patient's ZIP code ("" for none). None for
    either: no list is published."""
    check = LIST_BY_KEY[CBP_CHECK]
    if categories is None or area is None:
        return _not_published(check)
    if not zip_code:
        return ListVerdict("skipped", "not checked: the patient's ZIP code is not known")
    found = [c for c in dict.fromkeys(x.strip().upper() for x in codes) if c in categories]
    if not found or not area:
        return ListVerdict("passed", "not in a competitive bidding area for these items")
    named = "; ".join(f"{c} ({categories[c]})" for c in found)
    return ListVerdict(
        "failed",
        f"ZIP {zip_code} is in {area}: only a contract supplier may bill Medicare for {named}",
    )


__all__ = [
    "CBP_CHECK",
    "LIST_BY_KEY",
    "LIST_CHECKS",
    "LIST_DEFAULTS",
    "LIST_LEVELS",
    "PA_CHECK",
    "WOPD_CHECK",
    "ListCheck",
    "ListVerdict",
    "judge_cbp",
    "judge_pa",
    "judge_wopd",
]
