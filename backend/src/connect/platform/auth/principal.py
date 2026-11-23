"""Authenticated caller."""

from dataclasses import dataclass
from typing import Literal
from uuid import UUID

PrincipalKind = Literal["staff", "client"]


@dataclass(frozen=True, slots=True)
class Principal:
    """Staff are Entra ID users. Clients are tenant members. Local bypass uses the same kinds."""

    user_id: UUID
    email: str
    kind: PrincipalKind
    tenant_ids: frozenset[UUID]
    # Entra app roles of a staff member. Empty for a client.
    roles: frozenset[str] = frozenset()

    def allows_tenant(self, tenant_id: UUID) -> bool:
        return self.kind == "staff" or tenant_id in self.tenant_ids
