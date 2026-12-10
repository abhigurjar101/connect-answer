"""Charges, rentals, claims, their lines and history, and the ledger in the tenant's
database. A claim's diagnoses are sealed, bound to their claim. A ledger row is only ever
added; the database refuses changing one."""

from __future__ import annotations

import builtins
import json
from collections.abc import Sequence
from typing import Any, cast
from uuid import UUID

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.billing.domain.claims import (
    CLAIM_STATUSES,
    LEDGER_KINDS,
    LEVELS,
    SUBMIT_HOWS,
    BillingSettings,
    Charge,
    ChargeStatus,
    Claim,
    ClaimLine,
    ClaimMove,
    ClaimStatus,
    Frequency,
    LedgerKind,
    LedgerRow,
    Level,
    Party,
    Rental,
    RentalStatus,
    ScrubFinding,
    SubmitHow,
)
from connect.modules.billing.infrastructure.models import (
    BillingSettingsRow,
    ChargeRow,
    ClaimHistoryRow,
    ClaimLineRow,
    ClaimRow,
    CounterRow,
    LedgerEntryRow,
    PaymentRow,
    RentalRow,
)
from connect.modules.billing.infrastructure.pricing_repository import source_of
from connect.modules.billing.infrastructure.work_models import (
    BalanceReminderRow,
    FacilityLineRow,
    StatementDetailRow,
    StatementPrintRow,
    WriteOffItemRow,
)
from connect.platform.persistence.field_keys import field_cipher
from connect.platform.security.field_crypto import FieldCipher, place

CLAIM_SERIES = "CLM"


def _status(value: str) -> ClaimStatus:
    for status in CLAIM_STATUSES:
        if status == value:
            return status
    return "draft"


def _level(value: str) -> Level:
    for level in LEVELS:
        if level == value:
            return level
    return "P"


def _party(value: str) -> Party:
    return "patient" if value == "patient" else "insurance"


def _charge_status(value: str) -> ChargeStatus:
    return "billed" if value == "billed" else "void" if value == "void" else "open"


def _rental_status(value: str) -> RentalStatus:
    return "capped" if value == "capped" else "ended" if value == "ended" else "active"


def _frequency(value: str) -> Frequency:
    return "corrected" if value == "corrected" else "void" if value == "void" else "original"


def _how(value: str | None) -> SubmitHow | None:
    for how in SUBMIT_HOWS:
        if how == value:
            return how
    return None


def _kind(value: str) -> LedgerKind:
    for kind in LEDGER_KINDS:
        if kind == value:
            return kind
    raise ValueError(f"unknown ledger kind {value}")


def _charge(row: ChargeRow) -> Charge:
    return Charge(
        id=row.id,
        tenant_id=row.tenant_id,
        order_id=row.order_id,
        order_item_id=row.order_item_id,
        contact_id=row.contact_id,
        code=row.code,
        units=row.units,
        service_from=row.service_from,
        service_to=row.service_to,
        amount_cents=row.amount_cents,
        party=_party(row.party),
        created_at=row.created_at,
        status=_charge_status(row.status),
        modifiers=tuple(row.modifiers or ()),
        price_type=row.price_type,
        rental_month=row.rental_month,
        allowed_cents=row.allowed_cents,
        currency=row.currency,
        authorization_required=row.authorization_required,
        max_units=row.max_units,
        schedule_id=row.schedule_id,
        version_id=row.version_id,
        line_id=row.line_id,
        price_reason=row.price_reason,
        by_user=row.by_user,
        by_module=row.by_module,
        void_reason=row.void_reason,
        source=source_of(row.source),
        legacy_id=row.legacy_id,
    )


def _rental(row: RentalRow) -> Rental:
    return Rental(
        id=row.id,
        tenant_id=row.tenant_id,
        order_id=row.order_id,
        order_item_id=row.order_item_id,
        contact_id=row.contact_id,
        code=row.code,
        starts_on=row.starts_on,
        cap_months=row.cap_months,
        created_at=row.created_at,
        updated_at=row.updated_at,
        months_charged=row.months_charged,
        status=_rental_status(row.status),
        ends_on=row.ends_on,
        end_reason=row.end_reason,
    )


