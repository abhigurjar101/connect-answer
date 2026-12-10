"""HTTP schemas for onboarding, branches, members, and invitations."""

from __future__ import annotations

from dataclasses import fields
from datetime import date, datetime
from typing import Literal, cast
from uuid import UUID

from pydantic import BaseModel, Field

from connect.modules.tenants.application.people import MemberView
from connect.modules.tenants.application.permissions import FunctionalityAccess, PersonAccess
from connect.modules.tenants.application.setup import BranchInput, ProfileInput
from connect.modules.tenants.domain.branch_details import (
    CONTACT_METHODS,
    CONTRACT_TYPES,
    PAYMENT_PROVIDERS,
    TAX_ID_TYPES,
    BranchDetails,
    TicketTemplate,
)
from connect.modules.tenants.domain.invitation import ROLE_LABELS, Invitation
from connect.modules.tenants.domain.onboarding import Checklist
from connect.modules.tenants.domain.organization import Address, Branch, TenantProfile
from connect.modules.tenants.domain.staff_profile import (
    BOOKING_TYPES,
    ORDER_GROUP_TYPES,
    SKILL_SETS,
    TEAM_TYPES,
    TECHNICIAN_TYPES,
    USER_TYPES,
    StaffProfile,
)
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
    phone: str = Field(default="", max_length=40)
    fax: str = Field(default="", max_length=40)
    email: str = Field(default="", max_length=254)

    def to_input(self) -> ProfileInput:
        return ProfileInput(
            legal_name=self.legal_name,
            tax_id=self.tax_id,
            npi=self.npi,
            address=self.address.to_domain(),
            go_live_date=self.go_live_date,
            phone=self.phone,
            fax=self.fax,
            email=self.email,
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
            phone=profile.phone,
            fax=profile.fax,
            email=profile.email,
            complete=profile.is_complete,
            medical=profile.medical,
            updated_at=profile.updated_at,
        )


class BranchBody(BaseModel):
    name: str = Field(max_length=200)
    address: AddressBody = Field(default_factory=AddressBody)
    phone: str = Field(default="", max_length=40)
    npi: str = Field(default="", max_length=30)
    tax_id: str | None = Field(default=None, max_length=30)
    """Leave out to keep the tax id the branch has; an empty string removes it. The full
    value is never sent back."""
    ptan: str = Field(default="", max_length=30)
    taxonomy_code: str = Field(default="", max_length=20)
    time_zone: str = Field(default="", max_length=64)
    """An IANA name such as America/New_York. Empty means the organization's own."""
    default_billing: bool = False
    """At most one branch is the default for billing; choosing one clears the other."""
    details: BranchDetailsModel | None = None
    """None keeps what the branch has. Its delivery ticket templates change through their
    own routes and are kept either way."""
    bank_account: str | None = Field(default=None, max_length=40)
    """Like the tax id: leave out to keep it, an empty string removes it. Never sent back in
    full."""

    def to_input(self) -> BranchInput:
        return BranchInput(
            name=self.name,
            address=self.address.to_domain(),
            phone=self.phone,
            npi=self.npi,
            tax_id=self.tax_id,
            ptan=self.ptan,
            taxonomy_code=self.taxonomy_code,
            time_zone=self.time_zone,
            default_billing=self.default_billing,
            details=None if self.details is None else self.details.to_domain(),
            bank_account=self.bank_account,
        )


class TicketTemplateModel(BaseModel):
    id: UUID
    order_type: str
    """The order type whose delivery ticket wording is printed; empty: every type."""
    active: bool
    created_at: datetime
    created_by: UUID | None

    @classmethod
    def of(cls, entry: TicketTemplate) -> TicketTemplateModel:
        return cls(
            id=entry.id,
            order_type=entry.order_type,
            active=entry.active,
            created_at=entry.created_at,
            created_by=entry.created_by,
        )


