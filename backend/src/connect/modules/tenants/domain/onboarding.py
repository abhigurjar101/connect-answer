"""The setup checklist a tenant works through after registering.

The list depends on the organization type. A section is `completed` from the data it
covers, never from a flag someone ticks. `skipped` is a choice the administrator can
undo by filling the section in. `coming_soon` sections are shown but do not count.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from connect.modules.tenants.domain.tenant import LifecycleStatus, OrganizationType, is_medical
from connect.platform.common.errors import ValidationError

SectionKey = Literal[
    "organization_profile",
    "branches",
    "users",
    "branding",
    "communication",
    "compliance",
]
SectionStatus = Literal["completed", "pending", "skipped", "coming_soon"]


@dataclass(frozen=True, slots=True)
class OnboardingFacts:
    """What the checklist is computed from."""

    organization_type: OrganizationType
    lifecycle_status: LifecycleStatus
    profile_complete: bool
    branch_count: int
    member_count: int
    invitation_count: int
    skipped: frozenset[str]


@dataclass(frozen=True, slots=True)
class Section:
    key: SectionKey
    title: str
    description: str
    status: SectionStatus
    required: bool
    skippable: bool


@dataclass(frozen=True, slots=True)
class Checklist:
    sections: tuple[Section, ...]
    completed: int
    total: int
    can_request_go_live: bool

    @property
    def percent(self) -> int:
        return round(100 * self.completed / self.total) if self.total else 0


def parse_skippable(key: str) -> SectionKey:
    if key == "branches":
        return "branches"
    if key == "users":
        return "users"
    raise ValidationError("this section cannot be skipped")


def build_checklist(facts: OnboardingFacts) -> Checklist:
    medical = is_medical(facts.organization_type)

    def status(key: str, done: bool, *, required: bool) -> SectionStatus:
        if done:
            return "completed"
        if not required and key in facts.skipped:
            return "skipped"
        return "pending"

    branches_required = medical
    sections = [
        Section(
            key="organization_profile",
            title="Organization Profile",
            # A business outside healthcare has no NPI, so the step does not ask for one.
            description=(
                "Legal name, Tax ID, NPI, address" if medical else "Business name and address"
            ),
            status=status("organization_profile", facts.profile_complete, required=True),
            required=True,
            skippable=False,
        ),
        Section(
            key="branches",
            title="Branches & Locations",
            description="Add your offices and facilities",
            status=status("branches", facts.branch_count > 0, required=branches_required),
            required=branches_required,
            skippable=not branches_required,
        ),
        Section(
            key="users",
            title="Users & Permissions",
            description="Invite users and choose their roles",
            status=status(
                "users",
                facts.member_count > 1 or facts.invitation_count > 0,
                required=False,
            ),
            required=False,
            skippable=True,
        ),
        Section(
            key="branding",
            title="Branding & Domain",
            description="Logo, brand colors and domain",
            status="coming_soon",
            required=False,
            skippable=False,
        ),
        Section(
            key="communication",
            title="Communication Setup",
            description="Email, SMS and phone configuration",
            status="coming_soon",
            required=False,
            skippable=False,
        ),
    ]
    if medical:
        sections.append(
            Section(
                key="compliance",
                title="Integrations & Compliance",
                description="EHR, HIPAA and BAA, set up with our team",
                status="coming_soon",
                required=False,
                skippable=False,
            )
        )
    counted = [item for item in sections if item.status != "coming_soon"]
    finished = [item for item in counted if item.status in {"completed", "skipped"}]
    required_done = all(item.status == "completed" for item in counted if item.required)
    return Checklist(
        sections=tuple(sections),
        completed=len(finished),
        total=len(counted),
        can_request_go_live=required_done and facts.lifecycle_status == "onboarding",
    )


# ---- Healthcare Core readiness (master prompt 3A) ---------------------------------------
#
# For a medical organization only. Beside the six sections above, and never counted in
# their percent or in go-live: what an organization has set up of order types, doctors,
# payers, fee schedules and code catalogs, read from the modules that keep them; the
# answer to "is this feature ready" with what is missing; and what to set up next, in
# the order each step depends on the one before (user, branch, order types, doctors,
# insurance, fee schedules, catalogs). A business outside healthcare sees none of it.

HealthcareKey = Literal["order_types", "doctors", "payers", "fee_schedules", "code_catalogs"]
Feature = Literal["intake", "orders", "billing", "eligibility"]
FEATURES: tuple[Feature, ...] = ("intake", "orders", "billing", "eligibility")
ItemKey = Literal[
    "users",
    "branch",
    "branch_npi",
    "billing_branch",
    "order_types",
    "doctors",
    "payers",
    "fee_schedules",
    "hcpcs_catalog",
    "icd_catalog",
]

FEATURE_TITLES: dict[Feature, str] = {
    "intake": "Intake",
    "orders": "Orders",
    "billing": "Billing and claims",
    "eligibility": "Eligibility checks",
}

FEATURE_NEEDS: dict[Feature, tuple[ItemKey, ...]] = {
    "intake": ("branch", "order_types", "doctors", "payers", "hcpcs_catalog", "icd_catalog"),
    "orders": ("branch", "order_types", "hcpcs_catalog"),
    "billing": (
        "billing_branch",
        "order_types",
        "payers",
        "fee_schedules",
        "hcpcs_catalog",
        "icd_catalog",
    ),
    "eligibility": ("branch_npi", "payers"),
}
"""What each feature needs before it can carry out real work. A feature a client does not
use is never blocked by another feature's setup (progressive onboarding)."""

