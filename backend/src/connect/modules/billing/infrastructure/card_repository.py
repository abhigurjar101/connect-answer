"""A card on file in the tenant's database: saved cards (the provider's token, never a
number), the patient's agreements, the arrangements, their charges and each try."""

from __future__ import annotations

import builtins
from collections.abc import Sequence
from datetime import datetime
from typing import cast, get_args
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.billing.domain.card_on_file import (
    AGREEMENT_KINDS,
    PAY_CHOICES,
    Agreement,
    AgreementKind,
    Arrangement,
    ArrangementStatus,
    AttemptOutcome,
    CardCharge,
    CardStatus,
    ChargeAttempt,
    ChargeKind,
    ChargeStatus,
    PayChoice,
    RentalStatus,
    SavedCard,
)
from connect.modules.billing.infrastructure.models import (
    CardArrangementRow,
    CardChargeAttemptRow,
    CardChargeRow,
    PaymentAgreementRow,
    SavedCardRow,
)

_KIND_ORDER = {"full": 0, "instalment": 1, "after_setup": 2, "rental": 3}


def _one[T: str](value: str, options: tuple[T, ...]) -> T:
    if value not in options:
        raise ValueError(f"unknown value in a card table: {value!r}")
    return cast(T, value)


_CARD_STATUSES = cast(tuple[CardStatus, ...], get_args(CardStatus))
_ARRANGEMENT_STATUSES = cast(tuple[ArrangementStatus, ...], get_args(ArrangementStatus))
_RENTAL_STATUSES = cast(tuple[RentalStatus, ...], get_args(RentalStatus))
_CHARGE_KINDS = cast(tuple[ChargeKind, ...], get_args(ChargeKind))
_CHARGE_STATUSES = cast(tuple[ChargeStatus, ...], get_args(ChargeStatus))
_OUTCOMES = cast(tuple[AttemptOutcome, ...], get_args(AttemptOutcome))


def _card(row: SavedCardRow) -> SavedCard:
    return SavedCard(
        id=row.id,
        tenant_id=row.tenant_id,
        contact_id=row.contact_id,
        provider=row.provider,
        token=row.token,
        created_at=row.created_at,
        brand=row.brand,
        last4=row.last4,
        exp_month=row.exp_month,
        exp_year=row.exp_year,
        status=_one(row.status, _CARD_STATUSES),
        removed_at=row.removed_at,
        removed_reason=row.removed_reason,
    )


def _agreement(row: PaymentAgreementRow) -> Agreement:
    kind: AgreementKind = _one(row.kind, AGREEMENT_KINDS)
    return Agreement(
        id=row.id,
        tenant_id=row.tenant_id,
        contact_id=row.contact_id,
        record_type=row.record_type,
        record_id=row.record_id,
        kind=kind,
        text=row.text,
        version=row.version,
        name=row.name,
        accepted_at=row.accepted_at,
        ip=row.ip,
        user_agent=row.user_agent,
        revoked_at=row.revoked_at,
    )


def _arrangement(row: CardArrangementRow) -> Arrangement:
    choice: PayChoice = _one(row.choice, PAY_CHOICES)
    return Arrangement(
        id=row.id,
        tenant_id=row.tenant_id,
        contact_id=row.contact_id,
        record_type=row.record_type,
        record_id=row.record_id,
        choice=choice,
        total_cents=row.total_cents,
        created_at=row.created_at,
        updated_at=row.updated_at,
        order_id=row.order_id,
        count=row.count,
        keep_card=row.keep_card,
        session_id=row.session_id,
        url=row.url,
        status=_one(row.status, _ARRANGEMENT_STATUSES),
        card_id=row.card_id,
        charge_agreement_id=row.charge_agreement_id,
        rental_agreement_id=row.rental_agreement_id,
        rental_month_cents=row.rental_month_cents,
        rental_status=_one(row.rental_status, _RENTAL_STATUSES),
        rental_next_on=row.rental_next_on,
        rental_months=row.rental_months,
        stop_reason=row.stop_reason,
    )


def _charge(row: CardChargeRow) -> CardCharge:
    return CardCharge(
        id=row.id,
        tenant_id=row.tenant_id,
        arrangement_id=row.arrangement_id,
        kind=_one(row.kind, _CHARGE_KINDS),
        number=row.number,
        amount_cents=row.amount_cents,
        due_on=row.due_on,
        status=_one(row.status, _CHARGE_STATUSES),
        tries=row.tries,
        next_try_on=row.next_try_on,
        payment_id=row.payment_id,
        last_code=row.last_code,
    )


