# pyright: reportPrivateUsage=false
"""The order's Documents tab against PostgreSQL, with no new table or column: a file a
person attaches is kept as a fax, read, filed on the order with its fax kept on each
document, the order checks its documents again, and the audit entry holds counts only.
Synthetic data."""

import json

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from test_intake_db import _fax, _hire
from test_outreach_send_db import TENANT, _tenants

from connect.composition.intake.wiring import intake_store
from connect.modules.intake.application.desk import Actor, IntakeDesk
from connect.modules.intake.application.engine import ATTACHED, ATTACHED_BY
from connect.modules.intake.domain.case import Resolution
from connect.modules.intake.tests.fakes import CPAP_FAX, USER, World
from connect.platform.persistence.audit_log import SqlAuditLog
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration, pytest.mark.isolation]

FIRST_PAGE = CPAP_FAX.split("\f")[0]
STUDY = "SLEEP STUDY\nAHI: 22 events per hour\n"


async def test_an_attached_file_is_filed_on_the_order_on_real_storage(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    world = World()
    async with tenant_dbs.session(TENANT) as session:
        engine = await _hire(session, world, TENANT)
        store = intake_store(session)
        case = await _fax(engine, TENANT, FIRST_PAGE)
        assert (case.stage, case.waiting_for) == ("documents", "doctor")
        desk = IntakeDesk(store, engine, files=world.files, audit=SqlAuditLog(session))
        before = await desk.documents.view(TENANT, case.id)
        assert {line.key: line.status for line in before.checklist}["study"] == "asked"
        assert before.waiting and before.waiting[0].waits_on.startswith("The doctor's office")
        [outcome] = await desk.attach(
            TENANT,
            Actor(USER, administrator=False),
            case.id,
            [("Sampleton study.txt", "text/plain", STUDY.encode())],
        )
        assert outcome.filed
        view = await desk.documents.view(TENANT, case.id)
        assert {line.key: line.status for line in view.checklist}["study"] == "present"
        assert [f.own for f in view.files] == [True, False]
        await session.commit()

    async with tenant_dbs.session(TENANT) as session:
        store = intake_store(session)
        order_case = await store.get_case(TENANT, case.id)
        assert order_case is not None
        assert order_case.stage == "authorization" and order_case.missing == ()
        assert any(d.kind == "study" and d.fax_id == outcome.fax_id for d in order_case.documents)
        assert outcome.case_id is not None
        attached = await store.get_case(TENANT, outcome.case_id)
        assert attached is not None and attached.filed_on == order_case.order_id
        assert {f"{ATTACHED}{case.id}", f"{ATTACHED_BY}{USER}"} <= attached.marks
        fax = await store.get_fax(TENANT, outcome.fax_id)
        assert fax is not None and fax.source == "upload" and fax.state == "sorted"
        lines = [a.text for a in await store.activity(TENANT, limit=50, case_id=case.id)]
        assert any(line.startswith("A team member attached a file (1 page") for line in lines)

    async with tenant_dbs.session(TENANT) as session:
        row = (
            await session.execute(
                text(
                    "SELECT actor_id, target_type, target_id, detail::text AS detail"
                    " FROM audit_entry WHERE action = 'intake.documents.attached'"
                )
            )
        ).one()
        assert (row.actor_id, row.target_type, row.target_id) == (USER, "intake_case", str(case.id))
        detail = json.loads(row.detail)
        assert (detail["files"], detail["filed"], detail["pages"]) == (1, 1, 1)
        assert "Sampleton" not in row.detail and "study" not in row.detail.casefold()


async def test_a_suggested_order_is_filed_only_when_a_person_says_so_on_real_storage(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    world = World()
    async with tenant_dbs.session(TENANT) as session:
        engine = await _hire(session, world, TENANT)
        store = intake_store(session)
        first = await _fax(engine, TENANT, FIRST_PAGE)
        second = await _fax(engine, TENANT, FIRST_PAGE.replace("E0601, E0562", "E0601"))
        assert second.reason == "which_order" and second.filed_on is None
        desk = IntakeDesk(store, engine, files=world.files)
        [here] = (await desk.documents.view(TENANT, first.id)).suggestions
        assert here.fax_case_id == second.id and here.reason
        assert first.order_id is not None
        left = await desk.documents.not_this_order(TENANT, USER, here.item_id, first.order_id)
        assert not (await desk.documents.view(TENANT, first.id)).suggestions
        made = await engine.resolve(TENANT, left.id, Resolution("new"), by=USER)
        assert made.filed_on is None
        await session.commit()

    async with tenant_dbs.session(TENANT) as session:
        store = intake_store(session)
        old = await store.get_item(TENANT, here.item_id)
        assert old is not None and old.state == "withdrawn"
        item = await store.get_item(TENANT, left.id)
        assert item is not None and item.state == "resolved"
        assert all(choice.key != str(first.order_id) for choice in item.choices)