LINKS: dict[ItemKey, str] = {
    "users": "/app/users",
    "branch": "/app/branches",
    "branch_npi": "/app/branches",
    "billing_branch": "/app/branches",
    "order_types": "/app/orders?tab=settings",
    "doctors": "/app/directory",
    "payers": "/app/coverage?tab=payers",
    "fee_schedules": "/app/pricing",
    "hcpcs_catalog": "/app/lists",
    "icd_catalog": "/app/orders?tab=settings",
}
"""Where in the workspace each item is set up."""


@dataclass(frozen=True, slots=True)
class SetupCounts:
    """What the other modules hold, counted through their own application APIs."""

    order_types_listed: int = 0
    """Active order types in the organization's list."""
    order_types_with_items: int = 0
    """Active order types with at least one default item (HCPCS line) set up."""
    doctors: int = 0
    """Active doctors with an NPI."""
    payers: int = 0
    """Active payers."""
    fee_schedules: int = 0
    """Active fee schedules with a version in effect today."""
    hcpcs_codes: int = 0
    icd_codes: int = 0
    """ICD-10-CM codes from a loaded CMS file (the starting list does not count)."""


@dataclass(frozen=True, slots=True)
class HealthcareFacts:
    medical: bool
    counts: SetupCounts
    users_done: bool
    branch_count: int
    branch_with_npi: bool
    billing_branch_ready: bool
    """The default branch for billing is active and has its NPI and tax id."""


@dataclass(frozen=True, slots=True)
class ReadinessItem:
    key: ItemKey
    title: str
    description: str
    done: bool
    link: str


@dataclass(frozen=True, slots=True)
class HealthcareSection:
    key: HealthcareKey
    title: str
    description: str
    status: Literal["completed", "pending"]
    count: int
    link: str


@dataclass(frozen=True, slots=True)
class Readiness:
    feature: Feature
    title: str
    applies: bool
    """False for a business outside healthcare: nothing is asked of it."""
    ready: bool
    missing: tuple[ReadinessItem, ...]
    done: tuple[ReadinessItem, ...]


@dataclass(frozen=True, slots=True)
class Suggestion:
    step: int
    key: str
    title: str
    description: str
    link: str
    done: bool
    waiting_for: tuple[str, ...]
    """Earlier steps this one depends on that are not done yet."""


