"""The organization's own word on the eligibility provider's payers (the old Insurance Payer
tab): the payer's type, how a patient and a provider are searched at that payer, and payers
the organization adds that the provider's catalogue does not list (yet).

The catalogue itself is the provider's, shared by every organization; these settings are
the organization's, one row per payer id. A row is switched off, never deleted.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from connect.platform.common.errors import ValidationError

MAX_NAME = 200
MAX_CODE = 40
_PAYER_ID = re.compile(r"^[A-Za-z0-9._\-]{1,80}$")


@dataclass(frozen=True, slots=True)
class EligibilityPayerSetting:
    payer_id: str
    """The eligibility provider's id for the payer."""
    updated_at: datetime
    name: str = ""
    """The payer's name; given for a payer the organization added."""
    payer_type: str = ""
    """A code of coverage's `payer_type` list."""
    patient_search: str = ""
    """A code of coverage's `eligibility_patient_search` list."""
    provider_search: str = ""
    """A code of coverage's `eligibility_provider_search` list."""
    own: bool = False
    """Added by the organization: not (or not yet) in the provider's catalogue."""
    active: bool = True
    updated_by: UUID | None = None


def _code(value: str, what: str) -> str:
    code = value.strip()
    if len(code) > MAX_CODE:
        raise ValidationError(f"the {what} is a code of at most {MAX_CODE} characters")
    return code


def clean_setting(setting: EligibilityPayerSetting) -> EligibilityPayerSetting:
    payer_id = setting.payer_id.strip()
    if not _PAYER_ID.match(payer_id):
        raise ValidationError("a payer ID is 1 to 80 letters, digits, ., - or _")
    name = " ".join(setting.name.split())
    if len(name) > MAX_NAME:
        raise ValidationError(f"a payer name is at most {MAX_NAME} characters")
    if setting.own and not name:
        raise ValidationError("give the payer you add a description")
    return EligibilityPayerSetting(
        payer_id=payer_id,
        updated_at=setting.updated_at,
        name=name,
        payer_type=_code(setting.payer_type, "payer type"),
        patient_search=_code(setting.patient_search, "patient search option"),
        provider_search=_code(setting.provider_search, "provider search option"),
        own=setting.own,
        active=setting.active,
        updated_by=setting.updated_by,
    )
