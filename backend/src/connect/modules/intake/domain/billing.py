"""The billing branch with what a prior authorization request may need beyond the claim's
billing identity.

The `BillingBranch` port returns a `Branch`; the host returns this subclass when it knows
more, so nothing that reads a plain `Branch` changes. Every value is optional: a payer's
rules decide which ones a request needs, and a missing one becomes a task for a person.
"""

from __future__ import annotations

from dataclasses import dataclass

from connect.modules.intake.domain.rules import Branch


@dataclass(frozen=True, slots=True)
class BillingOffice(Branch):
    address_line1: str = ""
    address_line2: str = ""
    city: str = ""
    state: str = ""
    zip: str = ""
    phone: str = ""
    taxonomy_code: str = ""
    """The branch's taxonomy (specialty) code, kept by `tenants` with its billing identity."""
    submitter_id: str = ""
    """The organization's Availity submitter id, kept by `coverage` in Eligibility settings.
    One per organization: a payer that needs its own id is not covered yet."""
