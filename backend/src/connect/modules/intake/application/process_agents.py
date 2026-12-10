"""A process block's browser agent, through the client's browser agent desk.

The engine decides whether a block may run (`domain/process.py`, `agent_gate`); this
adapter only reads an agent's standing and runs its approved, switched-on version once
with the client's own portal login, from the agent's start address. The run is kept in
the agent's history like any other, with the order it was for.
"""

from __future__ import annotations

from collections.abc import Mapping
from uuid import UUID

from connect.modules.intake.application.browser_sns import Desks
from connect.modules.intake.application.ports import AgentBlockRun
from connect.modules.intake.domain.browser_agents import runnable
from connect.modules.intake.domain.connections import robots_forbidden
from connect.modules.intake.domain.process import AgentStanding
from connect.platform.common.errors import NotFoundError


class DeskProcessAgents:
    """`ProcessAgents` on the browser agent desk."""

    def __init__(self, desks: Desks) -> None:
        self._desks = desks

    async def standing(self, tenant_id: UUID, agent_id: UUID) -> AgentStanding:
        async with self._desks(tenant_id) as desk:
            try:
                versions = await desk.versions(tenant_id, agent_id)
            except NotFoundError:
                return AgentStanding()
            approved = next((v for v in versions if v.status == "approved"), None)
            if approved is None:
                return AgentStanding()
            permitted = await desk.permission_confirmed(tenant_id, approved.system)
        return AgentStanding(
            approved=approved.version,
            enabled=approved.enabled,
            forbidden=robots_forbidden(approved.system, permitted=permitted),
        )

    async def run(
        self, tenant_id: UUID, agent_id: UUID, *, case_id: UUID, inputs: Mapping[str, str]
    ) -> AgentBlockRun:
        async with self._desks(tenant_id) as desk:
            try:
                versions = await desk.versions(tenant_id, agent_id)
            except NotFoundError:
                versions = []
            agent = runnable(versions)
            if agent is None:
                return AgentBlockRun(
                    "failed", problem="The agent has no approved version that is switched on."
                )
            task = {name: value for name, value in inputs.items() if name in agent.inputs}
            run, outputs, result = await desk.run(
                agent,
                tenant_id,
                base_url=agent.start_url,
                tasks=[task],
                trigger="case_step",
                case_id=case_id,
            )
        outcome = (
            "done"
            if result.outcome == "done"
            else "unknown"
            if result.failure == "unknown"
            else "failed"
        )
        return AgentBlockRun(
            outcome,
            run_id=str(run.id),
            version=agent.version,
            problem=run.problem,
            outputs=dict(outputs.values),
        )
