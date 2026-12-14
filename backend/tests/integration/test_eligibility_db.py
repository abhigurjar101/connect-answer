# pyright: reportPrivateUsage=false
"""Eligibility checks against PostgreSQL, wired as the hosts wire them, with the local
stand-in as the provider: a check asked, sent and answered, kept with the person's details,
the answer and the raw answer sealed (no member id in plain anywhere), found again by its
request and by the member id, its moves and the meter kept; a check in progress moved on by
the runner; what is missing raised as a "Needs you" item from coverage; a manual result kept
as one; a payer's provider id kept when the whole payer list is saved; and nothing found
from another organization. The platform's payer catalogue and call budget are tested on the
platform database. Every member, name and number is invented."""

from datetime import UTC, date, datetime, timedelta
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from test_outreach_send_db import OTHER, TENANT, _tenants

from connect.composition.coverage.eligibility import eligibility_checks_with
from connect.integrations.eligibility.fake import FakeEligibilitySource
from connect.integrations.ports import SourcePayer
from connect.modules.coverage.application.checks import CheckAsk, ManualValues
from connect.modules.coverage.application.payers import PayerService
from connect.modules.coverage.domain.checks import (
    EligibilitySettings,
    MemberAsk,
    Requirement,
    Requirements,
)
from connect.modules.coverage.domain.payers import Payer
from connect.modules.coverage.infrastructure.platform_stores import (
    PlatformCallBudget,
    SqlPayerCatalogue,
)
from connect.modules.coverage.infrastructure.records import SqlResultStore
from connect.modules.coverage.infrastructure.repository import SqlPayerStore
from connect.platform.common.errors import NotFoundError
from testsupport import TenantDatabases, async_sessions

pytestmark = [pytest.mark.integration]

USER = UUID("33333333-3333-4333-8333-333333333333")
NOW = datetime(2026, 11, 27, 15, 0, tzinfo=UTC)
NPI = "1234567893"


def _ask(member: str, *, full: bool = True) -> CheckAsk:
    return CheckAsk(
        payer_id="FAKE01",
        member=MemberAsk(
            member_id=member, first_name="Testa", last_name="Sampleton", birth_date="1970-01-01"
        )
        if full
        else MemberAsk(member_id=member),
        service_types=("12",),
        service_date=date(2026, 11, 27),
        provider_npi=NPI,
    )


