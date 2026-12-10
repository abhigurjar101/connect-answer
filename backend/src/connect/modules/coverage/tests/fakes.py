"""In-memory storage for coverage tests, and for any module's tests that need payers,
policies, eligibility results or authorizations (Intake's tests use it)."""

from __future__ import annotations

import builtins
from collections.abc import Sequence
from dataclasses import replace
from uuid import UUID

from connect.modules.coverage.domain.authorizations import (
    AuthLine,
    AuthLogLine,
    AuthOrder,
    Authorization,
    AuthUse,
)
from connect.modules.coverage.domain.eligibility import EligibilityResult
from connect.modules.coverage.domain.payers import Payer, payer_matches
from connect.modules.coverage.domain.policies import Policy, identifier_key
from connect.modules.reference.domain.lists import ListDef


class MemoryPayerStore:
    def __init__(self) -> None:
        self.lists: dict[UUID, list[Payer]] = {}

    async def all(self, tenant_id: UUID) -> builtins.list[Payer]:
        return list(self.lists.get(tenant_id, []))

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
        found = sorted(
            (
                payer
                for payer in self.lists.get(tenant_id, [])
                if (include_inactive or payer.active)
                and payer_matches(payer, query)
                and payer.offered_at(branch_id)
            ),
            key=lambda payer: (payer.name.casefold(), payer.payer_id),
        )
        return found[offset : offset + limit], len(found)

    async def get(self, tenant_id: UUID, payer_id: str) -> Payer | None:
        return next((p for p in self.lists.get(tenant_id, []) if p.payer_id == payer_id), None)

    async def add(self, tenant_id: UUID, payer: Payer) -> None:
        if await self.get(tenant_id, payer.payer_id) is not None:
            raise AssertionError("the database refuses a second payer with this id")
        self.lists.setdefault(tenant_id, []).append(payer)

    async def save(self, tenant_id: UUID, payer: Payer) -> None:
        self.lists[tenant_id] = [
            payer if p.payer_id == payer.payer_id else p for p in self.lists.get(tenant_id, [])
        ]

    async def replace_all(self, tenant_id: UUID, payers: Sequence[Payer]) -> None:
        self.lists[tenant_id] = list(payers)


