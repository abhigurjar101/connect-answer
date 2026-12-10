# pyright: reportPrivateUsage=false
"""Intake's browser agents against PostgreSQL (t_0053): versions and approval through the
real store, one approved version per agent, a run's outputs sealed and nothing of the page
or the inputs in its plain columns, and retention. Synthetic data."""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from test_outreach_send_db import TENANT, _tenants

from connect.integrations.dme.logins import PortalLogin
from connect.modules.intake.application.browser_agents import (
    AgentResult,
    BrowserAgentDesk,
    TaskResult,
)
from connect.modules.intake.domain.browser_agents import TEMPLATE_BY_KEY, step_json
from connect.modules.intake.infrastructure.browser_agent_repository import SqlBrowserAgents
from connect.modules.intake.tests.browser_agent_fakes import MemoryFiles, MemoryLogins, StubRunner
from connect.modules.intake.tests.fakes import USER
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration, pytest.mark.isolation]

NOW = datetime(2026, 11, 29, 15, 0, tzinfo=UTC)
MBI = "1EG4TE5MK72"


def _body() -> dict[str, Any]:
    draft = TEMPLATE_BY_KEY["mycgs_same_or_similar"].draft
    return {
        "name": "myCGS Same or Similar",
        "system": "mycgs",
        "purpose": "same_or_similar",
        "allowed_hosts": ["127.0.0.1"],
        "start_url": "http://127.0.0.1:9/",
        "page_map": dict(draft.page_map),
        "sign_in": [step_json(s) for s in draft.sign_in],
        "steps": [step_json(s) for s in draft.steps],
        "row_steps": [step_json(s) for s in draft.row_steps],
        "inputs": list(draft.inputs),
        "placeholder": False,
    }


async def test_browser_agents_versions_runs_and_retention_on_real_storage(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    clock = [NOW - timedelta(days=200)]
    runner = StubRunner(
        AgentResult(
            "done",
            tasks=(TaskResult(rows=({"row.hcpcs": "E0601", "row.supplier": "Sample DME"},)),),
            screenshots=(("task.search", b"png"),),
        )
    )
    async with tenant_dbs.session(TENANT) as session:
        desk = BrowserAgentDesk(
            SqlBrowserAgents(session),
            logins=MemoryLogins({(TENANT, "mycgs"): PortalLogin("worker", "test-password-1")}),
            runner=runner,
            files=MemoryFiles(),
            now=lambda: clock[0],
        )
        template = await desk.create(TENANT, by=USER, body=None, template="parachute_fax_pull")
        assert template.placeholder and template.status == "draft"
        first = await desk.create(TENANT, by=USER, body=_body())
        first = await desk.approve(TENANT, first.id, by=USER, administrator=True)
        await desk.switch(TENANT, first.agent_id, True, administrator=True)
        second = await desk.save(TENANT, first.agent_id, {**_body(), "name": "v2"}, by=USER)
        second = await desk.approve(TENANT, second.id, by=USER, administrator=True)
        await session.commit()

        versions = await desk.versions(TENANT, first.agent_id)
        assert [(v.version, v.status, v.enabled) for v in versions] == [
            (2, "approved", True),
            (1, "retired", False),
        ]
        assert versions[0].steps == first.steps and versions[0].page_map == first.page_map
        found = await desk.runnable_for(TENANT, "same_or_similar", "mycgs")
        assert found is not None and found.version == 2

        old = await desk.test_run(
            TENANT,
            second.id,
            url="http://127.0.0.1:9/",
            values={
                "member.mbi": MBI,
                "member.first_name": "Quill",
                "member.last_name": "Testerly",
                "member.birth_date": "04/09/1961",
                "hcpcs": "E0601",
            },
            by=USER,
        )
        clock[0] = NOW
        await desk.test_run(
            TENANT,
            second.id,
            url="http://127.0.0.1:9/",
            values={
                "member.mbi": MBI,
                "member.first_name": "Quill",
                "member.last_name": "Testerly",
                "member.birth_date": "04/09/1961",
                "hcpcs": "E0601",
            },
            by=USER,
        )
        await session.commit()

        raw = (
            await session.execute(
                text(
                    "SELECT agent_name, failed_step, problem, screenshots::text, "
                    "steps_done::text, outputs_sealed FROM intake_browser_runs"
                )
            )
        ).all()
        assert len(raw) == 2
        for row in raw:
            plain = " ".join(str(part) for part in row[:5])
            assert MBI not in plain and "Testerly" not in plain and "Sample DME" not in plain
            assert row[5] is not None and b"Sample DME" not in row[5] and MBI.encode() not in row[5]
        outputs = await desk.run_outputs(TENANT, old.run.id, administrator=True)
        assert outputs.rows[0]["row.supplier"] == "Sample DME"
        listed = await desk.list(TENANT)
        assert {a.name for a in listed} == {"v2", "Parachute fax pull"}
        assert next(a for a in listed if a.name == "v2").last_run is not None

        await desk.save_settings(TENANT, 30, by=USER, administrator=True)
        assert (await desk.settings(TENANT)).retention_days == 30
        assert await desk.prune(TENANT) == 1
        assert len(await desk.runs(TENANT, first.agent_id)) == 1
        await session.commit()

    async with tenant_dbs.session(TENANT) as session:
        with pytest.raises(DBAPIError):
            await session.execute(
                text(
                    "UPDATE intake_browser_agents SET status = 'approved' "
                    "WHERE version = 1 AND name = 'myCGS Same or Similar'"
                )
            )
        await session.rollback()
        with pytest.raises(DBAPIError):
            await session.execute(
                text("UPDATE intake_browser_agents SET enabled = true WHERE status = 'draft'")
            )
        await session.rollback()
