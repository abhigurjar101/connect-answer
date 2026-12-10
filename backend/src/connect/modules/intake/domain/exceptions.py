"""GF14 (part 1): the category and the cause of every "Needs you" item.

Each reason an Intake item is raised for (`NeedsReason`) has one category from the
directive's list and one cause class, read from the table below. Nothing is stored on the
item: the reason is kept with it for good (the shared work queue's `kind`), so an item's
category and cause, open or settled, always come from its reason, and the resolution history
keeps them. Routing, buckets and escalation by category are part 2 (Phase 2), not here.

The cause class answers "whose problem was it", so that "staff handle real exceptions, not
AI mistakes" can be counted:

- `real_exception`: something about the order itself a person must decide (a document is
  missing, the payer denied, the client's process asks for a person).
- `ai_mistake`: the AI could not read or sort well enough (a value to confirm, a fax it
  could not name or read).
- `configuration_gap`: something the organization has not set up (a system not connected,
  an order-system step switched off).
- `integration_limitation`: an outside system failed or could not be reached.

The table is code-owned data. A new reason must be added here: a test fails otherwise
(`test_exception_catalogue.py`).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Literal, get_args

from connect.modules.intake.domain.workflow import NeedsReason
from connect.platform.common.errors import ValidationError

Category = Literal[
    "missing_information",
    "conflicting_information",
    "invalid_documentation",
    "qualification_failure",
    "quantity_discrepancy",
    "temporal_failure",
    "network_restriction",
    "authorization_issue",
    "integration_failure",
    "configuration_gap",
    "ai_processing_failure",
    "human_approval",
]
CATEGORIES: tuple[Category, ...] = get_args(Category)

CATEGORY_LABEL: dict[Category, str] = {
    "missing_information": "Missing information",
    "conflicting_information": "Conflicting information",
    "invalid_documentation": "Invalid documentation",
    "qualification_failure": "Qualification failure",
    "quantity_discrepancy": "Quantity discrepancy",
    "temporal_failure": "Temporal failure",
    "network_restriction": "Network restriction",
    "authorization_issue": "Authorization issue",
    "integration_failure": "Integration failure",
    "configuration_gap": "Configuration gap",
    "ai_processing_failure": "AI processing failure",
    "human_approval": "Human approval",
}

Cause = Literal["real_exception", "ai_mistake", "configuration_gap", "integration_limitation"]
CAUSES: tuple[Cause, ...] = get_args(Cause)

CAUSE_LABEL: dict[Cause, str] = {
    "real_exception": "Real exception",
    "ai_mistake": "AI or reading mistake",
    "configuration_gap": "Configuration gap",
    "integration_limitation": "Integration limitation",
}


@dataclass(frozen=True, slots=True)
class ExceptionClass:
    category: Category
    cause: Cause


def _c(category: Category, cause: Cause = "real_exception") -> ExceptionClass:
    return ExceptionClass(category, cause)


CATALOGUE: Mapping[str, ExceptionClass] = {
    # Reading and sorting: the AI was not sure enough, or could not read.
    "confirm_field": _c("ai_processing_failure", "ai_mistake"),
    "unknown_fax": _c("ai_processing_failure", "ai_mistake"),
    "check_sorting": _c("ai_processing_failure", "ai_mistake"),
    "unreadable_fax": _c("ai_processing_failure", "ai_mistake"),
    # What the fax says does not agree with itself or with what is on file.
    "which_patient": _c("conflicting_information"),
    "which_order": _c("conflicting_information"),
    "doctor_differs": _c("conflicting_information"),
    "wrong_patient": _c("conflicting_information"),
    "order_system_match": _c("conflicting_information"),
    # Something is missing and someone outside must send it.
    "doctor_not_responding": _c("missing_information"),
    "patient_not_responding": _c("missing_information"),
    "confirm_fax_number": _c("missing_information"),
    # A finding on a document a person must judge.
    "finding_needs_review": _c("invalid_documentation"),
    # The order does not meet a rule.
    "qualify_by_hand": _c("qualification_failure"),
    "insurance_problem": _c("qualification_failure"),
    "same_similar": _c("qualification_failure"),
    "configured_check": _c("qualification_failure"),
    "configured_warning": _c("qualification_failure"),
    # Not enough of a product to fill the order.
    "stock_short": _c("quantity_discrepancy"),
    # Time ran out.
    "step_over_time": _c("temporal_failure"),
    # The payer's authorization.
    "confirm_no_authorization": _c("authorization_issue"),
    "authorization_not_submitted": _c("authorization_issue"),
    "denial": _c("authorization_issue"),
    "authorization_reply": _c("authorization_issue"),
    "authorization_more_info": _c("authorization_issue"),
    "authorization_no_answer": _c("authorization_issue"),
    "authorization_call": _c("authorization_issue"),
    "authorization_review": _c("authorization_issue"),
    # An outside system failed or its answer is not known.
    "system_problem": _c("integration_failure", "integration_limitation"),
    "delivery_unknown": _c("integration_failure", "integration_limitation"),
    "delivery_failed": _c("integration_failure", "integration_limitation"),
    "step_keeps_failing": _c("integration_failure", "integration_limitation"),
    "order_system_failed": _c("integration_failure", "integration_limitation"),
    # Something the organization has not set up.
    "not_connected": _c("configuration_gap", "configuration_gap"),
    "order_system_off": _c("configuration_gap", "configuration_gap"),
    # A person's decision the organization or its process asks for.
    "approve_step": _c("human_approval"),
    "ready_for_review": _c("human_approval"),
    "confirm_setup_time": _c("human_approval"),
    "custom_step": _c("human_approval"),
    "process_stop": _c("human_approval"),
    "order_on_hold": _c("human_approval"),
    "process_task": _c("human_approval"),
    "inbox_document": _c("human_approval"),
    "audit_check": _c("human_approval"),
    "docs_filed": _c("human_approval"),
    "send_check": _c("human_approval"),
    "endpoint_task": _c("human_approval"),
    # GF16: a step of the order system a person does by hand, raised by `integrations` on
    # the record it was for (not an Intake reason; listed so the shared inbox can use it).
    "order_system": _c("integration_failure", "integration_limitation"),
}
"""Each reason's category and cause. Keys are Intake's `NeedsReason`s, and the kinds other
modules raise for Intake's flows (`order_system`, GF16)."""

