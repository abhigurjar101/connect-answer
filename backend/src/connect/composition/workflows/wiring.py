"""Workflows, and the wiring from a module's port to it.

`workflows` imports no other module. Here it is given every module's record kinds, each
with its default definition, built from the owner's own domain:

- `order` (owner orders): the four order statuses and the table of moves orders kept
  before (`MOVES`, `REASON_NEEDED` and every reopen), every move naming every order check.
  The stages are fixed, as orders knows its statuses by key. Orders keeps the status on the
  order and moves it itself: `OrderService.move` calls the runtime through its `StatusFlow`
  port (`OrderStatusFlow`), in the same transaction, and the runtime asks orders' checks
  back through `_OrderChecks`. A timer asks orders to move an order (`OrderMover`).
- `intake_case` (owner intake): Intake's case stages, every stage to every other, made by
  Intake or a person. Intake's engine still decides its stages; each change is mirrored
  here through Intake's `CaseStages` port (`IntakeCaseStages`), in a savepoint, and a
  failure to mirror is logged and never stops Intake.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from uuid import UUID

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from connect.composition.workflows.templates import KEY as TEMPLATE_KEY
from connect.composition.workflows.templates import OWNER as TEMPLATE_OWNER
from connect.composition.workflows.templates import stage_template
from connect.integrations.ports import OutsideSystemError
from connect.modules.intake.domain.case import Case
from connect.modules.intake.domain.workflow import CHECKS_STAGE, STAGE_LABEL, STAGES
from connect.modules.intake.domain.workflow import Stage as IntakeStage
from connect.modules.messaging.application.service import MessagingService
from connect.modules.messaging.domain.messages import Channel as MessageChannel
from connect.modules.messaging.domain.messages import Outgoing
from connect.modules.orders.application.ports import CHECK_NAMES, MoveOrigin, StatusChecks
from connect.modules.orders.domain.orders import (
    MOVES,
    REASON_NEEDED,
    STATUS_LABEL,
    STATUSES,
    Order,
    OrderStatus,
    is_reopen,
    status_of,
)
from connect.modules.workflows.api.dependencies import WorkflowsRuntime
from connect.modules.workflows.application.messages import StageMessageService
from connect.modules.workflows.application.service import WorkflowService
from connect.modules.workflows.domain.messages import Channel, Sent, StageMessage
from connect.modules.workflows.domain.workflows import (
    Actor,
    DefinitionSpec,
    Instance,
    Move,
    RecordKind,
    Stage,
    StageKind,
)
from connect.modules.workflows.infrastructure.messages import SqlStageMessageStore
from connect.modules.workflows.infrastructure.repository import SqlWorkflowStore
from connect.platform.common.errors import ConnectError
from connect.platform.common.time import utcnow
from connect.platform.config.settings import Settings
from connect.platform.persistence.audit_log import SqlAuditLog

log = structlog.get_logger(__name__)

ORDER_RECORD = "order"
INTAKE_CASE = "intake_case"

_ORDER_KINDS: dict[OrderStatus, StageKind] = {
    "open": "start",
    "on_hold": "waiting",
    "done": "done",
    "cancelled": "cancelled",
}


def order_default() -> DefinitionSpec:
    """Orders' table of moves, as a workflow: a move to on hold or cancelled, and every
    reopen, needs a reason; a person or an AI employee makes each; each names every order
    check, and orders' settings decide which run and how much each matters."""
    stages = tuple(
        Stage(status, STATUS_LABEL[status], index * 10, _ORDER_KINDS[status])
        for index, status in enumerate(STATUSES)
    )
    moves = tuple(
        Move(
            from_stage=start,
            to_stage=end,
            by=frozenset({"person", "employee"}),
            reason_required=end in REASON_NEEDED or is_reopen(start, end),
            checks=CHECK_NAMES,
        )
        for start in STATUSES
        for end in STATUSES
        if end in MOVES[start]
    )
    return DefinitionSpec(name="Order status", stages=stages, moves=moves)


MIRRORED_STAGES: tuple[IntakeStage, ...] = tuple(s for s in STAGES if s != CHECKS_STAGE)
"""Intake's stages as its case workflow lists them. GF11's Configured checks stage is left
out: each organization's installed definition keeps the stages it has (the kind's stages are
fixed), and a case in that stage shows at the stage before it until it moves on."""


def _intake_kind(stage: IntakeStage) -> StageKind:
    if stage == STAGES[0]:
        return "start"
    if stage == "done":
        return "done"
    return "waiting" if stage == "documents" else "working"


def intake_default() -> DefinitionSpec:
    """Intake's case stages, mirrored: Intake's engine decides each, so any stage may follow
    any other."""
    stages = tuple(
        Stage(stage, STAGE_LABEL[stage], index * 10, _intake_kind(stage))
        for index, stage in enumerate(MIRRORED_STAGES)
    )
    moves = tuple(
        Move(from_stage=start, to_stage=end, by=frozenset({"person", "employee"}))
        for start in MIRRORED_STAGES
        for end in MIRRORED_STAGES
        if start != end
    )
    return DefinitionSpec(name="Intake case stages", stages=stages, moves=moves)


