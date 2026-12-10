"""Contacts' tables around a contact (t_0079) in the tenant's database: alerts, the
allergy and disease lists, recent contacts, branch access, settings, the history of
changes and the birthday greetings sent. An alert's words, an allergy's or a disease's
details and a change's values are sealed; the history is insert-only."""

from __future__ import annotations

import builtins
import json
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any, cast
from uuid import UUID

from sqlalchemy import delete, insert, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.contacts.domain.record import (
    ChangeEntry,
    ClinicalEntry,
    ContactAlert,
    ContactSettings,
    FieldChange,
    alert_kind,
    birthday_channel,
    clinical_kind,
)
from connect.modules.contacts.infrastructure.models import (
    ContactAlertRow,
    ContactBranchAccessRow,
    ContactChangeRow,
    ContactClinicalRow,
    ContactGreetingRow,
    ContactRecentRow,
    ContactSettingsRow,
)
from connect.platform.common.time import utcnow
from connect.platform.persistence.field_keys import field_cipher
from connect.platform.security.field_crypto import FieldCipher, place

MAX_RECENT = 50


class SqlRecordStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def _cipher(self) -> FieldCipher:
        return await field_cipher(self._session)

    # ---- alerts -------------------------------------------------------------------------

    def _alert(self, cipher: FieldCipher, row: ContactAlertRow) -> ContactAlert:
        return ContactAlert(
            id=row.id,
            tenant_id=row.tenant_id,
            contact_id=row.contact_id,
            kind=alert_kind(row.kind),
            text=cipher.open(bytes(row.text_sealed), place("contacts_alerts", "text", row.id)),
            created_at=row.created_at,
            updated_at=row.updated_at,
            active=row.active,
            created_by=row.created_by,
            updated_by=row.updated_by,
        )

    async def alerts(self, tenant_id: UUID, contact_id: UUID) -> builtins.list[ContactAlert]:
        cipher = await self._cipher()
        rows = await self._session.scalars(
            select(ContactAlertRow)
            .where(ContactAlertRow.tenant_id == tenant_id, ContactAlertRow.contact_id == contact_id)
            .order_by(ContactAlertRow.created_at, ContactAlertRow.id)
            .execution_options(populate_existing=True)
        )
        return [self._alert(cipher, row) for row in rows]

    async def get_alert(self, tenant_id: UUID, alert_id: UUID) -> ContactAlert | None:
        row = await self._session.scalar(
            select(ContactAlertRow)
            .where(ContactAlertRow.tenant_id == tenant_id, ContactAlertRow.id == alert_id)
            .execution_options(populate_existing=True)
        )
        return self._alert(await self._cipher(), row) if row is not None else None

    async def save_alert(self, alert: ContactAlert) -> None:
        cipher = await self._cipher()
        values: dict[str, Any] = {
            "tenant_id": alert.tenant_id,
            "contact_id": alert.contact_id,
            "kind": alert.kind,
            "text_sealed": cipher.seal(alert.text, place("contacts_alerts", "text", alert.id)),
            "active": alert.active,
            "created_at": alert.created_at,
            "created_by": alert.created_by,
            "updated_at": alert.updated_at,
            "updated_by": alert.updated_by,
        }
        await self._session.execute(
            pg_insert(ContactAlertRow)
            .values(id=alert.id, **values)
            .on_conflict_do_update(index_elements=[ContactAlertRow.id], set_=values)
        )

    # ---- allergies and diseases ---------------------------------------------------------

    def _clinical(self, cipher: FieldCipher, row: ContactClinicalRow) -> ClinicalEntry:
        data = cast(
            Mapping[str, Any],
            json.loads(
                cipher.open(
                    bytes(row.details_sealed), place("contacts_clinical", "details", row.id)
                )
            ),
        )
        return ClinicalEntry(
            id=row.id,
            tenant_id=row.tenant_id,
            contact_id=row.contact_id,
            kind=clinical_kind(row.kind),
            name=str(data.get("name", "")),
            code=str(data.get("code", "")),
            reaction=str(data.get("reaction", "")),
            severity=cast(Any, str(data.get("severity", ""))),
            onset=str(data.get("onset", "")),
            note=str(data.get("note", "")),
            alert=row.alert,
            active=row.active,
            created_at=row.created_at,
            updated_at=row.updated_at,
            created_by=row.created_by,
            updated_by=row.updated_by,
        )

    async def clinical(self, tenant_id: UUID, contact_id: UUID) -> builtins.list[ClinicalEntry]:
        cipher = await self._cipher()
        rows = await self._session.scalars(
            select(ContactClinicalRow)
            .where(
                ContactClinicalRow.tenant_id == tenant_id,
                ContactClinicalRow.contact_id == contact_id,
            )
            .order_by(ContactClinicalRow.created_at, ContactClinicalRow.id)
            .execution_options(populate_existing=True)
        )
        return [self._clinical(cipher, row) for row in rows]

    async def get_clinical(self, tenant_id: UUID, entry_id: UUID) -> ClinicalEntry | None:
        row = await self._session.scalar(
            select(ContactClinicalRow)
            .where(ContactClinicalRow.tenant_id == tenant_id, ContactClinicalRow.id == entry_id)
            .execution_options(populate_existing=True)
        )
        return self._clinical(await self._cipher(), row) if row is not None else None

    async def save_clinical(self, entry: ClinicalEntry) -> None:
        cipher = await self._cipher()
        details = {
            "name": entry.name,
            "code": entry.code,
            "reaction": entry.reaction,
            "severity": entry.severity,
            "onset": entry.onset,
            "note": entry.note,
        }
        values: dict[str, Any] = {
            "tenant_id": entry.tenant_id,
            "contact_id": entry.contact_id,
            "kind": entry.kind,
            "details_sealed": cipher.seal(
                json.dumps(details), place("contacts_clinical", "details", entry.id)
            ),
            "alert": entry.alert,
            "active": entry.active,
            "created_at": entry.created_at,
            "created_by": entry.created_by,
            "updated_at": entry.updated_at,
            "updated_by": entry.updated_by,
        }
        await self._session.execute(
            pg_insert(ContactClinicalRow)
            .values(id=entry.id, **values)
            .on_conflict_do_update(index_elements=[ContactClinicalRow.id], set_=values)
        )

    # ---- recent and branch access -------------------------------------------------------

    async def opened(self, tenant_id: UUID, user_id: UUID, contact_id: UUID, at: datetime) -> None:
        await self._session.execute(
            pg_insert(ContactRecentRow)
            .values(tenant_id=tenant_id, user_id=user_id, contact_id=contact_id, opened_at=at)
            .on_conflict_do_update(
                index_elements=[
                    ContactRecentRow.tenant_id,
                    ContactRecentRow.user_id,
                    ContactRecentRow.contact_id,
                ],
                set_={"opened_at": at},
            )
        )
        keep = (
            select(ContactRecentRow.contact_id)
            .where(ContactRecentRow.tenant_id == tenant_id, ContactRecentRow.user_id == user_id)
            .order_by(ContactRecentRow.opened_at.desc())
            .limit(MAX_RECENT)
        )
        await self._session.execute(
            delete(ContactRecentRow).where(
                ContactRecentRow.tenant_id == tenant_id,
                ContactRecentRow.user_id == user_id,
                ContactRecentRow.contact_id.not_in(keep),
            )
        )

    async def recent(self, tenant_id: UUID, user_id: UUID, limit: int) -> builtins.list[UUID]:
        found = await self._session.scalars(
            select(ContactRecentRow.contact_id)
            .where(ContactRecentRow.tenant_id == tenant_id, ContactRecentRow.user_id == user_id)
            .order_by(ContactRecentRow.opened_at.desc())
            .limit(limit)
        )
        return list(found)

    async def branch_access(self, tenant_id: UUID, user_id: UUID) -> frozenset[UUID]:
        found = await self._session.scalars(
            select(ContactBranchAccessRow.branch_id).where(
                ContactBranchAccessRow.tenant_id == tenant_id,
                ContactBranchAccessRow.user_id == user_id,
            )
        )
        return frozenset(found)

    async def all_branch_access(self, tenant_id: UUID) -> dict[UUID, frozenset[UUID]]:
        rows = await self._session.execute(
            select(ContactBranchAccessRow.user_id, ContactBranchAccessRow.branch_id).where(
                ContactBranchAccessRow.tenant_id == tenant_id
            )
        )
        found: dict[UUID, set[UUID]] = {}
        for user_id, branch_id in rows:
            found.setdefault(user_id, set()).add(branch_id)
        return {user: frozenset(branches) for user, branches in found.items()}

    async def set_branch_access(
        self, tenant_id: UUID, user_id: UUID, branches: frozenset[UUID], by: UUID, at: datetime
    ) -> None:
        await self._session.execute(
            delete(ContactBranchAccessRow).where(
                ContactBranchAccessRow.tenant_id == tenant_id,
                ContactBranchAccessRow.user_id == user_id,
            )
        )
        if branches:
            await self._session.execute(
                insert(ContactBranchAccessRow),
                [
                    {
                        "tenant_id": tenant_id,
                        "user_id": user_id,
                        "branch_id": branch,
                        "created_at": at,
                        "created_by": by,
                    }
                    for branch in sorted(branches)
                ],
            )

    # ---- settings -----------------------------------------------------------------------

    async def settings(self, tenant_id: UUID) -> ContactSettings:
        row = await self._session.scalar(
            select(ContactSettingsRow)
            .where(ContactSettingsRow.tenant_id == tenant_id)
            .execution_options(populate_existing=True)
        )
        if row is None:
            return ContactSettings(tenant_id=tenant_id)
        return ContactSettings(
            tenant_id=tenant_id,
            birthday_greetings=row.birthday_greetings,
            birthday_channel=birthday_channel(row.birthday_channel),
            lock_identity=row.lock_identity,
            updated_at=row.updated_at,
            updated_by=row.updated_by,
        )

    async def save_settings(self, settings: ContactSettings) -> None:
        values: dict[str, Any] = {
            "birthday_greetings": settings.birthday_greetings,
            "birthday_channel": settings.birthday_channel,
            "lock_identity": settings.lock_identity,
            "updated_at": settings.updated_at or utcnow(),
            "updated_by": settings.updated_by,
        }
        await self._session.execute(
            pg_insert(ContactSettingsRow)
            .values(tenant_id=settings.tenant_id, **values)
            .on_conflict_do_update(index_elements=[ContactSettingsRow.tenant_id], set_=values)
        )

    # ---- history ------------------------------------------------------------------------

    async def add_change(self, entry: ChangeEntry) -> None:
        cipher = await self._cipher()
        sealed = {
            "what": entry.what,
            "changes": [[c.name, c.before, c.after] for c in entry.changes],
        }
        await self._session.execute(
            insert(ContactChangeRow).values(
                id=entry.id,
                tenant_id=entry.tenant_id,
                contact_id=entry.contact_id,
                part=entry.part,
                fields=",".join(c.name for c in entry.changes),
                changes_sealed=cipher.seal(
                    json.dumps(sealed), place("contacts_changes", "changes", entry.id)
                ),
                changed_at=entry.at,
                changed_by=entry.by,
            )
        )

    async def changes(
        self, tenant_id: UUID, contact_ids: Sequence[UUID], limit: int
    ) -> builtins.list[ChangeEntry]:
        cipher = await self._cipher()
        rows = await self._session.scalars(
            select(ContactChangeRow)
            .where(
                ContactChangeRow.tenant_id == tenant_id,
                ContactChangeRow.contact_id.in_(list(contact_ids)),
            )
            .order_by(ContactChangeRow.changed_at.desc(), ContactChangeRow.id)
            .limit(limit)
        )
        found: list[ChangeEntry] = []
        for row in rows:
            data = cast(
                Mapping[str, Any],
                json.loads(
                    cipher.open(
                        bytes(row.changes_sealed), place("contacts_changes", "changes", row.id)
                    )
                ),
            )
            found.append(
                ChangeEntry(
                    id=row.id,
                    tenant_id=row.tenant_id,
                    contact_id=row.contact_id,
                    part=cast(Any, row.part),
                    at=row.changed_at,
                    by=row.changed_by,
                    what=str(data.get("what", "")),
                    changes=tuple(
                        FieldChange(str(name), str(before), str(after))
                        for name, before, after in cast(list[list[Any]], data.get("changes", []))
                    ),
                )
            )
        return found

    # ---- greetings and merges -----------------------------------------------------------

    async def greeted(
        self, tenant_id: UUID, contact_id: UUID, year: int, channel: str, at: datetime
    ) -> bool:
        done = await self._session.execute(
            pg_insert(ContactGreetingRow)
            .values(
                tenant_id=tenant_id, contact_id=contact_id, year=year, channel=channel, sent_at=at
            )
            .on_conflict_do_nothing()
            .returning(ContactGreetingRow.contact_id)
        )
        return done.first() is not None

    async def greeting_sent(
        self, tenant_id: UUID, contact_id: UUID, year: int, message_id: UUID | None
    ) -> None:
        await self._session.execute(
            update(ContactGreetingRow)
            .where(
                ContactGreetingRow.tenant_id == tenant_id,
                ContactGreetingRow.contact_id == contact_id,
                ContactGreetingRow.year == year,
            )
            .values(message_id=message_id)
        )

    async def move(self, tenant_id: UUID, from_id: UUID, to_id: UUID) -> None:
        for table in (ContactAlertRow, ContactClinicalRow):
            await self._session.execute(
                update(table)
                .where(table.tenant_id == tenant_id, table.contact_id == from_id)
                .values(contact_id=to_id)
            )
