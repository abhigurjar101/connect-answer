"""Response bodies for Healthcare Core readiness and the branch tree."""

from __future__ import annotations

from datetime import date
from uuid import UUID

from pydantic import BaseModel

from connect.modules.tenants.domain.branch_tree import TreeNode
from connect.modules.tenants.domain.onboarding import (
    HealthcareSection,
    HealthcareSetup,
    Readiness,
    ReadinessItem,
    Suggestion,
)


class ReadinessItemResponse(BaseModel):
    key: str
    title: str
    description: str
    done: bool
    link: str
    """Where in the workspace it is set up."""

    @classmethod
    def of(cls, item: ReadinessItem) -> ReadinessItemResponse:
        return cls(
            key=item.key,
            title=item.title,
            description=item.description,
            done=item.done,
            link=item.link,
        )


class ReadinessResponse(BaseModel):
    feature: str
    title: str
    applies: bool
    """False for a business outside healthcare: nothing is asked of it."""
    ready: bool
    missing: list[ReadinessItemResponse]
    done: list[ReadinessItemResponse]

    @classmethod
    def of(cls, found: Readiness) -> ReadinessResponse:
        return cls(
            feature=found.feature,
            title=found.title,
            applies=found.applies,
            ready=found.ready,
            missing=[ReadinessItemResponse.of(item) for item in found.missing],
            done=[ReadinessItemResponse.of(item) for item in found.done],
        )


class HealthcareSectionResponse(BaseModel):
    key: str
    title: str
    description: str
    status: str
    count: int
    link: str

    @classmethod
    def of(cls, section: HealthcareSection) -> HealthcareSectionResponse:
        return cls(
            key=section.key,
            title=section.title,
            description=section.description,
            status=section.status,
            count=section.count,
            link=section.link,
        )


class SuggestionResponse(BaseModel):
    step: int
    key: str
    title: str
    description: str
    link: str
    done: bool
    waiting_for: list[str]

    @classmethod
    def of(cls, item: Suggestion) -> SuggestionResponse:
        return cls(
            step=item.step,
            key=item.key,
            title=item.title,
            description=item.description,
            link=item.link,
            done=item.done,
            waiting_for=list(item.waiting_for),
        )


class HealthcareSetupResponse(BaseModel):
    """Shown beside the setup checklist; never counted in its percent or in go-live."""

    applies: bool
    sections: list[HealthcareSectionResponse]
    suggestions: list[SuggestionResponse]
    next_step: str | None
    features: list[ReadinessResponse]

    @classmethod
    def of(cls, found: HealthcareSetup) -> HealthcareSetupResponse:
        step = found.next_step
        return cls(
            applies=found.applies,
            sections=[HealthcareSectionResponse.of(item) for item in found.sections],
            suggestions=[SuggestionResponse.of(item) for item in found.suggestions],
            next_step=step.key if step else None,
            features=[ReadinessResponse.of(item) for item in found.features],
        )


class BranchTreeNodeResponse(BaseModel):
    id: UUID
    name: str
    active: bool
    parent_branch_id: UUID | None
    """The parent on the day asked for; None for a top branch."""
    linked_parent_id: UUID | None
    """The parent the branch is linked to, whether or not the link applies that day."""
    parent_from: date | None
    parent_until: date | None
    depth: int

    @classmethod
    def of(cls, node: TreeNode) -> BranchTreeNodeResponse:
        return cls(
            id=node.id,
            name=node.name,
            active=node.active,
            parent_branch_id=node.parent_id,
            linked_parent_id=node.link.parent_id,
            parent_from=node.link.starts_on if node.link.parent_id else None,
            parent_until=node.link.ends_on if node.link.parent_id else None,
            depth=node.depth,
        )


class BranchParentBody(BaseModel):
    parent_branch_id: UUID | None = None
    """None: the branch becomes a top branch."""
    starts_on: date | None = None
    ends_on: date | None = None
