"""HTTP schemas for onboarding, branches, members, and invitations."""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal, cast
from uuid import UUID

from pydantic import BaseModel, Field

from connect.modules.tenants.application.people import MemberView
from connect.modules.tenants.application.permissions import FunctionalityAccess, PersonAccess
from connect.modules.tenants.application.setup import BranchInput, ProfileInput
from connect.modules.tenants.domain.invitation import ROLE_LABELS, Invitation
from connect.modules.tenants.domain.onboarding import Checklist
from connect.modules.tenants.domain.organization import Address, Branch, TenantProfile
from connect.modules.tenants.domain.tenant import ORGANIZATION_TYPE_LABELS, Tenant
from connect.platform.security.catalog import Level


class AddressBody(BaseModel):
    line1: str = Field(default="", max_length=300)
    line2: str = Field(default="", max_length=300)
    city: str = Field(default="", max_length=150)
    state: str = Field(default="", max_length=20)
    postal_code: str = Field(default="", max_length=20)

    def to_domain(self) -> Address:
        return Address(
            line1=self.line1,
            line2=self.line2,
            city=self.city,
            state=self.state,
            postal_code=self.postal_code,
        )

    @classmethod
    def of(cls, address: Address) -> AddressBody:
        return cls(
            line1=address.line1,
            line2=address.line2,
            city=address.city,
            state=address.state,
            postal_code=address.postal_code,
        )


class ProfileBody(BaseModel):
    legal_name: str = Field(default="", max_length=300)
    tax_id: str = Field(default="", max_length=30)
    npi: str = Field(default="", max_length=30)
    address: AddressBody = Field(default_factory=AddressBody)
    go_live_date: date | None = None

    def to_input(self) -> ProfileInput:
        return ProfileInput(
            legal_name=self.legal_name,
            tax_id=self.tax_id,
            npi=self.npi,
            address=self.address.to_domain(),
            go_live_date=self.go_live_date,
        )


class ProfileResponse(ProfileBody):
    complete: bool
    # False for a business outside healthcare, which is not asked for a Tax ID or NPI.
    medical: bool
    updated_at: datetime | None

    @classmethod
    def of(cls, profile: TenantProfile) -> ProfileResponse:
        return cls(
            legal_name=profile.legal_name,
            tax_id=profile.tax_id,
            npi=profile.npi,
            address=AddressBody.of(profile.address),
            go_live_date=profile.go_live_date,
            complete=profile.is_complete,
            medical=profile.medical,
            updated_at=profile.updated_at,
        )


class BranchBody(BaseModel):
    name: str = Field(max_length=200)
    address: AddressBody = Field(default_factory=AddressBody)
    phone: str = Field(default="", max_length=40)
    npi: str = Field(default="", max_length=30)

    def to_input(self) -> BranchInput:
        return BranchInput(
            name=self.name, address=self.address.to_domain(), phone=self.phone, npi=self.npi
        )


class BranchResponse(BranchBody):
    id: UUID

    @classmethod
    def of(cls, branch: Branch) -> BranchResponse:
        return cls(
            id=branch.id,
            name=branch.name,
            address=AddressBody.of(branch.address),
            phone=branch.phone,
            npi=branch.npi,
        )


class SectionResponse(BaseModel):
    key: str
    title: str
    description: str
    status: str
    required: bool
    skippable: bool


class OnboardingResponse(BaseModel):
    tenant_id: UUID
    name: str
    code: str
    organization_type: str
    organization_type_label: str
    medical: bool
    lifecycle_status: str
    your_role: str
    can_manage: bool
    percent: int
    completed: int
    total: int
    can_request_go_live: bool
    sections: list[SectionResponse]

    @classmethod
    def of(
        cls, tenant: Tenant, checklist: Checklist, *, role: str, can_manage: bool
    ) -> OnboardingResponse:
        return cls(
            tenant_id=tenant.id.value,
            name=tenant.name,
            code=tenant.code,
            organization_type=tenant.organization_type,
            organization_type_label=ORGANIZATION_TYPE_LABELS[tenant.organization_type],
            medical=tenant.healthcare_enabled,
            lifecycle_status=tenant.lifecycle_status,
            your_role=role,
            can_manage=can_manage,
            percent=checklist.percent,
            completed=checklist.completed,
            total=checklist.total,
            can_request_go_live=checklist.can_request_go_live and can_manage,
            sections=[
                SectionResponse(
                    key=item.key,
                    title=item.title,
                    description=item.description,
                    status=item.status,
                    required=item.required,
                    skippable=item.skippable,
                )
                for item in checklist.sections
            ],
        )


class MemberResponse(BaseModel):
    user_id: UUID
    email: str
    full_name: str
    role: str
    role_label: str
    joined_at: datetime
    is_you: bool

    @classmethod
    def of(cls, member: MemberView, *, you: UUID) -> MemberResponse:
        return cls(
            user_id=member.user_id,
            email=member.email,
            full_name=member.full_name,
            role=member.role,
            role_label=ROLE_LABELS.get(member.role, member.role),
            joined_at=member.joined_at,
            is_you=member.user_id == you,
        )


class InviteBody(BaseModel):
    email: str = Field(max_length=254)
    role: str = Field(max_length=20)


class RoleBody(BaseModel):
    role: str = Field(max_length=20)


class InvitationResponse(BaseModel):
    id: UUID
    email: str
    role: str
    role_label: str
    state: str
    created_at: datetime
    expires_at: datetime | None

    @classmethod
    def of(cls, invitation: Invitation, *, now: datetime) -> InvitationResponse:
        return cls(
            id=invitation.id,
            email=invitation.email,
            role=invitation.role,
            role_label=ROLE_LABELS.get(invitation.role, invitation.role),
            state=invitation.state(now=now),
            created_at=invitation.created_at,
            expires_at=invitation.expires_at,
        )


class PeopleResponse(BaseModel):
    members: list[MemberResponse]
    invitations: list[InvitationResponse]


LevelName = Literal["deny", "read", "write"]


def level_name(level: Level) -> LevelName:
    return cast(LevelName, level.name.lower())


class PermissionLevelBody(BaseModel):
    """The level to set on the person. Removing it (DELETE) follows the role again."""

    level: LevelName


class FunctionalityAccessResponse(BaseModel):
    code: str
    name: str
    from_role: LevelName
    # None when nothing is set on the person.
    on_person: LevelName | None
    effective: LevelName

    @classmethod
    def of(cls, item: FunctionalityAccess) -> FunctionalityAccessResponse:
        return cls(
            code=item.code,
            name=item.name,
            from_role=level_name(item.from_role),
            on_person=None if item.on_person is None else level_name(item.on_person),
            effective=level_name(item.effective),
        )


class FeatureAccessResponse(BaseModel):
    code: str
    name: str
    functionalities: list[FunctionalityAccessResponse]


class PersonAccessResponse(BaseModel):
    user_id: UUID
    email: str
    full_name: str
    role: str
    role_label: str
    # Why this person's permissions cannot be changed, or "" when they can.
    locked: str
    features: list[FeatureAccessResponse]

    @classmethod
    def of(cls, access: PersonAccess, *, email: str, full_name: str) -> PersonAccessResponse:
        return cls(
            user_id=access.user_id,
            email=email,
            full_name=full_name,
            role=access.role,
            role_label=ROLE_LABELS.get(access.role, access.role),
            locked=access.locked,
            features=[
                FeatureAccessResponse(
                    code=feature.code,
                    name=feature.name,
                    functionalities=[
                        FunctionalityAccessResponse.of(item) for item in feature.functionalities
                    ],
                )
                for feature in access.features
            ],
        )
