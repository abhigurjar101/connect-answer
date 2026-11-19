"""What an organization's own people may do: the tenant permission catalog (blueprint 09 §1).

Features group functionalities; a route asks for one functionality at a level. Grants come
from the person's role (`role_permission`) and from the person (`user_permission`), at
level 0 deny, 1 read or 2 write. A deny anywhere wins; otherwise the highest grant counts;
no grant at all is a deny.

The catalog is defined here, in code, and the fleet runner copies it into every tenant
database (`auth_feature`, `auth_functionality`). Each system role's defaults are written
once; an organization's later changes to them are kept. The defaults match what each role
could do before the catalog existed, so turning the checks on changes nobody's access.

Staff are not in this catalog. Their permissions are Entra app roles (`permissions.py`).
"""

from collections.abc import Iterable
from dataclasses import dataclass
from enum import IntEnum


class Level(IntEnum):
    DENY = 0
    READ = 1
    WRITE = 2


@dataclass(frozen=True, slots=True)
class Functionality:
    code: str
    name: str


@dataclass(frozen=True, slots=True)
class Feature:
    code: str
    module: str
    name: str
    functionalities: tuple[Functionality, ...]


ORGANIZATION_SETUP = "organization.setup"
ORGANIZATION_PEOPLE = "organization.people"

SALES_AGENT_SETTINGS = "sales_agent.settings"
SALES_AGENT_LEADS = "sales_agent.leads"
SALES_AGENT_EMAILS = "sales_agent.emails"
SALES_AGENT_BRAIN = "sales_agent.brain"
SALES_AGENT_MAILBOX = "sales_agent.mailbox"
SALES_AGENT_SENDING = "sales_agent.sending"
SALES_AGENT_REPLIES = "sales_agent.replies"
SALES_AGENT_REPORTS = "sales_agent.reports"

BILLING_ACCOUNT = "billing.account"
BILLING_EMPLOYEES = "billing.employees"

FEATURES: tuple[Feature, ...] = (
    Feature(
        code="organization",
        module="tenants",
        name="Organization",
        functionalities=(
            Functionality(
                ORGANIZATION_SETUP, "Setup checklist, business profile, branches and go-live"
            ),
            Functionality(ORGANIZATION_PEOPLE, "People, their roles and invitations"),
        ),
    ),
    Feature(
        code="sales_agent",
        module="outreach",
        name="Sam, the sales agent",
        functionalities=(
            Functionality(SALES_AGENT_SETTINGS, "Sam's status, hiring Sam and Sam's settings"),
            Functionality(SALES_AGENT_LEADS, "Leads, lead files and lead groups"),
            Functionality(
                SALES_AGENT_EMAILS, "Emails, follow-ups, writing style, drafts and test emails"
            ),
            Functionality(SALES_AGENT_BRAIN, "What Sam knows: facts, websites and questions"),
            Functionality(SALES_AGENT_MAILBOX, "The mailbox Sam sends from"),
            Functionality(SALES_AGENT_SENDING, "Sending to leads, and starting and pausing Sam"),
            Functionality(SALES_AGENT_REPLIES, "Replies and hand-offs"),
            Functionality(SALES_AGENT_REPORTS, "Reports and summaries"),
        ),
    ),
    Feature(
        code="billing",
        module="plans",
        name="Billing",
        functionalities=(
            Functionality(BILLING_ACCOUNT, "The billing page and the card on file"),
            Functionality(BILLING_EMPLOYEES, "Hiring and cancelling AI employees"),
        ),
    ),
)

FUNCTIONALITIES: frozenset[str] = frozenset(
    item.code for feature in FEATURES for item in feature.functionalities
)

# What each system role starts with. Every role names every functionality, so a missing
# entry can never be mistaken for a grant. A member works with Sam's leads, emails, Brain
# and replies, and sees the rest; hiring, settings, the mailbox, sending to leads and
# sending the summary are for administrators, as they were before the catalog. So are
# billing and hiring; a member sees which AI employees there are.
_ADMINISTRATOR: dict[str, Level] = dict.fromkeys(
    (
        BILLING_ACCOUNT,
        BILLING_EMPLOYEES,
        ORGANIZATION_SETUP,
        ORGANIZATION_PEOPLE,
        SALES_AGENT_SETTINGS,
        SALES_AGENT_LEADS,
        SALES_AGENT_EMAILS,
        SALES_AGENT_BRAIN,
        SALES_AGENT_MAILBOX,
        SALES_AGENT_SENDING,
        SALES_AGENT_REPLIES,
        SALES_AGENT_REPORTS,
    ),
    Level.WRITE,
)
ROLE_DEFAULTS: dict[str, dict[str, Level]] = {
    "owner": dict(_ADMINISTRATOR),
    "admin": dict(_ADMINISTRATOR),
    "member": {
        ORGANIZATION_SETUP: Level.READ,
        ORGANIZATION_PEOPLE: Level.DENY,
        SALES_AGENT_SETTINGS: Level.READ,
        SALES_AGENT_LEADS: Level.WRITE,
        SALES_AGENT_EMAILS: Level.WRITE,
        SALES_AGENT_BRAIN: Level.WRITE,
        SALES_AGENT_MAILBOX: Level.READ,
        SALES_AGENT_SENDING: Level.READ,
        SALES_AGENT_REPLIES: Level.WRITE,
        SALES_AGENT_REPORTS: Level.READ,
        BILLING_ACCOUNT: Level.DENY,
        BILLING_EMPLOYEES: Level.READ,
    },
}


def effective_level(grants: Iterable[int]) -> Level:
    """Deny wins; otherwise the highest grant; nothing granted is a deny."""
    found = [Level(value) for value in grants]
    if not found or Level.DENY in found:
        return Level.DENY
    return max(found)
