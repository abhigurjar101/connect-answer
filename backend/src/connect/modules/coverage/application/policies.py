"""The policy use cases: finding a person's policies, adding, changing, ending,
deactivating and reactivating one, and saving a person's whole list as Intake's patient
screen sends it.

Who may do it is decided before the call: by the route's permission for coverage's own
routes, by the calling module otherwise. A policy is never deleted: deactivating keeps it.
The person a policy covers must be one of the client's contacts; the `People` port, wired
by the host, says so, as no database key joins the two modules' tables.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import date, datetime, timedelta
from uuid import UUID, uuid4

from connect.modules.coverage.application.ports import ListSource, PayerStore, People, PolicyStore
from connect.modules.coverage.domain.numbers import member_id_problems
from connect.modules.coverage.domain.policies import (
    CoverageOn,
    ListSaved,
    Policy,
    PolicySaved,
    by_benefit_order,
    changed,
    check_benefit_order,
    check_overlap,
    clean_policy,
    coverage_on,
    end_policy,
    identifier_key,
    same_policy,
    shortened,
)
from connect.platform.common.errors import NotFoundError, ValidationError
from connect.platform.common.time import utcnow

MAX_PAGE = 200
MAX_ENDING_DAYS = 365


class PolicyService:
    def __init__(
        self,
        store: PolicyStore,
        lists: ListSource,
        people: People,
        *,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
        payers: PayerStore | None = None,
    ) -> None:
        self._store = store
        self._lists = lists
        self._people = people
        self._now = now
        self._new_id = new_id
        self._payers = payers

    async def _person(self, tenant_id: UUID, contact_id: UUID) -> None:
        if not await self._people.exists(tenant_id, contact_id):
            raise NotFoundError("that person is not in your contacts")

    async def policy(self, tenant_id: UUID, policy_id: UUID) -> Policy | None:
        return await self._store.get(tenant_id, policy_id)

    async def existing(self, tenant_id: UUID, policy_id: UUID) -> Policy:
        found = await self.policy(tenant_id, policy_id)
        if found is None:
            raise NotFoundError("that policy is not in your records")
        return found

    async def of_contact(
        self, tenant_id: UUID, contact_id: UUID, *, include_inactive: bool = False
    ) -> list[Policy]:
        """A person's policies in benefit order."""
        found = await self._store.of_contact(
            tenant_id, contact_id, include_inactive=include_inactive
        )
        return by_benefit_order(found)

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
    ) -> tuple[list[Policy], int]:
        return await self._store.page(
            tenant_id,
            contact_id=contact_id,
            member_id=identifier_key(member_id),
            payer_id=payer_id.strip(),
            include_inactive=include_inactive,
            limit=max(1, min(limit, MAX_PAGE)),
            offset=max(0, offset),
        )

    async def ending(
        self,
        tenant_id: UUID,
        *,
        days: int = 30,
        payer_id: str = "",
        include_ended: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Policy], int]:
        """Active policies that end within `days` from today, soonest first: the insurance
        expiry list. With `include_ended`, those that ended in the last `days` too."""
        if not 1 <= days <= MAX_ENDING_DAYS:
            raise ValidationError(f"choose between 1 and {MAX_ENDING_DAYS} days ahead")
        today = self._now().date()
        since = today - timedelta(days=days) if include_ended else today
        return await self._store.ending(
            tenant_id,
            since=since.isoformat(),
            until=(today + timedelta(days=days)).isoformat(),
            payer_id=payer_id.strip(),
            limit=max(1, min(limit, MAX_PAGE)),
            offset=max(0, offset),
        )

    async def number_problems(
        self, tenant_id: UUID, payer_id: str, member_id: str
    ) -> tuple[str, ...]:
        """What is wrong with a member id for a payer, said before a person saves."""
        payer = None
        if self._payers is not None and payer_id.strip():
            payer = await self._payers.get(tenant_id, payer_id.strip())
        return member_id_problems(member_id, payer)

    async def _check_number(self, policy: Policy) -> None:
        problems = await self.number_problems(policy.tenant_id, policy.payer_id, policy.member_id)
        if problems:
            raise ValidationError(problems[0])

    async def _check_order(self, policy: Policy) -> None:
        """The person's list as it would be with this policy follows the benefit order
        rules (a secondary needs a primary, a tertiary a primary or secondary). Kept on
        coverage's own routes (a service given the payers); Intake keeps its own rule."""
        if self._payers is None:
            return
        others = await self._store.of_contact(policy.tenant_id, policy.contact_id)
        check_benefit_order([*(p for p in others if p.id != policy.id), policy])

    async def with_member(self, tenant_id: UUID, member_id: str) -> list[UUID]:
        """The people with an active policy carrying this member id."""
        key = identifier_key(member_id)
        return await self._store.with_member(tenant_id, key) if key else []

    async def coverage_on(self, tenant_id: UUID, contact_id: UUID, day: date) -> CoverageOn:
        """The person's policies in force on a day. None in force: self pay, and no
        insurance check is made."""
        return coverage_on(await self._store.of_contact(tenant_id, contact_id), day)

    async def add(
        self, tenant_id: UUID, by: UUID, policy: Policy, *, legacy_id: str | None = None
    ) -> Policy:
        await self._person(tenant_id, policy.contact_id)
        now = self._now()
        cleaned = clean_policy(
            replace(
                policy,
                id=self._new_id(),
                tenant_id=tenant_id,
                created_at=now,
                updated_at=now,
                created_by=by,
                updated_by=by,
                active=True,
                source="legacy" if legacy_id else "person",
                legacy_id=legacy_id or None,
            ),
            await self._lists.current(tenant_id),
        )
        check_overlap(cleaned, await self._store.of_contact(tenant_id, cleaned.contact_id))
        if not legacy_id:
            # A loaded record is kept as the existing product had it.
            await self._check_number(cleaned)
            await self._check_order(cleaned)
        await self._store.add(cleaned)
        return cleaned

    async def change(
        self, tenant_id: UUID, by: UUID, policy_id: UUID, policy: Policy
    ) -> PolicySaved:
        """Someone changes a policy. The person it covers, whether it is active and where
        it came from stay as they were. A shorter policy is reported."""
        before = await self.existing(tenant_id, policy_id)
        cleaned = clean_policy(
            replace(
                policy,
                id=before.id,
                tenant_id=tenant_id,
                contact_id=before.contact_id,
                created_at=before.created_at,
                created_by=before.created_by,
                updated_at=self._now(),
                updated_by=by,
                active=before.active,
                source=before.source,
                legacy_id=before.legacy_id,
            ),
            await self._lists.current(tenant_id),
        )
        check_overlap(cleaned, await self._store.of_contact(tenant_id, cleaned.contact_id))
        if (cleaned.member_id, cleaned.payer_id) != (before.member_id, before.payer_id):
            await self._check_number(cleaned)
        await self._check_order(cleaned)
        await self._store.save(cleaned)
        return PolicySaved(cleaned, shortened(before, cleaned))

    async def end(self, tenant_id: UUID, by: UUID, policy_id: UUID, ends: str) -> PolicySaved:
        """The policy ends on a day: always allowed, and reported when it is earlier."""
        before = await self.existing(tenant_id, policy_id)
        after = end_policy(before, ends, at=self._now(), by=by)
        await self._check_order(after)
        await self._store.save(after)
        return PolicySaved(after, shortened(before, after))

    async def set_active(self, tenant_id: UUID, by: UUID, policy_id: UUID, active: bool) -> Policy:
        before = await self.existing(tenant_id, policy_id)
        after = replace(before, active=active, updated_at=self._now(), updated_by=by)
        if active:
            check_overlap(after, await self._store.of_contact(tenant_id, after.contact_id))
        await self._check_order(after)
        await self._store.save(after)

        return after

    async def replace_for_contact(
        self,
        tenant_id: UUID,
        contact_id: UUID,
        policies: Sequence[Policy],
        *,
        by: UUID | None = None,
        moving: bool = False,
    ) -> ListSaved:
        """A person's whole list, as Intake's patient screen saves it. A policy already
        kept (the same level, payer, member id and start) keeps its id; one no longer in
        the list is deactivated, never deleted. Nothing is written when nothing changed.
        `moving` is for policies moved from Intake's patient record as they were: they are
        cleaned but not checked for overlaps, so an old record never stops a save."""
        lists = await self._lists.current(tenant_id)
        kept = await self._store.of_contact(tenant_id, contact_id)
        unmatched = list(kept)
        now = self._now()
        result: list[Policy] = []
        saved: list[PolicySaved] = []
        writes: list[tuple[Policy, Policy | None]] = []
        for policy in policies:
            match = next((p for p in unmatched if same_policy(p, policy)), None)
            if match is not None:
                unmatched.remove(match)
            base = match or replace(
                policy,
                id=self._new_id(),
                created_at=now,
                created_by=by,
                source=policy.source,
                legacy_id=None,
            )
            cleaned = clean_policy(
                replace(
                    policy,
                    id=base.id,
                    tenant_id=tenant_id,
                    contact_id=contact_id,
                    created_at=base.created_at,
                    created_by=base.created_by,
                    updated_at=now,
                    updated_by=by,
                    active=True,
                    source=base.source,
                    legacy_id=base.legacy_id,
                    # What the patient screen does not show stays as it was.
                    plan_name=policy.plan_name or base.plan_name,
                    subscriber_contact_id=policy.subscriber_contact_id
                    or base.subscriber_contact_id,
                ),
                lists,
            )
            if match is not None and not changed(match, cleaned):
                result.append(match)
                continue
            writes.append((cleaned, match))
            result.append(cleaned)
        if not moving:
            for cleaned, _match in writes:
                check_overlap(cleaned, result)
        for cleaned, match in writes:
            if match is None:
                await self._store.add(cleaned)
            else:
                await self._store.save(cleaned)
                if (short := shortened(match, cleaned)) is not None:
                    saved.append(PolicySaved(cleaned, short))
        for gone in unmatched:
            await self._store.save(replace(gone, active=False, updated_at=now, updated_by=by))
        return ListSaved(tuple(by_benefit_order(result)), tuple(saved))
