"""Automatic assignment by shift (3 December 2026): the work queue's rotation, and the
queues of other modules that take it.

The work queue imports no other module, so each queue's records are reached here through
its `RotationTarget`. Intake's incoming faxes (`intake_fax`) are the first queue: a fax is
open while it is new, unreadable, set aside as a copy, or sorted with an order still open;
the rotation gives an open fax nobody has, and on stop takes back only one still with the
person it gave it to. Only people allowed to work intake orders (`intake.orders` write)
are put on its shifts.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import and_, exists, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from connect.composition.intake.workers import IntakeWorkers
from connect.modules.intake.infrastructure.models import IntakeCaseRow, IntakeFaxRow
from connect.modules.tenants.infrastructure.setup_repository import SqlMemberStore
from connect.modules.workqueue.application.rotation import RotationService, RotationTarget
from connect.modules.workqueue.infrastructure.rotation_repository import SqlRotationStore

INTAKE_FAX_QUEUE = "intake_fax"


def _open_fax() -> ColumnElement[bool]:
    open_case = exists().where(
        IntakeCaseRow.fax_id == IntakeFaxRow.id,
        IntakeCaseRow.tenant_id == IntakeFaxRow.tenant_id,
        IntakeCaseRow.state.not_in(("done", "closed")),
    )
    return or_(
        IntakeFaxRow.state.in_(("received", "failed", "copy")),
        and_(IntakeFaxRow.state == "sorted", open_case),
    )


class IntakeFaxQueue:
    """Intake's incoming faxes, as the rotation needs them."""

    label = "Incoming faxes"

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def waiting(self, tenant_id: UUID) -> list[UUID]:
        rows = await self._session.scalars(
            select(IntakeFaxRow.id)
            .where(
                IntakeFaxRow.tenant_id == tenant_id,
                IntakeFaxRow.assigned_to.is_(None),
                _open_fax(),
            )
            .order_by(IntakeFaxRow.received_at, IntakeFaxRow.id)
            .limit(1000)
        )
        return list(rows)

    async def give(self, tenant_id: UUID, record_id: UUID, to: UUID) -> bool:
        found = await self._session.execute(
            update(IntakeFaxRow)
            .where(
                IntakeFaxRow.tenant_id == tenant_id,
                IntakeFaxRow.id == record_id,
                IntakeFaxRow.assigned_to.is_(None),
                _open_fax(),
            )
            .values(assigned_to=to)
            .execution_options(synchronize_session=False)
            .returning(IntakeFaxRow.id)
        )
        return found.first() is not None

    async def take_back(self, tenant_id: UUID, record_id: UUID, from_user: UUID) -> bool:
        found = await self._session.execute(
            update(IntakeFaxRow)
            .where(
                IntakeFaxRow.tenant_id == tenant_id,
                IntakeFaxRow.id == record_id,
                IntakeFaxRow.assigned_to == from_user,
                _open_fax(),
            )
            .values(assigned_to=None)
            .execution_options(synchronize_session=False)
            .returning(IntakeFaxRow.id)
        )
        return found.first() is not None

    async def may_take(self, tenant_id: UUID, user_id: UUID) -> bool:
        return user_id in {
            worker.user_id for worker in await IntakeWorkers(self._session).who(tenant_id)
        }


class _Members:
    """A person's role in the organization, asked of `tenants` on its own database."""

    def __init__(self, session: AsyncSession) -> None:
        self._members = SqlMemberStore(session)

    async def role(self, tenant_id: UUID, user_id: UUID) -> str | None:
        membership = await self._members.get(tenant_id, user_id)
        return None if membership is None else str(membership.role)


def rotation_service(session: AsyncSession) -> RotationService:
    """The rotation on a tenant's session, with every queue that takes it."""
    targets: dict[str, RotationTarget] = {INTAKE_FAX_QUEUE: IntakeFaxQueue(session)}
    return RotationService(SqlRotationStore(session), _Members(session), targets)


class IntakeFaxRotation:
    """Intake's `FaxRotation` port: who a new fax goes to."""

    def __init__(self, session: AsyncSession) -> None:
        self._rotation = rotation_service(session)

    async def give_new(self, tenant_id: UUID, fax_id: UUID) -> UUID | None:
        return await self._rotation.give_new(tenant_id, INTAKE_FAX_QUEUE, fax_id)
