"""Claim files, the clearinghouse setup, status answers, options and deposit reopenings in
the tenant's own database. A file's content is sealed, bound to its row."""

from __future__ import annotations

import builtins
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.billing.domain.edi import (
    BillingOptions,
    ClaimStatusRecord,
    ClearinghouseSetup,
    DepositReopening,
    EdiFileRecord,
    EdiFileStatus,
    choice_of,
)
from connect.modules.billing.domain.switches import BillingSwitches
from connect.modules.billing.infrastructure.edi_models import (
    BillingOptionsRow,
    ClaimStatusRow,
    DepositReopeningRow,
    EdiFileRow,
    EdiSetupRow,
)
from connect.platform.persistence.field_keys import field_cipher
from connect.platform.security.field_crypto import place


def _where(file_id: UUID) -> bytes:
    return place("billing_edi_files", "content_sealed", file_id)


def _status(value: str) -> EdiFileStatus:
    for status in ("ready", "uploaded", "processed", "failed", "kept"):
        if status == value:
            return status
    return "kept"


def _file(row: EdiFileRow) -> EdiFileRecord:
    return EdiFileRecord(
        id=row.id,
        tenant_id=row.tenant_id,
        direction="sent" if row.direction == "sent" else "received",
        kind=row.kind,
        name=row.name,
        status=_status(row.status),
        created_at=row.created_at,
        size=row.size,
        clearinghouse=row.clearinghouse,
        batch_id=row.batch_id,
        claim_ids=tuple(row.claim_ids or ()),
        control_number=row.control_number,
        summary=row.summary,
        by_user=row.by_user,
        processed_at=row.processed_at,
        uploaded_at=row.uploaded_at,
        uploaded_by=row.uploaded_by,
    )


def _claim_status(row: ClaimStatusRow) -> ClaimStatusRecord:
    return ClaimStatusRecord(
        id=row.id,
        tenant_id=row.tenant_id,
        claim_id=row.claim_id,
        category=row.category,
        status_code=row.status_code,
        at=row.at,
        source=row.source,
        payer_claim_number=row.payer_claim_number,
        paid_cents=row.paid_cents,
        message=row.message,
    )


class SqlEdiStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # ---- setup and options -----------------------------------------------------------

    async def setup(self, tenant_id: UUID) -> ClearinghouseSetup | None:
        row = await self._session.get(EdiSetupRow, tenant_id, populate_existing=True)
        if row is None:
            return None
        return ClearinghouseSetup(
            tenant_id=row.tenant_id,
            updated_at=row.updated_at,
            clearinghouse=choice_of(row.clearinghouse),
            submitter_id=row.submitter_id,
            submitter_name=row.submitter_name,
            contact_name=row.contact_name,
            contact_phone=row.contact_phone,
            receiver_id=row.receiver_id,
            receiver_name=row.receiver_name,
            usage="test" if row.usage == "test" else "production",
            status_requests=row.status_requests,
            status_after_days=row.status_after_days,
            validate_before_sending=row.validate_before_sending,
            updated_by=row.updated_by,
        )

    async def save_setup(self, setup: ClearinghouseSetup) -> None:
        values = {
            "tenant_id": setup.tenant_id,
            "clearinghouse": setup.clearinghouse,
            "submitter_id": setup.submitter_id,
            "submitter_name": setup.submitter_name,
            "contact_name": setup.contact_name,
            "contact_phone": setup.contact_phone,
            "receiver_id": setup.receiver_id,
            "receiver_name": setup.receiver_name,
            "usage": setup.usage,
            "status_requests": setup.status_requests,
            "status_after_days": setup.status_after_days,
            "validate_before_sending": setup.validate_before_sending,
            "updated_at": setup.updated_at,
            "updated_by": setup.updated_by,
        }
        await self._session.execute(
            insert(EdiSetupRow)
            .values(**values)
            .on_conflict_do_update(
                index_elements=["tenant_id"],
                set_={k: v for k, v in values.items() if k != "tenant_id"},
            )
        )

    async def options(self, tenant_id: UUID) -> BillingOptions | None:
        row = await self._session.get(BillingOptionsRow, tenant_id, populate_existing=True)
        if row is None:
            return None
        return BillingOptions(
            tenant_id=row.tenant_id,
            updated_at=row.updated_at,
            deposit_reopen=row.deposit_reopen,
            default_modifier=row.default_modifier,
            release_clean_claims=row.release_clean_claims,
            updated_by=row.updated_by,
        )

    async def default_modifier(self, tenant_id: UUID) -> str:
        """`PricingDefaults`: the organization's default modifier."""
        found = await self.options(tenant_id)
        return found.default_modifier if found else ""

    async def save_options(self, options: BillingOptions) -> None:
        values = {
            "tenant_id": options.tenant_id,
            "deposit_reopen": options.deposit_reopen,
            "default_modifier": options.default_modifier,
            "release_clean_claims": options.release_clean_claims,
            "updated_at": options.updated_at,
            "updated_by": options.updated_by,
        }
        await self._session.execute(
            insert(BillingOptionsRow)
            .values(**values)
            .on_conflict_do_update(
                index_elements=["tenant_id"],
                set_={k: v for k, v in values.items() if k != "tenant_id"},
            )
        )

    # ---- the safety switches (wave 3, t_0103) -----------------------------------------

    async def switches(self, tenant_id: UUID) -> BillingSwitches | None:
        """`SwitchReader`: the organization's billing safety switches."""
        row = await self._session.get(BillingOptionsRow, tenant_id, populate_existing=True)
        if row is None:
            return None
        return BillingSwitches(
            tenant_id=row.tenant_id,
            deductible_unknown=row.deductible_unknown,
            proof_before_claim=row.proof_before_claim,
            route_enforced=row.route_enforced,
            updated_at=row.switches_updated_at,
            updated_by=row.switches_updated_by,
        )

    async def save_switches(self, switches: BillingSwitches) -> None:
        """Only the switches change; an organization with no options row gets one with
        every option as its default."""
        values = {
            "deductible_unknown": switches.deductible_unknown,
            "proof_before_claim": switches.proof_before_claim,
            "route_enforced": switches.route_enforced,
            "switches_updated_at": switches.updated_at,
            "switches_updated_by": switches.updated_by,
        }
        await self._session.execute(
            insert(BillingOptionsRow)
            .values(
                tenant_id=switches.tenant_id,
                updated_at=switches.updated_at or datetime.now(UTC),
                updated_by=None,
                **values,
            )
            .on_conflict_do_update(index_elements=["tenant_id"], set_=values)
        )

    # ---- files -----------------------------------------------------------------------

    async def add_file(self, record: EdiFileRecord, content: str) -> None:
        cipher = await field_cipher(self._session)
        self._session.add(
            EdiFileRow(
                id=record.id,
                tenant_id=record.tenant_id,
                direction=record.direction,
                kind=record.kind,
                name=record.name,
                status=record.status,
                size=record.size,
                content_sealed=cipher.seal(content, _where(record.id)),
                clearinghouse=record.clearinghouse,
                batch_id=record.batch_id,
                claim_ids=list(record.claim_ids),
                control_number=record.control_number,
                summary=record.summary,
                by_user=record.by_user,
                created_at=record.created_at,
                processed_at=record.processed_at,
                uploaded_at=record.uploaded_at,
                uploaded_by=record.uploaded_by,
            )
        )
        await self._session.flush()

    async def save_file(self, record: EdiFileRecord) -> None:
        """Only what may move: the status, what reading it found, the batch, the upload."""
        await self._session.execute(
            update(EdiFileRow)
            .where(EdiFileRow.tenant_id == record.tenant_id, EdiFileRow.id == record.id)
            .values(
                status=record.status,
                summary=record.summary,
                batch_id=record.batch_id,
                processed_at=record.processed_at,
                uploaded_at=record.uploaded_at,
                uploaded_by=record.uploaded_by,
            )
        )

    async def file(self, tenant_id: UUID, file_id: UUID) -> EdiFileRecord | None:
        row = await self._session.get(EdiFileRow, file_id, populate_existing=True)
        if row is None or row.tenant_id != tenant_id:
            return None
        return _file(row)

    async def lock_file(self, tenant_id: UUID, file_id: UUID) -> EdiFileRecord | None:
        row = await self._session.scalar(
            select(EdiFileRow)
            .where(EdiFileRow.tenant_id == tenant_id, EdiFileRow.id == file_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return _file(row) if row is not None else None

    async def content(self, tenant_id: UUID, file_id: UUID) -> str | None:
        row = await self._session.get(EdiFileRow, file_id, populate_existing=True)
        if row is None or row.tenant_id != tenant_id:
            return None
        cipher = await field_cipher(self._session)
        return cipher.open(bytes(row.content_sealed), _where(row.id))

    async def received_named(self, tenant_id: UUID, clearinghouse: str, name: str) -> bool:
        found = await self._session.scalar(
            select(func.count())
            .select_from(EdiFileRow)
            .where(
                EdiFileRow.tenant_id == tenant_id,
                EdiFileRow.direction == "received",
                EdiFileRow.clearinghouse == clearinghouse,
                EdiFileRow.name == name,
            )
        )
        return bool(found)

    async def files(
        self,
        tenant_id: UUID,
        *,
        direction: str | None,
        status: str | None,
        limit: int,
        offset: int,
    ) -> tuple[builtins.list[EdiFileRecord], int]:
        where = [EdiFileRow.tenant_id == tenant_id]
        if direction:
            where.append(EdiFileRow.direction == direction)
        if status:
            where.append(EdiFileRow.status == status)
        total = await self._session.scalar(
            select(func.count()).select_from(EdiFileRow).where(*where)
        )
        rows = await self._session.scalars(
            select(EdiFileRow)
            .where(*where)
            .order_by(EdiFileRow.created_at.desc(), EdiFileRow.id)
            .limit(limit)
            .offset(offset)
            .execution_options(populate_existing=True)
        )
        return [_file(row) for row in rows], int(total or 0)

    async def claims_waiting_in_files(self, tenant_id: UUID) -> set[UUID]:
        """Claims in a claim file a person has not uploaded yet."""
        rows = await self._session.scalars(
            select(EdiFileRow.claim_ids).where(
                EdiFileRow.tenant_id == tenant_id,
                EdiFileRow.direction == "sent",
                EdiFileRow.status == "ready",
            )
        )
        found: set[UUID] = set()
        for ids in rows:
            found.update(ids or ())
        return found

    # ---- claim statuses --------------------------------------------------------------

    async def add_claim_status(self, record: ClaimStatusRecord) -> None:
        self._session.add(
            ClaimStatusRow(
                id=record.id,
                tenant_id=record.tenant_id,
                claim_id=record.claim_id,
                category=record.category,
                status_code=record.status_code,
                at=record.at,
                source=record.source,
                payer_claim_number=record.payer_claim_number,
                paid_cents=record.paid_cents,
                message=record.message,
            )
        )
        await self._session.flush()

    async def claim_statuses(
        self, tenant_id: UUID, claim_id: UUID
    ) -> builtins.list[ClaimStatusRecord]:
        rows = await self._session.scalars(
            select(ClaimStatusRow)
            .where(ClaimStatusRow.tenant_id == tenant_id, ClaimStatusRow.claim_id == claim_id)
            .order_by(ClaimStatusRow.at, ClaimStatusRow.id)
        )
        return [_claim_status(row) for row in rows]

    async def last_status_at(
        self, tenant_id: UUID, claim_ids: builtins.list[UUID]
    ) -> dict[UUID, datetime]:
        if not claim_ids:
            return {}
        rows = await self._session.execute(
            select(ClaimStatusRow.claim_id, func.max(ClaimStatusRow.at))
            .where(ClaimStatusRow.tenant_id == tenant_id, ClaimStatusRow.claim_id.in_(claim_ids))
            .group_by(ClaimStatusRow.claim_id)
        )
        return {claim_id: at for claim_id, at in rows.all()}

    # ---- deposits --------------------------------------------------------------------

    async def add_reopening(self, reopening: DepositReopening) -> None:
        self._session.add(
            DepositReopeningRow(
                id=reopening.id,
                tenant_id=reopening.tenant_id,
                deposit_id=reopening.deposit_id,
                reason=reopening.reason,
                by_user=reopening.by_user,
                at=reopening.at,
            )
        )
        await self._session.flush()

    async def reopenings(
        self, tenant_id: UUID, deposit_id: UUID
    ) -> builtins.list[DepositReopening]:
        rows = await self._session.scalars(
            select(DepositReopeningRow)
            .where(
                DepositReopeningRow.tenant_id == tenant_id,
                DepositReopeningRow.deposit_id == deposit_id,
            )
            .order_by(DepositReopeningRow.at)
        )
        return [
            DepositReopening(
                id=r.id,
                tenant_id=r.tenant_id,
                deposit_id=r.deposit_id,
                reason=r.reason,
                by_user=r.by_user,
                at=r.at,
            )
            for r in rows
        ]