def _attempt(row: CardChargeAttemptRow) -> ChargeAttempt:
    return ChargeAttempt(
        id=row.id,
        tenant_id=row.tenant_id,
        charge_id=row.charge_id,
        card_id=row.card_id,
        key=row.key,
        amount_cents=row.amount_cents,
        at=row.at,
        outcome=_one(row.outcome, _OUTCOMES),
        provider_ref=row.provider_ref,
        payment_id=row.payment_id,
        code=row.code,
        by_user=row.by_user,
    )


def _arrangement_values(a: Arrangement) -> dict[str, object]:
    return {
        "id": a.id,
        "tenant_id": a.tenant_id,
        "contact_id": a.contact_id,
        "record_type": a.record_type,
        "record_id": a.record_id,
        "order_id": a.order_id,
        "choice": a.choice,
        "total_cents": a.total_cents,
        "count": a.count,
        "keep_card": a.keep_card,
        "session_id": a.session_id,
        "url": a.url,
        "status": a.status,
        "card_id": a.card_id,
        "charge_agreement_id": a.charge_agreement_id,
        "rental_agreement_id": a.rental_agreement_id,
        "rental_month_cents": a.rental_month_cents,
        "rental_status": a.rental_status,
        "rental_next_on": a.rental_next_on,
        "rental_months": a.rental_months,
        "stop_reason": a.stop_reason,
        "created_at": a.created_at,
        "updated_at": a.updated_at,
    }


class SqlCardStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # ---- cards ---------------------------------------------------------------------

    async def add_card(self, card: SavedCard) -> None:
        self._session.add(
            SavedCardRow(
                id=card.id,
                tenant_id=card.tenant_id,
                contact_id=card.contact_id,
                provider=card.provider,
                token=card.token,
                brand=card.brand,
                last4=card.last4,
                exp_month=card.exp_month,
                exp_year=card.exp_year,
                status=card.status,
                created_at=card.created_at,
                removed_at=card.removed_at,
                removed_reason=card.removed_reason,
            )
        )
        await self._session.flush()

    async def get_card(self, tenant_id: UUID, card_id: UUID) -> SavedCard | None:
        row = await self._session.scalar(
            select(SavedCardRow)
            .where(SavedCardRow.tenant_id == tenant_id, SavedCardRow.id == card_id)
            .execution_options(populate_existing=True)
        )
        return _card(row) if row is not None else None

    async def save_card(self, card: SavedCard) -> None:
        await self._session.execute(
            update(SavedCardRow)
            .where(SavedCardRow.tenant_id == card.tenant_id, SavedCardRow.id == card.id)
            .values(
                status=card.status,
                removed_at=card.removed_at,
                removed_reason=card.removed_reason,
            )
        )

    async def cards(self, tenant_id: UUID, contact_id: UUID) -> builtins.list[SavedCard]:
        rows = await self._session.scalars(
            select(SavedCardRow)
            .where(SavedCardRow.tenant_id == tenant_id, SavedCardRow.contact_id == contact_id)
            .order_by(SavedCardRow.created_at.desc())
            .execution_options(populate_existing=True)
        )
        return [_card(row) for row in rows]

    # ---- agreements ----------------------------------------------------------------

    async def add_agreement(self, agreement: Agreement) -> None:
        self._session.add(
            PaymentAgreementRow(
                id=agreement.id,
                tenant_id=agreement.tenant_id,
                contact_id=agreement.contact_id,
                record_type=agreement.record_type,
                record_id=agreement.record_id,
                kind=agreement.kind,
                text=agreement.text,
                version=agreement.version,
                name=agreement.name,
                accepted_at=agreement.accepted_at,
                ip=agreement.ip,
                user_agent=agreement.user_agent,
                revoked_at=agreement.revoked_at,
            )
        )
        await self._session.flush()

    async def agreements(self, tenant_id: UUID, contact_id: UUID) -> builtins.list[Agreement]:
        rows = await self._session.scalars(
            select(PaymentAgreementRow)
            .where(
                PaymentAgreementRow.tenant_id == tenant_id,
                PaymentAgreementRow.contact_id == contact_id,
            )
            .order_by(PaymentAgreementRow.accepted_at.desc())
            .execution_options(populate_existing=True)
        )
        return [_agreement(row) for row in rows]

    async def revoke_agreement(self, tenant_id: UUID, agreement_id: UUID, at: datetime) -> None:
        await self._session.execute(
            update(PaymentAgreementRow)
            .where(
                PaymentAgreementRow.tenant_id == tenant_id,
                PaymentAgreementRow.id == agreement_id,
                PaymentAgreementRow.revoked_at.is_(None),
            )
            .values(revoked_at=at)
        )

    # ---- arrangements --------------------------------------------------------------

    async def arrangement_of(
        self, tenant_id: UUID, record_type: str, record_id: UUID
    ) -> Arrangement | None:
        row = await self._session.scalar(
            select(CardArrangementRow)
            .where(
                CardArrangementRow.tenant_id == tenant_id,
                CardArrangementRow.record_type == record_type,
                CardArrangementRow.record_id == record_id,
            )
            .execution_options(populate_existing=True)
        )
        return _arrangement(row) if row is not None else None

    async def lock_arrangement(self, tenant_id: UUID, arrangement_id: UUID) -> Arrangement | None:
        row = await self._session.scalar(
            select(CardArrangementRow)
            .where(
                CardArrangementRow.tenant_id == tenant_id,
                CardArrangementRow.id == arrangement_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return _arrangement(row) if row is not None else None

    async def save_arrangement(self, arrangement: Arrangement) -> None:
        values = _arrangement_values(arrangement)
        changing = {k: v for k, v in values.items() if k not in ("id", "tenant_id", "created_at")}
        await self._session.execute(
            insert(CardArrangementRow)
            .values(**values)
            .on_conflict_do_update(index_elements=["id"], set_=changing)
        )

    async def arrangements(self, tenant_id: UUID, contact_id: UUID) -> builtins.list[Arrangement]:
        rows = await self._session.scalars(
            select(CardArrangementRow)
            .where(
                CardArrangementRow.tenant_id == tenant_id,
                CardArrangementRow.contact_id == contact_id,
            )
            .order_by(CardArrangementRow.created_at.desc())
            .execution_options(populate_existing=True)
        )
        return [_arrangement(row) for row in rows]

    async def live_arrangements(self, tenant_id: UUID) -> builtins.list[Arrangement]:
        rows = await self._session.scalars(
            select(CardArrangementRow)
            .where(
                CardArrangementRow.tenant_id == tenant_id,
                CardArrangementRow.status == "active",
            )
            .order_by(CardArrangementRow.created_at)
            .execution_options(populate_existing=True)
        )
        return [_arrangement(row) for row in rows]

    # ---- charges and tries ---------------------------------------------------------

    async def add_charges(self, charges: Sequence[CardCharge]) -> None:
        self._session.add_all(
            CardChargeRow(
                id=c.id,
                tenant_id=c.tenant_id,
                arrangement_id=c.arrangement_id,
                kind=c.kind,
                number=c.number,
                amount_cents=c.amount_cents,
                due_on=c.due_on,
                status=c.status,
                tries=c.tries,
                next_try_on=c.next_try_on,
                payment_id=c.payment_id,
                last_code=c.last_code,
            )
            for c in charges
        )
        await self._session.flush()

    async def charges(self, tenant_id: UUID, arrangement_id: UUID) -> builtins.list[CardCharge]:
        rows = await self._session.scalars(
            select(CardChargeRow)
            .where(
                CardChargeRow.tenant_id == tenant_id,
                CardChargeRow.arrangement_id == arrangement_id,
            )
            .execution_options(populate_existing=True)
        )
        found = [_charge(row) for row in rows]
        return sorted(found, key=lambda c: (_KIND_ORDER.get(c.kind, 9), c.number))

    async def lock_charge(self, tenant_id: UUID, charge_id: UUID) -> CardCharge | None:
        row = await self._session.scalar(
            select(CardChargeRow)
            .where(CardChargeRow.tenant_id == tenant_id, CardChargeRow.id == charge_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return _charge(row) if row is not None else None

    async def save_charge(self, charge: CardCharge) -> None:
        await self._session.execute(
            update(CardChargeRow)
            .where(CardChargeRow.tenant_id == charge.tenant_id, CardChargeRow.id == charge.id)
            .values(
                due_on=charge.due_on,
                status=charge.status,
                tries=charge.tries,
                next_try_on=charge.next_try_on,
                payment_id=charge.payment_id,
                last_code=charge.last_code,
            )
        )

    async def add_attempt(self, attempt: ChargeAttempt) -> None:
        self._session.add(
            CardChargeAttemptRow(
                id=attempt.id,
                tenant_id=attempt.tenant_id,
                charge_id=attempt.charge_id,
                card_id=attempt.card_id,
                key=attempt.key,
                amount_cents=attempt.amount_cents,
                at=attempt.at,
                outcome=attempt.outcome,
                provider_ref=attempt.provider_ref,
                payment_id=attempt.payment_id,
                code=attempt.code,
                by_user=attempt.by_user,
            )
        )
        await self._session.flush()

    async def attempts(
        self, tenant_id: UUID, charge_ids: Sequence[UUID]
    ) -> builtins.list[ChargeAttempt]:
        if not charge_ids:
            return []
        rows = await self._session.scalars(
            select(CardChargeAttemptRow)
            .where(
                CardChargeAttemptRow.tenant_id == tenant_id,
                CardChargeAttemptRow.charge_id.in_(list(charge_ids)),
            )
            .order_by(CardChargeAttemptRow.at, CardChargeAttemptRow.id)
            .execution_options(populate_existing=True)
        )
        return [_attempt(row) for row in rows]