@dataclass(frozen=True, slots=True)
class HealthcareSetup:
    applies: bool
    sections: tuple[HealthcareSection, ...]
    suggestions: tuple[Suggestion, ...]
    features: tuple[Readiness, ...]

    @property
    def next_step(self) -> Suggestion | None:
        return next((s for s in self.suggestions if not s.done and not s.waiting_for), None)


def parse_feature(value: str) -> Feature:
    for feature in FEATURES:
        if feature == value:
            return feature
    raise ValidationError("choose intake, orders, billing or eligibility")


def _count(value: int, one: str, many: str) -> str:
    return f"{value} {one if value == 1 else many}"


def readiness_items(facts: HealthcareFacts) -> dict[ItemKey, ReadinessItem]:
    counts = facts.counts

    def item(key: ItemKey, title: str, description: str, done: bool) -> ReadinessItem:
        return ReadinessItem(key, title, description, done, LINKS[key])

    return {
        "users": item(
            "users", "Your team", "Invite the people who will work here", facts.users_done
        ),
        "branch": item(
            "branch", "A branch", "Add at least one office or facility", facts.branch_count > 0
        ),
        "branch_npi": item(
            "branch_npi",
            "A branch with an NPI",
            "Give an active branch its NPI, sent as the provider on eligibility checks",
            facts.branch_with_npi,
        ),
        "billing_branch": item(
            "billing_branch",
            "A default branch for billing",
            "Choose the default branch for billing and give it its NPI and tax id",
            facts.billing_branch_ready,
        ),
        "order_types": item(
            "order_types",
            "Order types with their items",
            "Give at least one order type the items (HCPCS lines) it provides",
            counts.order_types_with_items > 0,
        ),
        "doctors": item(
            "doctors",
            "Referring and ordering doctors",
            "Add at least one doctor with an NPI to the directory",
            counts.doctors > 0,
        ),
        "payers": item(
            "payers",
            "Insurance payers",
            "Add the payers you bill and check eligibility with",
            counts.payers > 0,
        ),
        "fee_schedules": item(
            "fee_schedules",
            "Contracted fee schedules",
            "Add at least one fee schedule with a version in effect today",
            counts.fee_schedules > 0,
        ),
        "hcpcs_catalog": item(
            "hcpcs_catalog",
            "HCPCS code catalog",
            "CMS's HCPCS codes, loaded for you each quarter",
            counts.hcpcs_codes > 0,
        ),
        "icd_catalog": item(
            "icd_catalog",
            "ICD-10 diagnosis catalog",
            "Load CMS's ICD-10-CM code file (or have it refreshed on schedule)",
            counts.icd_codes > 0,
        ),
    }


def healthcare_sections(facts: HealthcareFacts) -> tuple[HealthcareSection, ...]:
    """The five Healthcare Core sections shown beside the checklist. Empty outside
    healthcare."""
    if not facts.medical:
        return ()
    counts = facts.counts

    def section(
        key: HealthcareKey, title: str, description: str, done: bool, count: int, link: str
    ) -> HealthcareSection:
        return HealthcareSection(
            key, title, description, "completed" if done else "pending", count, link
        )

    catalogs = counts.hcpcs_codes > 0 and counts.icd_codes > 0
    return (
        section(
            "order_types",
            "Order and service types",
            f"{_count(counts.order_types_with_items, 'type has', 'types have')} items set up,"
            f" of {counts.order_types_listed} in your list",
            counts.order_types_with_items > 0,
            counts.order_types_with_items,
            LINKS["order_types"],
        ),
        section(
            "doctors",
            "Referring and ordering doctors",
            f"{_count(counts.doctors, 'doctor', 'doctors')} with an NPI",
            counts.doctors > 0,
            counts.doctors,
            LINKS["doctors"],
        ),
        section(
            "payers",
            "Insurance payers",
            _count(counts.payers, "active payer", "active payers"),
            counts.payers > 0,
            counts.payers,
            LINKS["payers"],
        ),
        section(
            "fee_schedules",
            "Contracted fee schedules",
            f"{_count(counts.fee_schedules, 'schedule', 'schedules')} in effect today",
            counts.fee_schedules > 0,
            counts.fee_schedules,
            LINKS["fee_schedules"],
        ),
        section(
            "code_catalogs",
            "Billing and diagnosis code catalogs",
            f"{counts.hcpcs_codes:,} HCPCS and {counts.icd_codes:,} ICD-10 codes loaded",
            catalogs,
            counts.hcpcs_codes + counts.icd_codes,
            LINKS["icd_catalog"] if counts.hcpcs_codes else LINKS["hcpcs_catalog"],
        ),
    )


