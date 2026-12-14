# pyright: reportPrivateUsage=false
"""Intake's numbers against PostgreSQL: the host's queries add up faxes, orders, stage
moves, Needs you items, authorizations and usage in the database, give zeros and no
shares on an empty organization, and count usage the same way every time. All data is
invented."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy.engine import Engine
from test_intake_db import _fax, _hire
from test_outreach_send_db import TENANT, _tenants

from connect.composition.coverage.wiring import authorization_service
from connect.composition.intake.figures import IntakeFigures, intake_usage
from connect.composition.intake.wiring import intake_store
from connect.modules.intake.application.numbers import IntakeNumbers, Spread, Window
from connect.modules.intake.domain.case import Resolution
from connect.modules.intake.domain.messages import Consent
from connect.modules.intake.tests.fakes import USER, World
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration, pytest.mark.isolation]

ZONE = "America/New_York"


def _window(world: World, payer_id: str = "", source: str = "") -> Window:
    return Window(
        world.clock - timedelta(days=30),
        world.clock + timedelta(days=30),
        ZONE,
        payer_id=payer_id,
        source=source,
    )


async def test_an_empty_organization_has_zeros_and_no_shares(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    world = World()
    async with tenant_dbs.session(TENANT) as session:
        await _hire(session, world, TENANT)
        figures = IntakeFigures(session)
        window = _window(world)
        faxes = await figures.faxes(TENANT, window)
        assert (faxes.received, faxes.pages, faxes.failed) == (0, 0, 0)
        assert await figures.fax_kinds(TENANT, window) == []
        assert await figures.document_kinds(TENANT, window) == []
        orders = await figures.orders(TENANT, window)
        assert (orders.opened, orders.finished, orders.untouched) == (0, 0, 0)
        assert await figures.turnaround(TENANT, window) == Spread(0, None, None, None)
        assert await figures.ready_days(TENANT, window) == Spread(0, None, None, None)
        assert await figures.stage_times(TENANT, window) == []
        assert await figures.eligibility(TENANT, window) == []
        assert await figures.authorizations(TENANT, window) == []
        assert await figures.denials(TENANT, window, limit=10) == []
        assert await figures.sources(TENANT, window) == []
        assert await figures.usage(TENANT, window.start, window.end, ZONE) == []

        numbers = IntakeNumbers(intake_store(session), figures, now=lambda: world.clock)
        report = await numbers.report(TENANT)
        assert report.exception_percent is None and report.touchless_percent is None
        assert report.first_time_percent is None and report.orders_now == ()


async def test_one_order_from_fax_to_finished_is_counted_by_the_database(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    world = World()
    async with tenant_dbs.session(TENANT) as session:
        engine = await _hire(session, world, TENANT)
        store = intake_store(session)
        figures = IntakeFigures(session)
        case = await _fax(engine, TENANT)
        assert (case.stage, case.state) == ("authorization", "waiting")
        await session.commit()

        window = _window(world)
        faxes = await figures.faxes(TENANT, window)
        assert (faxes.received, faxes.uploaded, faxes.by_email, faxes.failed) == (1, 1, 0, 0)
        assert faxes.pages >= 1
        assert [(c.key, c.count) for c in await figures.fax_kinds(TENANT, window)] == [
            ("new_order", 1)
        ]
        kinds = {c.key for c in await figures.document_kinds(TENANT, window)}
        assert "prescription" in kinds
        orders = await figures.orders(TENANT, window)
        assert (orders.opened, orders.with_order, orders.finished) == (1, 1, 0)
        (sent,) = await figures.authorizations(TENANT, window)
        assert (sent.payer_id, sent.sent, sent.approved, sent.denied) == ("SHP01", 1, 0, 0)
        assert (sent.first_decided, sent.median_days) == (0, None)

        # The open order is at authorization: its time there has not ended, the stays
        # before it have.
        stays = {s.stage: s for s in await figures.stage_times(TENANT, window)}
        assert "authorization" not in stays
        assert stays and all(s.stays >= 1 for s in stays.values())
        assert await figures.first_history(TENANT) is not None

        # The ordering doctor is the source; a filter on another payer finds nothing.
        sources = await figures.sources(TENANT, window)
        assert len(sources) == 1 and sources[0].orders == 1
        assert (await figures.orders(TENANT, _window(world, payer_id="NOPE"))).opened == 0
        assert (await figures.orders(TENANT, _window(world, source=sources[0].source))).opened == 1
        assert (await figures.faxes(TENANT, _window(world, payer_id="NOPE"))).received == 1

        # Finish it, as the clean-order test does: the patient does not answer (a Needs
        # you item), a person retries, then registration and setup.
        world.later(hours=25)
        assert await engine.run_due(TENANT) == 1
        found = await store.get_case(TENANT, case.id)
        assert found is not None and found.patient_id is not None
        await engine.patients.save_consent(
            TENANT, found.patient_id, Consent(text=True, phone="5550100142")
        )
        item = (await store.items(TENANT, case_id=case.id))[0]
        await engine.resolve(TENANT, item.id, Resolution("retry"), by=USER)
        await engine.event(TENANT, case.id, "registered")
        done = await engine.event(TENANT, case.id, "setup_done")
        assert (done.stage, done.state) == ("done", "done")
        await session.commit()

        window = _window(world)
        orders = await figures.orders(TENANT, window)
        assert (orders.finished, orders.untouched) == (1, 0)  # it raised a Needs you item
        turnaround = await figures.turnaround(TENANT, window)
        assert turnaround.count == 1 and turnaround.median is not None
        assert turnaround.median == turnaround.p90 == turnaround.average
        assert turnaround.median >= 25  # hours from the fax to finished
        ready = await figures.ready_days(TENANT, window)
        assert ready.count == 1 and ready.median is not None and ready.median >= 1

        # Usage, counted twice, is the same: nothing is stored, nothing counted twice.
        first = await intake_usage(session, TENANT, window.start, window.end, ZONE)
        again = await intake_usage(session, TENANT, window.start, window.end, ZONE)
        assert sorted(map(repr, first)) == sorted(map(repr, again))
        by_unit: dict[str, int] = {}
        for row in first:
            by_unit[row.unit] = by_unit.get(row.unit, 0) + row.count
        assert by_unit["faxes_received"] == 1
        assert by_unit["orders_created"] == 1
        assert by_unit["pages_read"] == faxes.pages
        assert "ai_calls" not in by_unit

        numbers = IntakeNumbers(store, figures, now=lambda: world.clock)
        report = await numbers.report(TENANT)
        assert report.touchless_percent == 0 and report.orders_now == ()
        usage = await numbers.usage(TENANT, None, None)
        assert sum(day.count("faxes_received") for day in usage.days) == 1


async def test_a_period_outside_the_records_counts_nothing(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    world = World()
    async with tenant_dbs.session(TENANT) as session:
        engine = await _hire(session, world, TENANT)
        await _fax(engine, TENANT)
        await session.commit()
        figures = IntakeFigures(session)
        later = Window(datetime(2030, 1, 1, tzinfo=UTC), datetime(2030, 2, 1, tzinfo=UTC), ZONE)
        assert (await figures.faxes(TENANT, later)).received == 0
        assert (await figures.orders(TENANT, later)).opened == 0
        assert await figures.usage(TENANT, later.start, later.end, ZONE) == []
        assert replace(later, payer_id="x").filtered is True


async def test_a_denied_first_request_is_decided_and_its_words_are_sorted(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    world = World()
    async with tenant_dbs.session(TENANT) as session:
        engine = await _hire(session, world, TENANT)
        figures = IntakeFigures(session)
        case = await _fax(engine, TENANT)
        window = _window(world)
        # The payer denies it two days later: a first request decided, not approved, and
        # its words sorted by the keyword rules.
        coverage = authorization_service(session)
        (request,) = await coverage.for_case(TENANT, case.id)
        assert request.submitted_at is not None
        decided_on = (request.submitted_at + timedelta(days=2)).astimezone(ZoneInfo(ZONE))
        await coverage.save(
            replace(
                request,
                status="denied",
                decided_on=decided_on.date().isoformat(),
                denial_reason="Chart notes missing for the date of service",
            )
        )
        (denied,) = await figures.authorizations(TENANT, window)
        assert (denied.denied, denied.first_decided, denied.first_approved) == (1, 1, 0)
        assert denied.median_days == 2.0
        (denial,) = await figures.denials(TENANT, window, limit=10)
        assert denial.reason.startswith("Chart notes missing") and denial.case_id == case.id
        filtered = await figures.authorizations(TENANT, _window(world, payer_id="NOPE"))
        assert filtered == []
