"""GF11: the Configured checks stage's switch and its preview (Intake settings).

- `view`: whether the organization switched the stage on, and the level it runs at (the
  Qualification Checker's).
- `preview`: what the stage would have said about the organization's last N orders, computed
  now through the same port the stage uses. Nothing is written: no item, no run kept on a
  case, no move.
- `switch`: an owner or administrator turns the stage on or off. Turning it on needs the
  preview first (`previewed`), as the owner's rule asks for any change of behaviour. The
  change is audited. The general settings save never changes it (`IntakeDesk.save_settings`).

The stage itself is in `application/engine.py` (`Engine._configured`).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from uuid import UUID

from connect.integrations.ports import OutsideSystemError
from connect.modules.intake.application.desk import Actor
from connect.modules.intake.application.engine import Engine
from connect.modules.intake.application.ports import IntakeAgent, Store
from connect.modules.intake.domain.configured_checks import (
    Preview,
    PreviewOrder,
    SwitchView,
    clean_last,
    decide,
)
from connect.modules.intake.domain.workflow import CHECKS_STAGE, OWNER
from connect.platform.audit import AuditLog, AuditRecord
from connect.platform.common.errors import (
    NotFoundError,
    PermissionDeniedError,
    ServiceUnavailableError,
    ValidationError,
)
from connect.platform.common.time import utcnow


class ConfiguredChecksDesk:
    def __init__(
        self,
        store: Store,
        engine: Engine,
        *,
        audit: AuditLog | None = None,
        now: Callable[[], datetime] = utcnow,
    ) -> None:
        self._store = store
        self._engine = engine
        self._audit = audit
        self._now = now

    async def _agent(self, tenant_id: UUID) -> IntakeAgent:
        agent = await self._store.agent(tenant_id)
        if agent is None:
            raise NotFoundError("hire the Intake employee first")
        return agent

    async def view(self, tenant_id: UUID) -> SwitchView:
        agent = await self._agent(tenant_id)
        settings = agent.settings
        return SwitchView(settings.configured_checks, settings.level(OWNER[CHECKS_STAGE]))

    async def preview(self, tenant_id: UUID, last: int) -> Preview:
        """The organization's last `last` orders (newest first, one per order), each with
        what the stage would say now at its level. An order whose checks cannot be read now
        is counted apart, never as clean."""
        agent = await self._agent(tenant_id)
        port = self._engine.configured_checks
        if port is None:
            raise ServiceUnavailableError("the configured checks are not connected here")
        level = agent.settings.level(OWNER[CHECKS_STAGE])
        wanted = clean_last(last)
        cases = await self._store.list_cases(tenant_id, limit=wanted * 3)
        seen: set[UUID] = set()
        orders: list[PreviewOrder] = []
        failed = 0
        looked = 0
        for case in cases:
            if len(orders) + failed >= wanted:
                break
            looked += 1
            if case.order_id is None or case.order_id in seen:
                continue
            seen.add(case.order_id)
            try:
                results = await port.run(tenant_id, case.order_id)
            except NotFoundError, ValidationError, OutsideSystemError:
                failed += 1
                continue
            decision = decide(results.findings, level, case.marks)
            orders.append(
                PreviewOrder(
                    case_id=case.id,
                    case_number=case.number,
                    order_id=case.order_id,
                    stage=case.stage,
                    act=decision.act,
                    blocking=decision.blocking,
                    warnings=decision.warnings,
                    checked=sum(1 for f in results.findings if f.severity != "information"),
                    frozen=results.frozen,
                )
            )
        return Preview(level, tuple(orders), looked_at=looked, failed=failed)

    async def switch(
        self, tenant_id: UUID, actor: Actor, on: bool, *, previewed: bool
    ) -> SwitchView:
        """Turn the stage on or off. Only an owner or an administrator may; turning it on
        needs the preview first. Orders already past the stage are not run again; an order
        waiting at the stage when it is turned off goes on at its next pass."""
        if not actor.administrator:
            raise PermissionDeniedError(
                "only an owner or an administrator switches the Configured checks stage"
            )
        if on and not previewed:
            raise ValidationError("look at the preview before switching the stage on")
        agent = await self._agent(tenant_id)
        before = agent.settings.configured_checks
        if before != on:
            await self._store.save_agent(
                replace(agent, settings=replace(agent.settings, configured_checks=on))
            )
            if self._audit is not None:
                await self._audit.record(
                    AuditRecord(
                        actor_kind="user",
                        actor_id=actor.user_id,
                        action="intake.configured_checks_switched",
                        target_type="intake_settings",
                        target_id=str(tenant_id),
                        detail={
                            "on": on,
                            "level": agent.settings.level(OWNER[CHECKS_STAGE]),
                            "at": self._now().isoformat(),
                        },
                    )
                )
        return await self.view(tenant_id)