class BranchDetailsModel(BaseModel):
    """The old Branch Office page's plainer values. Codes come from `/branch-choices`."""

    in_house: bool = False
    default_npi: bool = False
    """At most one branch; choosing one clears the other."""
    default_branch: bool = False
    """At most one branch; choosing one clears the other."""
    company: str = Field(default="", max_length=200)
    alias_name: str = Field(default="", max_length=120)
    tax_id_type: str = Field(default="", max_length=10)
    branch_no: str = Field(default="", max_length=40)
    dba: str = Field(default="", max_length=200)
    legacy_reference: str = Field(default="", max_length=60)
    bank_name: str = Field(default="", max_length=120)
    performing_clia: str = Field(default="", max_length=20)
    reporting_clia: str = Field(default="", max_length=20)
    fee_schedule_id: UUID | None = None
    facility_contract_type: str = Field(default="", max_length=30)
    physician_first_name: str = Field(default="", max_length=60)
    physician_last_name: str = Field(default="", max_length=60)
    facility_name_box32: str = Field(default="", max_length=120)
    rendering_npi: str = Field(default="", max_length=20)
    shared_taxonomy_24j: str = Field(default="", max_length=20)
    payment_provider: str = Field(default="", max_length=30)
    notes: str = Field(default="", max_length=2000)
    preferred_contact_method: str = Field(default="", max_length=10)
    alternate_phone: str = Field(default="", max_length=40)
    fax: str = Field(default="", max_length=40)
    email: str = Field(default="", max_length=254)
    pay_to: AddressBody = Field(default_factory=AddressBody)
    """Empty: claims use the billing address."""
    ticket_templates: list[TicketTemplateModel] = Field(default_factory=list)
    """Read only here."""

    def to_domain(self) -> BranchDetails:
        return BranchDetails(
            in_house=self.in_house,
            default_npi=self.default_npi,
            default_branch=self.default_branch,
            company=self.company,
            alias_name=self.alias_name,
            tax_id_type=self.tax_id_type,
            branch_no=self.branch_no,
            dba=self.dba,
            legacy_reference=self.legacy_reference,
            bank_name=self.bank_name,
            performing_clia=self.performing_clia,
            reporting_clia=self.reporting_clia,
            fee_schedule_id=self.fee_schedule_id,
            facility_contract_type=self.facility_contract_type,
            physician_first_name=self.physician_first_name,
            physician_last_name=self.physician_last_name,
            facility_name_box32=self.facility_name_box32,
            rendering_npi=self.rendering_npi,
            shared_taxonomy_24j=self.shared_taxonomy_24j,
            payment_provider=self.payment_provider,
            notes=self.notes,
            preferred_contact_method=self.preferred_contact_method,
            alternate_phone=self.alternate_phone,
            fax=self.fax,
            email=self.email,
            pay_to=self.pay_to.to_domain(),
        )

    @classmethod
    def of(cls, details: BranchDetails) -> BranchDetailsModel:
        return cls(
            in_house=details.in_house,
            default_npi=details.default_npi,
            default_branch=details.default_branch,
            company=details.company,
            alias_name=details.alias_name,
            tax_id_type=details.tax_id_type,
            branch_no=details.branch_no,
            dba=details.dba,
            legacy_reference=details.legacy_reference,
            bank_name=details.bank_name,
            performing_clia=details.performing_clia,
            reporting_clia=details.reporting_clia,
            fee_schedule_id=details.fee_schedule_id,
            facility_contract_type=details.facility_contract_type,
            physician_first_name=details.physician_first_name,
            physician_last_name=details.physician_last_name,
            facility_name_box32=details.facility_name_box32,
            rendering_npi=details.rendering_npi,
            shared_taxonomy_24j=details.shared_taxonomy_24j,
            payment_provider=details.payment_provider,
            notes=details.notes,
            preferred_contact_method=details.preferred_contact_method,
            alternate_phone=details.alternate_phone,
            fax=details.fax,
            email=details.email,
            pay_to=AddressBody.of(details.pay_to),
            ticket_templates=[TicketTemplateModel.of(item) for item in details.ticket_templates],
        )


class ChoiceModel(BaseModel):
    value: str
    label: str


class BranchChoicesResponse(BaseModel):
    tax_id_types: list[ChoiceModel]
    contact_methods: list[ChoiceModel]
    contract_types: list[ChoiceModel]
    payment_providers: list[ChoiceModel]

    @classmethod
    def build(cls) -> BranchChoicesResponse:
        def pairs(found: dict[str, str]) -> list[ChoiceModel]:
            return [ChoiceModel(value=key, label=label) for key, label in found.items()]

        return cls(
            tax_id_types=pairs(TAX_ID_TYPES),
            contact_methods=pairs(CONTACT_METHODS),
            contract_types=pairs(CONTRACT_TYPES),
            payment_providers=pairs(PAYMENT_PROVIDERS),
        )


class TicketTemplateBody(BaseModel):
    order_type: str = Field(default="", max_length=20)


BranchBody.model_rebuild()


