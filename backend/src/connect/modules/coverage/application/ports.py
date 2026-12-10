"""What the coverage use cases need from storage, from the lists of values, and from the
module that keeps the people a policy covers."""

from __future__ import annotations

import builtins
from collections.abc import Sequence
from typing import Protocol
from uuid import UUID

from connect.modules.coverage.domain.authorizations import (
    AuthLine,
    AuthLogLine,
    AuthOrder,
    Authorization,
    AuthUse,
)
from connect.modules.coverage.domain.eligibility import EligibilityResult
from connect.modules.coverage.domain.payers import Payer
from connect.modules.coverage.domain.policies import Policy
from connect.modules.reference.domain.lists import ListDef


class PayerStore(Protocol):
    """One client's payers. Every call names the tenant."""

    async def all(self, tenant_id: UUID) -> builtins.list[Payer]:
        """Every payer, active or not."""
        ...

    async def page(
        self,
        tenant_id: UUID,
        *,
        query: str = "",
        include_inactive: bool = False,
        limit: int = 50,
        offset: int = 0,
        branch_id: UUID | None = None,
    ) -> tuple[builtins.list[Payer], int]:
        """One page, by name, and how many fit the search in all. With a branch, only the
        payers used at it (those limited to no branch included)."""
        ...

    async def get(self, tenant_id: UUID, payer_id: str) -> Payer | None: ...

    async def add(self, tenant_id: UUID, payer: Payer) -> None: ...

    async def save(self, tenant_id: UUID, payer: Payer) -> None: ...

    async def replace_all(self, tenant_id: UUID, payers: Sequence[Payer]) -> None:
        """The whole list at once, as Intake's settings page saves it."""
        ...


class PolicyStore(Protocol):
    """A client's policies. Every call names the tenant."""

    async def get(self, tenant_id: UUID, policy_id: UUID) -> Policy | None: ...

    async def of_contact(
        self, tenant_id: UUID, contact_id: UUID, *, include_inactive: bool = False
    ) -> builtins.list[Policy]:
        """Every policy of the person, oldest first."""
        ...

    async def page(
        self,
        tenant_id: UUID,
        *,
        contact_id: UUID | None = None,
        member_id: str = "",
        payer_id: str = "",
        include_inactive: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[builtins.list[Policy], int]:
        """One page, newest first, and how many fit in all."""
        ...

    async def with_member(self, tenant_id: UUID, member_id: str) -> builtins.list[UUID]:
        """The contacts with an active policy carrying this member id, at most 25."""
        ...

    async def ending(
        self,
        tenant_id: UUID,
        *,
        since: str,
        until: str,
        payer_id: str = "",
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[builtins.list[Policy], int]:
        """Active policies whose end date is from `since` to `until` (ISO days), soonest
        end first, and how many in all."""
        ...

    async def add(self, policy: Policy) -> None: ...

    async def save(self, policy: Policy) -> None: ...

    async def repoint(self, tenant_id: UUID, from_id: UUID, to_id: UUID) -> None:
        """Every policy of contact `from_id` now covers `to_id`, as subscriber too."""
        ...


class ResultStore(Protocol):
    """A client's eligibility results: added, voided, never changed otherwise."""

    async def get(self, tenant_id: UUID, result_id: UUID) -> EligibilityResult | None: ...

    async def get_many(
        self, tenant_id: UUID, result_ids: Sequence[UUID]
    ) -> builtins.list[EligibilityResult]: ...

    async def page(
        self,
        tenant_id: UUID,
        *,
        contact_id: UUID | None = None,
        policy_id: UUID | None = None,
        include_voided: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[builtins.list[EligibilityResult], int]:
        """One page, newest check first, and how many fit in all."""
        ...

    async def add(self, result: EligibilityResult) -> None: ...

    async def void(self, tenant_id: UUID, result_id: UUID) -> None: ...

    async def repoint(self, tenant_id: UUID, from_id: UUID, to_id: UUID) -> None: ...


class AuthorizationStore(Protocol):
    """A client's authorizations, their units and their log."""

    async def get(self, tenant_id: UUID, authorization_id: UUID) -> Authorization | None: ...

    async def for_case(self, tenant_id: UUID, case_id: UUID) -> builtins.list[Authorization]:
        """Every authorization asked for by this work item, oldest first."""
        ...

    async def page(
        self,
        tenant_id: UUID,
        *,
        order_id: UUID | None = None,
        status: str = "",
        number: str = "",
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[builtins.list[Authorization], int]:
        """One page, newest first, and how many fit in all."""
        ...

    async def approved(self, tenant_id: UUID) -> builtins.list[Authorization]:
        """Every approved authorization with an end date."""
        ...

    async def save(self, authorization: Authorization) -> None:
        """Add the authorization or change the one kept."""
        ...

    async def lines(self, tenant_id: UUID, authorization_id: UUID) -> builtins.list[AuthLine]:
        """By billing code."""
        ...

    async def save_lines(
        self, tenant_id: UUID, authorization_id: UUID, lines: Sequence[AuthLine]
    ) -> None:
        """The authorization's lines become these."""
        ...

    async def lock_line(self, tenant_id: UUID, line_id: UUID) -> AuthLine | None:
        """The line read fresh and held until the transaction ends, so two uses of the
        same units are counted one after the other."""
        ...

    async def save_line(self, line: AuthLine) -> None: ...

    async def add_log(self, line: AuthLogLine) -> None: ...

    async def log_for_case(self, tenant_id: UUID, case_id: UUID) -> builtins.list[AuthLogLine]:
        """Every log line of the work item's authorizations, newest first."""
        ...

    async def log_of(self, tenant_id: UUID, authorization_id: UUID) -> builtins.list[AuthLogLine]:
        """Every log line of one authorization, newest first."""
        ...

    async def orders(self, tenant_id: UUID, authorization_id: UUID) -> builtins.list[AuthOrder]:
        """The other orders linked to the authorization (not its own order), oldest first."""
        ...

    async def link_order(self, link: AuthOrder) -> None:
        """Add the link; one already kept is left as it is."""
        ...

    async def unlink_order(
        self, tenant_id: UUID, authorization_id: UUID, order_id: UUID
    ) -> None: ...

    async def uses(self, tenant_id: UUID, authorization_id: UUID) -> builtins.list[AuthUse]:
        """Every use of the authorization's units, oldest first."""
        ...

    async def add_use(self, use: AuthUse) -> None:
        """Only ever added."""
        ...


class ListSource(Protocol):
    """The lists of values coverage checks fields against, with this client's own values.
    The host wires `reference` here."""

    async def current(self, tenant_id: UUID) -> tuple[ListDef, ...]: ...


class People(Protocol):
    """Whether a contact exists in the client's contacts. The host wires the `contacts`
    module here; coverage keeps only the contact's id, with no database key."""

    async def exists(self, tenant_id: UUID, contact_id: UUID) -> bool: ...
