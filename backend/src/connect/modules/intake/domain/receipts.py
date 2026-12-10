"""A receipt confirmation to the sender of a referral (check catalog, stage 1, "Receipt
confirmation"): a draft fax that tells the referring office its referral arrived.

It is only ever a draft until a person sends it, and only when the organization switched
receipt confirmations on (`options.receipt_confirmation`). The words name no patient: the
practice, when the referral arrived, how many pages and an opaque reference. It goes only
to a fax number the directory has on file for the sender.
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID

from connect.modules.intake.domain.options import RECEIPT_WORDS

ReceiptState = Literal["draft", "sent", "failed", "cancelled", "blocked"]


@dataclass(frozen=True, slots=True)
class Receipt:
    id: UUID
    tenant_id: UUID
    fax_id: UUID
    to_number: str
    words: str
    reference: str
    created_at: datetime
    state: ReceiptState = "draft"
    sender_label: str = ""
    """The directory's name for the sender (a doctor's office or a facility)."""
    decided_at: datetime | None = None
    decided_by: UUID | None = None
    sent_reference: str = ""
    """The fax service's reference once sent."""
    problem: str = ""


def receipt_reference() -> str:
    """Opaque and random: it says nothing about the patient or the order."""
    return "RC-" + secrets.token_hex(4).upper()


def receipt_words(practice: str, received: str, pages: int, reference: str) -> str:
    return RECEIPT_WORDS.format(
        practice=practice.strip() or "We",
        received=received,
        pages=pages,
        plural="s" if pages != 1 else "",
        reference=reference,
    )