class MemoryPolicyStore:
    def __init__(self) -> None:
        self.rows: dict[UUID, Policy] = {}

    async def get(self, tenant_id: UUID, policy_id: UUID) -> Policy | None:
        found = self.rows.get(policy_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def of_contact(
        self, tenant_id: UUID, contact_id: UUID, *, include_inactive: bool = False
    ) -> builtins.list[Policy]:
        return [
            p
            for p in self.rows.values()
            if p.tenant_id == tenant_id
            and p.contact_id == contact_id
            and (include_inactive or p.active)
        ]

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
        found = [
            p
            for p in reversed(list(self.rows.values()))
            if p.tenant_id == tenant_id
            and (contact_id is None or p.contact_id == contact_id)
            and (not member_id or identifier_key(p.member_id) == member_id)
            and (not payer_id or p.payer_id == payer_id)
            and (include_inactive or p.active)
        ]
        return found[offset : offset + limit], len(found)

    async def with_member(self, tenant_id: UUID, member_id: str) -> builtins.list[UUID]:
        return list(
            dict.fromkeys(
                p.contact_id
                for p in self.rows.values()
                if p.tenant_id == tenant_id
                and p.active
                and identifier_key(p.member_id) == member_id
            )
        )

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
        found = sorted(
            (
                p
                for p in self.rows.values()
                if p.tenant_id == tenant_id
                and p.active
                and p.ends
                and since <= p.ends <= until
                and (not payer_id or p.payer_id == payer_id)
            ),
            key=lambda p: (p.ends, str(p.id)),
        )
        return found[offset : offset + limit], len(found)

    async def add(self, policy: Policy) -> None:
        assert policy.id not in self.rows, "a policy is added once"
        self.rows[policy.id] = policy

    async def save(self, policy: Policy) -> None:
        assert policy.id in self.rows
        self.rows[policy.id] = policy

    async def repoint(self, tenant_id: UUID, from_id: UUID, to_id: UUID) -> None:
        for key, policy in list(self.rows.items()):
            if policy.tenant_id != tenant_id:
                continue
            if policy.contact_id == from_id:
                policy = replace(policy, contact_id=to_id)
            if policy.subscriber_contact_id == from_id:
                policy = replace(policy, subscriber_contact_id=to_id)
            self.rows[key] = policy


class MemoryResultStore:
    def __init__(self) -> None:
        self.rows: dict[UUID, EligibilityResult] = {}

    async def get(self, tenant_id: UUID, result_id: UUID) -> EligibilityResult | None:
        found = self.rows.get(result_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def get_many(
        self, tenant_id: UUID, result_ids: Sequence[UUID]
    ) -> builtins.list[EligibilityResult]:
        return [r for i in result_ids if (r := self.rows.get(i)) and r.tenant_id == tenant_id]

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
        found = sorted(
            (
                r
                for r in self.rows.values()
                if r.tenant_id == tenant_id
                and (contact_id is None or r.contact_id == contact_id)
                and (policy_id is None or r.policy_id == policy_id)
                and (include_voided or not r.voided)
            ),
            key=lambda r: r.checked_at,
            reverse=True,
        )
        return found[offset : offset + limit], len(found)

    async def add(self, result: EligibilityResult) -> None:
        assert result.id not in self.rows, "a result is never changed"
        self.rows[result.id] = result

    async def void(self, tenant_id: UUID, result_id: UUID) -> None:
        self.rows[result_id] = replace(self.rows[result_id], voided=True)

    async def repoint(self, tenant_id: UUID, from_id: UUID, to_id: UUID) -> None:
        for key, result in list(self.rows.items()):
            if result.tenant_id == tenant_id and result.contact_id == from_id:
                self.rows[key] = replace(result, contact_id=to_id)


class MemoryAuthorizationStore:
    def __init__(self) -> None:
        self.rows: dict[UUID, Authorization] = {}
        self.line_rows: dict[UUID, AuthLine] = {}
        self.log: list[AuthLogLine] = []
        self.locked: list[UUID] = []
        self.links: list[AuthOrder] = []
        self.use_rows: list[AuthUse] = []

    async def get(self, tenant_id: UUID, authorization_id: UUID) -> Authorization | None:
        found = self.rows.get(authorization_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def for_case(self, tenant_id: UUID, case_id: UUID) -> builtins.list[Authorization]:
        return [a for a in self.rows.values() if a.tenant_id == tenant_id and a.case_id == case_id]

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
        found = sorted(
            (
                a
                for a in self.rows.values()
                if a.tenant_id == tenant_id
                and (
                    order_id is None
                    or a.order_id == order_id
                    or any(
                        link.authorization_id == a.id and link.order_id == order_id
                        for link in self.links
                    )
                )
                and (not status or a.status == status)
                and (not number or number in (a.number, a.reference))
            ),
            key=lambda a: (a.created_at, str(a.id)),
            reverse=True,
        )
        return found[offset : offset + limit], len(found)

    async def approved(self, tenant_id: UUID) -> builtins.list[Authorization]:
        return [
            a
            for a in self.rows.values()
            if a.tenant_id == tenant_id and a.status == "approved" and a.ends
        ]

    async def save(self, authorization: Authorization) -> None:
        self.rows[authorization.id] = authorization

    async def lines(self, tenant_id: UUID, authorization_id: UUID) -> builtins.list[AuthLine]:
        return sorted(
            (
                line
                for line in self.line_rows.values()
                if line.tenant_id == tenant_id and line.authorization_id == authorization_id
            ),
            key=lambda line: line.hcpcs,
        )

    async def save_lines(
        self, tenant_id: UUID, authorization_id: UUID, lines: Sequence[AuthLine]
    ) -> None:
        for key, line in list(self.line_rows.items()):
            if line.authorization_id == authorization_id:
                del self.line_rows[key]
        for line in lines:
            self.line_rows[line.id] = line

    async def lock_line(self, tenant_id: UUID, line_id: UUID) -> AuthLine | None:
        self.locked.append(line_id)
        found = self.line_rows.get(line_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def save_line(self, line: AuthLine) -> None:
        self.line_rows[line.id] = line

    async def add_log(self, line: AuthLogLine) -> None:
        assert line.authorization_id in self.rows
        self.log.append(line)

    async def log_for_case(self, tenant_id: UUID, case_id: UUID) -> builtins.list[AuthLogLine]:
        found = [line for line in self.log if line.case_id == case_id]
        return sorted(found[::-1], key=lambda line: line.at, reverse=True)

    async def log_of(self, tenant_id: UUID, authorization_id: UUID) -> builtins.list[AuthLogLine]:
        found = [line for line in self.log if line.authorization_id == authorization_id]
        return sorted(found[::-1], key=lambda line: line.at, reverse=True)

    async def orders(self, tenant_id: UUID, authorization_id: UUID) -> builtins.list[AuthOrder]:
        return [
            link
            for link in self.links
            if link.tenant_id == tenant_id and link.authorization_id == authorization_id
        ]

    async def link_order(self, link: AuthOrder) -> None:
        if not any(
            (k.authorization_id, k.order_id) == (link.authorization_id, link.order_id)
            for k in self.links
        ):
            self.links.append(link)

    async def unlink_order(self, tenant_id: UUID, authorization_id: UUID, order_id: UUID) -> None:
        self.links = [
            k
            for k in self.links
            if (k.authorization_id, k.order_id) != (authorization_id, order_id)
        ]

    async def uses(self, tenant_id: UUID, authorization_id: UUID) -> builtins.list[AuthUse]:
        return [
            u
            for u in self.use_rows
            if u.tenant_id == tenant_id and u.authorization_id == authorization_id
        ]

    async def add_use(self, use: AuthUse) -> None:
        self.use_rows.append(use)


class FixedLists:
    """Coverage's lists with their starting values."""

    def __init__(self, lists: Sequence[ListDef]) -> None:
        self._lists = tuple(lists)

    async def current(self, tenant_id: UUID) -> tuple[ListDef, ...]:
        return self._lists


class KnownPeople:
    """The contacts a test says exist."""

    def __init__(self, *people: UUID) -> None:
        self.ids: set[UUID] = set(people)

    async def exists(self, tenant_id: UUID, contact_id: UUID) -> bool:
        return contact_id in self.ids
