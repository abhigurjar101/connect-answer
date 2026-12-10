"""GF15: the workflow endpoint's settings, preview and switch (Intake settings).

- `view`: the organization's endpoint (if set), whether it is switched on (off for every
  organization until then), its words and warnings.
- `save`: an owner or administrator sets the endpoint: the step the AI stops after, the
  hand-over scope and the person's task. Saving does not switch it on. Changing it while it
  is on needs the preview first.
- `preview`: what the endpoint would change for the last N orders: which would stop there,
  which are already past it (they finish at their next move without the later steps), and
  which are finished (nothing changes). Writes nothing.
- `switch`: an owner or administrator turns it on or off. On needs an endpoint and the
  preview. Audited, as is every save.

The engine keeps to it in `Engine._at_endpoint` and `Engine._hand_over_part`; an approved
process may name its own endpoint (`domain/process.py`).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime
from uuid import UUID

from connect.modules.intake.application.desk import Actor
from connect.modules.intake.application.ports import IntakeAgent, Store
from connect.modules.intake.domain.endpoint import (
    Preview,
    clean_endpoint,
    clean_last,
    endpoint_warnings,
    endpoint_words,
    preview_of,
)
from connect.modules.intake.domain.workflow import Endpoint
from connect.platform.audit import AuditLog, AuditRecord, DetailValue
from connect.platform.common.errors import NotFoundError, PermissionDeniedError, ValidationError
from connect.platform.common.time import utcnow


@dataclass(frozen=True, slots=True)
class EndpointView:
    on: bool
    endpoint: Endpoint | None
    words: str
    """The endpoint in one sentence; "Every order runs to Done." when none is set."""
    warnings: tuple[str, ...]
    processes: int
    """Approved processes naming an endpoint of their own."""


EVERY_ORDER = "Every order runs to Done, as before."


class EndpointDesk:
    def __init__(
        self,
        store: Store,
        *,
        audit: AuditLog | None = None,
        now: Callable[[], datetime] = utcnow,
    ) -> None:
        self._store = store
        self._audit = audit
        self._now = now

    async def _agent(self, tenant_id: UUID) -> IntakeAgent:
        agent = await self._store.agent(tenant_id)
        if agent is None:
            raise NotFoundError("hire the Intake employee first")
        return agent

    async def _processes(self, tenant_id: UUID) -> int:
        """Approved processes whose body names an endpoint."""
        return sum(
            1
            for found in await self._store.processes(tenant_id)
            if found.state == "approved" and found.body.get("endpoint")
        )

    async def view(self, tenant_id: UUID) -> EndpointView:
        settings = (await self._agent(tenant_id)).settings
        endpoint = settings.endpoint
        return EndpointView(
            on=settings.endpoint_on and endpoint is not None,
            endpoint=endpoint,
            words=endpoint_words(endpoint) if endpoint is not None else EVERY_ORDER,
            warnings=tuple(endpoint_warnings(endpoint, settings)) if endpoint else (),
            processes=await self._processes(tenant_id),
        )

    async def preview(
        self, tenant_id: UUID, last: int, endpoint: Endpoint | None = None
    ) -> Preview:
        """The last `last` orders, newest first, with what `endpoint` (the saved one when
        none is given) would change for each. Reads only."""
        agent = await self._agent(tenant_id)
        wanted = clean_endpoint(endpoint) if endpoint is not None else agent.settings.endpoint
        if wanted is None:
            raise ValidationError("set where the AI stops first")
        cases = await self._store.list_cases(tenant_id, limit=clean_last(last))
        return preview_of(
            wanted,
            agent.settings,
            [(case.id, case.number, case.stage, case.state) for case in cases],
            processes=await self._processes(tenant_id),
        )

    def _admin(self, actor: Actor) -> None:
        if not actor.administrator:
            raise PermissionDeniedError(
                "only an owner or an administrator changes where the AI stops"
            )

    async def save(
        self, tenant_id: UUID, actor: Actor, endpoint: Endpoint, *, previewed: bool
    ) -> EndpointView:
        """Set the organization's endpoint. While it is switched on, a change needs the
        preview first; while it is off, nothing changes for any order."""
        self._admin(actor)
        cleaned = clean_endpoint(endpoint)
        agent = await self._agent(tenant_id)
        if agent.settings.endpoint_on and not previewed and cleaned != agent.settings.endpoint:
            raise ValidationError("look at the preview before changing where the AI stops")
        if cleaned != agent.settings.endpoint:
            await self._store.save_agent(
                replace(agent, settings=replace(agent.settings, endpoint=cleaned))
            )
            await self._audited(
                tenant_id,
                actor,
                "intake.endpoint_saved",
                {
                    "stop_after": cleaned.stop_after,
                    "scope": cleaned.scope,
                    "task": cleaned.task.label if cleaned.task else None,
                    "role": cleaned.task.role if cleaned.task else None,
                },
            )
        return await self.view(tenant_id)

    async def switch(
        self, tenant_id: UUID, actor: Actor, on: bool, *, previewed: bool
    ) -> EndpointView:
        """Turn the endpoint on or off. Orders that finished are not changed; an order past
        the endpoint finishes at its next move; turning it off lets the next moves run to
        Done as before."""
        self._admin(actor)
        agent = await self._agent(tenant_id)
        if on and agent.settings.endpoint is None:
            raise ValidationError("set where the AI stops before switching it on")
        if on and not previewed:
            raise ValidationError("look at the preview before switching it on")
        if agent.settings.endpoint_on != on:
            await self._store.save_agent(
                replace(agent, settings=replace(agent.settings, endpoint_on=on))
            )
            await self._audited(tenant_id, actor, "intake.endpoint_switched", {"on": on})
        return await self.view(tenant_id)

    async def _audited(
        self, tenant_id: UUID, actor: Actor, action: str, detail: dict[str, DetailValue]
    ) -> None:
        if self._audit is None:
            return
        await self._audit.record(
            AuditRecord(
                actor_kind="user",
                actor_id=actor.user_id,
                action=action,
                target_type="intake_settings",
                target_id=str(tenant_id),
                detail={**detail, "at": self._now().isoformat()},
            )
        )
