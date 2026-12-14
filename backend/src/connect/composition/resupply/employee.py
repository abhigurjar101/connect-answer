"""The resupply AI employee, and the wiring from its ports to the modules around it.

On the tenant's session: whether Connect Answer switched the employee on is billing's
subscription in the control plane (read once per service, as the staff worker; a failure
to read it counts as off, so resupply works as before); contact permission is `contacts`'
`may_contact` (purpose care coordination; a call asks for the AI-voice agreement too); a
hand-off or an ask to approve is a "Needs you" item in `workqueue`, for the role the
organization chose; the confirmation questions are rule sets of `rules` (the kind
`resupply/resupply_questionnaire`); the events Connect Intelligence learns from go to the
organization's outbox in the same transaction; and the settings and the outbound switch are
written to the audit log. `composition/resupply/wiring.py` hands the employee to resupply's service.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from uuid import UUID, uuid4

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from connect.composition.billing.payments import has_employee
from connect.composition.messaging.wiring import consent_service
from connect.composition.rules.wiring import rule_service
from connect.composition.workqueue.wiring import workqueue_service
from connect.modules.resupply.application.employee import (
    QuestionnaireVersion,
    ResupplyEmployee,
)
from connect.modules.resupply.domain.cycles import Cycle
from connect.modules.resupply.domain.employee import (
    CONSENT_PURPOSE,
    EMPLOYEE_KEY,
    Channel,
    EventKind,
    Verdict,
)
from connect.modules.resupply.domain.employee_questionnaire import QUESTIONNAIRE_RULES
from connect.modules.resupply.domain.programs import OWNER
from connect.modules.resupply.infrastructure.employee_repository import SqlEmployeeStore
from connect.modules.resupply.infrastructure.question_repository import SqlQuestionStore
from connect.modules.rules.application.service import RuleService
from connect.modules.rules.domain.rules import Actor, RuleSet
from connect.modules.workqueue.domain.work import Item as WorkItem
from connect.platform.common.errors import NotFoundError
from connect.platform.common.time import utcnow
from connect.platform.config.settings import Settings, load_settings
from connect.platform.messaging.contracts import (
    RESUPPLY_CONFIRMED,
    RESUPPLY_CONTACTED,
    RESUPPLY_DECLINED,
    RESUPPLY_DUE,
    RESUPPLY_NO_ANSWER,
)
from connect.platform.messaging.outbox import SqlOutbox
from connect.platform.persistence.audit_log import SqlAuditLog
from connect.platform.persistence.databases import get_databases
from connect.platform.tenancy.context import apply_session_context, require_rls

log = structlog.get_logger(__name__)

CYCLE_RECORD = "resupply_cycle"
_EVENT_TYPES: dict[EventKind, str] = {
    "due": RESUPPLY_DUE.type,
    "contacted": RESUPPLY_CONTACTED.type,
    "confirmed": RESUPPLY_CONFIRMED.type,
    "declined": RESUPPLY_DECLINED.type,
    "no_answer": RESUPPLY_NO_ANSWER.type,
}


class ControlPlaneSwitch:
    """Whether the organization has the resupply employee: its subscription in billing.
    Read as the staff worker; when it cannot be read the employee counts as off."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings

    async def on(self, tenant_id: UUID) -> bool:
        databases = get_databases(self._settings or load_settings())
        session = databases.control_plane()
        try:
            await require_rls(session)
            await apply_session_context(
                session, principal_kind="staff", tenant_id=None, tenant_ids=frozenset()
            )
            return await has_employee(session, tenant_id, EMPLOYEE_KEY)
        except Exception as error:
            log.warning(
                "resupply.employee_switch_unread",
                tenant_id=str(tenant_id),
                error=type(error).__name__,
            )
            return False
        finally:
            await session.rollback()
            await session.close()


class FixedSwitch:
    """The answer the route already read."""

    def __init__(self, on: bool) -> None:
        self._on = on

    async def on(self, tenant_id: UUID) -> bool:
        return self._on


class ConsentPermission:
    """Implements the employee's `ContactPermission` with `contacts`' `may_contact`."""

    def __init__(self, session: AsyncSession) -> None:
        self._consent = consent_service(session)

    async def may_contact(self, tenant_id: UUID, contact_id: UUID, channel: Channel) -> Verdict:
        found = await self._consent.may_contact(
            tenant_id, contact_id, channel, CONSENT_PURPOSE, ai_voice=channel == "voice"
        )
        return Verdict(
            channel=channel,
            allowed=found.allowed,
            reason=found.reason,
            consent_event_id=found.consent_event_id,
        )


