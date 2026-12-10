"""A person's policies with storage in memory: the cleaning rules, no two of one order on the
same days, ending and shortening reported, self pay as no policy, the whole list as
Intake's patient screen saves it, eligibility results kept and voided, a merged person's
records following, and one client never seeing another's. All names and numbers are
invented."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime
from uuid import UUID

import pytest

from connect.modules.coverage.application.eligibility import EligibilityService
from connect.modules.coverage.application.merges import FollowContactMerges
from connect.modules.coverage.application.policies import PolicyService
from connect.modules.coverage.domain.eligibility import EligibilityResult
from connect.modules.coverage.domain.lists import DEFAULT_LISTS
from connect.modules.coverage.domain.policies import (
    Employer,
    Policy,
    Subscriber,
    coverage_on,
    overlaps,
)
from connect.modules.coverage.tests.fakes import (
    FixedLists,
    KnownPeople,
    MemoryPolicyStore,
    MemoryResultStore,
)
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError

TENANT = UUID("11111111-1111-4111-8111-111111111111")
OTHER = UUID("22222222-2222-4222-8222-222222222222")
USER = UUID("33333333-3333-4333-8333-333333333333")
PERSON = UUID("66666666-6666-4666-8666-666666666661")
SECOND = UUID("66666666-6666-4666-8666-666666666662")
NOW = datetime(2026, 11, 27, 15, 0, tzinfo=UTC)


def _policy(level: str = "P", **changes: object) -> Policy:
    base = Policy(
        id=UUID(int=0),
        tenant_id=TENANT,
        contact_id=PERSON,
        level=level,
        created_at=NOW,
        updated_at=NOW,
        payer_id="SHP01",
        member_id="ZZT0001234",
        starts="2026-01-01",
    )
    return replace(base, **changes)  # pyright: ignore[reportArgumentType]


def _service() -> tuple[PolicyService, MemoryPolicyStore]:
    store = MemoryPolicyStore()
    count = iter(range(1, 10000))
    service = PolicyService(
        store,
        FixedLists(DEFAULT_LISTS),
        KnownPeople(PERSON, SECOND),
        now=lambda: NOW,
        new_id=lambda: UUID(int=next(count)),
    )
    return service, store


async def test_a_policy_is_cleaned_and_self_pay_is_no_policy() -> None:
    service, _store = _service()
    with pytest.raises(ValidationError, match="self pay is not a policy"):
        await service.add(TENANT, USER, _policy("SP"))
    with pytest.raises(ValidationError, match="from the list"):
        await service.add(TENANT, USER, _policy("X"))
    with pytest.raises(ValidationError, match="member id"):
        await service.add(TENANT, USER, _policy(member_id=" "))
    with pytest.raises(ValidationError, match="insurance provider"):
        await service.add(TENANT, USER, _policy(payer_id=""))
    with pytest.raises(ValidationError, match="before its start"):
        await service.add(TENANT, USER, _policy(ends="2025-12-31"))
    with pytest.raises(ValidationError, match="subscriber's first and last name"):
        await service.add(TENANT, USER, _policy(relationship="C"))
    with pytest.raises(NotFoundError, match="not in your contacts"):
        await service.add(TENANT, USER, _policy(contact_id=UUID(int=99)))
    child = await service.add(
        TENANT,
        USER,
        _policy(relationship="C", subscriber=Subscriber("Pat", "Sampleton", "1970-02-03")),
    )
    assert (child.source, child.legacy_id, child.created_by) == ("person", None, USER)
    assert child.subscriber.last_name == "Sampleton"
    own = await service.change(TENANT, USER, child.id, replace(child, relationship="S"))
    assert own.policy.subscriber == Subscriber()  # the person is the subscriber now


async def test_the_insureds_details_and_employer_are_cleaned_and_kept() -> None:
    service, _store = _service()
    insured = Subscriber(
        "Pat",
        "Sampleton",
        "1970-02-03",
        title="MR",
        middle_name="Q",
        address=" 1 Example Way,  Austin ",
        phone="(512) 555-0100",
        mobile="1-512-555-0101",
        ssn="123-45-6789",
    )
    employer = Employer(name=" Example Works ", phone="512.555.0102", state="tx")
    child = await service.add(
        TENANT, USER, _policy(relationship="C", subscriber=insured, employer=employer)
    )
    assert child.subscriber.address == "1 Example Way, Austin"
    assert (child.subscriber.phone, child.subscriber.mobile) == ("5125550100", "5125550101")
    assert child.subscriber.ssn == "123456789"
    assert (child.employer.name, child.employer.phone, child.employer.state) == (
        "Example Works",
        "5125550102",
        "TX",
    )
    own = await service.change(TENANT, USER, child.id, replace(child, relationship="S"))
    assert own.policy.employer.name == "Example Works"  # the employer stays with the policy
    with pytest.raises(ValidationError, match="SSN"):
        await service.add(
            TENANT,
            USER,
            _policy("S", relationship="C", subscriber=replace(insured, ssn="12345")),
        )
    with pytest.raises(ValidationError, match="employer's phone"):
        await service.add(TENANT, USER, _policy("S", employer=Employer(phone="555")))


async def test_two_policies_of_one_order_may_not_share_a_day() -> None:
    service, _store = _service()
    first = await service.add(TENANT, USER, _policy(ends="2026-06-30"))
    with pytest.raises(ConflictError, match="same order for these dates"):
        await service.add(TENANT, USER, _policy(starts="2026-06-30", member_id="OTHER1"))
    # Starting the day after is fine, and a secondary may overlap a primary.
    await service.add(TENANT, USER, _policy(starts="2026-07-01", member_id="OTHER1"))
    await service.add(TENANT, USER, _policy("S", member_id="SEC1"))
    # Another person may have the same dates.
    await service.add(TENANT, USER, _policy(contact_id=SECOND))
    # Deactivating the first makes room; reactivating it while the other is in its place
    # is refused.
    await service.set_active(TENANT, USER, first.id, False)
    await service.add(TENANT, USER, _policy(starts="2026-02-01", ends="2026-03-01"))
    with pytest.raises(ConflictError):
        await service.set_active(TENANT, USER, first.id, True)
    assert overlaps(_policy(starts="", ends=""), _policy(starts="2030-01-01"))


async def test_ending_or_shortening_a_policy_is_allowed_and_reported() -> None:
    service, _store = _service()
    policy = await service.add(TENANT, USER, _policy())
    ended = await service.end(TENANT, USER, policy.id, "2026-12-31")
    assert ended.policy.ends == "2026-12-31"
    assert ended.shortened is not None and (ended.shortened.ended_before, ended.shortened.ends) == (
        "",
        "2026-12-31",
    )
    shorter = await service.change(TENANT, USER, policy.id, replace(policy, ends="2026-11-30"))
    assert shorter.shortened is not None and shorter.shortened.ended_before == "2026-12-31"
    longer = await service.change(TENANT, USER, policy.id, replace(policy, ends="2027-01-31"))
    assert longer.shortened is None
    with pytest.raises(ValidationError, match="before its start"):
        await service.end(TENANT, USER, policy.id, "2025-01-01")


async def test_a_person_with_no_policy_in_force_is_self_pay() -> None:
    service, store = _service()
    assert (await service.coverage_on(TENANT, PERSON, date(2026, 11, 27))).self_pay
    await service.add(TENANT, USER, _policy("S", member_id="SEC1"))
    await service.add(TENANT, USER, _policy(ends="2026-12-31"))
    now = await service.coverage_on(TENANT, PERSON, date(2026, 11, 27))
    assert [p.level for p in now.policies] == ["P", "S"]
    assert now.needs_insurance_checks and now.primary is not None
    # Once the primary has ended, only the secondary is in force.
    later = coverage_on(store.rows.values(), date(2027, 1, 1))
    assert [p.level for p in later.policies] == ["S"]
    assert not coverage_on([], date(2027, 1, 1)).needs_insurance_checks


async def test_a_whole_list_keeps_ids_deactivates_what_is_gone_and_skips_unchanged() -> None:
    service, store = _service()
    primary, secondary = _policy(), _policy("S", member_id="SEC1", payer_id="DEMO2")
    saved = await service.replace_for_contact(TENANT, PERSON, [primary, secondary], by=USER)
    ids = {p.level: p.id for p in saved.policies}
    again = await service.replace_for_contact(
        TENANT, PERSON, [replace(primary, group_number="GRP9"), secondary]
    )
    assert {p.level: p.id for p in again.policies} == ids
    assert store.rows[ids["P"]].group_number == "GRP9"
    shorter = await service.replace_for_contact(
        TENANT, PERSON, [replace(primary, group_number="GRP9", ends="2026-12-31")]
    )
    assert [s.policy.id for s in shorter.shortened] == [ids["P"]]
    assert store.rows[ids["S"]].active is False  # gone from the list, kept
    assert len(store.rows) == 2
    with pytest.raises(ConflictError):
        await service.replace_for_contact(
            TENANT, PERSON, [primary, replace(primary, member_id="ZZ2", starts="2026-05-01")]
        )
    # Moving an old record as it was is not checked for overlaps.
    moved = await service.replace_for_contact(
        TENANT,
        SECOND,
        [_policy(contact_id=SECOND), _policy(contact_id=SECOND, member_id="ZZ2")],
        moving=True,
    )
    assert len(moved.policies) == 2
    assert await service.with_member(TENANT, "zzt-0001234") == [PERSON, SECOND]
    assert await service.with_member(OTHER, "ZZT0001234") == []


async def test_eligibility_results_are_kept_voided_and_follow_a_merge() -> None:
    policies, policy_store = _service()
    results = MemoryResultStore()
    service = EligibilityService(results, policy_store, now=lambda: NOW)
    policy = await policies.add(TENANT, USER, _policy())
    phone = EligibilityResult(
        id=UUID(int=0),
        tenant_id=TENANT,
        payer_id="",
        checked_at=NOW,
        source="payer",
        status="active",
        copay_cents=2500,
        spoke_to=" Rep  Example ",
        call_reference="CALL-1",
        call_date="2026-11-27",
        raw="should not be kept for a call",
    )
    kept = await service.add_phone(TENANT, USER, policy.id, phone)
    assert (kept.source, kept.payer_id, kept.contact_id, kept.spoke_to, kept.raw) == (
        "phone",
        "SHP01",
        PERSON,
        "Rep Example",
        "",
    )
    with pytest.raises(ValidationError, match="future"):
        await service.add_phone(TENANT, USER, policy.id, replace(phone, call_date="2026-12-01"))
    with pytest.raises(NotFoundError):
        await service.add_phone(OTHER, USER, policy.id, phone)
    assert (await service.page(TENANT, contact_id=PERSON))[1] == 1
    await service.void(TENANT, kept.id)
    assert (await service.page(TENANT, contact_id=PERSON))[1] == 0
    assert (await service.page(TENANT, contact_id=PERSON, include_voided=True))[1] == 1

    await FollowContactMerges(policy_store, results).contact_merged(TENANT, SECOND, PERSON)
    assert [p.contact_id for p in policy_store.rows.values()] == [SECOND]
    assert [r.contact_id for r in results.rows.values()] == [SECOND]
