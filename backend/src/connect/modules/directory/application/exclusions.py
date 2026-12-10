"""Screening doctors against public exclusion lists, and a person's review of the result.

Only the doctor's NPI and name are looked up. Each screening is kept with the day it was
done. A possible match or a failed lookup raises a review item for a person (through the
`ReviewQueue` port the hosts wire to the work queue); nothing here ever marks a doctor
excluded on its own, blocks an order or changes the doctor's record. A person's review is
kept as its own row beside the screening it settles.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import datetime
from typing import Protocol
from uuid import UUID, uuid4

import structlog

from connect.integrations.ports import (
    ExclusionAnswer,
    ExclusionList,
    ExclusionQuery,
    NotConnected,
    OutsideSystemError,
)
from connect.modules.directory.application.service import DirectoryService
from connect.modules.directory.domain.entries import Person
from connect.modules.directory.domain.exclusions import (
    MAX_MATCHES,
    SOURCE_LABELS,
    ExclusionCheck,
    ListedEntry,
    ListSource,
    clean_review,
    judge,
)
from connect.platform.common.errors import ConflictError, NotFoundError
from connect.platform.common.time import utcnow

log = structlog.get_logger()

NOT_SET_UP = (
    "Exclusion screening is not set up. Ask your administrator to set the OIG exclusion list."
)


class ExclusionStore(Protocol):
    async def add_check(self, check: ExclusionCheck) -> None: ...

    async def checks(self, tenant_id: UUID, person_id: UUID) -> list[ExclusionCheck]:
        """Newest first."""
        ...

    async def get_check(self, tenant_id: UUID, check_id: UUID) -> ExclusionCheck | None: ...

    async def latest(
        self, tenant_id: UUID, person_ids: Sequence[UUID]
    ) -> dict[UUID, ExclusionCheck]:
        """Each person's newest row, for those that have one."""
        ...


class ReviewQueue(Protocol):
    """Where a person is asked to look at a possible match or a failed lookup."""

    async def raise_review(
        self, check: ExclusionCheck, person: Person, summary: str
    ) -> UUID | None:
        """The review item's id, or None when it could not be raised."""
        ...


class ExclusionService:
    def __init__(
        self,
        directory: DirectoryService,
        store: ExclusionStore,
        *,
        lists: Sequence[ExclusionList] = (),
        review: ReviewQueue | None = None,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._directory = directory
        self._store = store
        self._lists = tuple(lists)
        self._review = review
        self._now = now
        self._new_id = new_id

    @property
    def configured(self) -> bool:
        return bool(self._lists)

    async def history(self, tenant_id: UUID, person_id: UUID) -> list[ExclusionCheck]:
        await self._directory.existing_person(tenant_id, person_id)
        return await self._store.checks(tenant_id, person_id)

    async def latest(
        self, tenant_id: UUID, person_ids: Sequence[UUID]
    ) -> dict[UUID, ExclusionCheck]:
        return await self._store.latest(tenant_id, list(dict.fromkeys(person_ids))[:500])

    async def screen(
        self, tenant_id: UUID, person_id: UUID, *, by: UUID | None
    ) -> list[ExclusionCheck]:
        """Screen one doctor against every list switched on. With none switched on the
        doctor is recorded as not checked, for a person to review."""
        person = await self._directory.existing_person(tenant_id, person_id)
        if not self._lists:
            return [await self._record(person, "oig_leie", None, by=by, failure=NOT_SET_UP)]
        found: list[ExclusionCheck] = []
        query = ExclusionQuery(
            npi=person.npi, first_name=person.first_name, last_name=person.last_name
        )
        for source in self._lists:
            listed = _source(source.source)
            try:
                answer = await asyncio.to_thread(source.screen, query)
            except NotConnected as error:
                found.append(await self._record(person, listed, None, by=by, failure=str(error)))
                continue
            except OutsideSystemError as error:
                found.append(await self._record(person, listed, None, by=by, failure=str(error)))
                continue
            except Exception:  # A broken list is a failed lookup, never a verdict.
                log.warning("directory.exclusion_lookup_failed", source=listed, exc_info=True)
                failure = f"The {SOURCE_LABELS[listed]} lookup failed."
                found.append(await self._record(person, listed, None, by=by, failure=failure))
                continue
            found.append(await self._record(person, listed, answer, by=by))
        return found

    async def screen_all(self, tenant_id: UUID) -> int:
        """The scheduled screening: every active doctor with an NPI, once. Returns how many
        were screened. Does nothing while no list is switched on."""
        if not self._lists:
            return 0
        done, offset, page = 0, 0, 200
        while True:
            people, total = await self._directory.people(tenant_id, limit=page, offset=offset)
            for person in people:
                if person.active and person.npi:
                    await self.screen(tenant_id, person.id, by=None)
                    done += 1
            offset += page
            if offset >= total or not people:
                return done

    async def review(
        self, tenant_id: UUID, check_id: UUID, *, by: UUID, decision: str, note: str
    ) -> ExclusionCheck:
        """A person settles a possible match or a failed lookup."""
        found = await self._store.get_check(tenant_id, check_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that screening is not on record")
        if not found.needs_review:
            raise ConflictError("only a possible match or a failed lookup is reviewed")
        outcome, text = clean_review(decision, note)
        check = ExclusionCheck(
            id=self._new_id(),
            tenant_id=tenant_id,
            person_id=found.person_id,
            source=found.source,
            outcome=outcome,
            checked_at=self._now(),
            reason=text,
            matches=found.matches,
            list_date=found.list_date,
            checked_by=by,
            reviews_check_id=found.id,
        )
        await self._store.add_check(check)
        return check

    async def _record(
        self,
        person: Person,
        source: ListSource,
        answer: ExclusionAnswer | None,
        *,
        by: UUID | None,
        failure: str = "",
    ) -> ExclusionCheck:
        if answer is None:
            outcome, reason, matches, list_date = "not_checked", failure, (), ""
        else:
            matches = tuple(
                ListedEntry(
                    last_name=item.last_name,
                    first_name=item.first_name,
                    organization=item.organization,
                    npi=item.npi,
                    specialty=item.specialty,
                    state=item.state,
                    exclusion_type=item.exclusion_type,
                    excluded_on=item.excluded_on,
                    reinstated_on=item.reinstated_on,
                    matched_by=item.matched_by,
                )
                for item in answer.entries[:MAX_MATCHES]
            )
            outcome, reason = judge(matches)
            list_date = answer.list_date
        check = ExclusionCheck(
            id=self._new_id(),
            tenant_id=person.tenant_id,
            person_id=person.id,
            source=source,
            outcome=outcome,
            checked_at=self._now(),
            reason=reason[:500],
            matches=matches,
            list_date=list_date[:40],
            checked_by=by,
        )
        if check.needs_review and self._review is not None:
            label = SOURCE_LABELS[source]
            summary = (
                f"{person.label}: possible match on the {label}. Check it before relying on it."
                if outcome == "possible_match"
                else f"{person.label}: the {label} could not be checked. Check it another way."
            )
            item = await self._review.raise_review(check, person, summary)
            if item is not None:
                check = replace(check, review_item_id=item)
        await self._store.add_check(check)
        return check


def _source(value: str) -> ListSource:
    return "sam" if value == "sam" else "oig_leie"