class BranchResponse(BaseModel):
    id: UUID
    name: str
    address: AddressBody
    phone: str
    npi: str
    tax_id_last4: str
    """The last four digits of the tax id, or empty when the branch has none."""
    ptan: str
    taxonomy_code: str
    time_zone: str
    default_billing: bool
    active: bool
    bank_account_last4: str
    """The last four digits of the bank account, or empty."""
    details: BranchDetailsModel
    parent_branch_id: UUID | None = None
    """The branch this one reports under (roll-up reports only), and the days it applies."""
    parent_from: date | None = None
    parent_until: date | None = None

    @classmethod
    def of(cls, branch: Branch) -> BranchResponse:
        return cls(
            id=branch.id,
            name=branch.name,
            address=AddressBody.of(branch.address),
            phone=branch.phone,
            npi=branch.npi,
            tax_id_last4=branch.tax_id_last4,
            ptan=branch.ptan,
            taxonomy_code=branch.taxonomy_code,
            time_zone=branch.time_zone,
            default_billing=branch.default_billing,
            active=branch.active,
            bank_account_last4=branch.bank_account_last4,
            details=BranchDetailsModel.of(branch.details or BranchDetails()),
            parent_branch_id=branch.parent_branch_id,
            parent_from=branch.parent_from,
            parent_until=branch.parent_until,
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
            role_label=ROLE_LABELS.get(member.role) or member.role_label or member.role,
            joined_at=member.joined_at,
            is_you=member.user_id == you,
        )


class StaffProfileModel(BaseModel):
    """A person's work profile. Codes come from `/staff-profile-choices`; the ids name a
    branch, a directory doctor or place, a payer and inventory locations."""

    first_name: str = Field(default="", max_length=60)
    last_name: str = Field(default="", max_length=60)
    phone: str = Field(default="", max_length=40)
    branch_id: UUID | None = None
    time_zone: str = Field(default="", max_length=64)
    non_calendar_legacy_id: str = Field(default="", max_length=40)
    booking_type: str = Field(default="", max_length=20)
    team_type: str = Field(default="", max_length=20)
    user_type: str = Field(default="", max_length=20)
    physician_id: UUID | None = None
    legacy_technician_no: str = Field(default="", max_length=40)
    facility_id: UUID | None = None
    payer_id: str = Field(default="", max_length=60)
    legacy_sales_id: str = Field(default="", max_length=40)
    technician_type: str = Field(default="", max_length=20)
    skill_set: str = Field(default="", max_length=20)
    warehouse_id: UUID | None = None
    vehicle_id: UUID | None = None
    order_group_type: str = Field(default="", max_length=20)
    facility_level_access: bool = False
    notes: str = Field(default="", max_length=2000)

    def to_domain(self) -> StaffProfile:
        return StaffProfile(**self.model_dump())

    @classmethod
    def of(cls, profile: StaffProfile) -> StaffProfileModel:
        return cls(**{item.name: getattr(profile, item.name) for item in fields(profile)})


class StaffProfileChoicesResponse(BaseModel):
    user_types: list[ChoiceModel]
    booking_types: list[ChoiceModel]
    team_types: list[ChoiceModel]
    technician_types: list[ChoiceModel]
    skill_sets: list[ChoiceModel]
    order_group_types: list[ChoiceModel]

    @classmethod
    def build(cls) -> StaffProfileChoicesResponse:
        def pairs(found: dict[str, str]) -> list[ChoiceModel]:
            return [ChoiceModel(value=key, label=label) for key, label in found.items()]

        return cls(
            user_types=pairs(USER_TYPES),
            booking_types=pairs(BOOKING_TYPES),
            team_types=pairs(TEAM_TYPES),
            technician_types=pairs(TECHNICIAN_TYPES),
            skill_sets=pairs(SKILL_SETS),
            order_group_types=pairs(ORDER_GROUP_TYPES),
        )


class InviteBody(BaseModel):
    email: str = Field(max_length=254)
    role: str = Field(max_length=32)
    profile: StaffProfileModel | None = None
    """The person's work profile, kept for when they accept."""


class RoleBody(BaseModel):
    role: str = Field(max_length=32)


class InvitationResponse(BaseModel):
    id: UUID
    email: str
    role: str
    role_label: str
    state: str
    created_at: datetime
    expires_at: datetime | None

    @classmethod
    def of(
        cls, invitation: Invitation, *, now: datetime, names: dict[str, str] | None = None
    ) -> InvitationResponse:
        return cls(
            id=invitation.id,
            email=invitation.email,
            role=invitation.role,
            role_label=ROLE_LABELS.get(invitation.role)
            or (names or {}).get(invitation.role, invitation.role),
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
    def of(
        cls, access: PersonAccess, *, email: str, full_name: str, role_label: str = ""
    ) -> PersonAccessResponse:
        return cls(
            user_id=access.user_id,
            email=email,
            full_name=full_name,
            role=access.role,
            role_label=ROLE_LABELS.get(access.role) or role_label or access.role,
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