ORDER_KIND = RecordKind(
    owner="orders",
    record_type=ORDER_RECORD,
    noun="order",
    default=order_default(),
    checks=frozenset(CHECK_NAMES),
    fixed_stages=True,
    owner_moves=True,
)
INTAKE_CASE_KIND = RecordKind(
    owner="intake",
    record_type=INTAKE_CASE,
    noun="intake case",
    default=intake_default(),
    fixed_stages=True,
    owner_moves=True,
)
KINDS: tuple[RecordKind, ...] = (ORDER_KIND, INTAKE_CASE_KIND)
"""Every module's record kinds, in the order the kinds list shows them."""


class OrderMover:
    """A timer's move of an order, asked of orders, so its own move (status, history, checks)
    is the one that runs."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def move(
        self, tenant_id: UUID, record_id: UUID, to: str, *, expected_from: str, reason: str
    ) -> None:
        # Orders' host wires its status flow to this module, so it is imported when used.
        from connect.composition.orders.wiring import order_service

        await order_service(self._session).move(
            tenant_id,
            record_id,
            status_of(to),
            by_module="workflows",
            reason=reason,
            origin="timer",
            expected=status_of(expected_from),
        )


class RecordContacts:
    """The contact a record is about, asked of its owner: an order's contact, an Intake
    case's patient."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def contact_of(self, tenant_id: UUID, record_type: str, record_id: UUID) -> UUID | None:
        if record_type == ORDER_RECORD:
            from connect.modules.orders.infrastructure.repository import SqlOrderStore

            order = await SqlOrderStore(self._session).get(tenant_id, record_id)
            return order.contact_id if order is not None else None
        if record_type == INTAKE_CASE:
            from connect.composition.intake.wiring import intake_store

            case = await intake_store(self._session).get_case(tenant_id, record_id)
            return case.patient_id if case is not None else None
        return None


_GONE: tuple[str, ...] = ("sent", "delivered", "queued", "scheduled")
"""Messaging's states of a message that went or will go by itself."""


class StageMessageSender:
    """Where a stage message goes. A text or an email leaves through `messaging`, which
    asks the contact's consent and keeps the quiet hours; a note is written on the record
    by `workqueue`. A refusal or a provider's failure is answered, never raised, and logged
    with the message id only."""

    def __init__(self, session: AsyncSession, messaging: MessagingService) -> None:
        self._session = session
        self._messaging = messaging

    async def wording(self, tenant_id: UUID, channel: Channel) -> str:
        if channel == "note":
            return ""
        saved = await self._messaging.saved_template(
            tenant_id, TEMPLATE_OWNER, TEMPLATE_KEY, channel
        )
        return saved.body if saved is not None and saved.body else stage_template(channel).built_in

    async def send(self, message: StageMessage, *, by: UUID | None) -> Sent:
        try:
            if message.channel == "note":
                return await self._note(message, by)
            return await self._out(message, by)
        except ConnectError as error:
            log.info("workflows.stage_message_not_sent", message_id=str(message.id))
            return Sent(False, problem=error.message)
        except OutsideSystemError as error:
            log.info("workflows.stage_message_not_sent", message_id=str(message.id))
            return Sent(False, problem=str(error) or "the provider did not take it")

    async def _note(self, message: StageMessage, by: UUID | None) -> Sent:
        if by is None:
            return Sent(False, problem="no person to write the note in the name of")
        from connect.composition.workqueue.wiring import workqueue_service

        note = await workqueue_service(self._session).add_note(
            message.tenant_id,
            by,
            record_type=message.record_type,
            record_id=message.record_id,
            text=message.body,
        )
        return Sent(True, message_id=note.id)

    async def _out(self, message: StageMessage, by: UUID | None) -> Sent:
        from connect.composition.messaging.wiring import ContactReach
        from connect.modules.contacts.infrastructure.repository import SqlContactStore

        contact = await RecordContacts(self._session).contact_of(
            message.tenant_id, message.record_type, message.record_id
        )
        if contact is None:
            return Sent(False, problem="the record names no contact to send to")
        reach = await ContactReach(SqlContactStore(self._session)).reach(message.tenant_id, contact)
        channel: MessageChannel = "text" if message.channel == "text" else "email"
        address = reach.phone if channel == "text" else reach.email_address
        saved = await self._messaging.saved_template(
            message.tenant_id, TEMPLATE_OWNER, TEMPLATE_KEY, channel
        )
        kept = await self._messaging.send(
            Outgoing(
                tenant_id=message.tenant_id,
                channel=channel,
                contact_id=contact,
                address=address,
                body=message.body,
                purpose="care",
                module=TEMPLATE_OWNER,
                idempotency_key=f"workflows:stage:{message.id}",
                record_type=message.record_type,
                record_id=message.record_id,
                template_key=TEMPLATE_KEY,
                template_version=saved.version if saved is not None else 0,
                audience="contact",
                sent_by=by,
                key=f"stage:{message.id}",
            )
        )
        if kept.status in _GONE:
            return Sent(True, message_id=kept.id)
        return Sent(
            False, message_id=kept.id, problem=kept.problem or kept.status.replace("_", " ")
        )


