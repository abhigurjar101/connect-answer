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
