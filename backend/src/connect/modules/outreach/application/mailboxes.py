"""Several mailboxes per organization (campaigns Phase 6).

The first mailbox is the one Sam always had (`MailboxDesk` with no `mailbox_id`); its From
name, signature and daily limit are the Settings ones, so nothing changes for a client who
never adds another. Each extra mailbox is Google or Microsoft, connected the same way, with
its own name, From name, signature and daily limit. A campaign picks its mailbox; the
default sequence always uses the first one. Domain rotation and warm-up networks are not
offered (campaigns plan, section 16).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from connect.modules.outreach.application.audit import SamAudit
from connect.modules.outreach.application.mailbox import MailboxDesk, MailboxStatus
from connect.modules.outreach.application.ports import (
    AgentStore,
    CampaignStore,
    MailboxDirectory,
)
from connect.modules.outreach.domain.mailbox import (
    MAX_MAILBOXES,
    ExtraMailbox,
    clean_mailbox_details,
    daily_cap_for,
    mailbox_id_of,
)
from connect.platform.audit import AuditLog
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
)
from connect.platform.common.ids import new_id
from connect.platform.common.time import utcnow

MAIN_LABEL = "Main mailbox"


@dataclass(frozen=True, slots=True)
class MailboxView:
    # None for the first mailbox.
    mailbox_id: UUID | None
    label: str
    from_name: str
    signature: str
    daily_cap: int
    status: MailboxStatus
    # Names of the campaigns (not finished) that send from it.
    campaigns: tuple[str, ...]

    @property
    def is_default(self) -> bool:
        return self.mailbox_id is None


class MailboxesDesk:
    def __init__(
        self,
        *,
        agents: AgentStore,
        directory: MailboxDirectory,
        campaigns: CampaignStore,
        desk: MailboxDesk,
        clock: Callable[[], datetime] | None = None,
        audit: AuditLog | None = None,
    ) -> None:
        self._agents = agents
        self._directory = directory
        self._campaigns = campaigns
        self._desk = desk
        self._clock = clock or utcnow
        self._audit = SamAudit(audit)

    @staticmethod
    def _administrator(administrator: bool) -> None:
        if not administrator:
            raise PermissionDeniedError("only a tenant administrator can change mailboxes")

    async def _users(self, tenant_id: UUID) -> dict[UUID | None, list[str]]:
        found: dict[UUID | None, list[str]] = {}
        for campaign in await self._campaigns.list(tenant_id):
            if campaign.state != "completed":
                found.setdefault(mailbox_id_of(campaign.mailbox), []).append(campaign.name)
        return found

    async def list(self, tenant_id: UUID) -> list[MailboxView]:
        """The first mailbox, then the others in the order they were added."""
        agent = await self._agents.get(tenant_id)
        if agent is None:
            raise ConflictError("set Sam up first")
        users = await self._users(tenant_id)
        main = await self._desk.status(tenant_id)
        views = [
            MailboxView(
                mailbox_id=None,
                label=MAIN_LABEL,
                from_name=agent.settings.sender_name,
                signature=agent.settings.signature,
                daily_cap=daily_cap_for(agent.settings.daily_cap, personal=main.personal),
                status=main,
                campaigns=tuple(users.get(None, [])),
            )
        ]
        for item in await self._directory.list(tenant_id):
            status = await self._desk.status(tenant_id, item.id)
            views.append(
                MailboxView(
                    mailbox_id=item.id,
                    label=item.label,
                    from_name=item.from_name,
                    signature=item.signature,
                    daily_cap=daily_cap_for(item.daily_cap, personal=status.personal),
                    status=status,
                    campaigns=tuple(users.get(item.id, [])),
                )
            )
        return views

    async def _view(self, tenant_id: UUID, mailbox_id: UUID) -> MailboxView:
        found = next(
            (item for item in await self.list(tenant_id) if item.mailbox_id == mailbox_id), None
        )
        if found is None:
            raise NotFoundError("that mailbox was not found")
        return found

    async def add(
        self,
        tenant_id: UUID,
        *,
        administrator: bool,
        by: UUID,
        label: str,
        from_name: str,
        signature: str,
        daily_cap: int,
    ) -> MailboxView:
        """Add a mailbox. It sends nothing until it is connected and a campaign picks it."""
        self._administrator(administrator)
        if await self._agents.get(tenant_id) is None:
            raise ConflictError("set Sam up first")
        if len(await self._directory.list(tenant_id)) >= MAX_MAILBOXES:
            raise ConflictError(
                f"An organization can have at most {MAX_MAILBOXES} extra mailboxes."
            )
        name, sender, text, cap = clean_mailbox_details(
            label=label, from_name=from_name, signature=signature, daily_cap=daily_cap
        )
        mailbox = ExtraMailbox(
            id=new_id(),
            tenant_id=tenant_id,
            label=name,
            from_name=sender,
            signature=text,
            daily_cap=cap,
            created_at=self._clock(),
        )
        await self._directory.add(mailbox)
        await self._audit(
            "mailbox.add",
            by=by,
            tenant_id=tenant_id,
            target_type="sales_mailbox",
            target_id=str(mailbox.id),
            daily_cap=cap,
        )
        return await self._view(tenant_id, mailbox.id)

    async def update(
        self,
        tenant_id: UUID,
        mailbox_id: UUID,
        *,
        administrator: bool,
        by: UUID,
        label: str,
        from_name: str,
        signature: str,
        daily_cap: int,
    ) -> MailboxView:
        self._administrator(administrator)
        if await self._directory.get(tenant_id, mailbox_id) is None:
            raise NotFoundError("that mailbox was not found")
        name, sender, text, cap = clean_mailbox_details(
            label=label, from_name=from_name, signature=signature, daily_cap=daily_cap
        )
        await self._directory.update(
            tenant_id,
            mailbox_id,
            label=name,
            from_name=sender,
            signature=text,
            daily_cap=cap,
            now=self._clock(),
        )
        await self._audit(
            "mailbox.edit",
            by=by,
            tenant_id=tenant_id,
            target_type="sales_mailbox",
            target_id=str(mailbox_id),
            daily_cap=cap,
        )
        return await self._view(tenant_id, mailbox_id)

    async def remove(
        self, tenant_id: UUID, mailbox_id: UUID, *, administrator: bool, by: UUID
    ) -> None:
        """Remove a mailbox no campaign uses any more. Its sign-in is forgotten."""
        self._administrator(administrator)
        if await self._directory.get(tenant_id, mailbox_id) is None:
            raise NotFoundError("that mailbox was not found")
        using = (await self._users(tenant_id)).get(mailbox_id, [])
        if using:
            raise ConflictError(
                f"{len(using)} campaign(s) send from this mailbox, such as "
                f'"{using[0]}". Move them to another mailbox first.'
            )
        await self._directory.remove(tenant_id, mailbox_id)
        await self._audit(
            "mailbox.remove",
            by=by,
            tenant_id=tenant_id,
            target_type="sales_mailbox",
            target_id=str(mailbox_id),
        )
