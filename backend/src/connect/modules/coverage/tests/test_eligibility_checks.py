"""Eligibility checks with storage in memory and a scripted provider: what is missing said
exactly before anything is sent, a payer the provider cannot reach sent to a person, the
same request reused within the freshness window, polling and retries with growing waits, a
rejected request never sent again unchanged, the budget and the daily cap making checks
wait, the meter, the decision by code against the threshold, what changed since the last
answer, the order other plans pay in, the patient's share, a manual result, the scheduled
re-checks and what was known on a day. Every member, name and number is invented."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from connect.integrations.ports import CoverageReply, FieldProblem, PayerField, PayerRules
from connect.modules.coverage.application.check_ports import (
    CataloguePayer,
    Ongoing,
    PersonIdentity,
    Visit,
)
from connect.modules.coverage.application.checks import (
    ITEM_CHANGED,
    ITEM_COORDINATION,
    ITEM_MANUAL,
    ITEM_MISSING,
    ITEM_REJECTED,
    ITEM_UNCLEAR,
    CheckAsk,
    EligibilityChecks,
    ManualValues,
)
from connect.modules.coverage.domain.checks import (
    EligibilitySettings,
    MemberAsk,
    Requirement,
    Requirements,
)
from connect.modules.coverage.domain.payers import Payer
from connect.modules.coverage.domain.policies import Policy
from connect.modules.coverage.domain.verdict import OrderLine
from connect.modules.coverage.tests.check_fakes import (
    FixedProvider,
    MemoryCatalogue,
    MemoryCheckStore,
    MemoryCorrections,
    MemoryNeedsYou,
    MemoryOrderLines,
    MemoryPeople,
    MemoryShares,
    MemoryUpcoming,
    ScriptedSource,
    SimpleEstimator,
    entry,
    neutral_document,
)
from connect.modules.coverage.tests.fakes import (
    MemoryPayerStore,
    MemoryPolicyStore,
    MemoryResultStore,
)
from connect.platform.common.errors import (
    ConflictError,
    IntegrationNotConfigured,
    NotFoundError,
    ValidationError,
)

TENANT = UUID("11111111-1111-4111-8111-111111111111")
OTHER = UUID("22222222-2222-4222-8222-222222222222")
USER = UUID("33333333-3333-4333-8333-333333333333")
PERSON = UUID("66666666-6666-4666-8666-666666666661")
ORDER = UUID("77777777-7777-4777-8777-777777777771")
NOW = datetime(2026, 11, 27, 15, 0, tzinfo=UTC)
TODAY = NOW.date()
MEMBER = "SYN0001234"


def answer(
    *,
    status: str = "active",
    first: str = "Testa",
    deductible_left: str = "40000",
    auth: str = "no",
    other: bool = False,
    replacing: bool = False,
    plan: str = "Fixture Gold PPO",
    **more: object,
) -> CoverageReply:
    payers: list[dict[str, object]] = []
    if other:
        payers.append(
            {
                "name": "Sample Secondary Mutual",
                "payer_id": "SYN02",
                "where": "plans[0].additionalPayers[0]",
            }
        )
    if replacing:
        payers.append(
            {
                "name": "Example Advantage Plan",
                "payer_id": "SYN03",
                "insurance_type_code": "HN",
                "where": "plans[0].additionalPayers[0]",
            }
        )
    document = neutral_document(
        member_id=MEMBER,
        first=first,
        status_code="1" if status == "active" else "6",
        plan=plan,
        deductible_left=f"{int(deductible_left) / 100:.2f}",
        authorization=auth == "yes",
        additional_payers=tuple(payers),
        **more,  # pyright: ignore[reportArgumentType]
    )
    return CoverageReply(
        "complete", reference="SYN-REF-1", status_code="4", document=document, raw="{}", calls=2
    )


class World:
    def __init__(self, *replies: CoverageReply, catalogue: MemoryCatalogue | None = None) -> None:
        self.now = NOW
        self.store = MemoryCheckStore()
        self.payers = MemoryPayerStore()
        self.payers.lists[TENANT] = [
            Payer("SYN01", "Synthetic Health Plan"),
            Payer("SYN02", "Sample Secondary Mutual"),
            Payer("SYN03", "Example Advantage Plan", eligibility_payer_id="ADV03"),
        ]
        self.policies = MemoryPolicyStore()
        self.results = MemoryResultStore()
        self.source = ScriptedSource(*replies)
        self.catalogue = catalogue
        self.queue = MemoryNeedsYou()
        self.shares = MemoryShares()
        self.people = MemoryPeople()
        self.people.people[PERSON] = PersonIdentity("Testa", "Sampleton", "1970-01-01", "F")
        self.people.orders[ORDER] = PERSON
        self.provider = FixedProvider()
        self.upcoming = MemoryUpcoming()
        self.lines = MemoryOrderLines()
        self.estimator = SimpleEstimator()
        self.corrections = MemoryCorrections()
        self.slept: list[float] = []

        async def sleep(seconds: float) -> None:
            self.slept.append(seconds)
            self.now += timedelta(seconds=seconds)

        self.checks = EligibilityChecks(
            self.store,
            self.payers,
            self.policies,
            self.results,
            source=self.source,
            catalogue=catalogue,
            queue=self.queue,
            shares=self.shares,
            people=self.people,
            provider=self.provider,
            upcoming=self.upcoming,
            lines=self.lines,
            estimator=self.estimator,
            corrections=self.corrections,
            now=lambda: self.now,
            sleep=sleep,
        )

    async def policy(self, payer: str = "SYN01", member: str = MEMBER, **changes: object) -> Policy:
        found = Policy(
            id=uuid4(),
            tenant_id=TENANT,
            contact_id=PERSON,
            level="P",
            created_at=NOW,
            updated_at=NOW,
            payer_id=payer,
            member_id=member,
            starts="2026-01-01",
        )
        found = replace(found, **changes)  # pyright: ignore[reportArgumentType]
        await self.policies.add(found)
        return found


def ask(**changes: object) -> CheckAsk:
    base = CheckAsk(
        payer_id="SYN01",
        contact_id=PERSON,
        member=MemberAsk(member_id=MEMBER),
        service_types=("12",),
        service_date=TODAY,
    )
    return replace(base, **changes)  # pyright: ignore[reportArgumentType]


async def test_a_clear_answer_is_usable_and_kept_with_where_each_value_came_from() -> None:
    world = World(answer())
    asked = await world.checks.check_now(TENANT, USER, ask())
    check = asked.check
    assert check.state == "complete" and check.decision == "clear" and check.usable
    # Nothing ordered, so nothing is priced: what the patient owes is not known, and says so.
    assert check.confidence == 95
    assert {r.code for r in check.reasons if not r.passed} == {"patient_owes"}
    assert check.verdict is not None
    assert [q.certainty for q in check.verdict.questions] == [
        "yes",  # covered
        "yes",  # payer
        "yes",  # items
        "no",  # before delivery: nothing needed
        "unknown",  # patient owes
        "yes",  # in network
        "yes",  # line choice
        "yes",  # identity
    ]
    found = check.answer
    assert found is not None and found.coverage == "active"
    assert found.remaining_cents("deductible") == 40000
    assert found.coinsurance_percent is not None and found.coinsurance_percent.value == 20
    assert (
        found.coinsurance_percent.where == "plans[0].benefits[0].amounts.coInsurance.inNetwork[0]"
    )
    assert found.dme_covered is not None and found.dme_covered.value
    assert found.authorization_required is not None and not found.authorization_required.value
    # What was sent: the provider NPI from the default billing branch, the name from contacts.
    sent = world.source.asked[0]
    assert sent.fields["provider_npi"] == "1234567893"
    assert sent.fields["first_name"] == "Testa" and sent.service_types == ("12",)
    # A result is kept in coverage's results, and nobody is asked.
    assert check.result_id is not None
    kept = await world.results.get(TENANT, check.result_id)
    assert kept is not None and kept.status == "active" and kept.deductible_remaining_cents == 40000
    assert kept.check_id == check.id
    assert world.queue.open() == []
    # The meter: one check started, two provider calls (sign-in and the request).
    assert world.store.counts[(TENANT, TODAY, "SYN01", "check_started", "started")] == 1
    assert world.store.counts[(TENANT, TODAY, "SYN01", "provider_call", "complete")] == 2
    moves = await world.checks.history(TENANT, check.id)
    assert [m.to_state for m in moves] == ["requested", "queued", "complete"]


async def test_what_is_missing_is_said_exactly_and_nothing_is_sent() -> None:
    world = World()
    asked = await world.checks.request(
        TENANT,
        USER,
        ask(contact_id=None, member=MemberAsk(member_id=MEMBER, last_name="Sampleton")),
    )
    check = asked.check
    assert check.state == "waiting_for_details"
    assert [(m.field, m.why) for m in check.missing] == [
        ("first_name", "missing"),
        ("birth_date", "missing"),
    ]
    assert world.source.asked == []
    (item,) = world.queue.open()
    assert item.kind == ITEM_MISSING and "Patient first name" in item.summary
    # Given the details, it is checked again and queued.
    again = await world.checks.retry(
        TENANT, USER, check.id, MemberAsk(first_name="Testa", birth_date="1970-01-01")
    )
    assert again.state == "queued" and again.missing == ()
    assert world.queue.open() == []


async def test_a_payers_own_rules_are_checked_before_sending() -> None:
    catalogue = MemoryCatalogue([CataloguePayer("SYN01", "Synthetic Health Plan", True, NOW)])
    catalogue.kept_rules["SYN01"] = Requirements(
        "SYN01",
        (
            Requirement("member_id", True, "Member ID", pattern=r"^SYN\d{7}$"),
            Requirement("group_number", True, "Group number"),
            Requirement("plan_code", True, "Plan code", known=False),
        ),
        from_provider=True,
    )
    world = World(catalogue=catalogue)
    check = (await world.checks.request(TENANT, USER, ask())).check
    # A field Connect Answer cannot send means a person checks another way.
    assert check.state == "needs_person" and check.decision == "manual_needed"
    assert {(m.field, m.why) for m in check.missing} >= {
        ("group_number", "missing"),
        ("plan_code", "unsupported"),
    }
    (item,) = world.queue.open()
    assert item.kind == ITEM_MANUAL


async def test_a_payer_the_provider_does_not_reach_goes_to_a_person_for_a_manual_check() -> None:
    catalogue = MemoryCatalogue([CataloguePayer("SYN01", "Synthetic Health Plan", False, NOW)])
    world = World(catalogue=catalogue)
    check = (await world.checks.request(TENANT, USER, ask())).check
    assert check.state == "needs_person" and world.source.asked == []
    (item,) = world.queue.open()
    assert item.kind == ITEM_MANUAL and item.severity == "high"
    manual = await world.checks.record_manual(
        TENANT,
        USER,
        check.id,
        ManualValues(
            how="phone",
            checked_on=TODAY,
            active=True,
            spoke_to="Rep Fixture",
            reference="CALL-1",
            deductible_remaining_cents=1000,
            coinsurance_percent=20,
        ),
    )
    assert manual.state == "complete" and manual.decision == "manual" and manual.usable
    assert manual.answer is not None and manual.answer.manual
    assert manual.answer.coinsurance_percent is not None
    assert manual.answer.coinsurance_percent.where == "manual"
    kept = await world.results.get(TENANT, manual.result_id or uuid4())
    assert kept is not None and kept.source == "phone" and kept.spoke_to == "Rep Fixture"
    assert world.queue.open() == []
    with pytest.raises(ConflictError):
        await world.checks.record_manual(
            TENANT, USER, check.id, ManualValues(how="portal", checked_on=TODAY, active=True)
        )
    with pytest.raises(ValidationError, match="future"):
        other = (await world.checks.request(TENANT, USER, ask(service_types=("18",)))).check
        await world.checks.record_manual(
            TENANT,
            USER,
            other.id,
            ManualValues(how="portal", checked_on=TODAY + timedelta(days=1), active=True),
        )


async def test_the_same_request_is_reused_within_the_freshness_window_unless_forced() -> None:
    world = World(answer(), answer())
    first = (await world.checks.check_now(TENANT, USER, ask())).check
    again = await world.checks.check_now(TENANT, USER, ask())
    assert again.reused and again.check.id == first.id and len(world.source.asked) == 1
    forced = await world.checks.check_now(TENANT, USER, ask(), force=True)
    assert not forced.reused and forced.check.id != first.id and len(world.source.asked) == 2
    world.now = NOW + timedelta(hours=25)
    later = await world.checks.request(TENANT, USER, ask())
    assert not later.reused
    # Another service type is another request.
    world.now = NOW
    other = await world.checks.request(TENANT, USER, ask(service_types=("18",)))
    assert not other.reused


async def test_in_progress_is_polled_with_growing_waits_until_final() -> None:
    progress = CoverageReply("in_progress", reference="SYN-REF-9", status_code="0", calls=2)
    still = CoverageReply("in_progress", reference="SYN-REF-9", status_code="0", calls=1)
    world = World(progress, still, answer())
    asked = await world.checks.check_now(TENANT, USER, ask())
    assert asked.check.state == "complete"
    assert world.source.polled == ["SYN-REF-9", "SYN-REF-9"]
    assert world.slept == [2.0, 2.0]
    assert asked.check.calls == 5


async def test_a_slow_payer_is_left_to_the_runner() -> None:
    progress = CoverageReply("in_progress", reference="SYN-REF-9", status_code="0", calls=1)
    world = World(progress, progress, progress, progress, progress, answer())
    asked = await world.checks.check_now(TENANT, USER, ask(), polls=1)
    assert asked.check.state == "in_progress"
    assert await world.checks.run_due(TENANT) >= 1
    found = await world.checks.get(TENANT, asked.check.id)
    assert found.state == "complete"


async def test_communication_errors_are_retried_later_then_sent_to_a_person() -> None:
    down = CoverageReply("communication_error", status_code="14", calls=1)
    world = World(down, down, down)
    await world.checks.save_settings(
        TENANT, USER, EligibilitySettings(tenant_id=TENANT, max_attempts=3)
    )
    check = (await world.checks.check_now(TENANT, USER, ask())).check
    assert check.state == "payer_error" and check.attempts == 1
    assert check.next_try_at == NOW + timedelta(minutes=1)
    # Not before its time.
    assert (await world.checks.advance(TENANT, check.id)).attempts == 1
    world.now = NOW + timedelta(minutes=2)
    check = await world.checks.advance(TENANT, check.id)
    assert check.attempts == 2 and check.next_try_at == world.now + timedelta(minutes=5)
    world.now += timedelta(minutes=6)
    check = await world.checks.advance(TENANT, check.id)
    assert check.state == "needs_person" and check.decision == "manual_needed"
    (item,) = world.queue.open()
    assert item.kind == ITEM_MANUAL and "3 tries" in item.summary


async def test_maintenance_waits_longer() -> None:
    world = World(CoverageReply("maintenance", status_code="15", calls=1))
    check = (await world.checks.check_now(TENANT, USER, ask())).check
    assert check.state == "payer_error" and check.next_try_at == NOW + timedelta(minutes=30)


async def test_a_rejected_request_is_never_sent_again_unchanged() -> None:
    rejected = CoverageReply(
        "rejected",
        status_code="19",
        problems=(FieldProblem("member_id", "72"),),
        rejected_by="request",
        calls=1,
    )
    world = World(rejected, answer())
    check = (await world.checks.check_now(TENANT, USER, ask())).check
    assert check.state == "rejected" and check.problems == ("member_id:72",)
    (item,) = world.queue.open()
    assert item.kind == ITEM_REJECTED
    with pytest.raises(ConflictError, match="unchanged"):
        await world.checks.retry(TENANT, USER, check.id)
    fixed = await world.checks.retry(TENANT, USER, check.id, MemberAsk(member_id="SYN0001235"))
    assert fixed.state == "queued" and fixed.member.member_id == "SYN0001235"


async def test_over_budget_and_the_daily_cap_make_checks_wait_not_drop() -> None:
    world = World(answer())
    world.source.over_budget = 1
    check = (await world.checks.check_now(TENANT, USER, ask())).check
    assert check.state == "queued" and check.next_try_at == NOW + timedelta(minutes=1)
    assert world.store.counts[(TENANT, TODAY, "SYN01", "provider_call", "over_budget")] == 1
    world.now = NOW + timedelta(minutes=2)
    assert (await world.checks.advance(TENANT, check.id)).state == "complete"

    capped = World(answer())
    await capped.checks.save_settings(
        TENANT, USER, EligibilitySettings(tenant_id=TENANT, daily_cap=1)
    )
    await capped.store.count(TENANT, TODAY, "SYN01", "provider_call", "complete", 1)
    waiting = (await capped.checks.check_now(TENANT, USER, ask())).check
    assert waiting.state == "queued" and capped.source.asked == []
    assert waiting.next_try_at is not None and waiting.next_try_at.date() == TODAY + timedelta(1)


async def test_an_unclear_answer_raises_a_needs_you_item_with_what_to_check() -> None:
    # A lower threshold lets the same answer through.
    lenient = World(answer(first="Tessa"))
    await lenient.checks.save_settings(
        TENANT, USER, EligibilitySettings(tenant_id=TENANT, threshold=80)
    )
    check = (await lenient.checks.check_now(TENANT, USER, ask())).check
    assert check.decision == "clear" and check.confidence == 80
    second = World(answer(first="Tessa"))
    check = (await second.checks.check_now(TENANT, USER, ask())).check
    assert check.decision == "unclear" and not check.usable
    assert check.answer is not None
    assert [d.field for d in check.answer.differences] == ["first_name"]
    (item,) = second.queue.open()
    assert item.kind == ITEM_UNCLEAR and "first name" in item.summary
    resolved = await second.checks.resolve(TENANT, USER, check.id, usable=True, note="Nickname")
    assert resolved.decision == "accepted" and resolved.usable and second.queue.open() == []


async def test_inactive_coverage_is_never_clear() -> None:
    world = World(answer(status="inactive"))
    await world.checks.save_settings(
        TENANT, USER, EligibilitySettings(tenant_id=TENANT, threshold=0)
    )
    check = (await world.checks.check_now(TENANT, USER, ask())).check
    assert check.decision == "unclear"


async def test_a_change_since_the_last_answer_is_shown_and_raised() -> None:
    world = World(answer(deductible_left="1000"), answer(deductible_left="150000", auth="yes"))
    first = (await world.checks.check_now(TENANT, USER, ask())).check
    world.now = NOW + timedelta(days=40)
    second = (await world.checks.check_now(TENANT, USER, ask(service_date=world.now.date()))).check
    assert second.previous_check_id == first.id
    assert {d.code for d in second.differences} == {
        "deductible_reset",
        "authorization_now_required",
    }
    (item,) = world.queue.open()
    assert item.kind == ITEM_CHANGED


async def test_other_plans_are_put_in_a_proposed_order_a_person_confirms() -> None:
    world = World(answer(other=True), answer())
    await world.checks.save_settings(
        TENANT, USER, EligibilitySettings(tenant_id=TENANT, check_other_policy=True)
    )
    primary = await world.policy()
    secondary = await world.policy(payer="SYN02", member="SYN0009999", level="S")
    check = (
        await world.checks.check_now(
            TENANT, USER, CheckAsk(policy_id=primary.id, service_types=("12",))
        )
    ).check
    assert check.proposal is not None
    assert [o.payer for o in check.proposal.order] == [
        "Synthetic Health Plan",
        "Sample Secondary Mutual",
    ]
    (item,) = [i for i in world.queue.open() if i.check_id == check.id]
    assert item.kind == ITEM_COORDINATION
    # The other policy is checked too, as the setting asks.
    others = [c for c in world.store.checks.values() if c.policy_id == secondary.id]
    assert len(others) == 1 and others[0].reason == "other_policy"
    with pytest.raises(ValidationError):
        await world.checks.resolve(
            TENANT, USER, check.id, usable=True, confirmed_order=["Unknown Plan"]
        )
    done = await world.checks.resolve(
        TENANT,
        USER,
        check.id,
        usable=True,
        confirmed_order=["Sample Secondary Mutual", "Synthetic Health Plan"],
    )
    assert done.proposal is not None and done.proposal.confirmed_by == USER
    # Code never reorders the policies.
    assert (await world.policies.get(TENANT, primary.id)) == primary


async def test_a_replacing_plan_is_proposed_first() -> None:
    world = World(answer(replacing=True))
    check = (await world.checks.check_now(TENANT, USER, ask())).check
    assert check.proposal is not None and check.proposal.order[0].payer == "Example Advantage Plan"
    assert not next(r for r in check.reasons if r.code == "payer").passed


async def test_the_patients_share_is_estimated_by_billing_for_the_order() -> None:
    world = World(answer())
    check = (await world.checks.check_now(TENANT, USER, ask(order_id=ORDER))).check
    assert check.share_estimate_id is not None
    share = await world.checks.share(TENANT, check)
    assert share is not None and share.lines[0].code == "E0601"
    refused = World(answer())
    refused.shares.refuse = "no price for E0601: give the amount"
    check = (await refused.checks.check_now(TENANT, USER, ask(order_id=ORDER))).check
    assert check.share_estimate_id is None and "no price for E0601" in check.note


async def test_ownership_is_checked_for_the_policy_order_branch_and_payer() -> None:
    world = World()
    with pytest.raises(NotFoundError):
        await world.checks.request(TENANT, USER, ask(order_id=uuid4()))
    with pytest.raises(NotFoundError):
        await world.checks.request(TENANT, USER, ask(policy_id=uuid4()))
    with pytest.raises(NotFoundError):
        await world.checks.request(TENANT, USER, ask(branch_id=uuid4()))
    with pytest.raises(NotFoundError):
        await world.checks.request(TENANT, USER, ask(payer_id="NOPE"))
    with pytest.raises(NotFoundError):
        await world.checks.request(OTHER, USER, ask())
    check = (await world.checks.request(TENANT, USER, ask())).check
    with pytest.raises(NotFoundError):
        await world.checks.get(OTHER, check.id)


async def test_no_provider_answers_not_connected() -> None:
    world = World()
    checks = EligibilityChecks(
        world.store, world.payers, world.policies, world.results, source=None
    )
    with pytest.raises(IntegrationNotConfigured):
        await checks.request(TENANT, USER, ask())
    assert await checks.run_due(TENANT) == 0


async def test_the_provider_payer_id_is_used_when_mapped() -> None:
    world = World(answer())
    check = (await world.checks.check_now(TENANT, USER, ask(payer_id="SYN03"))).check
    assert check.source_payer_id == "ADV03" and world.source.asked[0].payer_id == "ADV03"


async def test_cancel_withdraws_a_request_in_progress() -> None:
    world = World(CoverageReply("in_progress", reference="SYN-REF-5", status_code="0", calls=1))
    check = (await world.checks.check_now(TENANT, USER, ask(), polls=0)).check
    cancelled = await world.checks.cancel(TENANT, USER, check.id, "asked twice")
    assert cancelled.state == "cancelled" and world.source.cancelled == ["SYN-REF-5"]
    with pytest.raises(ConflictError):
        await world.checks.cancel(TENANT, USER, check.id, "again")


async def test_a_batch_tracks_each_check_and_says_why_a_row_failed() -> None:
    world = World()
    batch, rows = await world.checks.batch(
        TENANT, USER, "Tomorrow", [ask(), ask(payer_id="NOPE"), ask(service_types=("18",))]
    )
    assert batch.total == 3
    assert [bool(r.check) for r in rows] == [True, False, True]
    assert "payer" in rows[1].error
    _found, counts = await world.checks.batch_status(TENANT, batch.id)
    assert counts == {"queued": 2}
    assert await world.checks.run_due(TENANT) == 2
    _found, counts = await world.checks.batch_status(TENANT, batch.id)
    assert counts == {"complete": 2}


async def test_rechecks_run_before_visits_monthly_and_for_changed_policies_once_each() -> None:
    world = World()
    policy = await world.policy()
    world.upcoming.visits_ = [Visit(PERSON, TODAY + timedelta(days=1), "delivery", ORDER)]
    world.upcoming.rentals_ = [Ongoing(PERSON, ORDER)]
    world.now = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
    world.upcoming.visits_ = [Visit(PERSON, date(2026, 12, 2), "delivery", ORDER)]
    asked = await world.checks.recheck(TENANT)
    reasons = sorted(c.reason for c in world.store.checks.values())
    assert asked == 2 and reasons == ["before_delivery", "monthly_rental"]
    assert {c.service_date for c in world.store.checks.values()} == {
        date(2026, 12, 1),
        date(2026, 12, 2),
    }
    # The next pass the same day asks nothing again.
    assert await world.checks.recheck(TENANT) == 0
    # A policy changed: checked again, with why.
    world.now = datetime(2026, 12, 3, 9, 0, tzinfo=UTC)
    world.upcoming.visits_ = []
    world.store.policy_changes[TENANT] = [policy.id]
    assert await world.checks.recheck(TENANT) == 1
    assert sorted(c.reason for c in world.store.checks.values())[-1] == "policy_changed"


async def test_what_was_known_on_a_day_is_the_newest_answer_by_then() -> None:
    world = World(answer(plan="Fixture Gold PPO"), answer(plan="Fixture Silver HMO"))
    policy = await world.policy()
    first = (
        await world.checks.check_now(
            TENANT, USER, CheckAsk(policy_id=policy.id, service_types=("12",))
        )
    ).check
    world.now = NOW + timedelta(days=3)
    await world.checks.check_now(
        TENANT, USER, CheckAsk(policy_id=policy.id, service_types=("12",)), force=True
    )
    known = await world.checks.known_on(TENANT, policy.id, TODAY + timedelta(days=1))
    assert known is not None and known.id == first.id
    assert await world.checks.known_on(TENANT, policy.id, TODAY - timedelta(days=1)) is None


async def test_a_stale_answer_is_checked_again_when_something_needs_it() -> None:
    world = World(answer(), answer())
    policy = await world.policy()
    first = (
        await world.checks.check_now(
            TENANT, USER, CheckAsk(policy_id=policy.id, service_types=("12",))
        )
    ).check
    assert (await world.checks.current(TENANT, policy.id)).check.id == first.id
    world.now = NOW + timedelta(hours=30)
    stale = await world.checks.current(TENANT, policy.id)
    assert not stale.reused and stale.check.reason == "stale"


async def test_settings_are_checked() -> None:
    world = World()
    with pytest.raises(ValidationError):
        await world.checks.save_settings(
            TENANT, USER, EligibilitySettings(tenant_id=TENANT, threshold=101)
        )
    with pytest.raises(ValidationError):
        await world.checks.save_settings(
            TENANT, USER, EligibilitySettings(tenant_id=TENANT, service_types=("12; DROP",))
        )
    saved = await world.checks.save_settings(
        TENANT, USER, EligibilitySettings(tenant_id=TENANT, freshness_hours=48)
    )
    assert saved.updated_by == USER and (await world.checks.settings(TENANT)).freshness_hours == 48


# ---- the business answers ------------------------------------------------------------------


def _three_lines(network: str = "in") -> tuple[dict[str, object], ...]:
    at = "plans[0].benefits[0]"
    return (
        entry("status", network, f"{at}.statusDetails.{network}[0]", status_code="1"),
        entry(
            "deductible",
            network,
            f"{at}.d[0]",
            total="1000",
            remaining="250",
            level="individual",
        ),
        entry(
            "out_of_pocket",
            network,
            f"{at}.o[0]",
            total="4000",
            remaining="2600",
            level="individual",
        ),
        entry(
            "coinsurance",
            network,
            f"{at}.c[0]",
            amount="0",
            units="Percent",
            authorization_required=False,
            notes=["DIABETIC SUPPLIES"],
        ),
        entry(
            "coinsurance",
            network,
            f"{at}.c[1]",
            amount=".3",
            units="Percent",
            authorization_required=True,
            notes=["MOTORIZED WHEELCHAIRS", "AUTHORIZATION REQUIRED VIA EXAMPLE MOBILITY REVIEW"],
            contacts=[
                {
                    "type_code": "VN",
                    "name": "Example Mobility Review",
                    "phones": ["555-0142"],
                    "where": f"{at}.c[1].contacts[0]",
                }
            ],
        ),
        entry(
            "coinsurance",
            network,
            f"{at}.c[2]",
            amount=".2",
            units="Percent",
            authorization_required=False,
            notes=["ALL OTHER DME", "AFTER DEDUCTIBLE"],
        ),
    )


async def test_an_order_asks_for_its_equipment_and_gets_a_line_by_line_estimate() -> None:
    world = World(answer(service_types=("DM", "30"), entries=_three_lines()))
    world.lines.orders[ORDER] = [
        OrderLine("i1", "K0823", "purchase", allowed_cents=500000),
        OrderLine("i2", "A4253", "purchase", allowed_cents=4000),
    ]
    check = (
        await world.checks.check_now(TENANT, USER, ask(order_id=ORDER, service_types=()))
    ).check
    # The job chose the service types: the plan's, equipment's, and the purchase type.
    assert world.source.asked[0].service_types == ("30", "DM", "12")
    verdict = check.verdict
    assert verdict is not None
    chair, strips = verdict.lines
    assert chair.authorization == "yes" and chair.vendor is not None
    assert chair.vendor.phone == "555-0142"
    (estimate,) = chair.estimates
    # The plan's deductible left (400.00) first, then the wheelchair line's 30 % of the rest.
    assert (estimate.deductible_cents, estimate.coinsurance_cents) == (40000, 138000)
    assert strips.estimates[0].patient_cents == 0
    assert verdict.estimate_rule_version == 3 and not verdict.estimate_range
    assert verdict.patient_low_cents == 178000
    owes = verdict.answer("patient_owes")
    assert owes is not None and owes.certainty == "yes" and "version 3" in owes.reasons[0]
    assert verdict.certainty("in_network") == "yes"
    facts = (await world.checks.facts(TENANT, order_id=ORDER))[1]
    assert facts["eligibility.authorization_required"] == "yes"
    assert facts["eligibility.authorization_vendor"] == "Example Mobility Review"
    assert facts["eligibility.authorization_vendor_phone"] == "555-0142"
    assert facts["eligibility.patient_estimate_minor"] == 178000
    assert facts["eligibility.covered"] == "yes" and facts["eligibility.in_network"] == "yes"
    assert facts["eligibility.confidence"] == check.confidence
    assert facts["eligibility.changed_since_last"] is False


async def test_unknown_network_gives_a_range_and_both_estimates() -> None:
    both = (
        *_three_lines("in"),
        entry(
            "coinsurance",
            "out",
            "plans[0].benefits[0].c.out[0]",
            amount=".4",
            units="Percent",
            notes=["AFTER DEDUCTIBLE"],
        ),
        entry(
            "deductible",
            "out",
            "plans[0].benefits[0].d.out[0]",
            total="3000",
            remaining="3000",
            level="individual",
        ),
    )
    world = World(answer(service_types=("DM",), entries=both))
    world.lines.orders[ORDER] = [OrderLine("i1", "E0601", "rental", allowed_cents=100000)]
    check = (await world.checks.check_now(TENANT, USER, ask(order_id=ORDER))).check
    assert check.verdict is not None
    assert check.verdict.certainty("in_network") == "unknown"
    (line,) = check.verdict.lines
    assert [e.network for e in line.estimates] == ["in", "out"]
    assert check.verdict.estimate_range
    # In network: 250.00 deductible, then 20 % of 750.00; out: the whole 1,000.00 deductible.
    assert (check.verdict.patient_low_cents, check.verdict.patient_high_cents) == (40000, 100000)
    owes = check.verdict.answer("patient_owes")
    assert owes is not None and owes.certainty == "unknown" and "Between" in owes.value
    facts = (await world.checks.facts(TENANT, check_id=check.id))[1]
    assert facts["eligibility.patient_estimate_low_minor"] == 40000
    assert facts["eligibility.patient_estimate_minor"] is None


async def test_a_required_unknown_goes_to_a_person_with_the_payers_phone() -> None:
    only_status = (entry("status", "in", "plans[0].benefits[0].s[0]", status_code="1"),)
    world = World(
        answer(service_types=("DM",), entries=only_status),
        answer(service_types=("DM",), entries=only_status),
    )
    check = (await world.checks.check_now(TENANT, USER, ask(service_types=("DM",)))).check
    assert check.decision == "unclear"
    (item,) = world.queue.open()
    assert "authorization" in item.summary and "555-0100" in item.summary
    # Not required: the same answer is clear.
    await world.checks.save_settings(
        TENANT,
        USER,
        EligibilitySettings(tenant_id=TENANT, required_questions=("covered",), threshold=70),
    )
    again = (
        await world.checks.check_now(TENANT, USER, ask(service_types=("DM",)), force=True)
    ).check
    assert again.decision == "clear"


async def test_suggestions_are_accepted_or_dismissed_by_a_person_only() -> None:
    subscriber: dict[str, object] = {
        "first_name": "ALEX",
        "last_name": "EXAMPLESON",
        "birth_date": "1968-02-02",
        "member_id": MEMBER,
        "where": "subscriber",
    }
    world = World(answer(first="Tessa", relationship_code="01", subscriber=subscriber))
    policy = await world.policy()
    check = (
        await world.checks.check_now(
            TENANT, USER, CheckAsk(policy_id=policy.id, service_types=("12",))
        )
    ).check
    assert check.verdict is not None
    by_field = {s.field: s for s in check.verdict.suggestions}
    # Nothing is applied until a person says so.
    assert (await world.policies.get(TENANT, policy.id)) == policy
    assert world.corrections.made == []
    await world.checks.decide_suggestion(
        TENANT, USER, check.id, by_field["subscriber_last_name"].index, accept=True
    )
    kept = await world.policies.get(TENANT, policy.id)
    assert kept is not None and kept.subscriber.last_name == "Exampleson"
    await world.checks.decide_suggestion(
        TENANT, USER, check.id, by_field["first_name"].index, accept=True
    )
    assert world.corrections.made == [(PERSON, "first_name", "Tessa")]
    dismissed = await world.checks.decide_suggestion(
        TENANT, USER, check.id, by_field["subscriber_birth_date"].index, accept=False
    )
    assert dismissed.verdict is not None
    states = {s.field: s.state for s in dismissed.verdict.suggestions}
    assert states["subscriber_birth_date"] == "dismissed" and states["first_name"] == "accepted"
    with pytest.raises(ConflictError):
        await world.checks.decide_suggestion(
            TENANT, USER, check.id, by_field["first_name"].index, accept=False
        )
    with pytest.raises(NotFoundError):
        await world.checks.decide_suggestion(TENANT, USER, check.id, 99, accept=True)


async def test_polling_follows_the_providers_eta_and_a_dropped_answer_is_asked_anew() -> None:
    eta = NOW + timedelta(seconds=40)
    progress = CoverageReply(
        "in_progress",
        reference="SYN-REF-7",
        status_code="0",
        eta=eta,
        expires=NOW + timedelta(hours=24),
        calls=1,
    )
    world = World(progress, progress, answer())
    check = (await world.checks.check_now(TENANT, USER, ask(), polls=0)).check
    assert check.state == "in_progress" and check.next_try_at == eta
    assert check.provider_expires_at == NOW + timedelta(hours=24)
    # Past the provider's expiry, a poll would ask for what it forgot: it asks anew.
    world.now = NOW + timedelta(hours=25)
    again = await world.checks.advance(TENANT, check.id)
    assert world.source.polled == [] and len(world.source.asked) == 2
    assert again.state == "in_progress"
    # A far eta is followed within five minutes.
    far = CoverageReply(
        "in_progress",
        reference="R",
        status_code="0",
        eta=world.now + timedelta(hours=2),
        calls=1,
    )
    world.source.replies.insert(0, far)
    world.now += timedelta(minutes=10)
    later = await world.checks.advance(TENANT, check.id)
    assert later.next_try_at == world.now + timedelta(minutes=5)


async def test_the_tax_id_is_sent_only_when_the_payers_rules_ask() -> None:
    plain = World(answer())
    await plain.checks.check_now(TENANT, USER, ask())
    assert "provider_tax_id" not in plain.source.asked[0].fields
    catalogue = MemoryCatalogue([CataloguePayer("SYN01", "Synthetic Health Plan", True, NOW)])
    catalogue.kept_rules["SYN01"] = Requirements(
        "SYN01",
        (
            Requirement("member_id", True, "Member ID"),
            Requirement("provider_tax_id", True, "Provider tax id"),
            Requirement("submitter_id", False, "Submitter id"),
        ),
        from_provider=True,
    )
    asking = World(answer(), catalogue=catalogue)
    await asking.checks.save_settings(
        TENANT, USER, EligibilitySettings(tenant_id=TENANT, submitter_id="SUB-SYN-1")
    )
    await asking.checks.check_now(TENANT, USER, ask())
    sent = asking.source.asked[0].fields
    assert sent["provider_tax_id"] == "00-0000001" and sent["submitter_id"] == "SUB-SYN-1"
    kept = next(iter(asking.store.checks.values()))
    assert "00-0000001" not in repr(kept.member)


async def test_an_orders_check_is_linked_to_its_primary_policy() -> None:
    world = World(answer())
    secondary = await world.policy(payer="SYN02", member="SYN0009999", level="S")
    primary = await world.policy()
    check = (
        await world.checks.request(
            TENANT, USER, CheckAsk(order_id=ORDER, service_types=("12",), service_date=TODAY)
        )
    ).check
    assert check.policy_id == primary.id and check.policy_id != secondary.id
    assert check.payer_id == "SYN01" and check.member.member_id == MEMBER


async def test_a_payer_in_use_gets_its_rules_before_its_first_check_goes_out() -> None:
    """A fresh platform: the payer list was never fetched, so no payer has rules."""
    world = World(answer(), catalogue=MemoryCatalogue())
    world.source.rules = PayerRules(
        "SYN01", (PayerField("submitter_id", True, "Submitter ID"),), service_types=("12",)
    )
    await world.checks.save_settings(
        TENANT, USER, replace(await world.checks.settings(TENANT), submitter_id="SUB123")
    )
    check = (await world.checks.check_now(TENANT, USER, ask())).check
    assert world.catalogue is not None
    # The payer was recorded, its rules fetched once, and the request carried the submitter id.
    assert "SYN01" in world.catalogue.wanted and world.source.rules_asked == ["SYN01"]
    assert [a.fields.get("submitter_id") for a in world.source.asked] == ["SUB123"]
    assert check.state == "complete"
    # Loaded once: the next check does not fetch them again.
    await world.checks.check_now(TENANT, USER, ask(), force=True)
    assert world.source.rules_asked == ["SYN01"]


async def test_a_check_waits_when_the_payers_rules_cannot_be_fetched_yet() -> None:
    world = World(answer(), catalogue=MemoryCatalogue())
    world.source.rules_over_budget = 1
    check = (await world.checks.check_now(TENANT, USER, ask())).check
    assert check.state == "queued" and world.source.asked == []
    assert check.next_try_at == NOW + timedelta(minutes=1) and "rules" in check.note
    # Its time comes and the budget allows: the rules load, then it goes out and completes.
    world.now = NOW + timedelta(minutes=2)
    done = await world.checks.advance(TENANT, check.id)
    assert done.state == "complete" and len(world.source.asked) == 1


async def test_a_payer_whose_rules_the_provider_does_not_have_is_sent_with_the_defaults() -> None:
    world = World(answer(), catalogue=MemoryCatalogue())
    check = (await world.checks.check_now(TENANT, USER, ask())).check
    assert check.state == "complete" and world.source.rules_asked == ["SYN01"]
    await world.checks.check_now(TENANT, USER, ask(), force=True)
    assert world.source.rules_asked == ["SYN01"]


def test_a_rejection_is_put_in_plain_words_without_patient_details() -> None:
    from connect.modules.coverage.domain.rejections import rejection_words

    assert rejection_words(("request:50",)) == "payer code 50 (Provider ineligible for inquiries)"
    assert rejection_words(("submitter_id", "service_type:invalid", "request:50", "99")) == (
        "submitter id; service type (invalid); payer code 50 (Provider ineligible for inquiries);"
        " payer code 99"
    )
    assert rejection_words(()) == ""
