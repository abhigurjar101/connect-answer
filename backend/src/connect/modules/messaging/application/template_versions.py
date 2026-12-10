"""Template version history and approval (t_0107): keeping each save as a version, the
approval of a version, and the per-organization switch "new wording is used only once
approved" with its preview. The switch is off for every organization; switching it is
written to the audit log.

Who may do it is decided by the route: looking needs `messaging.see`, approving and the
switch need `messaging.templates.approve`.
"""

from __future__ import annotations

import builtins
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Protocol
from uuid import UUID

from connect.modules.messaging.application.ports import MessagingStore
from connect.modules.messaging.domain.template_versions import (
    ApprovalSetting,
    TemplateVersion,
    VersionState,
    approve,
)
from connect.modules.messaging.domain.templates import Template
from connect.platform.audit import AuditLog, AuditRecord
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError
from connect.platform.common.time import utcnow


class TemplateVersionStore(Protocol):
    async def latest(
        self, tenant_id: UUID, owner: str, key: str, channel: str
    ) -> TemplateVersion | None: ...

    async def add_version(self, version: TemplateVersion) -> None: ...

    async def save_version(self, version: TemplateVersion) -> None:
        """Write the state and approval of a kept version."""
        ...

    async def versions(
        self, tenant_id: UUID, owner: str, key: str, channel: str
    ) -> builtins.list[TemplateVersion]:
        """Newest first."""
        ...

    async def in_use(self, tenant_id: UUID) -> builtins.list[TemplateVersion]:
        """The version in use of every template the organization saved wording for."""
        ...

    async def setting(self, tenant_id: UUID) -> ApprovalSetting | None: ...

    async def save_setting(self, setting: ApprovalSetting) -> None: ...


@dataclass(frozen=True, slots=True)
class ApprovalPreview:
    """With the switch on: the templates whose wording in use was never approved. They keep
    their wording; any new change of them waits for approval."""

    unapproved: tuple[TemplateVersion, ...]


class TemplateVersions:
    def __init__(
        self,
        store: TemplateVersionStore,
        live: MessagingStore,
        *,
        audit: AuditLog | None = None,
        now: Callable[[], datetime] = utcnow,
    ) -> None:
        self._store = store
        self._live = live
        self._audit = audit
        self._now = now

    async def setting(self, tenant_id: UUID) -> ApprovalSetting:
        return await self._store.setting(tenant_id) or ApprovalSetting(tenant_id)

    async def keep(self, saved: Template, before: Template | None) -> Template | None:
        """Keep a save as a version. Off: it goes into use (as always) and the version in use
        before it is replaced. On: it waits for approval and the wording in use stays.
        Returns the wording in use afterwards."""
        latest = await self._store.latest(saved.tenant_id, saved.owner, saved.key, saved.channel)
        number = max(saved.version, (latest.version if latest else 0) + 1)
        numbered = replace(saved, version=number)
        waits = (await self.setting(saved.tenant_id)).approved_only
        state: VersionState = "waiting" if waits else "in_use"
        if not waits:
            await self._replace_in_use(saved.tenant_id, saved.owner, saved.key, saved.channel)
        await self._store.add_version(
            TemplateVersion(
                tenant_id=saved.tenant_id,
                owner=saved.owner,
                key=saved.key,
                channel=saved.channel,
                version=number,
                body=saved.body,
                state=state,
                saved_at=saved.updated_at,
                saved_by=saved.updated_by,
            )
        )
        if waits:
            return before
        await self._live.save_template(numbered)
        return numbered

    async def _replace_in_use(self, tenant_id: UUID, owner: str, key: str, channel: str) -> None:
        for version in await self._store.versions(tenant_id, owner, key, channel):
            if version.state == "in_use":
                await self._store.save_version(replace(version, state="replaced"))

    async def versions(
        self, tenant_id: UUID, owner: str, key: str, channel: str
    ) -> list[TemplateVersion]:
        return await self._store.versions(tenant_id, owner, key, channel)

    async def approve(
        self,
        tenant_id: UUID,
        by: UUID,
        owner: str,
        key: str,
        channel: str,
        version: int,
        note: str = "",
    ) -> TemplateVersion:
        """Record a person's approval. A waiting version then goes into use."""
        found = next(
            (
                v
                for v in await self._store.versions(tenant_id, owner, key, channel)
                if v.version == version
            ),
            None,
        )
        if found is None:
            raise NotFoundError("that version of the template is not kept")
        approved = approve(found, by=by, at=self._now(), note=note)
        if found.state == "waiting":
            await self._replace_in_use(tenant_id, owner, key, channel)
            approved = replace(approved, state="in_use")
            await self._live.save_template(
                Template(
                    tenant_id=tenant_id,
                    owner=owner,
                    key=key,
                    channel=channel,
                    body=found.body,
                    version=found.version,
                    updated_at=self._now(),
                    updated_by=found.saved_by,
                )
            )
        await self._store.save_version(approved)
        await self._record(
            by,
            "messaging.template.approved",
            f"{owner}/{key}/{channel}"[:128],
            version=version,
        )
        return approved

    async def preview(self, tenant_id: UUID) -> ApprovalPreview:
        """What switching on would mean: the templates in use without an approval. Reads
        only."""
        found = [v for v in await self._store.in_use(tenant_id) if not v.approved]
        return ApprovalPreview(tuple(found))

    async def switch(
        self, tenant_id: UUID, by: UUID, *, approved_only: bool, previewed: int | None
    ) -> ApprovalSetting:
        """Switch "new wording is used only once approved". Switching on needs the preview's
        count, so a person saw it; the switch is written to the audit log."""
        before = await self.setting(tenant_id)
        if approved_only and not before.approved_only:
            if previewed is None:
                raise ValidationError("look at the preview first")
            if len((await self.preview(tenant_id)).unapproved) != previewed:
                raise ConflictError("the templates changed since the preview: look again")
        saved = ApprovalSetting(
            tenant_id=tenant_id, approved_only=approved_only, updated_at=self._now(), updated_by=by
        )
        await self._store.save_setting(saved)
        await self._record(
            by,
            "messaging.templates.approval_switched",
            str(tenant_id),
            approved_only=approved_only,
            was=before.approved_only,
            previewed=previewed,
        )
        return saved

    async def _record(
        self, by: UUID, action: str, target: str, **detail: str | int | bool | None
    ) -> None:
        if self._audit is not None:
            await self._audit.record(
                AuditRecord(
                    actor_kind="user",
                    actor_id=by,
                    action=action,
                    target_type="messaging_template",
                    target_id=target,
                    detail=detail,
                )
            )