UNKNOWN = ExceptionClass("human_approval", "real_exception")
"""For a kind this table does not know (an item another module raised): shown as a
person's decision, never as an AI mistake."""


def exception_class(reason: str) -> ExceptionClass:
    """The category and cause of an item raised for this reason."""
    return CATALOGUE.get(reason, UNKNOWN)


def reasons_in(categories: Iterable[str]) -> frozenset[NeedsReason]:
    """The Intake reasons of these categories. Refuses a category not on the list."""
    wanted = frozenset(categories)
    unknown = wanted - frozenset(CATEGORIES)
    if unknown:
        raise ValidationError(f"'{sorted(unknown)[0]}' is not an exception category")
    return frozenset(
        reason for reason in get_args(NeedsReason) if CATALOGUE[reason].category in wanted
    )


def by_category(counts: Mapping[str, int]) -> dict[Category, int]:
    """Counts by reason added up by category, every category listed (0 when none)."""
    found: dict[Category, int] = dict.fromkeys(CATEGORIES, 0)
    for reason, count in counts.items():
        found[exception_class(reason).category] += count
    return found


def by_cause(counts: Mapping[str, int]) -> dict[Cause, int]:
    """Counts by reason added up by cause, every cause listed (0 when none)."""
    found: dict[Cause, int] = dict.fromkeys(CAUSES, 0)
    for reason, count in counts.items():
        found[exception_class(reason).cause] += count
    return found