def stage_messages(
    session: AsyncSession,
    messaging: MessagingService | None = None,
    *,
    now: Callable[[], datetime] = utcnow,
) -> StageMessageService:
    """Stage messages on a tenant's session. Without a messaging service with a provider
    (inside a move) it prepares messages but a text or an email it sends is kept as not
    connected."""
    if messaging is None:
        from connect.composition.messaging.wiring import messaging_service

        messaging = messaging_service(session)
    return StageMessageService(
        SqlStageMessageStore(session),
        SqlWorkflowStore(session),
        KINDS,
        StageMessageSender(session, messaging),
        audit=SqlAuditLog(session),
        now=now,
    )


def workflow_service(
    session: AsyncSession, *, now: Callable[[], datetime] = utcnow
) -> WorkflowService:
    """The workflows on a tenant's session: what a module's own port is wired to. Every
    move prepares the stage messages its rules ask for."""
    return WorkflowService(
        SqlWorkflowStore(session),
        KINDS,
        movers={ORDER_RECORD: OrderMover(session)},
        now=now,
        hook=stage_messages(session, now=now),
        audit=SqlAuditLog(session),
    )


class _OrderChecks:
    """Orders' own checks for this one move, as the runtime asks for them."""

    def __init__(self, checks: StatusChecks) -> None:
        self._checks = checks

    async def refusal(
        self, tenant_id: UUID, instance: Instance, to: str, names: tuple[str, ...]
    ) -> str:
        return await self._checks.refusal(names)


def order_actor(by: UUID | None, by_module: str, origin: MoveOrigin) -> Actor:
    if origin == "timer":
        return Actor.timer()
    if origin == "person" and by is not None:
        return Actor.person(by)
    return Actor.ai_employee(by_module or "orders", user_id=by)


class OrderStatusFlow:
    """Orders' `StatusFlow`: each order is an instance of the order workflow."""

    def __init__(self, workflows: WorkflowService) -> None:
        self._workflows = workflows

    async def start(
        self, tenant_id: UUID, order: Order, *, by: UUID | None, by_module: str
    ) -> None:
        origin: MoveOrigin = "person" if by is not None and not by_module else "employee"
        await self._workflows.start(
            tenant_id, ORDER_RECORD, order.id, order.status, order_actor(by, by_module, origin)
        )

    async def move(
        self,
        tenant_id: UUID,
        order: Order,
        to: OrderStatus,
        *,
        by: UUID | None,
        by_module: str,
        origin: MoveOrigin,
        reason: str,
        checks: StatusChecks,
    ) -> str:
        applied = await self._workflows.apply(
            tenant_id,
            ORDER_RECORD,
            order.id,
            to,
            actor=order_actor(by, by_module, origin),
            reason=reason,
            current=order.status,
            checks=_OrderChecks(checks),
        )
        return applied.reason


def order_status_flow(session: AsyncSession) -> OrderStatusFlow:
    return OrderStatusFlow(workflow_service(session))


class IntakeCaseStages:
    """Intake's `CaseStages`: each case stage change, mirrored as a move of the case's
    instance, in a savepoint so a failure leaves Intake's own transaction whole. A failure
    is logged with the case id and the stages only, and never stops Intake."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def started(self, case: Case) -> None:
        await self._mirror(case, None)

    async def moved(self, case: Case, from_stage: IntakeStage) -> None:
        await self._mirror(case, from_stage)

    async def _mirror(self, case: Case, before: str | None) -> None:
        if case.stage == CHECKS_STAGE:
            # GF11: not a stage of the mirrored workflow; it stays at the one before.
            return
        if before == CHECKS_STAGE:
            # Leaving it: the instance moves on from where it stayed.
            before = ""
        actor = Actor.ai_employee("intake")
        try:
            async with self._session.begin_nested():
                service = workflow_service(self._session)
                if before is None:
                    await service.start(case.tenant_id, INTAKE_CASE, case.id, case.stage, actor)
                else:
                    await service.apply(
                        case.tenant_id,
                        INTAKE_CASE,
                        case.id,
                        case.stage,
                        actor=actor,
                        current=before or None,
                    )
        except Exception as error:
            log.warning(
                "workflows.mirror_failed",
                record_type=INTAKE_CASE,
                record_id=str(case.id),
                from_stage=before,
                to_stage=case.stage,
                error=type(error).__name__,
            )


def stage_message_services(settings: Settings) -> Callable[[AsyncSession], StageMessageService]:
    """Stage messages on a tenant's session, sending through this environment's provider:
    for a person's send and for the workflow worker."""
    from connect.composition.messaging.wiring import messaging_services

    build_messaging = messaging_services(settings)

    def build(session: AsyncSession) -> StageMessageService:
        return stage_messages(session, build_messaging(session))

    return build


def build_workflows_runtime(settings: Settings | None = None) -> WorkflowsRuntime:
    return WorkflowsRuntime(
        service=workflow_service,
        messages=stage_message_services(settings) if settings is not None else stage_messages,
    )
