"""What an order grid shows beside each order besides the order itself (the old workflow
bucket grid's Primary and Secondary Insurance, Referral Source and Last Comment columns).

Read-only and gathered for a page of orders at once; nothing here changes a record.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

MAX_GRID_ORDERS = 200
"""The most orders one call describes (the order list pages by 200)."""

MAX_COMMENT = 300
"""The last comment is cut to this many characters; the notes keep the whole text."""


@dataclass(frozen=True, slots=True)
class GridFacts:
    order_id: UUID
    primary_insurance: str = ""
    """The payer the order bills first, with its plan when it has one."""
    secondary_insurance: str = ""
    referral_source: str = ""
    last_comment: str = ""
    last_comment_at: datetime | None = None


def payer_text(payer_name: str, plan_name: str) -> str:
    """The payer with its plan in brackets, or the one that is there."""
    payer, plan = payer_name.strip(), plan_name.strip()
    if payer and plan and plan.lower() != payer.lower():
        return f"{payer} ({plan})"
    return payer or plan


def comment_text(text: str) -> str:
    cleaned = " ".join(text.split())
    return cleaned if len(cleaned) <= MAX_COMMENT else f"{cleaned[: MAX_COMMENT - 1]}…"