class OutboxEvents:
    """Implements the employee's `EmployeeEvents` with the organization's outbox."""

    def __init__(self, session: AsyncSession) -> None:
        self._outbox = SqlOutbox(session)

    def emit(self, tenant_id: UUID, kind: EventKind, payload: Mapping[str, object]) -> None:
        event_type = _EVENT_TYPES.get(kind)
        if event_type is None:
            return
        self._outbox.append(
            tenant_id=tenant_id, event_type=event_type, payload=payload, occurred_at=utcnow()
        )


class WorkqueueHandOff:
    """Implements the employee's `HandOff` with a "Needs you" item in `workqueue`."""

    def __init__(self, session: AsyncSession) -> None:
        self._work = workqueue_service(session)

    async def raise_item(self, cycle: Cycle, kind: str, summary: str, role: str) -> None:
        await self._work.raise_item(
            WorkItem(
                id=uuid4(),
                tenant_id=cycle.tenant_id,
                kind=kind,
                record_type=CYCLE_RECORD,
                record_id=cycle.id,
                summary=summary,
                raised_by=EMPLOYEE_KEY,
                raised_by_module=OWNER,
                opened_at=utcnow(),
                details={"cycle_id": str(cycle.id), "enrolment_id": str(cycle.enrolment_id)},
                source="resupply",
                assigned_role=role,
            )
        )


def _version(found: RuleSet) -> QuestionnaireVersion:
    return QuestionnaireVersion(
        id=found.id,
        key=found.scope.get("questionnaire", ""),
        version=found.version,
        state=found.state,
        body=found.body,
        name=found.name,
        proposed_by=found.proposed_by,
        approved_at=found.approved_at,
    )


class RuleQuestionnaires:
    """Implements the employee's `Questionnaires` with `rules`: the kind
    `resupply/resupply_questionnaire`, scoped by the questionnaire's key."""

    def __init__(self, rules: RuleService) -> None:
        self._rules = rules

    async def current(self, tenant_id: UUID, key: str) -> QuestionnaireVersion | None:
        found = await self._rules.resolve(
            tenant_id, OWNER, QUESTIONNAIRE_RULES, {"questionnaire": key}
        )
        return _version(found) if found is not None else None

    async def versions(self, tenant_id: UUID) -> list[QuestionnaireVersion]:
        found, _ = await self._rules.page(
            tenant_id, owner=OWNER, kind=QUESTIONNAIRE_RULES, limit=200
        )
        return [_version(x) for x in found]

    async def get(self, tenant_id: UUID, version_id: UUID) -> QuestionnaireVersion | None:
        found = await self._rules.get(tenant_id, version_id)
        if found is None or found.owner != OWNER or found.kind != QUESTIONNAIRE_RULES:
            return None
        return _version(found)

    async def draft(
        self,
        tenant_id: UUID,
        key: str,
        body: Mapping[str, Any],
        *,
        by: UUID | None,
        name: str = "",
        note: str = "",
    ) -> QuestionnaireVersion:
        actor = Actor.person(by) if by is not None else Actor.ai_employee(EMPLOYEE_KEY)
        found = await self._rules.draft(
            tenant_id,
            actor,
            OWNER,
            QUESTIONNAIRE_RULES,
            {"questionnaire": key},
            body,
            name=name,
            note=note,
        )
        return _version(found)

    async def change(
        self,
        tenant_id: UUID,
        version_id: UUID,
        body: Mapping[str, Any],
        *,
        by: UUID,
        name: str = "",
    ) -> QuestionnaireVersion:
        await self._owned(tenant_id, version_id)
        found = await self._rules.change(tenant_id, Actor.person(by), version_id, body, name=name)
        return _version(found)

    async def approve(self, tenant_id: UUID, version_id: UUID, *, by: UUID) -> QuestionnaireVersion:
        await self._owned(tenant_id, version_id)
        return _version(await self._rules.approve(tenant_id, Actor.person(by), version_id))

    async def _owned(self, tenant_id: UUID, version_id: UUID) -> None:
        if await self.get(tenant_id, version_id) is None:
            raise NotFoundError("that questionnaire is not in your records")


def employee_with(
    session: AsyncSession,
    switch: ControlPlaneSwitch | FixedSwitch,
    *,
    voice_connected: bool = False,
) -> ResupplyEmployee:
    """The resupply employee on a tenant's session, every port wired."""
    return ResupplyEmployee(
        SqlEmployeeStore(session),
        switch=switch,
        permission=ConsentPermission(session),
        handoff=WorkqueueHandOff(session),
        events=OutboxEvents(session),
        questionnaires=RuleQuestionnaires(rule_service(session)),
        questions=SqlQuestionStore(session),
        audit=SqlAuditLog(session),
        voice_connected=voice_connected,
    )
