# pyright: reportPrivateUsage=false
"""The AI agents against PostgreSQL (t_0082, cp_0009), over HTTP: every agent is off until
Connect Answer switches it on; once on, the summary agent reads a made-up person's order and
proposes a summary that cites it; nothing is saved until a member approves, once, and then
the note is on the record; the proposal's words are sealed at rest; and every step is in the
audit log. All names are invented."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from uuid import UUID

import pytest
from sqlalchemy import create_engine, pool, text
from test_outreach_send_db import TENANT
from test_workflows_db import MEMBER, Rig
from test_workflows_db import rig as workflows_rig  # noqa: F401  # pyright: ignore[reportUnusedImport]

from connect.ai.agents.api import AgentsRuntime
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration]

ALL_ON = frozenset({"insurance_agent", "appointment_agent", "communication_agent", "summary_agent"})


@pytest.fixture
def rig(workflows_rig: Rig) -> Iterator[Rig]:  # noqa: F811
    yield workflows_rig


@pytest.mark.isolation
def test_agents_are_off_until_switched_on(rig: Rig) -> None:
    listed = rig.call(MEMBER, "GET", "/ai-agents")
    assert listed.status_code == 200, listed.text
    agents = listed.json()["agents"]
    assert {a["key"] for a in agents} == {"insurance", "appointment", "communication", "summary"}
    assert not any(a["on"] or a["can_ask"] for a in agents)
    order = rig.order()
    refused = rig.call(
        MEMBER, "POST", "/ai-agents/summary/ask", {"record_type": "order", "record_id": order["id"]}
    )
    assert refused.status_code == 403


@pytest.mark.isolation
def test_a_summary_is_proposed_cited_sealed_and_saved_once_approved(
    rig: Rig, tenant_dbs: TenantDatabases
) -> None:
    app = rig.client.app
    real: AgentsRuntime = app.state.ai_agents  # type: ignore[attr-defined]

    async def all_on(tenant_id: UUID) -> frozenset[str]:
        return ALL_ON

    app.state.ai_agents = replace(real, switched_on=all_on)  # type: ignore[attr-defined]
    order = rig.order()
    asked = rig.call(
        MEMBER,
        "POST",
        "/ai-agents/summary/ask",
        {"record_type": "order", "record_id": order["id"], "instructions": "Short please"},
    )
    assert asked.status_code == 200, asked.text
    proposal = asked.json()
    assert proposal["status"] == "waiting"
    assert proposal["citations"], proposal
    assert any(c["record_type"] == "order" for c in proposal["citations"])
    number = str(order["order"]["number"]) if "order" in order else str(order["number"])
    assert number in proposal["body"]

    engine = create_engine(tenant_dbs.url(TENANT, admin=True), poolclass=pool.NullPool)
    try:
        with engine.connect() as connection:
            sealed = connection.execute(
                text("SELECT body_sealed, details_sealed FROM ai_agent_proposals WHERE id = :id"),
                {"id": proposal["id"]},
            ).one()
        assert number not in str(sealed.body_sealed)
        assert "Short please" not in str(sealed.details_sealed)
    finally:
        engine.dispose()

    approved = rig.call(MEMBER, "POST", f"/ai-agents/proposals/{proposal['id']}/approve", {})
    assert approved.status_code == 200, approved.text
    done = approved.json()
    assert done["status"] == "done", done
    assert done["outcome_type"] == "workqueue_note"
    again = rig.call(MEMBER, "POST", f"/ai-agents/proposals/{proposal['id']}/approve", {})
    assert again.status_code == 409

    listed = rig.call(MEMBER, "GET", "/ai-agents/proposals?status=done").json()
    assert listed["total"] == 1

    engine = create_engine(tenant_dbs.url(TENANT, admin=True), poolclass=pool.NullPool)
    try:
        with engine.connect() as connection:
            actions = list(
                connection.execute(
                    text("SELECT action FROM audit_entry WHERE target_id = :id ORDER BY chain_seq"),
                    {"id": proposal["id"]},
                ).scalars()
            )
        assert actions == ["ai_agents.proposal.made", "ai_agents.proposal.approved"]
    finally:
        engine.dispose()
