# pyright: reportPrivateUsage=false
"""Intake's lists counted and paged by PostgreSQL (volume test, 1 December 2026): the
database's rows and counts (`composition/intake/index.py`) give what reading every order whole
gave (`StoreIndex`, the old way) on a seeded set; an order saved before its list columns
(t_0061) is opened and then filled; more than 2,000 open items are all reachable page by
page; the accuracy counted by the database is the accuracy counted check by check. All
data is invented."""

from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from test_intake_db import _fax, _hire
from test_outreach_send_db import TENANT, _tenants

from connect.composition.intake.index import SqlCaseIndex
from connect.composition.intake.wiring import intake_store
from connect.modules.contacts.domain.people import search_terms
from connect.modules.intake.application.board import OrderBoard
from connect.modules.intake.application.desk import Actor, IntakeDesk
from connect.modules.intake.application.lists import (
    CaseIndex,
    CaseRow,
    Paging,
    StoreIndex,
    completed,
)
from connect.modules.intake.application.numbers import IntakeNumbers, Window
from connect.modules.intake.domain.board import clean_filter
from connect.modules.intake.domain.case import NeedsYou
from connect.modules.intake.domain.quality import (
    FieldCheck,
    accuracy,
    accuracy_of,
)
from connect.modules.intake.infrastructure.learning_repository import SqlLearning
from connect.modules.intake.tests.fakes import CPAP_FAX, USER, World
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration, pytest.mark.isolation]

ADMIN = Actor(USER, administrator=True)


def _other(text_: str, first: str, last: str, member: str) -> str:
    return text_.replace("Testa", first).replace("Sampleton", last).replace("ZZT0001234", member)


