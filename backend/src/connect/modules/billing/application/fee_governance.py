"""Governing fee schedules and contracts (t_0107): the approval switch with its preview, a
second person's decision on a version that waits, contract precedence, and saved column
maps for the fee import.

Who may do it is decided by the route: `billing.settings.change` to switch approval or set
the precedence, `billing.pricing.change` to decide a version or keep a column map,
`billing.see` to look. Switching approval and setting the precedence are written to the
organization's audit log, as the check catalog's safety switches are. Nothing here changes a
price that is in use: a version that waits never prices until it is approved.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from uuid import UUID, uuid4

from connect.modules.billing.application.contracts import ContractStore
from connect.modules.billing.application.ports import GovernanceStore, PricingStore
from connect.modules.billing.domain.fee_governance import (
    ApprovalPreview,
    Governing,
    ImportMap,
    Precedence,
    PricingSettings,
    approval_preview,
    clean_import_map,
    decide,
    governing,
    precedence_of,
)
from connect.modules.billing.domain.pricing import FeeSchedule, FeeVersion
from connect.platform.audit import AuditLog, AuditRecord, DetailValue
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError
from connect.platform.common.time import utcnow

PREVIEW_DAYS = 90


@dataclass(frozen=True, slots=True)
class WaitingVersion:
    schedule: FeeSchedule
    version: FeeVersion


class FeeGovernanceService:
    def __init__(
        self,
        store: GovernanceStore,
        pricing: PricingStore,
        *,
        contracts: ContractStore | None = None,
        audit: AuditLog | None = None,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._store = store
        self._pricing = pricing
        self._contracts = contracts
        self._audit = audit
        self._now = now
        self._new_id = new_id

    async def settings(self, tenant_id: UUID) -> PricingSettings:
        return await self._store.settings(tenant_id) or PricingSettings(tenant_id)

    async def _record(self, by: UUID, action: str, target: str, **detail: DetailValue) -> None:
        if self._audit is not None:
            await self._audit.record(
                AuditRecord(
                    actor_kind="user",
                    actor_id=by,
                    action=action,
                    target_type="fee_schedules",
                    target_id=target,
                    detail=detail,
                )
            )

    # ---- the approval switch ------------------------------------------------------------

    async def _all_versions(self, tenant_id: UUID) -> tuple[list[FeeSchedule], list[FeeVersion]]:
        schedules = await self._pricing.all_schedules(tenant_id)
        versions = await self._pricing.versions_of(tenant_id, [s.id for s in schedules])
        return schedules, versions

    async def approval_preview(self, tenant_id: UUID, *, on: bool) -> ApprovalPreview:
        """What switching approval on (or off) would change. Reads only."""
        schedules, versions = await self._all_versions(tenant_id)
        return approval_preview(
            versions,
            schedules=len([s for s in schedules if s.active]),
            turning_on=on,
            since=self._now() - timedelta(days=PREVIEW_DAYS),
            days=PREVIEW_DAYS,
        )

    async def set_approval(
        self, tenant_id: UUID, by: UUID, *, on: bool, previewed: int | None
    ) -> PricingSettings:
        """Switch approval. Switching it on needs the preview's count of recent versions, so
        a person saw what would now wait; it is written to the audit log."""
        before = await self.settings(tenant_id)
        turning_on = on and not before.versions_need_approval
        if turning_on:
            if previewed is None:
                raise ValidationError("look at the preview of what would wait first")
            preview = await self.approval_preview(tenant_id, on=True)
            if preview.recent_versions != previewed:
                raise ConflictError("versions were saved since the preview: look at it again")
        saved = replace(before, versions_need_approval=on, updated_at=self._now(), updated_by=by)
        await self._store.save_settings(saved)
        await self._record(
            by,
            "billing.pricing.approval_switched",
            str(tenant_id),
            on=on,
            was=before.versions_need_approval,
            previewed=previewed,
        )
        return saved

    async def waiting(self, tenant_id: UUID) -> list[WaitingVersion]:
        schedules, versions = await self._all_versions(tenant_id)
        by_id = {s.id: s for s in schedules}
        found = [
            WaitingVersion(by_id[v.schedule_id], v)
            for v in versions
            if v.state == "waiting" and v.schedule_id in by_id
        ]
        found.sort(key=lambda w: w.version.created_at)
        return found

    async def decide(
        self,
        tenant_id: UUID,
        by: UUID,
        schedule_id: UUID,
        number: int,
        *,
        approve: bool,
        note: str = "",
    ) -> FeeVersion:
        """A second person approves or rejects a version that waits."""
        schedule = await self._pricing.lock_schedule(tenant_id, schedule_id)
        if schedule is None or schedule.tenant_id != tenant_id:
            raise NotFoundError("fee schedule not found")
        version = next(
            (v for v in await self._pricing.versions(tenant_id, schedule_id) if v.number == number),
            None,
        )
        if version is None:
            raise NotFoundError("version not found")
        decision = decide(version, by=by, at=self._now(), approve=approve, note=note)
        await self._pricing.add_decision(decision)
        await self._record(
            by,
            "billing.pricing.version_decided",
            str(version.id),
            decision=decision.decision,
            schedule=str(schedule_id),
            number=number,
        )
        return replace(
            version,
            decision=decision.decision,
            decided_by=by,
            decided_at=decision.decided_at,
            decision_note=decision.note,
        )

    # ---- contract precedence ------------------------------------------------------------

    async def set_precedence(self, tenant_id: UUID, by: UUID, precedence: str) -> PricingSettings:
        before = await self.settings(tenant_id)
        chosen: Precedence = precedence_of(precedence)
        saved = replace(before, contract_precedence=chosen, updated_at=self._now(), updated_by=by)
        await self._store.save_settings(saved)
        await self._record(
            by,
            "billing.contracts.precedence_set",
            str(tenant_id),
            precedence=chosen,
            was=before.contract_precedence,
        )
        return saved

    async def governing(
        self,
        tenant_id: UUID,
        *,
        payer_id: str,
        day: date,
        plan_id: str = "",
        billing_entity_id: str = "",
        branch_id: UUID | None = None,
        sees_rates: bool = False,
    ) -> Governing:
        """Which contract governs on a day, by the organization's precedence. Reads only."""
        if self._contracts is None:
            raise ValidationError("contracts are not connected")
        settings = await self.settings(tenant_id)
        found = governing(
            await self._contracts.contracts(tenant_id, payer_id=payer_id.strip()),
            payer_id=payer_id.strip(),
            day=day,
            precedence=settings.contract_precedence,
            plan_id=plan_id,
            billing_entity_id=billing_entity_id,
            branch_id=branch_id,
        )
        if sees_rates:
            return found
        return replace(
            found,
            in_force=tuple(c.masked() for c in found.in_force),
            governing=found.governing.masked() if found.governing else None,
        )

    # ---- column maps --------------------------------------------------------------------

    async def maps(self, tenant_id: UUID) -> list[ImportMap]:
        found = await self._store.maps(tenant_id)
        return sorted(found, key=lambda m: m.name.casefold())

    async def map(self, tenant_id: UUID, map_id: UUID) -> ImportMap:
        found = await self._store.map(tenant_id, map_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("column map not found")
        return found

    async def save_map(
        self,
        tenant_id: UUID,
        by: UUID,
        *,
        map_id: UUID | None,
        name: str,
        columns: Mapping[str, str],
    ) -> ImportMap:
        now = self._now()
        before = await self.map(tenant_id, map_id) if map_id else None
        cleaned = clean_import_map(
            ImportMap(
                id=before.id if before else self._new_id(),
                tenant_id=tenant_id,
                name=name,
                columns=dict(columns),
                created_at=before.created_at if before else now,
                created_by=before.created_by if before else by,
                updated_at=now,
                updated_by=by,
            )
        )
        await self._store.save_map(cleaned)
        return cleaned