def feature_readiness(facts: HealthcareFacts, feature: Feature) -> Readiness:
    """Whether a feature has what it needs, and what is missing with where to set it up.
    Outside healthcare nothing is asked: the answer is ready and does not apply."""
    title = FEATURE_TITLES[feature]
    if not facts.medical:
        return Readiness(feature, title, applies=False, ready=True, missing=(), done=())
    items = readiness_items(facts)
    needed = [items[key] for key in FEATURE_NEEDS[feature]]
    missing = tuple(item for item in needed if not item.done)
    done = tuple(item for item in needed if item.done)
    return Readiness(feature, title, applies=True, ready=not missing, missing=missing, done=done)


# The onboarding order Dave described: each step depends on the ones before it, except
# the code catalogs, which are system data and may come first.
_STEPS: tuple[tuple[str, tuple[ItemKey, ...], tuple[str, ...]], ...] = (
    ("users", ("users",), ()),
    ("branch", ("branch",), ()),
    ("order_types", ("order_types",), ("branch",)),
    ("doctors", ("doctors",), ("branch",)),
    ("payers", ("payers",), ("branch",)),
    ("fee_schedules", ("fee_schedules",), ("order_types", "payers")),
    ("code_catalogs", ("hcpcs_catalog", "icd_catalog"), ()),
)
_STEP_TITLES = {
    "users": ("Invite your team", "Your first administrator is set; invite the others"),
    "branch": ("Add your branches", "Each office or facility, with its billing identity"),
    "order_types": ("Set up order types", "The services and equipment you provide"),
    "doctors": ("Add referring doctors", "The doctors who refer and order, with NPIs"),
    "payers": ("Add insurance payers", "Who pays, and how eligibility and claims are routed"),
    "fee_schedules": ("Add fee schedules", "Your contracted rates by payer, branch and date"),
    "code_catalogs": ("Load the code catalogs", "HCPCS and ICD-10 codes from CMS"),
}


def setup_suggestions(facts: HealthcareFacts) -> tuple[Suggestion, ...]:
    """What to set up next, in dependency order. Empty outside healthcare."""
    if not facts.medical:
        return ()
    items = readiness_items(facts)
    done = {key: all(items[item].done for item in needs) for key, needs, _after in _STEPS}
    found: list[Suggestion] = []
    for step, (key, needs, after) in enumerate(_STEPS, start=1):
        title, description = _STEP_TITLES[key]
        link = next((items[item].link for item in needs if not items[item].done), None)
        found.append(
            Suggestion(
                step=step,
                key=key,
                title=title,
                description=description,
                link=link or items[needs[0]].link,
                done=done[key],
                waiting_for=tuple(earlier for earlier in after if not done[earlier]),
            )
        )
    return tuple(found)


def build_healthcare(facts: HealthcareFacts) -> HealthcareSetup:
    """Sections, suggestions and every feature's readiness. Empty outside healthcare."""
    features = tuple(feature_readiness(facts, f) for f in FEATURES) if facts.medical else ()
    return HealthcareSetup(
        applies=facts.medical,
        sections=healthcare_sections(facts),
        suggestions=setup_suggestions(facts),
        features=features,
    )