async def test_the_databases_lists_and_counts_match_reading_every_order_whole(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    world = World()
    async with tenant_dbs.session(TENANT) as session:
        engine = await _hire(session, world, TENANT)
        store = intake_store(session)
        cases = [await _fax(engine, TENANT)]
        for first, last, member in (
            ("Rowan", "Exampleton", "LAPSED0001"),
            ("Sky", "Fakerly", "ZZT0005555"),
            ("Robin", "Testwood", "NOANSWER01"),
        ):
            world.later(minutes=7)
            cases.append(await _fax(engine, TENANT, _other(CPAP_FAX, first, last, member)))
        desk_old = IntakeDesk(store, engine, now=lambda: world.clock)
        await desk_old.assign_case(TENANT, ADMIN, cases[2].id, USER)
        await session.commit()

        sql: CaseIndex = SqlCaseIndex(session)
        old: CaseIndex = StoreIndex(store)

        def by_id(rows: list[CaseRow]) -> list[CaseRow]:
            return sorted(rows, key=lambda row: str(row.id))

        for finished in (0, 500):
            assert by_id(list(await sql.rows(TENANT, finished_limit=finished))) == by_id(
                list(await old.rows(TENANT, finished_limit=finished))
            )
        mine_sql = await sql.rows(TENANT, finished_limit=0, assigned_to=USER)
        assert {row.id for row in mine_sql} == {cases[2].id}
        assert by_id(list(mine_sql)) == by_id(
            list(await old.rows(TENANT, finished_limit=0, assigned_to=USER))
        )
        # A patient search: the fingerprints kept beside each order say who fits.
        for words in ("Fakerly", "sky fakerly", "03/04/1957", "Nobody Here"):
            search = search_terms(words)
            found = await sql.rows(TENANT, finished_limit=500, search=search)
            assert {row.id: row.name_hit for row in found} == {
                row.id: row.name_hit
                for row in await old.rows(TENANT, finished_limit=500, search=search)
            }
        assert {row.id for row in found if row.name_hit} == set()
        sky = await sql.rows(TENANT, finished_limit=500, search=search_terms("sky fakerly"))
        assert {row.id for row in sky if row.name_hit} == {cases[2].id}

        assert await sql.open_by_sub(TENANT) == await old.open_by_sub(TENANT)
        assert await sql.untouched(TENANT, finished_limit=1000) == await old.untouched(
            TENANT, finished_limit=1000
        )
        start, end = world.clock - timedelta(days=1), world.clock + timedelta(days=1)
        assert await sql.faxes_between(TENANT, start, end) == await old.faxes_between(
            TENANT, start, end
        )
        assert await sql.unsorted_faxes(TENANT) == await old.unsorted_faxes(TENANT)
        since = world.clock - timedelta(days=30)
        assert await sql.numbers(TENANT, since=since) == await old.numbers(TENANT, since=since)
        orders = [case.order_id for case in cases if case.order_id is not None]
        assert {
            key: [(i.hcpcs, i.units) for i in value]
            for key, value in (await sql.order_lines(TENANT, orders)).items()
        } == {
            key: [(i.hcpcs, i.units) for i in value]
            for key, value in (await old.order_lines(TENANT, orders)).items()
        }
        items_sql, total_sql = await sql.open_items(TENANT, offset=0, limit=100)
        items_old, total_old = await old.open_items(TENANT, offset=0, limit=100)
        assert total_sql == total_old >= 1
        assert {item.id for item in items_sql} == {item.id for item in items_old}

        # The screens give the same with either index.
        desk_sql = IntakeDesk(store, engine, now=lambda: world.clock, index=sql)
        work_sql = await desk_sql.work(TENANT, USER, clean_filter())
        work_old = await desk_old.work(TENANT, USER, clean_filter())
        assert [row.case.id for row in work_sql.rows] == [row.case.id for row in work_old.rows]
        assert (work_sql.counts, work_sql.open_count, work_sql.needs_person) == (
            work_old.counts,
            work_old.open_count,
            work_old.needs_person,
        )
        assert work_sql.confidence_counts == work_old.confidence_counts
        assert await desk_sql.live(TENANT) == await desk_old.live(TENANT)
        assert await desk_sql.numbers(TENANT) == await desk_old.numbers(TENANT)
        assert await desk_sql.mine(TENANT, ADMIN) == await desk_old.mine(TENANT, ADMIN)
        board_sql = OrderBoard(store, engine, now=lambda: world.clock, index=sql)
        board_old = OrderBoard(store, engine, now=lambda: world.clock)
        for wanted in (clean_filter(), clean_filter(search="Fakerly"), clean_filter(search="IN-")):
            got = await board_sql.view(TENANT, USER, wanted)
            was = await board_old.view(TENANT, USER, wanted)
            assert [(c.status.key, c.total, [k.case.id for k in c.cards]) for c in got.columns] == [
                (c.status.key, c.total, [k.case.id for k in c.cards]) for c in was.columns
            ]
            assert got.confidence_counts == was.confidence_counts
            assert got.payers == was.payers
        report_sql = await IntakeNumbers(store, None, now=lambda: world.clock, index=sql)._open(
            TENANT,
            _window(world),
            {},
            world.clock,
            _paging(),
        )
        report_old = await IntakeNumbers(store, None, now=lambda: world.clock)._open(
            TENANT, _window(world), {}, world.clock, _paging()
        )
        assert report_sql == report_old

        # An order saved before t_0061: its columns are empty, it is opened for them,
        # and the fill keeps them.
        await session.execute(
            text(
                "UPDATE intake_cases SET confidence = NULL, name_prints = NULL, "
                "field_counts = NULL WHERE id = :id"
            ),
            {"id": cases[3].id},
        )
        legacy = [row for row in await sql.rows(TENANT, finished_limit=0) if row.id == cases[3].id]
        assert legacy[0].level is None
        filled = await completed(store, TENANT, legacy, search_terms("Testwood"))
        assert filled[0].level is not None and filled[0].name_hit is True
        assert (await sql.numbers(TENANT, since=since)).unknown == (cases[3].id,)
        assert await desk_sql.numbers(TENANT) == await desk_old.numbers(TENANT)
        assert await store.fill_list_columns(TENANT, limit=10) == 1
        assert await store.fill_list_columns(TENANT, limit=10) == 0
        assert by_id(list(await sql.rows(TENANT, finished_limit=500))) == by_id(
            list(await old.rows(TENANT, finished_limit=500))
        )
        await session.rollback()


def _window(world: World) -> Window:
    return Window(
        world.clock - timedelta(days=30), world.clock + timedelta(days=1), "America/New_York"
    )


def _paging() -> Paging:
    return Paging(0, 100)


async def test_more_than_two_thousand_open_items_are_all_reachable_page_by_page(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    """The work queue read at most 2,000 items, oldest first: the newest were silently
    left out of Needs you. Paged, every one is there once, and the count is exact."""
    _tenants(admin_engine, tenant_dbs)
    world = World()
    async with tenant_dbs.session(TENANT) as session:
        engine = await _hire(session, world, TENANT)
        store = intake_store(session)
        case = await _fax(engine, TENANT)
        base = (await SqlCaseIndex(session).open_items(TENANT, offset=0, limit=1))[1]
        raised: list[NeedsYou] = []
        for n in range(2050):
            item = NeedsYou(
                id=uuid4(),
                tenant_id=TENANT,
                case_id=case.id,
                reason="confirm_field",
                sub="order_processor",
                stage=case.stage,
                detail=f"Sample item {n}",
                choices=(),
                created_at=world.clock + timedelta(seconds=n // 3),
            )
            await store.add_item(item)
            raised.append(item)
        await session.commit()

        desk = IntakeDesk(store, engine, now=lambda: world.clock, index=SqlCaseIndex(session))
        seen: list[object] = []
        offset, total = 0, -1
        while True:
            page, total = await desk.needs_page(TENANT, offset=offset, limit=300)
            if not page:
                break
            seen.extend(item.id for item, _case in page)
            offset += len(page)
        assert total == base + 2050
        assert len(seen) == len(set(seen)) == total
        assert {item.id for item in raised} <= set(seen)
        # The newest item is there, on the last page.
        assert raised[-1].id in seen[-300:]
        # Narrowed to the order, and to a person: the counts are exact too.
        _page, on_case = await desk.needs_page(TENANT, offset=0, limit=1, case_ids=[case.id])
        assert on_case >= 2050
        await store.save_item(replace(raised[0], assigned_to=USER))
        mine = await desk.mine(TENANT, ADMIN)
        assert mine.items_total == 1 and [i.id for i, _c in mine.items] == [raised[0].id]
        await session.rollback()


async def test_accuracy_counted_by_the_database_is_the_accuracy_counted_check_by_check(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    world = World()
    fields = ("member_id", "patient_dob", "hcpcs_codes", "finding:ahi")
    documents = ("prescription", "sleep_study", "none")
    methods = ("both", "one", "asked", "directory")
    levels = ("high", "medium", "low", None)
    sources = ("review", "audit", "approved")
    checks = [
        FieldCheck(
            id=uuid4(),
            tenant_id=TENANT,
            case_id=uuid4(),
            at=world.clock - timedelta(hours=n),
            field=fields[n % 4],
            document=documents[n % 3],
            method=methods[n % 4],  # type: ignore[arg-type]
            level=levels[(n // 2) % 4],  # type: ignore[arg-type]
            right=n % 5 != 0,
            source=sources[n % 3],  # type: ignore[arg-type]
        )
        for n in range(600)
    ]
    async with tenant_dbs.session(TENANT) as session:
        learning = SqlLearning(session)
        await learning.add_checks(checks)
        await session.commit()
        since, until = world.clock - timedelta(days=20), world.clock + timedelta(seconds=1)
        counted = accuracy_of(
            await learning.check_counts(TENANT, since=since, until=until), since, until
        )
        one_by_one = accuracy(
            await learning.checks(TENANT, since=since, until=until, opened=False), since, until
        )
        assert counted == one_by_one
        assert counted.overall.checked > 400 and counted.by_source and counted.by_level
