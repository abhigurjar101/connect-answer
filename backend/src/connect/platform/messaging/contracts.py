"""Event names shared by publishers and consumers."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class EventContract:
    type: str
    version: int


TENANT_CREATED = EventContract(type="tenant.created", version=1)
MEMBERSHIP_ADDED = EventContract(type="tenant.membership_added", version=1)
EMAIL_REQUESTED = EventContract(type="platform.email_requested", version=1)
# Names the invitation, never its token. The worker creates the token when it sends.
INVITATION_REQUESTED = EventContract(type="tenant.invitation_requested", version=1)
GO_LIVE_REQUESTED = EventContract(type="tenant.go_live_requested", version=1)
ORGANIZATION_INVITATION_REQUESTED = EventContract(
    type="platform.organization_invitation_requested", version=1
)

# Account events name the user, never a token. The worker's handler creates the token
# when it sends the email.
VERIFICATION_REQUESTED = EventContract(type="identity.verification_requested", version=1)
PASSWORD_RESET_REQUESTED = EventContract(type="identity.password_reset_requested", version=1)
DUPLICATE_REGISTRATION = EventContract(type="identity.duplicate_registration", version=1)
PASSWORD_CHANGED = EventContract(type="identity.password_changed", version=1)
