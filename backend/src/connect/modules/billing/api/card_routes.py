"""A card on file over HTTP (decision P22, changed 30 November 2026): a patient's saved
cards (brand, last four, expiry: never a number or a token), what was set up with them,
each charge and each try, and the agreements accepted.

Looking needs `billing.see`. "Charge now", "Stop" and "Remove card" need
`billing.payments.post`. A refund of a card charge goes through the payment's own refund
route, as any other payment.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from connect.modules.billing.api.dependencies import BillingClient, get_billing
from connect.modules.billing.api.permissions import PAYMENTS, SEE
from connect.modules.billing.application.card_on_file import (
    ArrangementView,
    CardOnFileService,
)
from connect.modules.billing.domain.card_on_file import (
    Agreement,
    CardCharge,
    ChargeAttempt,
    SavedCard,
    stop_reason,
)
from connect.platform.common.errors import ServiceUnavailableError

router = APIRouter(prefix="/tenants/{tenant_id}/billing", tags=["billing-cards"])

Client = Annotated[BillingClient, Depends(get_billing)]


def _cards(client: BillingClient) -> CardOnFileService:
    if client.cards is None:
        raise ServiceUnavailableError("saved cards are not configured")
    return client.cards


class SavedCardModel(BaseModel):
    """What may be shown of a saved card. Never its number or its token."""

    id: UUID
    brand: str
    last4: str
    expiry: str
    """MM/YY, or empty when the provider did not say."""
    status: str
    created_at: datetime
    removed_at: datetime | None
    removed_reason: str

    @classmethod
    def of(cls, card: SavedCard) -> SavedCardModel:
        return cls(
            id=card.id,
            brand=card.brand,
            last4=card.last4,
            expiry=card.expiry,
            status=card.status,
            created_at=card.created_at,
            removed_at=card.removed_at,
            removed_reason=card.removed_reason,
        )


class CardChargeModel(BaseModel):
    id: UUID
    kind: str
    """`full`, `instalment`, `after_setup` or `rental` (a month of the rental)."""
    number: int
    amount_cents: int
    due_on: date | None
    """None: after setup, until the order is delivered."""
    status: str
    """`scheduled`, `paid`, `retrying`, `needs_person` or `cancelled`."""
    tries: int
    next_try_on: date | None
    payment_id: UUID | None
    last_code: str

    @classmethod
    def of(cls, charge: CardCharge) -> CardChargeModel:
        return cls(
            id=charge.id,
            kind=charge.kind,
            number=charge.number,
            amount_cents=charge.amount_cents,
            due_on=charge.due_on,
            status=charge.status,
            tries=charge.tries,
            next_try_on=charge.next_try_on,
            payment_id=charge.payment_id,
            last_code=charge.last_code,
        )


class CardArrangementModel(BaseModel):
    id: UUID
    record_type: str
    record_id: UUID
    order_id: UUID | None
    choice: str
    """`full`, `plan` or `after_setup`."""
    total_cents: int
    count: int
    keep_card: bool
    status: str
    """`waiting_card`, `active`, `completed` or `stopped`."""
    card_id: UUID | None
    rental_month_cents: int
    rental_status: str
    """The monthly rental's authorization: `none`, `active` or `stopped`."""
    rental_next_on: date | None
    rental_months: int
    stop_reason: str
    created_at: datetime
    charges: list[CardChargeModel]

    @classmethod
    def of(cls, view: ArrangementView) -> CardArrangementModel:
        a = view.arrangement
        return cls(
            id=a.id,
            record_type=a.record_type,
            record_id=a.record_id,
            order_id=a.order_id,
            choice=a.choice,
            total_cents=a.total_cents,
            count=a.count,
            keep_card=a.keep_card,
            status=a.status,
            card_id=a.card_id,
            rental_month_cents=a.rental_month_cents,
            rental_status=a.rental_status,
            rental_next_on=a.rental_next_on,
            rental_months=a.rental_months,
            stop_reason=a.stop_reason,
            created_at=a.created_at,
            charges=[CardChargeModel.of(c) for c in view.charges],
        )


