"""The product modules a tenant can be given.

The catalog lives in code because a module is code: adding one means shipping it. Which
tenant has which module is data, set by staff. A tenant with no entry for a module does
not have it.
"""

from dataclasses import dataclass

from connect.platform.common.errors import ValidationError


@dataclass(frozen=True, slots=True)
class Module:
    key: str
    name: str
    description: str


CATALOG: tuple[Module, ...] = (
    Module("brain", "Brain", "The knowledge the AI employees answer from."),
    Module("employees", "AI employees", "Voice and chat employees and their settings."),
    Module("contacts", "Contacts", "Patients, customers, and referral sources."),
    Module("calls", "Calls", "Inbound call handling, recordings, and transcripts."),
    Module("outreach", "Outreach", "Outbound call and message campaigns."),
    Module("intake", "Intake", "New orders and referrals collected by the AI employees."),
    Module("workqueue", "Work queue", "Tasks the AI employees hand to people."),
    Module("workflows", "Workflows", "Rules that route work and trigger follow-ups."),
    Module("plans", "Plans", "Insurance plans and coverage rules."),
    Module("billing", "Billing", "Invoices and payments for the tenant's own customers."),
)

_BY_KEY = {module.key: module for module in CATALOG}
MODULE_KEYS: frozenset[str] = frozenset(_BY_KEY)


def parse_module(key: str) -> Module:
    module = _BY_KEY.get(key.strip().lower())
    if module is None:
        raise ValidationError("unknown module")
    return module
