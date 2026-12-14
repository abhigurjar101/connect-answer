"""The work queue, and the wiring from a module's port to it.

`workqueue` imports no other module but `reference`'s types. Its lists are added to the
reference registry in `composition/reference/wiring.py`. Whether a person is one of the
organization's people, and an administrator, is asked of `tenants` here on the tenant's session.
Intake settles its own "Needs you" items on its own screen, so the work queue refuses to close them
directly. When contacts merges two people, the notes, tasks and items on the merged contact follow
(see `composition/contacts/wiring.py`).
"""

from __future__ import annotations

from uuid import UUID

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from connect.composition.identity.teams import team_directory
from connect.composition.reference.wiring import owner_lists
from connect.composition.workqueue.rotations import rotation_service
from connect.modules.tenants.infrastructure.setup_repository import SqlMemberStore
from connect.modules.workqueue.api.dependencies import WorkQueueRuntime
from connect.modules.workqueue.application.organize import WorkOrganizer
from connect.modules.workqueue.application.organize_ports import StaffNotifier
from connect.modules.workqueue.application.ports import ItemResponder
from connect.modules.workqueue.application.service import WorkQueueService
from connect.modules.workqueue.domain.lists import OWNER as WORKQUEUE_LISTS
from connect.modules.workqueue.infrastructure.organize_repository import SqlOrganizeStore
from connect.modules.workqueue.infrastructure.repository import SqlWorkStore
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import get_databases

work_lists = owner_lists(WORKQUEUE_LISTS)
_log = structlog.get_logger(__name__)

SELF_SETTLING = ("intake", "integrations", "coverage")
"""The modules that settle their own "Needs you" items."""


class TenantMembers:
    """A person's role in the organization, asked of `tenants` on its own database."""

    def __init__(self, session: AsyncSession) -> None:
        self._members = SqlMemberStore(session)

    async def role(self, tenant_id: UUID, user_id: UUID) -> str | None:
        membership = await self._members.get(tenant_id, user_id)
        return None if membership is None else str(membership.role)


class TenantTeams:
    """The organization's teams, asked of `identity` on its own database."""

    def __init__(self, session: AsyncSession) -> None:
        self._teams = team_directory(session)

    async def teams_of(self, tenant_id: UUID, user_id: UUID) -> frozenset[UUID]:
        return await self._teams.teams_of(tenant_id, user_id)

    async def takes_work(self, tenant_id: UUID, team_id: UUID) -> bool:
        return await self._teams.active_team(tenant_id, team_id) is not None


def workqueue_organizer(
    session: AsyncSession, *, notifier: StaffNotifier | None = None
) -> WorkOrganizer:
    """Comments, reasons per note type, buckets, queues, shifts and reminders."""
    return WorkOrganizer(
        SqlWorkStore(session),
        SqlOrganizeStore(session),
        work_lists(session),
        TenantMembers(session),
        notifier=notifier,
    )


def workqueue_service(session: AsyncSession) -> WorkQueueService:
    """The work queue on a tenant's session: what a module's own port is wired to. Work
    raised into a queue's bucket (`queue:<key>`) is handed out by the queue's shifts."""
    return WorkQueueService(
        SqlWorkStore(session),
        work_lists(session),
        TenantMembers(session),
        self_settling=SELF_SETTLING,
        teams=TenantTeams(session),
        responders=item_responders(session),
        organizer=workqueue_organizer(session),
    )


def item_responders(session: AsyncSession) -> dict[str, ItemResponder]:
    """The modules told, in the same transaction, what a person did with an item they
    raised. Each module's responder is added in `composition/workqueue/item_responders.py`."""
    from connect.composition.workqueue.item_responders import responders_for

    return responders_for(session)


class StaffEmailNotifier:
    """Emails one of the organization's people, found by their account. Best effort: a
    reminder is always kept in the app, so a failed email is logged and skipped."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    async def notify(self, tenant_id: UUID, user_id: UUID, subject: str, text: str) -> bool:
        try:
            from connect.composition.messaging.email import build_email_sender
            from connect.modules.identity.infrastructure.people import SqlPeopleDirectory

            async with get_databases(self._settings).control_plane() as session:
                found = (await SqlPeopleDirectory(session).describe([user_id])).get(user_id)
            if found is None or not found.email:
                return False
            build_email_sender(self._settings).send(to=found.email, subject=subject, body=text)
            return True
        except Exception:
            _log.warning("workqueue.reminder_email_failed", tenant_id=str(tenant_id))
            return False


def staff_notifier(settings: Settings) -> StaffNotifier | None:
    """No email while sends are held (local and tests)."""
    return None if settings.sends_held else StaffEmailNotifier(settings)


def build_workqueue_runtime() -> WorkQueueRuntime:
    return WorkQueueRuntime(
        service=workqueue_service, organizer=workqueue_organizer, rotation=rotation_service
    )
