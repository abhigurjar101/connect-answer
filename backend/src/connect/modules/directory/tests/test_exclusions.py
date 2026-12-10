"""Screening doctors against public exclusion lists, with the list and storage in memory
(master prompt 3A and 14B: "uncertain registry response"): no match, a possible match by
NPI or by name, a failed or switched-off lookup, and a person's review. A lookup never
decides on its own: every possible match and failed lookup goes to a person, and the
doctor's record is never changed. All names and numbers are invented; no real list is
read."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, datetime
from uuid import UUID

import pytest

from connect.integrations.exclusions.fake import FakeExclusionList
from connect.integrations.exclusions.sam import SamExclusions
from connect.integrations.ports import ExclusionEntry
from connect.modules.directory.application.exclusions import ExclusionService
from connect.modules.directory.application.service import DirectoryService
from connect.modules.directory.domain.entries import Person
from connect.modules.directory.domain.exclusions import ExclusionCheck, clean_review, judge
from connect.modules.directory.domain.lists import DEFAULT_LISTS
from connect.modules.directory.tests.fakes import FixedLists, MemoryDirectoryStore
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError

TENANT = UUID("11111111-1111-4111-8111-111111111111")
USER = UUID("33333333-3333-4333-8333-333333333333")
NOW = datetime(2026, 12, 6, 15, 0, tzinfo=UTC)
NPI = "1999999984"
LISTED = ExclusionEntry(
    last_name="Fixture",
    first_name="Riley",
    npi=NPI,
    specialty="Family Practice",
    state="VA",
    exclusion_type="1128a1",
    excluded_on="2020-03-19",
)
NAME_ONLY = ExclusionEntry(last_name="Exampleson", first_name="Pat", exclusion_type="1128b4")


class MemoryChecks:
    def __init__(self) -> None:
        self.rows: list[ExclusionCheck] = []

    async def add_check(self, check: ExclusionCheck) -> None:
        self.rows.append(check)

    async def checks(self, tenant_id: UUID, person_id: UUID) -> list[ExclusionCheck]:
        found = [c for c in self.rows if c.tenant_id == tenant_id and c.person_id == person_id]
        return list(reversed(found))

    async def get_check(self, tenant_id: UUID, check_id: UUID) -> ExclusionCheck | None:
        return next((c for c in self.rows if c.id == check_id and c.tenant_id == tenant_id), None)

    async def latest(
        self, tenant_id: UUID, person_ids: Sequence[UUID]
    ) -> dict[UUID, ExclusionCheck]:
        found: dict[UUID, ExclusionCheck] = {}
        for check in self.rows:
            if check.tenant_id == tenant_id and check.person_id in person_ids:
                found[check.person_id] = check
        return found


class MemoryReview:
    def __init__(self) -> None:
        self.raised: list[tuple[ExclusionCheck, str]] = []

    async def raise_review(self, check: ExclusionCheck, person: Person, summary: str) -> UUID:
        self.raised.append((check, summary))
        return UUID(int=len(self.raised))


async def _world(
    *entries: ExclusionEntry, down: bool = False, lists: bool = True
) -> tuple[ExclusionService, MemoryChecks, MemoryReview, DirectoryService, FakeExclusionList]:
    directory = DirectoryService(MemoryDirectoryStore(), FixedLists(DEFAULT_LISTS), now=lambda: NOW)
    fake = FakeExclusionList(list(entries), down=down)
    checks, review = MemoryChecks(), MemoryReview()
    service = ExclusionService(
        directory, checks, lists=(fake,) if lists else (), review=review, now=lambda: NOW
    )
    return service, checks, review, directory, fake


async def _doctor(directory: DirectoryService, **changes: object) -> Person:
    person = Person(UUID(int=0), TENANT, "Riley", "Fixture", NOW, NOW, npi=NPI)
    return await directory.add_person(TENANT, USER, replace(person, **changes))  # pyright: ignore[reportArgumentType]


async def test_no_match_is_kept_with_the_day_checked_and_raises_nothing() -> None:
    service, _checks, review, directory, fake = await _world(NAME_ONLY)
    riley = await _doctor(directory)
    [check] = await service.screen(TENANT, riley.id, by=USER)
    assert (check.outcome, check.source, check.checked_at, check.checked_by) == (
        "no_match",
        "oig_leie",
        NOW,
        USER,
    )
    assert check.list_date == "2026-12-01" and not check.needs_review
    assert review.raised == []
    # Only the NPI and the name are looked up.
    assert fake.asked[0].npi == NPI and fake.asked[0].last_name == "Fixture"


async def test_an_npi_match_is_a_possible_match_for_a_person_never_a_verdict() -> None:
    service, _checks, review, directory, _fake = await _world(LISTED)
    riley = await _doctor(directory)
    [check] = await service.screen(TENANT, riley.id, by=USER)
    assert check.outcome == "possible_match" and check.needs_review
    assert check.matches[0].matched_by == "npi" and check.matches[0].exclusion_type == "1128a1"
    assert check.review_item_id == UUID(int=1)
    assert "possible match" in review.raised[0][1]
    # The doctor's own record is unchanged: still active, nothing marked.
    assert (await directory.existing_person(TENANT, riley.id)) == riley


async def test_a_name_only_match_says_it_may_be_someone_else() -> None:
    service, _checks, review, directory, _fake = await _world(NAME_ONLY)
    pat = await _doctor(directory, first_name="Pat", last_name="Exampleson", npi="")
    [check] = await service.screen(TENANT, pat.id, by=USER)
    assert check.outcome == "possible_match" and "may be someone else" in check.reason
    assert len(review.raised) == 1


async def test_a_failed_lookup_becomes_a_review_task_never_a_verdict() -> None:
    service, _checks, review, directory, _fake = await _world(LISTED, down=True)
    riley = await _doctor(directory)
    [check] = await service.screen(TENANT, riley.id, by=USER)
    assert (check.outcome, check.matches) == ("not_checked", ())
    assert check.needs_review and "could not be checked" in review.raised[0][1]


async def test_screening_with_no_list_switched_on_records_not_checked() -> None:
    service, _checks, review, directory, _fake = await _world(lists=False)
    riley = await _doctor(directory)
    [check] = await service.screen(TENANT, riley.id, by=USER)
    assert check.outcome == "not_checked" and "not set up" in check.reason
    assert not service.configured and len(review.raised) == 1


async def test_sam_gov_needs_an_account_and_is_recorded_as_not_checked() -> None:
    directory = DirectoryService(MemoryDirectoryStore(), FixedLists(DEFAULT_LISTS), now=lambda: NOW)
    service = ExclusionService(directory, MemoryChecks(), lists=(SamExclusions(),), now=lambda: NOW)
    riley = await _doctor(directory)
    [check] = await service.screen(TENANT, riley.id, by=USER)
    assert (check.source, check.outcome) == ("sam", "not_checked")
    assert "SAM.gov account" in check.reason


async def test_a_person_reviews_a_possible_match_with_a_note() -> None:
    service, _checks, _review, directory, _fake = await _world(LISTED)
    riley = await _doctor(directory)
    [check] = await service.screen(TENANT, riley.id, by=USER)
    with pytest.raises(ValidationError):
        await service.review(TENANT, check.id, by=USER, decision="cleared", note=" ")
    cleared = await service.review(
        TENANT, check.id, by=USER, decision="cleared", note="Different middle name and state."
    )
    assert (cleared.outcome, cleared.reviews_check_id, cleared.checked_by) == (
        "cleared",
        check.id,
        USER,
    )
    history = await service.history(TENANT, riley.id)
    assert [c.outcome for c in history] == ["cleared", "possible_match"]
    with pytest.raises(ConflictError):
        await service.review(TENANT, cleared.id, by=USER, decision="confirmed", note="again")
    with pytest.raises(NotFoundError):
        await service.review(TENANT, UUID(int=99), by=USER, decision="cleared", note="x")
    latest = await service.latest(TENANT, [riley.id])
    assert latest[riley.id].outcome == "cleared"


async def test_the_scheduled_screening_covers_active_doctors_with_an_npi() -> None:
    service, checks, _review, directory, _fake = await _world()
    await _doctor(directory)
    await _doctor(directory, first_name="Pat", last_name="Exampleson", npi="")
    assert await service.screen_all(TENANT) == 1
    assert len(checks.rows) == 1
    off, _c, _r, _d, _f = await _world(lists=False)
    assert await off.screen_all(TENANT) == 0


def test_a_lookup_never_says_more_than_possible() -> None:
    assert judge(())[0] == "no_match"
    assert clean_review("confirmed", "Same NPI and name")[0] == "confirmed"
    with pytest.raises(ValidationError):
        clean_review("excluded", "x")
