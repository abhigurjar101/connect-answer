"""The client's own order system and its optional operations (GF16), wired.

The connector is the one Intake's hand-over uses (`hosts.intake.build_dme`): Bonafide when
it is switched on (only the bundled order entry until its screens are recorded), the local
"try it" fake with every operation (`CONNECT_INTAKE_DME_TRY_IT`, developer's machine only),
the simulator elsewhere on a developer's machine, and none in other places. An operation
that cannot run becomes a "Needs you" item in `workqueue` on the record it was for.
"""

from __future__ import annotations

from uuid import UUID, uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from connect.composition.workqueue.wiring import workqueue_service
from connect.integrations.dme.fake_emr import FakeEmr
from connect.integrations.ports import DmeSystem
from connect.modules.integrations.api.emr_routes import EmrRuntime
from connect.modules.integrations.application.emr import EmrService
from connect.modules.integrations.domain.emr import OPERATION_LABELS, OperationRecord
from connect.modules.integrations.infrastructure.emr_store import SqlEmrStore
from connect.modules.workqueue.domain.work import Item as WorkItem
from connect.platform.common.time import utcnow
from connect.platform.config.settings import Settings

NEEDS_PERSON = "order_system"
"""The kind of a "Needs you" item for an order-system step a person does by hand."""
OWNER = "integrations"


class EmrNeedsYou:
    def __init__(self, session: AsyncSession) -> None:
        self._work = workqueue_service(session)

    async def raise_task(self, record: OperationRecord, summary: str) -> UUID:
        item_id = uuid4()
        await self._work.raise_item(
            WorkItem(
                id=item_id,
                tenant_id=record.tenant_id,
                kind=NEEDS_PERSON,
                record_type=record.record_type,
                record_id=record.record_id,
                summary=summary[:500],
                raised_by=OWNER,
                raised_by_module=OWNER,
                opened_at=utcnow(),
                step=record.operation,
                details={
                    "operation": record.operation,
                    "label": OPERATION_LABELS[record.operation],
                    "state": record.state,
                    "system": record.system,
                },
                source="integrations",
            )
        )
        return item_id


def emr_service(
    session: AsyncSession, system: DmeSystem | None, *, try_it: bool = False
) -> EmrService:
    return EmrService(
        SqlEmrStore(session), system=system, tasks=EmrNeedsYou(session), try_it=try_it
    )


def build_emr_runtime(settings: Settings, *, system: DmeSystem | None) -> EmrRuntime:
    """`system`: the connector Intake was given (`build_dme`), so both reach the same one."""
    try_it = settings.env == "local" and isinstance(system, FakeEmr)

    def build(session: AsyncSession) -> EmrService:
        return emr_service(session, system, try_it=try_it)

    return EmrRuntime(service=build)
