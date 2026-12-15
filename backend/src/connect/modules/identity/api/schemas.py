"""Account request and response bodies."""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from connect.modules.identity.domain.user import User
from connect.platform.tenancy.directory import TenantAccess


class UserResponse(BaseModel):
    id: UUID
    email: str
    full_name: str


class RegisterRequest(BaseModel):
    """The sign-up form. Lengths are capped here; the rules are checked in the domain,
    so every refusal comes back in the API's own error shape."""

    organization_name: str = Field(max_length=300)
    organization_type: str = Field(max_length=60)
    full_name: str = Field(max_length=300)
    email: str = Field(max_length=254)
    phone: str = Field(max_length=40)
    password: str = Field(max_length=1024)
    accept_terms: bool = False
    terms_version: str = Field(default="", max_length=40)
    invitation_token: str = Field(default="", max_length=200)


class RegisterResponse(BaseModel):
    """`verified` is true only for a registration through an invitation from staff."""

    ok: bool = True
    verified: bool = False


class OrganizationInvitationPreviewResponse(BaseModel):
    email: str
    organization_name: str
    organization_type: str


class EmailRequest(BaseModel):
    email: str = Field(max_length=254)


class TokenRequest(BaseModel):
    token: str = Field(max_length=200)


class OrganizationEmailRequest(BaseModel):
    """Forgot password: the email address, and optionally which organization (D30, D33)."""

    # The organization code (D33), for example "CA-7KQ2M9XA". Empty (D41): every
    # organization where this email has an account gets its own reset email.
    organization: str = Field(default="", max_length=40)
    email: str = Field(max_length=254)


class OrganizationTokenRequest(BaseModel):
    # The organization code (D33), for example "CA-7KQ2M9XA". Email links carry it.
    organization: str = Field(min_length=3, max_length=40)
    token: str = Field(max_length=200)


class ResetPasswordRequest(BaseModel):
    # The organization code (D33), for example "CA-7KQ2M9XA". Email links carry it.
    organization: str = Field(min_length=3, max_length=40)
    token: str = Field(max_length=200)
    password: str = Field(max_length=1024)


class AcceptedResponse(BaseModel):
    ok: bool = True


class AcceptInvitationRequest(BaseModel):
    """Name, password, and terms are needed only when the person has no verified account."""

    # The organization code (D33), for example "CA-7KQ2M9XA". Email links carry it.
    organization: str = Field(min_length=3, max_length=40)
    token: str = Field(max_length=200)
    full_name: str = Field(default="", max_length=300)
    password: str = Field(default="", max_length=1024)
    accept_terms: bool = False
    terms_version: str = Field(default="", max_length=40)


class InvitationPreviewResponse(BaseModel):
    organization_name: str
    email: str
    role: str
    needs_account: bool


class TermsResponse(BaseModel):
    version: str
    password_min_length: int


class TenantAccessResponse(BaseModel):
    id: UUID
    name: str
    slug: str
    role: str
    code: str
    lifecycle_status: str


class AccessResponse(BaseModel):
    """The signed-in person's access snapshot (D49): codes held at read or write. A code that
    is absent is denied."""

    tenant_id: UUID
    role: str
    permissions: dict[str, Literal["read", "write"]]
    # How often the UI asks again while in use (blueprint 01 §8).
    refresh_seconds: int = 30


class SessionResponse(BaseModel):
    user: UserResponse
    tenants: list[TenantAccessResponse]

    @classmethod
    def of(cls, user: User, tenants: list[TenantAccess]) -> SessionResponse:
        return cls(
            user=UserResponse(id=user.id, email=user.email, full_name=user.full_name),
            tenants=[
                TenantAccessResponse(
                    id=item.tenant_id,
                    name=item.name,
                    slug=item.slug,
                    role=item.role,
                    code=item.code,
                    lifecycle_status=item.lifecycle_status,
                )
                for item in tenants
            ],
        )