def _line(row: ClaimLineRow) -> ClaimLine:
    return ClaimLine(
        id=row.id,
        claim_id=row.claim_id,
        number=row.number,
        charge_id=row.charge_id,
        code=row.code,
        units=row.units,
        service_from=row.service_from,
        service_to=row.service_to,
        amount_cents=row.amount_cents,
        modifiers=tuple(row.modifiers or ()),
        rental_month=row.rental_month,
        authorization_id=row.authorization_id,
        authorization_number=row.authorization_number,
        diagnosis_pointers=tuple(row.diagnosis_pointers or ()),
        units_used=row.units_used,
    )


def _finding(data: dict[str, Any]) -> ScrubFinding:
    severity = "warning" if data.get("severity") == "warning" else "error"
    return ScrubFinding(
        key=str(data.get("key") or ""),
        label=str(data.get("label") or ""),
        severity=severity,
        detail=str(data.get("detail") or ""),
        line=cast(int | None, data.get("line")),
    )


def _where(claim_id: UUID) -> bytes:
    return place("billing_claims", "diagnoses_sealed", claim_id)


def _ledger(row: LedgerEntryRow) -> LedgerRow:
    return LedgerRow(
        id=row.id,
        tenant_id=row.tenant_id,
        posting_id=row.posting_id,
        at=row.at,
        kind=_kind(row.kind),
        party="facility" if row.party == "facility" else _party(row.party),
        contact_id=row.contact_id,
        charge_id=row.charge_id,
        amount_cents=row.amount_cents,
        currency=row.currency,
        claim_id=row.claim_id,
        claim_line_id=row.claim_line_id,
        reverses_id=row.reverses_id,
        remittance_id=row.remittance_id,
        remittance_line_id=row.remittance_line_id,
        payment_id=row.payment_id,
        refund_id=row.refund_id,
        group_code=row.group_code,
        reason_code=row.reason_code,
        note=row.note,
        by_user=row.by_user,
        by_module=row.by_module,
    )


def ledger_values(row: LedgerRow) -> dict[str, Any]:
    return {
        "id": row.id,
        "tenant_id": row.tenant_id,
        "posting_id": row.posting_id,
        "at": row.at,
        "kind": row.kind,
        "party": row.party,
        "contact_id": row.contact_id,
        "charge_id": row.charge_id,
        "claim_id": row.claim_id,
        "claim_line_id": row.claim_line_id,
        "amount_cents": row.amount_cents,
        "currency": row.currency,
        "reverses_id": row.reverses_id,
        "remittance_id": row.remittance_id,
        "remittance_line_id": row.remittance_line_id,
        "payment_id": row.payment_id,
        "refund_id": row.refund_id,
        "group_code": row.group_code,
        "reason_code": row.reason_code,
        "note": row.note,
        "by_user": row.by_user,
        "by_module": row.by_module,
    }


class SqlClaimStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def _cipher(self) -> FieldCipher:
        return await field_cipher(self._session)

    # ---- charges -------------------------------------------------------------------------

    async def add_charge(self, charge: Charge) -> bool:
        result = await self._session.execute(
            insert(ChargeRow)
            .values(
                id=charge.id,
                tenant_id=charge.tenant_id,
                order_id=charge.order_id,
                order_item_id=charge.order_item_id,
                contact_id=charge.contact_id,
                code=charge.code,
                modifiers=list(charge.modifiers),
                price_type=charge.price_type,
                units=charge.units,
                rental_month=charge.rental_month,
                service_from=charge.service_from,
                service_to=charge.service_to,
                amount_cents=charge.amount_cents,
                allowed_cents=charge.allowed_cents,
                currency=charge.currency,
                party=charge.party,
                status=charge.status,
                authorization_required=charge.authorization_required,
                max_units=charge.max_units,
                schedule_id=charge.schedule_id,
                version_id=charge.version_id,
                line_id=charge.line_id,
                price_reason=charge.price_reason,
                void_reason=charge.void_reason,
                created_at=charge.created_at,
                by_user=charge.by_user,
                by_module=charge.by_module,
                source=charge.source,
                legacy_id=charge.legacy_id,
            )
            .on_conflict_do_nothing(constraint="billing_charges_once")
            .returning(ChargeRow.id)
        )
        return result.scalar_one_or_none() is not None

    async def get_charge(self, tenant_id: UUID, charge_id: UUID) -> Charge | None:
        row = await self._session.scalar(
            select(ChargeRow)
            .where(ChargeRow.tenant_id == tenant_id, ChargeRow.id == charge_id)
            .execution_options(populate_existing=True)
        )
        return _charge(row) if row is not None else None

    async def lock_charges(
        self, tenant_id: UUID, charge_ids: Sequence[UUID]
    ) -> builtins.list[Charge]:
        if not charge_ids:
            return []
        rows = await self._session.scalars(
            select(ChargeRow)
            .where(ChargeRow.tenant_id == tenant_id, ChargeRow.id.in_(list(charge_ids)))
            .order_by(ChargeRow.service_from, ChargeRow.created_at, ChargeRow.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return [_charge(row) for row in rows]

    async def save_charge(self, charge: Charge) -> None:
        await self._session.execute(
            update(ChargeRow)
            .where(ChargeRow.tenant_id == charge.tenant_id, ChargeRow.id == charge.id)
            .values(status=charge.status, void_reason=charge.void_reason)
        )

    async def charges(
        self,
        tenant_id: UUID,
        *,
        order_id: UUID | None,
        contact_id: UUID | None,
        status: ChargeStatus | None,
        limit: int,
        offset: int,
    ) -> tuple[builtins.list[Charge], int]:
        query = select(ChargeRow).where(ChargeRow.tenant_id == tenant_id)
        if order_id is not None:
            query = query.where(ChargeRow.order_id == order_id)
        if contact_id is not None:
            query = query.where(ChargeRow.contact_id == contact_id)
        if status is not None:
            query = query.where(ChargeRow.status == status)
        total = await self._session.scalar(select(func.count()).select_from(query.subquery()))
        rows = await self._session.scalars(
            query.order_by(ChargeRow.service_from, ChargeRow.created_at, ChargeRow.id)
            .limit(limit)
            .offset(offset)
            .execution_options(populate_existing=True)
        )
        return [_charge(row) for row in rows], int(total or 0)

    # ---- rentals -------------------------------------------------------------------------

    async def rental_of_item(self, tenant_id: UUID, order_item_id: UUID) -> Rental | None:
        row = await self._session.scalar(
            select(RentalRow).where(
                RentalRow.tenant_id == tenant_id, RentalRow.order_item_id == order_item_id
            )
        )
        return _rental(row) if row is not None else None

    async def add_rental(self, rental: Rental) -> None:
        self._session.add(
            RentalRow(
                id=rental.id,
                tenant_id=rental.tenant_id,
                order_id=rental.order_id,
                order_item_id=rental.order_item_id,
                contact_id=rental.contact_id,
                code=rental.code,
                starts_on=rental.starts_on,
                cap_months=rental.cap_months,
                months_charged=rental.months_charged,
                status=rental.status,
                ends_on=rental.ends_on,
                end_reason=rental.end_reason,
                created_at=rental.created_at,
                updated_at=rental.updated_at,
            )
        )
        await self._session.flush()

    async def lock_rental(self, tenant_id: UUID, rental_id: UUID) -> Rental | None:
        row = await self._session.scalar(
            select(RentalRow)
            .where(RentalRow.tenant_id == tenant_id, RentalRow.id == rental_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return _rental(row) if row is not None else None

    async def save_rental(self, rental: Rental) -> None:
        await self._session.execute(
            update(RentalRow)
            .where(RentalRow.tenant_id == rental.tenant_id, RentalRow.id == rental.id)
            .values(
                months_charged=rental.months_charged,
                status=rental.status,
                ends_on=rental.ends_on,
                end_reason=rental.end_reason,
                updated_at=rental.updated_at,
            )
        )

    async def rentals(
        self,
        tenant_id: UUID,
        *,
        order_id: UUID | None,
        status: RentalStatus | None,
        limit: int,
        offset: int,
    ) -> tuple[builtins.list[Rental], int]:
        query = select(RentalRow).where(RentalRow.tenant_id == tenant_id)
        if order_id is not None:
            query = query.where(RentalRow.order_id == order_id)
        if status is not None:
            query = query.where(RentalRow.status == status)
        total = await self._session.scalar(select(func.count()).select_from(query.subquery()))
        rows = await self._session.scalars(
            query.order_by(RentalRow.starts_on, RentalRow.id)
            .limit(limit)
            .offset(offset)
            .execution_options(populate_existing=True)
        )
        return [_rental(row) for row in rows], int(total or 0)

    # ---- claims --------------------------------------------------------------------------

    async def next_number(self, tenant_id: UUID) -> str:
        value = await self._session.scalar(
            insert(CounterRow)
            .values(tenant_id=tenant_id, series=CLAIM_SERIES, next_value=2)
            .on_conflict_do_update(
                index_elements=["tenant_id", "series"],
                set_={"next_value": CounterRow.next_value + 1},
            )
            .returning(CounterRow.next_value)
        )
        return f"{CLAIM_SERIES}-{int(value or 2) - 1:06d}"

    def _claim(self, row: ClaimRow, cipher: FieldCipher) -> Claim:
        diagnoses: tuple[str, ...] = ()
        if row.diagnoses_sealed is not None:
            opened = json.loads(cipher.open(bytes(row.diagnoses_sealed), _where(row.id)))
            diagnoses = tuple(str(code) for code in cast(list[Any], opened))
        return Claim(
            id=row.id,
            tenant_id=row.tenant_id,
            number=row.number,
            contact_id=row.contact_id,
            order_id=row.order_id,
            status=_status(row.status),
            created_at=row.created_at,
            updated_at=row.updated_at,
            level=_level(row.level),
            payer_id=row.payer_id,
            policy_id=row.policy_id,
            frequency=_frequency(row.frequency),
            billing_branch_id=row.billing_branch_id,
            billing_name=row.billing_name,
            billing_npi=row.billing_npi,
            prescriber_name=row.prescriber_name,
            prescriber_npi=row.prescriber_npi,
            diagnoses=diagnoses,
            total_cents=row.total_cents,
            currency=row.currency,
            original_claim_id=row.original_claim_id,
            primary_claim_id=row.primary_claim_id,
            status_changed_at=row.status_changed_at,
            submitted_at=row.submitted_at,
            submitted_how=_how(row.submitted_how),
            submitted_by=row.submitted_by,
            queued_at=row.queued_at,
            payer_claim_number=row.payer_claim_number,
            scrubbed_at=row.scrubbed_at,
            findings=tuple(_finding(f) for f in cast(list[dict[str, Any]], row.findings)),
            created_by=row.created_by,
            by_module=row.by_module,
            source=source_of(row.source),
            legacy_id=row.legacy_id,
            referring_name=row.referring_name,
            referring_npi=row.referring_npi,
            contract_id=row.contract_id,
        )

    def _values(self, claim: Claim, cipher: FieldCipher) -> dict[str, Any]:
        return {
            "status": claim.status,
            "level": claim.level,
            "payer_id": claim.payer_id,
            "policy_id": claim.policy_id,
            "frequency": claim.frequency,
            "billing_branch_id": claim.billing_branch_id,
            "billing_name": claim.billing_name,
            "billing_npi": claim.billing_npi,
            "prescriber_name": claim.prescriber_name,
            "prescriber_npi": claim.prescriber_npi,
            "referring_name": claim.referring_name,
            "referring_npi": claim.referring_npi,
            "contract_id": claim.contract_id,
            "diagnoses_sealed": cipher.seal(json.dumps(list(claim.diagnoses)), _where(claim.id)),
            "total_cents": claim.total_cents,
            "currency": claim.currency,
            "original_claim_id": claim.original_claim_id,
            "primary_claim_id": claim.primary_claim_id,
            "status_changed_at": claim.status_changed_at,
            "submitted_at": claim.submitted_at,
            "submitted_how": claim.submitted_how,
            "submitted_by": claim.submitted_by,
            "queued_at": claim.queued_at,
            "payer_claim_number": claim.payer_claim_number,
            "scrubbed_at": claim.scrubbed_at,
            "findings": [
                {
                    "key": f.key,
                    "label": f.label,
                    "severity": f.severity,
                    "detail": f.detail,
                    "line": f.line,
                }
                for f in claim.findings
            ],
            "updated_at": claim.updated_at,
        }

    def _line_values(self, tenant_id: UUID, line: ClaimLine) -> dict[str, Any]:
        return {
            "id": line.id,
            "tenant_id": tenant_id,
            "claim_id": line.claim_id,
            "number": line.number,
            "charge_id": line.charge_id,
            "code": line.code,
            "modifiers": list(line.modifiers),
            "units": line.units,
            "service_from": line.service_from,
            "service_to": line.service_to,
            "rental_month": line.rental_month,
            "amount_cents": line.amount_cents,
            "authorization_id": line.authorization_id,
            "authorization_number": line.authorization_number,
            "diagnosis_pointers": list(line.diagnosis_pointers),
            "units_used": line.units_used,
        }

    async def add_claim(self, claim: Claim, lines: Sequence[ClaimLine]) -> None:
        cipher = await self._cipher()
        self._session.add(
            ClaimRow(
                id=claim.id,
                tenant_id=claim.tenant_id,
                number=claim.number,
                contact_id=claim.contact_id,
                order_id=claim.order_id,
                created_at=claim.created_at,
                created_by=claim.created_by,
                by_module=claim.by_module,
                source=claim.source,
                legacy_id=claim.legacy_id,
                **self._values(claim, cipher),
            )
        )
        await self._session.flush()
        self._session.add_all(
            ClaimLineRow(**self._line_values(claim.tenant_id, line)) for line in lines
        )
        await self._session.flush()

    async def get_claim(self, tenant_id: UUID, claim_id: UUID) -> Claim | None:
        row = await self._session.scalar(
            select(ClaimRow)
            .where(ClaimRow.tenant_id == tenant_id, ClaimRow.id == claim_id)
            .execution_options(populate_existing=True)
        )
        return self._claim(row, await self._cipher()) if row is not None else None

    async def lock_claim(self, tenant_id: UUID, claim_id: UUID) -> Claim | None:
        row = await self._session.scalar(
            select(ClaimRow)
            .where(ClaimRow.tenant_id == tenant_id, ClaimRow.id == claim_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return self._claim(row, await self._cipher()) if row is not None else None

    async def save_claim(self, claim: Claim) -> None:
        await self._session.execute(
            update(ClaimRow)
            .where(ClaimRow.tenant_id == claim.tenant_id, ClaimRow.id == claim.id)
            .values(**self._values(claim, await self._cipher()))
        )

    async def lines(self, tenant_id: UUID, claim_id: UUID) -> builtins.list[ClaimLine]:
        rows = await self._session.scalars(
            select(ClaimLineRow)
            .where(ClaimLineRow.tenant_id == tenant_id, ClaimLineRow.claim_id == claim_id)
            .order_by(ClaimLineRow.number)
            .execution_options(populate_existing=True)
        )
        return [_line(row) for row in rows]

    async def save_line(self, line: ClaimLine) -> None:
        values = self._line_values(UUID(int=0), line)
        for key in ("id", "tenant_id", "claim_id", "number", "charge_id"):
            values.pop(key)
        await self._session.execute(
            update(ClaimLineRow).where(ClaimLineRow.id == line.id).values(**values)
        )

    async def claims(
        self,
        tenant_id: UUID,
        *,
        status: ClaimStatus | None,
        contact_id: UUID | None,
        order_id: UUID | None,
        payer_id: str | None,
        limit: int,
        offset: int,
    ) -> tuple[builtins.list[Claim], int]:
        query = select(ClaimRow).where(ClaimRow.tenant_id == tenant_id)
        if status is not None:
            query = query.where(ClaimRow.status == status)
        if contact_id is not None:
            query = query.where(ClaimRow.contact_id == contact_id)
        if order_id is not None:
            query = query.where(ClaimRow.order_id == order_id)
        if payer_id is not None:
            query = query.where(ClaimRow.payer_id == payer_id)
        total = await self._session.scalar(select(func.count()).select_from(query.subquery()))
        rows = await self._session.scalars(
            query.order_by(ClaimRow.created_at.desc(), ClaimRow.number.desc())
            .limit(limit)
            .offset(offset)
            .execution_options(populate_existing=True)
        )
        cipher = await self._cipher()
        return [self._claim(row, cipher) for row in rows], int(total or 0)

    async def live_claims_of_charges(
        self, tenant_id: UUID, charge_ids: Sequence[UUID]
    ) -> builtins.list[tuple[Claim, ClaimLine]]:
        if not charge_ids:
            return []
        found = await self._session.execute(
            select(ClaimRow, ClaimLineRow)
            .join(ClaimLineRow, ClaimLineRow.claim_id == ClaimRow.id)
            .where(
                ClaimRow.tenant_id == tenant_id,
                ClaimLineRow.charge_id.in_(list(charge_ids)),
                ClaimRow.status.not_in(("void", "corrected")),
                ClaimRow.frequency != "void",
            )
            .execution_options(populate_existing=True)
        )
        cipher = await self._cipher()
        return [(self._claim(claim, cipher), _line(line)) for claim, line in found]

    async def secondaries(self, tenant_id: UUID, primary_claim_id: UUID) -> builtins.list[Claim]:
        rows = await self._session.scalars(
            select(ClaimRow).where(
                ClaimRow.tenant_id == tenant_id, ClaimRow.primary_claim_id == primary_claim_id
            )
        )
        cipher = await self._cipher()
        return [self._claim(row, cipher) for row in rows]

    async def claim_by_number(self, tenant_id: UUID, number: str) -> Claim | None:
        row = await self._session.scalar(
            select(ClaimRow)
            .where(ClaimRow.tenant_id == tenant_id, ClaimRow.number == number)
            .execution_options(populate_existing=True)
        )
        return self._claim(row, await self._cipher()) if row is not None else None

    async def claim_line(self, tenant_id: UUID, line_id: UUID) -> tuple[ClaimLine, Claim] | None:
        line = await self._session.scalar(
            select(ClaimLineRow)
            .where(ClaimLineRow.tenant_id == tenant_id, ClaimLineRow.id == line_id)
            .execution_options(populate_existing=True)
        )
        if line is None:
            return None
        claim = await self.get_claim(tenant_id, line.claim_id)
        return (_line(line), claim) if claim is not None else None

    async def replaced_by(self, tenant_id: UUID, claim_id: UUID) -> builtins.list[Claim]:
        rows = await self._session.scalars(
            select(ClaimRow).where(
                ClaimRow.tenant_id == tenant_id, ClaimRow.original_claim_id == claim_id
            )
        )
        cipher = await self._cipher()
        return [self._claim(row, cipher) for row in rows]

    async def live_claims_of_order(self, tenant_id: UUID, order_id: UUID) -> int:
        """How many claims of the order still bill (orders' reopen guard asks)."""
        found = await self._session.scalar(
            select(func.count())
            .select_from(ClaimRow)
            .where(
                ClaimRow.tenant_id == tenant_id,
                ClaimRow.order_id == order_id,
                ClaimRow.status.not_in(("void", "corrected")),
            )
        )
        return int(found or 0)

    async def repoint_contact(self, tenant_id: UUID, from_id: UUID, to_id: UUID) -> None:
        """A merged contact's charges, rentals, claims and payments now name the one kept,
        and so do the claim work and statement rows that hold a contact: write-off items,
        statement details and prints, facility invoice lines and balance reminders. Ledger
        rows keep the contact they were written for; a contact's balance follows its
        charges."""
        for model in (
            ChargeRow,
            RentalRow,
            ClaimRow,
            PaymentRow,
            WriteOffItemRow,
            StatementDetailRow,
            StatementPrintRow,
            FacilityLineRow,
            BalanceReminderRow,
        ):
            await self._session.execute(
                update(model)
                .where(model.tenant_id == tenant_id, model.contact_id == from_id)
                .values(contact_id=to_id)
            )

    async def add_move(self, move: ClaimMove) -> None:
        self._session.add(
            ClaimHistoryRow(
                id=move.id,
                tenant_id=move.tenant_id,
                claim_id=move.claim_id,
                from_status=move.from_status,
                to_status=move.to_status,
                at=move.at,
                by_user=move.by_user,
                by_module=move.by_module,
                reason=move.reason,
            )
        )
        await self._session.flush()

    async def moves(self, tenant_id: UUID, claim_id: UUID) -> builtins.list[ClaimMove]:
        rows = await self._session.scalars(
            select(ClaimHistoryRow)
            .where(ClaimHistoryRow.tenant_id == tenant_id, ClaimHistoryRow.claim_id == claim_id)
            .order_by(ClaimHistoryRow.seq)
        )
        return [
            ClaimMove(
                id=row.id,
                tenant_id=row.tenant_id,
                claim_id=row.claim_id,
                from_status=_status(row.from_status) if row.from_status else None,
                to_status=_status(row.to_status),
                at=row.at,
                by_user=row.by_user,
                by_module=row.by_module,
                reason=row.reason,
            )
            for row in rows
        ]

    # ---- the ledger ----------------------------------------------------------------------

    async def add_rows(self, rows: Sequence[LedgerRow]) -> None:
        if not rows:
            return
        await self._session.execute(insert(LedgerEntryRow), [ledger_values(r) for r in rows])

    async def rows(
        self,
        tenant_id: UUID,
        *,
        claim_id: UUID | None = None,
        charge_ids: Sequence[UUID] | None = None,
        contact_id: UUID | None = None,
    ) -> builtins.list[LedgerRow]:
        query = select(LedgerEntryRow).where(LedgerEntryRow.tenant_id == tenant_id)
        if claim_id is not None:
            query = query.where(LedgerEntryRow.claim_id == claim_id)
        if charge_ids is not None:
            query = query.where(LedgerEntryRow.charge_id.in_(list(charge_ids)))
        if contact_id is not None:
            query = query.where(
                or_(
                    LedgerEntryRow.charge_id.in_(
                        select(ChargeRow.id).where(
                            ChargeRow.tenant_id == tenant_id, ChargeRow.contact_id == contact_id
                        )
                    ),
                    and_(
                        LedgerEntryRow.charge_id.is_(None),
                        LedgerEntryRow.payment_id.in_(
                            select(PaymentRow.id).where(
                                PaymentRow.tenant_id == tenant_id,
                                PaymentRow.contact_id == contact_id,
                            )
                        ),
                    ),
                )
            )
        found = await self._session.scalars(query.order_by(LedgerEntryRow.seq))
        return [_ledger(row) for row in found]

    # ---- settings ------------------------------------------------------------------------

    async def settings(self, tenant_id: UUID) -> BillingSettings | None:
        row = await self._session.get(BillingSettingsRow, tenant_id, populate_existing=True)
        if row is None:
            return None
        return BillingSettings(
            tenant_id=row.tenant_id,
            updated_at=row.updated_at,
            rental_cap_months=row.rental_cap_months,
            scrub={str(k): str(v) for k, v in row.scrub.items()},
            updated_by=row.updated_by,
            scrub_words={str(k): str(v) for k, v in (row.scrub_words or {}).items()},
        )

    async def save_settings(self, settings: BillingSettings) -> None:
        values = {
            "rental_cap_months": settings.rental_cap_months,
            "scrub": dict(settings.scrub),
            "scrub_words": dict(settings.scrub_words),
            "updated_at": settings.updated_at,
            "updated_by": settings.updated_by,
        }
        await self._session.execute(
            insert(BillingSettingsRow)
            .values(tenant_id=settings.tenant_id, **values)
            .on_conflict_do_update(index_elements=["tenant_id"], set_=values)
        )
