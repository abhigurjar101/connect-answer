"""The AI usage meter on PostgreSQL: calls queued from model threads are written by the
meter's loop, a month's report prices each day with the price in force, a price is never
changed once added, starter prices are marked, and an organization whose limit is reached
with new work held is known to the gate. No text is stored: the table has no column for
it. All names are invented."""

from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from connect.ai.metering.application import UsageDesk
from connect.ai.metering.domain import UsageCall
from connect.ai.metering.infrastructure import SqlUsageStore, UsageMeter
from connect.platform.common.errors import ConflictError
from connect.platform.persistence.databases import shared_engine
from testsupport import DatabaseUrls

pytestmark = [pytest.mark.integration]

ORG = UUID("a1a1a1a1-0000-4000-8000-0000000000b1")
NOW = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)


def _call(model: str, inp: int, out: int, *, tenant: UUID | None = ORG) -> UsageCall:
    return UsageCall(
        id=uuid4(),
        called_at=NOW,
        tenant_id=tenant,
        employee="intake",
        feature="documents",
        provider="azure",
        model=model,
        input_tokens=inp,
        output_tokens=out,
        cached_tokens=0,
    )


async def test_calls_are_written_priced_and_a_reached_limit_holds_new_work(
    database_urls: DatabaseUrls, platform_engine: Engine, clean_database: None
) -> None:
    engine = shared_engine(database_urls.platform_app, null_pool=True)

    def session() -> AsyncSession:
        return AsyncSession(engine, expire_on_commit=False)

    model = f"test-model-{uuid4().hex[:8]}"
    meter = UsageMeter(session, now=lambda: NOW)
    meter.record(_call(model, 2_000_000, 0))
    meter.record(_call(model, 0, 0, tenant=None))
    meter.record(_call("unpriced-model", 10, 10))
    assert meter.waiting == 3
    assert await meter.flush() == 3
    assert meter.waiting == 0

    async with session() as one:
        desk = UsageDesk(SqlUsageStore(one), now=lambda: NOW)
        price = await desk.add_price(
            provider="azure",
            model=model,
            effective_from=date(2026, 12, 1),
            input_per_million=Decimal(5),
            cached_input_per_million=Decimal(1),
            output_per_million=Decimal(10),
            note="Checked against a fictional price list",
            by="staff@example.test",
        )
        with pytest.raises(ConflictError):
            await desk.add_price(
                provider="azure",
                model=model,
                effective_from=date(2026, 12, 1),
                input_per_million=Decimal(1),
                cached_input_per_million=Decimal(1),
                output_per_million=Decimal(1),
                note="",
                by="staff@example.test",
            )
        report = await desk.report(ORG, date(2026, 12, 1))
        assert report.cost == Decimal(10)
        assert report.unpriced_calls == 1
        assert report.state == "no_limit"
        await desk.set_limit(
            ORG, monthly_limit=Decimal(10), at_limit="pause_new_work", by="staff@example.test"
        )
        prices = await desk.prices()
        await one.commit()
    assert any(p.starter for p in prices)  # the shipped placeholders are marked
    assert not next(p for p in prices if p.id == price.id).starter

    assert await meter.refresh_limits() == frozenset({ORG})
    assert meter.holds_new_work(ORG)

    async with session() as two:
        reports = await UsageDesk(SqlUsageStore(two), now=lambda: NOW).reports(date(2026, 12, 1))
    by_tenant = {report.tenant_id: report for report in reports}
    assert by_tenant[ORG].state == "reached"
    assert None in by_tenant  # the public website's own line

    with platform_engine.begin() as connection, pytest.raises(DBAPIError, match="never changed"):
        connection.execute(
            text("UPDATE ai_model_price SET input_per_million = 0 WHERE id = :id"),
            {"id": price.id},
        )
    with platform_engine.connect() as connection:
        columns = set(
            connection.execute(
                text(
                    "SELECT column_name FROM information_schema.columns"
                    " WHERE table_name = 'ai_usage_call'"
                )
            ).scalars()
        )
    assert not columns & {"prompt", "answer", "text", "content"}
    await engine.dispose()


async def test_switched_off_features_and_prompt_versions_are_kept(
    database_urls: DatabaseUrls, platform_engine: Engine, clean_database: None
) -> None:
    engine = shared_engine(database_urls.platform_app, null_pool=True)

    def session() -> AsyncSession:
        return AsyncSession(engine, expire_on_commit=False)

    meter = UsageMeter(session, now=lambda: NOW)
    call = replace(_call("gpt-4.1", 10, 10), prompt_version="v7")
    meter.record(call)
    assert await meter.flush() == 1

    async with session() as one:
        await one.execute(
            text(
                "INSERT INTO ai_feature_switch (id, feature, tenant_id, reason, switched_off_by)"
                " VALUES (:a, 'documents', :org, 'test', 'staff@example.test'),"
                " (:b, 'questions', NULL, 'test', 'staff@example.test')"
            ),
            {"a": uuid4(), "b": uuid4(), "org": ORG},
        )
        kept = await one.scalar(
            text("SELECT prompt_version FROM ai_usage_call WHERE id = :id"), {"id": call.id}
        )
        await one.commit()
    assert kept == "v7"

    await meter.refresh_limits()
    assert meter.switched_off(ORG, "documents")
    assert not meter.switched_off(uuid4(), "documents")
    assert meter.switched_off(None, "questions")

    with platform_engine.begin() as connection, pytest.raises(DBAPIError):
        connection.execute(  # one row per feature, NULL organization included
            text(
                "INSERT INTO ai_feature_switch (id, feature, tenant_id)"
                " VALUES (:id, 'questions', NULL)"
            ),
            {"id": uuid4()},
        )