class ChargeAttemptModel(BaseModel):
    id: UUID
    charge_id: UUID
    card_id: UUID
    amount_cents: int
    at: datetime
    outcome: str
    """`approved`, `declined` or `unknown` (looked up again before anything is resent)."""
    provider_ref: str
    payment_id: UUID | None
    code: str
    by_user: UUID | None

    @classmethod
    def of(cls, attempt: ChargeAttempt) -> ChargeAttemptModel:
        return cls(
            id=attempt.id,
            charge_id=attempt.charge_id,
            card_id=attempt.card_id,
            amount_cents=attempt.amount_cents,
            at=attempt.at,
            outcome=attempt.outcome,
            provider_ref=attempt.provider_ref,
            payment_id=attempt.payment_id,
            code=attempt.code,
            by_user=attempt.by_user,
        )


class AgreementModel(BaseModel):
    id: UUID
    kind: str
    text: str
    version: str
    name: str
    accepted_at: datetime
    revoked_at: datetime | None

    @classmethod
    def of(cls, agreement: Agreement) -> AgreementModel:
        return cls(
            id=agreement.id,
            kind=agreement.kind,
            text=agreement.text,
            version=agreement.version,
            name=agreement.name,
            accepted_at=agreement.accepted_at,
            revoked_at=agreement.revoked_at,
        )


class CardOverviewResponse(BaseModel):
    ready: bool
    """A payment provider that keeps cards is configured."""
    cards: list[SavedCardModel]
    arrangements: list[CardArrangementModel]
    attempts: list[ChargeAttemptModel]
    agreements: list[AgreementModel]


class CardStopBody(BaseModel):
    reason: str = Field(max_length=40)
    """`returned`, `revoked` (the patient withdrew the agreement), `order_cancelled` or
    `staff`."""


class CardRemoveBody(BaseModel):
    note: str = Field(default="", max_length=500)


class CardRemovedResponse(BaseModel):
    confirmed: bool
    """False: the provider did not confirm; the card is never charged here again, and is
    removed by hand at the provider."""


@router.get("/cards/{contact_id}", **SEE)
async def get_billing_cards(contact_id: UUID, client: Client) -> CardOverviewResponse:
    found = await _cards(client).overview(client.tenant_id, contact_id)
    return CardOverviewResponse(
        ready=found.ready,
        cards=[SavedCardModel.of(c) for c in found.cards],
        arrangements=[CardArrangementModel.of(a) for a in found.arrangements],
        attempts=[ChargeAttemptModel.of(a) for a in found.attempts],
        agreements=[AgreementModel.of(a) for a in found.agreements],
    )


@router.post("/card-charges/{charge_id}/charge", **PAYMENTS)
async def charge_billing_card_now(charge_id: UUID, client: Client) -> CardChargeModel:
    charge = await _cards(client).charge_now(client.tenant_id, client.user_id, charge_id)
    return CardChargeModel.of(charge)


@router.post("/card-arrangements/{arrangement_id}/stop", **PAYMENTS)
async def stop_billing_card_arrangement(
    arrangement_id: UUID, body: CardStopBody, client: Client
) -> CardArrangementModel:
    view = await _cards(client).stop(
        client.tenant_id, client.user_id, arrangement_id, reason=stop_reason(body.reason)
    )
    return CardArrangementModel.of(view)


@router.post("/saved-cards/{card_id}/remove", **PAYMENTS)
async def remove_billing_saved_card(
    card_id: UUID, body: CardRemoveBody, client: Client
) -> CardRemovedResponse:
    confirmed = await _cards(client).remove_card(
        client.tenant_id, client.user_id, card_id, note=body.note
    )
    return CardRemovedResponse(confirmed=confirmed)
