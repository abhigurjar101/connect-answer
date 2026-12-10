"""A payer's other details, as the old Insurance Provider and Billing Payer screens kept
them: plain values a person writes and reads, kept as written (`coverage_payers.details`,
t_0086).

They are general billing settings (tax type, provider number, admin and penalty fees, the
physician and taxonomy codes printed on claims), portal and remittance contacts, the
compliance and eligibility choices, the claim payer configuration (transmission,
submission, claim status follow-up), the EDI transactions the payer supports, and the
fields of the payer's PAR documents. A select's value is a code of a list of values
(`coverage`'s lists, a workflow or a rule set); the list owns its wording.

Each field has one kind. Unknown fields are refused; empty and false values are left out.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any, Literal

from connect.platform.common.errors import ValidationError

DetailKind = Literal["text", "flag", "number", "list"]

PAYER_DETAILS: dict[str, DetailKind] = {
    # General information
    "tax_type": "text",
    "group": "text",
    "legacy_code": "text",
    "provider_number": "text",
    "fee_schedule_type": "text",
    "ignore_creating_order": "flag",
    "percentage": "text",
    "override_charges": "flag",
    "custom_field_1": "text",
    "additional_classification": "text",
    "admin_fee_hcpcs": "text",
    "admin_fee_percent": "text",
    "admin_fee_flat": "text",
    "physician_first_name": "text",
    "physician_last_name": "text",
    "rendering_npi": "text",
    "shared_taxonomy_24j": "text",
    "billing_taxonomy": "text",
    "payment_terms": "text",
    "penalty_hcpcs": "text",
    "penalty_percent": "text",
    "penalty_flat": "text",
    "penalty_workflow": "text",
    "wfs_post_penalty": "flag",
    "invoice_message": "text",
    # Portal registration
    "portal_type": "text",
    "portal_email": "text",
    "portal_claims": "text",
    "verification_url": "text",
    "portal_comment": "text",
    # Compliance
    "mark_compliant": "flag",
    "tracking_bucket": "flag",
    "bucket": "text",
    "rule_group": "text",
    "long_term_report": "flag",
    "long_term_rule_group": "text",
    "interval_days": "number",
    # Eligibility
    "default_covered": "flag",
    "insurance_type": "text",
    "eligibility_field_config": "text",
    "preferred_provider": "text",
    "service_type": "text",
    "default_network": "text",
    # Billing payer configuration
    "facility_billing": "flag",
    "transmission_type": "text",
    "submission": "text",
    "enrollment_required": "flag",
    "send_advance_payment": "flag",
    "pricing_methodology": "text",
    "hcpcs_description_in_claims": "flag",
    "taxonomy_in_24j": "flag",
    "auto_claim_status": "flag",
    "status_after_days": "number",
    "workflow_after_request": "text",
    "response_wait_days": "number",
    "workflow_no_response": "text",
    # Remits
    "remit_contact": "text",
    "remit_type": "text",
    "remit_phone": "text",
    "remit_email": "text",
    "remit_payer_name": "text",
    "remit_url": "text",
    "remit_comments": "text",
    # Billing payer (EDI)
    "claim_filing_indicator": "text",
    "submission_type": "text",
    "edi_277_accept": "text",
    "edi_277_reject": "text",
    "enrollment": "text",
    "edi_837p": "flag",
    "edi_837i": "flag",
    "edi_835": "flag",
    "primary_support": "flag",
    "secondary_support": "flag",
    "tertiary_support": "flag",
    "professional_claim_sub": "flag",
    "institutional_claim_sub": "flag",
    "edi_276": "flag",
    # PAR documents: each field as "kind:label" (kind is input, radio or check).
    "par_fields": "list",
}

MAX_TEXT = 500
MAX_NUMBER = 3650
MAX_LIST = 100
PAR_KINDS = ("input", "radio", "check")
_PAR_FIELD = re.compile(r"^(input|radio|check):.{1,120}$")


def clean_payer_details(values: Mapping[str, Any], name: str) -> dict[str, Any]:
    """The known fields, each of its kind; empty and false values left out."""
    kept: dict[str, Any] = {}
    for key, value in values.items():
        kind = PAYER_DETAILS.get(key)
        if kind is None:
            raise ValidationError(f"{key} is not a detail of a payer")
        if value is None or value == "" or value is False or value == []:
            continue
        if kind == "text":
            text = " ".join(str(value).split())
            if len(text) > MAX_TEXT:
                raise ValidationError(f"{key} for {name} is at most {MAX_TEXT} characters")
            if text:
                kept[key] = text
        elif kind == "flag":
            kept[key] = bool(value)
        elif kind == "number":
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValidationError(f"{key} for {name} is a whole number")
            if not 0 <= value <= MAX_NUMBER:
                raise ValidationError(f"{key} for {name} is 0 to {MAX_NUMBER}")
            kept[key] = value
        else:
            if not isinstance(value, list | tuple):
                raise ValidationError(f"{key} for {name} is a list")
            items = [" ".join(str(item).split()) for item in value]  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]
            items = [item for item in items if item]
            if len(items) > MAX_LIST:
                raise ValidationError(f"{key} for {name} holds at most {MAX_LIST} values")
            for item in items:
                if not _PAR_FIELD.match(item):
                    raise ValidationError(
                        f"a PAR document field for {name} is input, radio or check, then a label"
                    )
            if items:
                kept[key] = list(dict.fromkeys(items))
    return kept
