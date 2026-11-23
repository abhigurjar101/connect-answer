"""Commands accepted by tenant use cases."""

from dataclasses import dataclass
from uuid import UUID


@dataclass(frozen=True, slots=True)
class CreateTenantCommand:
    name: str
    slug: str
    healthcare_enabled: bool


@dataclass(frozen=True, slots=True)
class AddMembershipCommand:
    tenant_id: UUID
    user_id: UUID
    role: str