@pytest.mark.isolation
async def test_checks_are_kept_sealed_and_found_again(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    clock = {"now": NOW}
    source = FakeEligibilitySource(clock=lambda: clock["now"])
    async with tenant_dbs.session(TENANT) as session:
        payers = PayerService(SqlPayerStore(session))
        await payers.add(TENANT, Payer("FAKE01", "Fixture Health Plan"))
        await payers.add(TENANT, Payer("SAMPLE", "Sample Mutual"))
        await payers.map_eligibility(TENANT, "SAMPLE", "FAKE02")
        # Saving the whole list, as Intake's fee schedule does, keeps the provider's id.
        await payers.replace_all(
            TENANT, [Payer("FAKE01", "Fixture Health Plan"), Payer("SAMPLE", "Sample Mutual")]
        )
        assert (await payers.existing(TENANT, "SAMPLE")).eligibility_payer_id == "FAKE02"
        checks = eligibility_checks_with(session, source, None, now=lambda: clock["now"])
        await checks.save_settings(
            TENANT, USER, EligibilitySettings(tenant_id=TENANT, threshold=70, freshness_hours=12)
        )
        done = await checks.check_now(TENANT, USER, _ask("SYN-ACTIVE-1"))
        assert done.check.state == "complete" and done.check.simulated
        slow = await checks.check_now(TENANT, USER, _ask("SYN-PROGRESS-1"), polls=0)
        assert slow.check.state == "in_progress"
        waiting = await checks.request(TENANT, USER, _ask("SYN-ACTIVE-2", full=False))
        assert waiting.check.state == "waiting_for_details"
        await session.commit()

    async with tenant_dbs.session(TENANT) as session:
        checks = eligibility_checks_with(session, source, None, now=lambda: clock["now"])
        assert (await checks.settings(TENANT)).threshold == 70
        found = await checks.get(TENANT, done.check.id)
        assert found.answer is not None and found.answer.coverage == "active"
        assert found.answer.remaining_cents("deductible") == 40000
        assert found.member.member_id == "SYN-ACTIVE-1" and found.raw
        assert found.decision == "clear" and found.result_id is not None
        kept = await SqlResultStore(session).get(TENANT, found.result_id)
        assert kept is not None and kept.check_id == found.id
        # The payer's whole answer and the business answers come back from the sealed row.
        assert found.document is not None and found.document.plans
        assert found.verdict is not None and found.verdict.certainty("covered") == "yes"
        moves = await checks.history(TENANT, found.id)
        assert [m.to_state for m in moves] == ["requested", "queued", "complete"]
        again = await checks.request(TENANT, USER, _ask("SYN-ACTIVE-1"))
        assert again.reused and again.check.id == found.id
        listed, total = await checks.page(TENANT, q="SYN-ACTIVE-1")
        assert total == 1 and listed[0].id == found.id
        listed, total = await checks.page(TENANT, states=("in_progress",))
        assert [c.id for c in listed] == [slow.check.id]
        clock["now"] = NOW + timedelta(seconds=5)
        assert await checks.run_due(TENANT, checkpoint=session.commit) >= 1
        assert (await checks.get(TENANT, slow.check.id)).state == "complete"
        manual = await checks.record_manual(
            TENANT,
            USER,
            waiting.check.id,
            ManualValues(how="portal", checked_on=date(2026, 11, 27), active=True, reference="P-1"),
        )
        assert manual.decision == "manual"
        report = await checks.usage(TENANT, date(2026, 11, 1), date(2026, 11, 30))
        assert report.calls_today >= 3
        assert {(r.kind, r.outcome) for r in report.rows} >= {
            ("check_started", "started"),
            ("provider_call", "complete"),
            ("provider_call", "in_progress"),
        }
        await session.commit()

    async with tenant_dbs.session(TENANT) as session:
        rows = (
            (
                await session.execute(
                    text("SELECT * FROM public.coverage_eligibility_checks WHERE tenant_id = :t"),
                    {"t": TENANT},
                )
            )
            .mappings()
            .all()
        )
        assert len(rows) == 3
        for row in rows:
            for value in row.values():
                if isinstance(value, (bytes, memoryview)):
                    assert b"SYN-ACTIVE" not in bytes(value) and b"Sampleton" not in bytes(value)
                else:
                    assert "SYN-ACTIVE" not in str(value) and "Sampleton" not in str(value)
        items = (
            await session.execute(
                text(
                    "SELECT kind, source, record_type FROM public.workqueue_items"
                    " WHERE tenant_id = :t"
                ),
                {"t": TENANT},
            )
        ).all()
        assert ("eligibility_missing_details", "coverage", "coverage_eligibility_check") in [
            tuple(item) for item in items
        ]
        sources = (
            (
                await session.execute(
                    text(
                        "SELECT source FROM public.coverage_eligibility_results"
                        " WHERE tenant_id = :t"
                    ),
                    {"t": TENANT},
                )
            )
            .scalars()
            .all()
        )
        assert sorted(sources) == ["manual", "payer", "payer"]

    async with tenant_dbs.session(OTHER) as session:
        checks = eligibility_checks_with(session, source, None)
        with pytest.raises(NotFoundError):
            await checks.get(OTHER, done.check.id)
        assert (await checks.page(OTHER))[1] == 0


async def test_the_payer_catalogue_and_the_call_budget_are_shared(
    platform_engine: Engine, clean_database: None
) -> None:
    with platform_engine.begin() as connection:
        connection.execute(text("DELETE FROM public.eligibility_payer_catalogue"))
        connection.execute(text("DELETE FROM public.eligibility_call_budget"))
    sessions = async_sessions(platform_engine)
    catalogue = SqlPayerCatalogue(sessions)
    await catalogue.save_listing(
        "fake",
        [SourcePayer("FAKE01", "Fixture Health Plan", True), SourcePayer("FAKE09", "Gone", False)],
        NOW,
    )
    assert await catalogue.count("fake") == 2 and await catalogue.listed_at("fake") == NOW
    listed = await catalogue.payer("fake", "fake01")
    assert listed is not None and listed.eligibility is True
    page, total = await catalogue.page("fake", q="fixture")
    assert total == 1 and page[0].payer_id == "FAKE01"
    await catalogue.want("fake", "FAKE01", NOW)
    assert await catalogue.rules_due("fake", NOW - timedelta(days=7), 10) == ["FAKE01"]
    rules = Requirements(
        "FAKE01", (Requirement("member_id", True, "Member ID", max_length=20),), from_provider=True
    )
    await catalogue.save_rules("fake", "FAKE01", rules, NOW)
    kept = await catalogue.rules("fake", "FAKE01")
    assert kept is not None and kept.fields[0].max_length == 20
    assert await catalogue.rules_due("fake", NOW - timedelta(days=7), 10) == []

    clock = {"now": NOW}
    waited: list[float] = []

    async def sleep(seconds: float) -> None:
        waited.append(seconds)
        clock["now"] += timedelta(seconds=1)

    budget = PlatformCallBudget(
        sessions, per_second=2, per_day=3, clock=lambda: clock["now"], sleep=sleep
    )
    assert [await budget.take("fake") for _ in range(2)] == [True, True]
    # The third call this second waits for the next one.
    assert await budget.take("fake") is True and len(waited) == 1
    # The day is used.
    assert await budget.take("fake") is False
    assert await budget.prune(NOW + timedelta(hours=2)) >= 2


async def test_a_payer_in_use_is_recorded_before_the_payer_list_was_ever_fetched(
    platform_engine: Engine, clean_database: None
) -> None:
    with platform_engine.begin() as connection:
        connection.execute(text("DELETE FROM public.eligibility_payer_catalogue"))
    catalogue = SqlPayerCatalogue(async_sessions(platform_engine))
    await catalogue.want("fake", "FAKE01", NOW)
    await catalogue.want("fake", "fake01", NOW)  # the same payer: not recorded twice
    assert await catalogue.count("fake") == 1
    assert await catalogue.rules_due("fake", NOW - timedelta(days=7), 10) == ["FAKE01"]
    held = await catalogue.payer("fake", "FAKE01")
    assert held is not None and held.rules_at is None and held.eligibility is None
    # The recorded payer does not make the payer list look fresh, so the list is fetched.
    assert await catalogue.listed_at("fake") is not None
    assert (await catalogue.listed_at("fake") or NOW) < NOW - timedelta(days=365)
    # When the list comes it names the payer and keeps it wanted.
    await catalogue.save_listing("fake", [SourcePayer("FAKE01", "Fixture Health Plan", True)], NOW)
    listed = await catalogue.payer("fake", "FAKE01")
    assert (
        listed is not None and listed.name == "Fixture Health Plan" and listed.eligibility is True
    )
    assert await catalogue.rules_due("fake", NOW - timedelta(days=7), 10) == ["FAKE01"]
