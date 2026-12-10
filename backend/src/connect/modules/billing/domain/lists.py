"""The lists of values billing owns, kept by the shared `reference` module under the owner
"billing". The host adds `DEFAULT_LISTS` to the registry at start-up.

They are the choices of the old Billing Setup screens: the payment type of a posting code
(Transaction Code Setup), and how a fee schedule line is billed (allowed frequency, billing
period, billing unit of measure, period name). A client changes them on the lists screen.
"""

from __future__ import annotations

from connect.modules.reference.domain.lists import ORIGIN_NOTE, ListDef, Origin, options_from

OWNER = "billing"


def _list(key: str, label: str, origin: Origin, text: str = "") -> ListDef:
    return ListDef(
        owner=OWNER,
        key=key,
        label=label,
        group="Billing setup",
        options=options_from(text),
        origin=origin,
        note=ORIGIN_NOTE[origin],
    )


DEFAULT_LISTS: tuple[ListDef, ...] = (
    _list(
        "payment_type",
        "Payment type of a posting code",
        "standard",
        "PAY=Payment; ADJ=Adjustment; REF=Refund; WO=Write-off; TR=Transfer; REV=Reversal",
    ),
    _list(
        "allowed_frequency",
        "Allowed frequency",
        "standard",
        "D=Daily; W=Weekly; M=Monthly; Q=Quarterly; SA=Every 6 months; Y=Yearly; O=Once",
    ),
    _list(
        "billing_period",
        "Billing period",
        "standard",
        "M=Monthly; W=Weekly; D=Daily; O=One time",
    ),
    _list(
        "billing_uom",
        "Billing unit of measure",
        "standard",
        "EA=Each; BX=Box; PK=Pack; CS=Case; MO=Month; DA=Day; PR=Pair",
    ),
    _list(
        "period_name",
        "Fee schedule period name",
        "standard",
        "P=Purchase; M1=Month 1; M2=Months 2-3; M4=Months 4-13; M14=Month 14 on",
    ),
)

KEYS: frozenset[str] = frozenset(item.key for item in DEFAULT_LISTS)
