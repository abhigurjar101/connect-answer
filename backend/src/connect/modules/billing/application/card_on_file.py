"""A card on file: saving the patient's card on the provider's page, the charges agreed,
the job that charges them, and what a person does with them (decision P22, changed 30
November 2026).

The card is typed only on the payment provider's own page; we receive its token. Nothing
is set up before the patient accepted the agreement the choice needs. We schedule every
charge and charge the token ourselves with our own key: a charge is paid only on the
provider's own approval and recorded once per provider reference through the patient
account (`PatientAccountService.record_card_charge`). A refused charge is tried again on a
small policy, then raises a "Needs you" item. A charge with no clear answer is looked up by
its key before anything is sent again. Nothing charges in Shadow, or when no provider that
keeps cards is configured. Refunds go through the patient account's one refund path.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime
from uuid import UUID, uuid4

import structlog

from connect.integrations.ports import OutsideSystemError, StoredCardPort, TokenCharge
from connect.modules.billing.application.payments import PatientAccountService
from connect.modules.billing.application.ports import (
    CardRules,
    CardStore,
    ClaimStore,
    Orders,
    Receipts,
    WorkQueue,
)
from connect.modules.billing.domain.card_on_file import (
    PATIENT_ONLY,
    STOP_WORDS,
    Agreement,
    AgreementIn,
    AgreementKind,
    Arrangement,
    CardCharge,
    ChargeAttempt,
    PayChoice,
    SavedCard,
    StopReason,
    after_refusal,
    after_unknown,
    charge_key,
    charge_words,
    check_agreements,
    clean_last4,
    clean_token,
    first_charges,
    is_due,
    patient_may_stop,
    receipt_text,
    rental_starts,
    split,
    stopped_text,
)
from connect.modules.billing.domain.claims import add_months
from connect.modules.billing.domain.money import clean_cents, words
from connect.modules.billing.domain.pricing import clean_note
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError
from connect.platform.common.time import utcnow

_log = structlog.get_logger()

ARRANGEMENT_RECORD = "billing_card_arrangement"
CHARGE_FAILED = "billing_card_charge_failed"
CARD_REMOVED = "billing_card_removed"
PATIENT_STOPPED = "billing_card_patient_stopped"
"""The kinds of "Needs you" item a card on file raises."""


@dataclass(frozen=True, slots=True)
class ArrangementView:
    arrangement: Arrangement
    charges: tuple[CardCharge, ...]
    card: SavedCard | None


@dataclass(frozen=True, slots=True)
class CardOverview:
    """A contact's saved cards, what was set up, and every try at charging."""

    cards: tuple[SavedCard, ...]
    arrangements: tuple[ArrangementView, ...]
    attempts: tuple[ChargeAttempt, ...]
    agreements: tuple[Agreement, ...]
    ready: bool
    """A provider that keeps cards is configured."""


class CardOnFileService:
    def __init__(
        self,
        store: CardStore,
        accounts: PatientAccountService,
        claims: ClaimStore,
        *,
        cards: StoredCardPort | None,
        provider_name: str = "",
        rules: CardRules | None = None,
        orders: Orders | None = None,
        receipts: Receipts | None = None,
        work: WorkQueue | None = None,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._store = store
        self._accounts = accounts
        self._claims = claims
        self._cards = cards
        self._provider_name = provider_name
        self._rules = rules
        self._orders = orders
        self._receipts = receipts
        self._work = work
        self._now = now
        self._new_id = new_id

    @property
    def ready(self) -> bool:
        return self._cards is not None

    def _today(self) -> date:
        return self._now().date()

    def _port(self) -> StoredCardPort:
        if self._cards is None:
            raise ValidationError("Saving a card is not set up. The office takes payment at setup.")
        return self._cards

    async def _may_charge(self, tenant_id: UUID) -> bool:
        return self._cards is not None and (
            self._rules is not None and await self._rules.may_charge(tenant_id)
        )

    # ---- the patient's choice ------------------------------------------------------

    async def arrangement_of(
        self, tenant_id: UUID, record_type: str, record_id: UUID
    ) -> ArrangementView | None:
        found = await self._store.arrangement_of(tenant_id, record_type, record_id)
        return await self._view(found) if found is not None else None

    async def _view(self, arrangement: Arrangement) -> ArrangementView:
        card = (
            await self._store.get_card(arrangement.tenant_id, arrangement.card_id)
            if arrangement.card_id
            else None
        )
        charges = await self._store.charges(arrangement.tenant_id, arrangement.id)
        return ArrangementView(arrangement, tuple(charges), card)

    async def start(
        self,
        tenant_id: UUID,
        *,
        contact_id: UUID,
        record_type: str,
        record_id: UUID,
        order_id: UUID | None,
        choice: PayChoice,
        keep_card: bool,
        total_cents: int,
        count: int,
        rental_month_cents: int,
        agreements: Sequence[AgreementIn],
        description: str,
        return_url: str,
    ) -> ArrangementView:
        """Keep the patient's agreements, then make the provider's page where the card is
        saved. Nothing is charged here."""
        port = self._port()
        if not await self._may_charge(tenant_id):
            raise ValidationError("Saving a card is not set up. The office takes payment at setup.")
        accepted = check_agreements(choice, keep_card, tuple(agreements))
        total = clean_cents(total_cents, "the amount", allow_zero=choice == "after_setup")
        if choice == "plan":
            split(total, count)
        rental = clean_cents(rental_month_cents, "the monthly amount") if keep_card else 0
        if keep_card and rental <= 0:
            raise ValidationError("there is no monthly rental to keep the card for")
        if total <= 0 and rental <= 0:
            raise ValidationError("there is nothing to charge")
        known = await self._store.arrangement_of(tenant_id, record_type, record_id)
        if known is not None and known.status != "waiting_card":
            raise ConflictError("payment is already set up for this order; call the office")
        now = self._now()
        kept: dict[AgreementKind, UUID] = {}
        for one in accepted:
            agreement = Agreement(
                id=self._new_id(),
                tenant_id=tenant_id,
                contact_id=contact_id,
                record_type=record_type,
                record_id=record_id,
                kind=one.kind,
                text=one.text,
                version=one.version,
                name=one.name,
                accepted_at=now,
                ip=one.ip,
                user_agent=one.user_agent,
            )
            await self._store.add_agreement(agreement)
            kept[one.kind] = agreement.id
        arrangement_id = known.id if known is not None else self._new_id()
        try:
            session = await asyncio.to_thread(
                lambda: port.create_card_session(
                    description=description[:100],
                    return_url=return_url,
                    idempotency_key=f"card:{tenant_id}:{record_id}:{arrangement_id}:{choice}",
                )
            )
        except OutsideSystemError as error:
            raise ValidationError(
                "Saving a card is not working now. Please try again later."
            ) from (error)
        arrangement = Arrangement(
            id=arrangement_id,
            tenant_id=tenant_id,
            contact_id=contact_id,
            record_type=record_type,
            record_id=record_id,
            choice=choice,
            total_cents=total,
            created_at=known.created_at if known is not None else now,
            updated_at=now,
            order_id=order_id,
            count=count if choice == "plan" else 1,
            keep_card=keep_card,
            session_id=session.id,
            url=session.url,
            charge_agreement_id=kept.get("plan") or kept.get("after_setup"),
            rental_agreement_id=kept.get("rental"),
            rental_month_cents=rental,
        )
        await self._store.save_arrangement(arrangement)
        return await self._view(arrangement)

    async def settle(
        self, tenant_id: UUID, record_type: str, record_id: UUID
    ) -> ArrangementView | None:
        """Ask the provider whether the card was saved. Once it was: keep the token alone,
        set up the charges, and charge what is due today."""
        found = await self._store.arrangement_of(tenant_id, record_type, record_id)
        if found is None:
            return None
        arrangement = await self._store.lock_arrangement(tenant_id, found.id)
        if arrangement is None or arrangement.status != "waiting_card" or self._cards is None:
            return await self._view(arrangement or found)
        port = self._cards
        try:
            token = await asyncio.to_thread(port.saved_card, arrangement.session_id)
        except OutsideSystemError:
            return await self._view(arrangement)
        if token is None:
            return await self._view(arrangement)
        now = self._now()
        card = SavedCard(
            id=self._new_id(),
            tenant_id=tenant_id,
            contact_id=arrangement.contact_id,
            provider=self._provider_name,
            token=clean_token(token.token),
            created_at=now,
            brand=" ".join(token.brand.split())[:20],
            last4=clean_last4(token.last4),
            exp_month=token.exp_month if 1 <= token.exp_month <= 12 else 0,
            exp_year=token.exp_year if token.exp_year >= 2000 else 0,
        )
        await self._store.add_card(card)
        today = self._today()
        charges = first_charges(arrangement, today, [self._new_id() for _ in range(12)])
        await self._store.add_charges(charges)
        arrangement = replace(
            arrangement,
            status="active",
            card_id=card.id,
            updated_at=now,
            rental_status="active" if arrangement.keep_card else "none",
            # After setup, the rental's months start from the delivery.
            rental_next_on=(
                rental_starts(today)
                if arrangement.keep_card and arrangement.choice != "after_setup"
                else None
            ),
        )
        await self._store.save_arrangement(arrangement)
        if await self._may_charge(tenant_id):
            for charge in charges:
                if is_due(charge, today):
                    await self._charge(arrangement, charge, card, by=None)
        return await self._view(await self._fresh(arrangement))

    async def _fresh(self, arrangement: Arrangement) -> Arrangement:
        found = await self._store.lock_arrangement(arrangement.tenant_id, arrangement.id)
        return found or arrangement

    # ---- charging ------------------------------------------------------------------

    async def _charge(
        self, arrangement: Arrangement, charge: CardCharge, card: SavedCard, *, by: UUID | None
    ) -> CardCharge:
        """One try at a charge. Approved: recorded from the provider's answer, with a
        receipt. Refused: tried again later, then a person's. Unknown: looked up by the same
        key next time."""
        port = self._port()
        tenant_id = arrangement.tenant_id
        tries = await self._store.attempts(tenant_id, [charge.id])
        last = tries[-1] if tries else None
        today = self._today()
        if last is not None and last.outcome == "unknown":
            key = last.key
            try:
                answer = await asyncio.to_thread(
                    lambda: port.charge_result(
                        idempotency_key=key, amount_cents=charge.amount_cents
                    )
                )
            except OutsideSystemError:
                answer = TokenCharge("unknown", code="no_answer")
            if answer.state == "unknown":
                answer = await self._send(port, card, charge, key)
        else:
            key = charge_key(charge, len(tries) + 1)
            answer = await self._send(port, card, charge, key)
        payment_id: UUID | None = None
        if answer.state == "approved" and answer.amount_cents != charge.amount_cents:
            # Never record an amount we cannot be sure of: a person looks.
            answer = TokenCharge("unknown", answer.provider_ref, code="amount_unclear")
        if answer.state == "approved":
            payment = await self._accounts.record_card_charge(
                tenant_id,
                arrangement.contact_id,
                provider_ref=answer.provider_ref,
                amount_cents=answer.amount_cents,
                note=charge_words(charge, arrangement.count),
            )
            payment_id = payment.id
            saved = replace(
                charge, status="paid", payment_id=payment.id, next_try_on=None, last_code=""
            )
        elif answer.state == "declined":
            refused = charge.tries + 1
            again = after_refusal(refused, today)
            saved = replace(
                charge,
                tries=refused,
                status="retrying" if again else "needs_person",
                next_try_on=again,
                last_code=answer.code[:40],
            )
            if again is None:
                await self._raise(
                    arrangement,
                    CHARGE_FAILED,
                    "A saved card was refused three times: contact the patient.",
                    {"charge": str(charge.id), "number": str(charge.number)},
                )
        else:
            saved = replace(
                charge,
                status="retrying",
                next_try_on=after_unknown(today),
                last_code=(answer.code or "unknown")[:40],
            )
        await self._store.add_attempt(
            ChargeAttempt(
                id=self._new_id(),
                tenant_id=tenant_id,
                charge_id=charge.id,
                card_id=card.id,
                key=key,
                amount_cents=charge.amount_cents,
                at=self._now(),
                outcome=answer.state,
                provider_ref=answer.provider_ref,
                payment_id=payment_id,
                code=answer.code[:40],
                by_user=by,
            )
        )
        await self._store.save_charge(saved)
        if saved.status == "paid":
            await self._receipt(arrangement, saved, card, answer.provider_ref)
            await self._after_paid(arrangement, saved)
        return saved

    async def _send(
        self, port: StoredCardPort, card: SavedCard, charge: CardCharge, key: str
    ) -> TokenCharge:
        try:
            return await asyncio.to_thread(
                lambda: port.charge_token(
                    token=card.token,
                    amount_cents=charge.amount_cents,
                    description="Payment",
                    idempotency_key=key,
                )
            )
        except OutsideSystemError:
            return TokenCharge("unknown", code="no_answer")

    async def _receipt(
        self, arrangement: Arrangement, charge: CardCharge, card: SavedCard, reference: str
    ) -> None:
        if self._receipts is None:
            return
        practice, phone = (
            await self._rules.sender(arrangement.tenant_id) if self._rules else ("", "")
        )
        text = receipt_text(
            practice=practice,
            amount_cents=charge.amount_cents,
            on=self._today(),
            last4=card.last4,
            reference=reference,
            what=charge_words(charge, arrangement.count),
            callback_phone=phone,
        )
        try:
            await self._receipts.send(
                arrangement.tenant_id,
                arrangement.contact_id,
                charge.id,
                text,
                key=f"billing:card-receipt:{charge.id}",
            )
        except Exception as error:  # A receipt that could not go never undoes a payment.
            _log.warning("billing.card_receipt_failed", error=type(error).__name__)

    async def _after_paid(self, arrangement: Arrangement, charge: CardCharge) -> None:
        await self._complete_if_done(arrangement)

    async def _complete_if_done(self, arrangement: Arrangement) -> None:
        fresh = await self._fresh(arrangement)
        if fresh.status != "active" or fresh.rental_status == "active":
            return
        charges = await self._store.charges(fresh.tenant_id, fresh.id)
        if all(c.status in ("paid", "cancelled") for c in charges):
            await self._store.save_arrangement(
                replace(fresh, status="completed", updated_at=self._now())
            )

    async def _raise(
        self, arrangement: Arrangement, kind: str, summary: str, details: dict[str, str]
    ) -> None:
        if self._work is None:
            return
        await self._work.raise_item(
            arrangement.tenant_id,
            kind=kind,
            record_type=ARRANGEMENT_RECORD,
            record_id=arrangement.id,
            summary=summary,
            details=details,
        )

    # ---- the job -------------------------------------------------------------------

    async def run_due(self, tenant_id: UUID) -> int:
        """Charge what is due: plan payments, the charge after setup once the order is
        delivered, and each rental month until it stops. Returns how many tries were made.
        Nothing in Shadow, nothing without a provider that keeps cards."""
        if not await self._may_charge(tenant_id):
            return 0
        tried = 0
        today = self._today()
        for found in await self._store.live_arrangements(tenant_id):
            arrangement = await self._store.lock_arrangement(tenant_id, found.id)
            if arrangement is None or arrangement.status != "active":
                continue
            arrangement = await self._follow_order(arrangement, today)
            if arrangement.status != "active" or arrangement.card_id is None:
                continue
            card = await self._store.get_card(tenant_id, arrangement.card_id)
            if card is None or card.status != "active":
                continue
            arrangement = await self._next_rental_month(arrangement, today)
            for charge in await self._store.charges(tenant_id, arrangement.id):
                if is_due(charge, today):
                    await self._charge(arrangement, charge, card, by=None)
                    tried += 1
            await self._complete_if_done(arrangement)
        return tried

    async def _follow_order(self, arrangement: Arrangement, today: date) -> Arrangement:
        """The order decides the day after setup, and whether the rental goes on."""
        if self._orders is None or arrangement.order_id is None:
            return arrangement
        order = await self._orders.order(arrangement.tenant_id, arrangement.order_id)
        if order is None:
            return arrangement
        if order.cancelled:
            await self._stop(arrangement, "order_cancelled", by=None, everything=True)
            return await self._fresh(arrangement)
        if order.delivered_on is not None:
            for charge in await self._store.charges(arrangement.tenant_id, arrangement.id):
                if charge.kind == "after_setup" and charge.due_on is None:
                    await self._store.save_charge(replace(charge, due_on=order.delivered_on))
            if arrangement.rental_status == "active" and arrangement.rental_next_on is None:
                # After setup, the rental's months start from the delivery.
                arrangement = replace(
                    arrangement,
                    rental_next_on=add_months(order.delivered_on, 1),
                    updated_at=self._now(),
                )
                await self._store.save_arrangement(arrangement)
        if arrangement.rental_status == "active":
            for line in order.items:
                rental = await self._claims.rental_of_item(arrangement.tenant_id, line.id)
                if rental is not None and rental.status in ("ended", "capped"):
                    reason: StopReason = "returned" if rental.status == "ended" else "capped"
                    await self._stop(arrangement, reason, by=None, everything=False)
                    return await self._fresh(arrangement)
        return arrangement

    async def _next_rental_month(self, arrangement: Arrangement, today: date) -> Arrangement:
        """A rental month comes due: its charge is made, once, on its day."""
        if (
            arrangement.rental_status != "active"
            or arrangement.rental_next_on is None
            or arrangement.rental_next_on > today
        ):
            return arrangement
        month = arrangement.rental_months + 2  # month 1 was in the share
        await self._store.add_charges(
            [
                CardCharge(
                    id=self._new_id(),
                    tenant_id=arrangement.tenant_id,
                    arrangement_id=arrangement.id,
                    kind="rental",
                    number=month,
                    amount_cents=arrangement.rental_month_cents,
                    due_on=arrangement.rental_next_on,
                )
            ]
        )
        moved = replace(
            arrangement,
            rental_months=arrangement.rental_months + 1,
            rental_next_on=add_months(arrangement.rental_next_on, 1),
            updated_at=self._now(),
        )
        await self._store.save_arrangement(moved)
        return moved

    # ---- what a person does --------------------------------------------------------

    async def overview(self, tenant_id: UUID, contact_id: UUID) -> CardOverview:
        arrangements = [
            await self._view(a) for a in await self._store.arrangements(tenant_id, contact_id)
        ]
        charge_ids = [c.id for view in arrangements for c in view.charges]
        return CardOverview(
            cards=tuple(await self._store.cards(tenant_id, contact_id)),
            arrangements=tuple(arrangements),
            attempts=tuple(await self._store.attempts(tenant_id, charge_ids)),
            agreements=tuple(await self._store.agreements(tenant_id, contact_id)),
            ready=self.ready,
        )

    async def charge_now(self, tenant_id: UUID, by: UUID, charge_id: UUID) -> CardCharge:
        """A person charges one charge now: one not paid or cancelled, on an active card.
        A person's press is allowed in Shadow (the Intake employee charges nothing there)."""
        charge = await self._store.lock_charge(tenant_id, charge_id)
        if charge is None:
            raise NotFoundError("charge not found")
        if charge.status in ("paid", "cancelled"):
            raise ConflictError("this charge is paid or cancelled")
        arrangement = await self._store.lock_arrangement(tenant_id, charge.arrangement_id)
        if arrangement is None or arrangement.card_id is None:
            raise ConflictError("no card is saved for this charge")
        card = await self._store.get_card(tenant_id, arrangement.card_id)
        if card is None or card.status != "active":
            raise ConflictError("the card was removed: ask the patient to pay another way")
        if charge.due_on is None:
            charge = replace(charge, due_on=self._today())
        if charge.status == "needs_person":
            charge = replace(charge, status="retrying")
        return await self._charge(arrangement, charge, card, by=by)

    async def stop(
        self, tenant_id: UUID, by: UUID, arrangement_id: UUID, *, reason: StopReason
    ) -> ArrangementView:
        """Stop the charges still to come. What is owed stays on the account."""
        arrangement = await self._store.lock_arrangement(tenant_id, arrangement_id)
        if arrangement is None:
            raise NotFoundError("arrangement not found")
        if arrangement.status in ("completed", "stopped"):
            raise ConflictError("nothing is left to stop")
        everything = reason not in ("returned", "capped")
        await self._stop(arrangement, reason, by=by, everything=everything)
        return await self._view(await self._fresh(arrangement))

    async def _stop(
        self, arrangement: Arrangement, reason: StopReason, *, by: UUID | None, everything: bool
    ) -> None:
        """`everything`: every charge still to come; otherwise the monthly rental only."""
        now = self._now()
        for charge in await self._store.charges(arrangement.tenant_id, arrangement.id):
            if charge.status in ("paid", "cancelled"):
                continue
            if everything or charge.kind == "rental":
                await self._store.save_charge(replace(charge, status="cancelled"))
        if reason == "revoked" or reason in PATIENT_ONLY:
            for agreement_id in (arrangement.charge_agreement_id, arrangement.rental_agreement_id):
                if agreement_id is not None:
                    await self._store.revoke_agreement(arrangement.tenant_id, agreement_id, now)
        stopped = replace(
            arrangement,
            rental_status="stopped" if arrangement.rental_status == "active" else "none",
            status="stopped" if everything else arrangement.status,
            stop_reason=STOP_WORDS[reason],
            updated_at=now,
        )
        await self._store.save_arrangement(stopped)
        _log.info("billing.card_arrangement_stopped", reason=reason, by_person=by is not None)
        if not everything:
            await self._complete_if_done(stopped)

    async def stop_by_patient(
        self, tenant_id: UUID, record_type: str, record_id: UUID
    ) -> ArrangementView:
        """The patient stopped every future charge from the link (decision P31). The caller
        has proven who the patient is. The arrangement stops, its agreements are marked
        revoked (only `revoked_at` changes), the saved card is removed at the provider when
        nothing else active uses it, a person is asked to follow up on the equipment or the
        balance, and the patient gets a confirmation with no clinical detail (consent
        rules apply). What is owed stays on the account."""
        found = await self._store.arrangement_of(tenant_id, record_type, record_id)
        arrangement = (
            await self._store.lock_arrangement(tenant_id, found.id) if found is not None else None
        )
        if arrangement is None or not patient_may_stop(arrangement):
            raise ConflictError("there are no future card charges to stop")
        rental = arrangement.rental_status == "active"
        left = sum(
            c.amount_cents
            for c in await self._store.charges(tenant_id, arrangement.id)
            if c.status not in ("paid", "cancelled")
        )
        await self._stop(arrangement, "patient_revoked", by=None, everything=True)
        card = (
            await self._store.get_card(tenant_id, arrangement.card_id)
            if arrangement.card_id
            else None
        )
        if card is not None and card.status == "active" and self._cards is not None:
            others = [
                a
                for a in await self._store.arrangements(tenant_id, card.contact_id)
                if a.id != arrangement.id
                and a.card_id == card.id
                and a.status in ("waiting_card", "active")
            ]
            if not others:
                await self.remove_card(
                    tenant_id, None, card.id, note="Removed when the patient stopped the charges"
                )
        then = (
            "Arrange the return of the equipment, or another way to pay the rental."
            if rental
            else f"Contact the patient about the remaining balance of {words(left)}."
        )
        await self._raise(
            arrangement,
            PATIENT_STOPPED,
            f"Patient stopped card charges. {then}",
            {"next": then, "rental": "yes" if rental else "no", "left_cents": str(left)},
        )
        await self._stopped_message(arrangement, card, rental)
        return await self._view(await self._fresh(arrangement))

    async def _stopped_message(
        self, arrangement: Arrangement, card: SavedCard | None, rental: bool
    ) -> None:
        if self._receipts is None:
            return
        practice, phone = (
            await self._rules.sender(arrangement.tenant_id) if self._rules else ("", "")
        )
        text = stopped_text(
            practice=practice,
            on=self._today(),
            last4=card.last4 if card else "",
            rental=rental,
            callback_phone=phone,
        )
        try:
            await self._receipts.send(
                arrangement.tenant_id,
                arrangement.contact_id,
                arrangement.id,
                text,
                key=f"billing:card-stopped:{arrangement.id}",
            )
        except Exception as error:  # A message that could not go never undoes the stop.
            _log.warning("billing.card_stopped_message_failed", error=type(error).__name__)

    async def remove_card(
        self, tenant_id: UUID, by: UUID | None, card_id: UUID, *, note: str = ""
    ) -> bool:
        """Remove a saved card: at the provider, and here, so it is never charged again.
        Its charges still to come stop, and a person asks the patient for the rest.
        Returns whether the provider confirmed."""
        card = await self._store.get_card(tenant_id, card_id)
        if card is None:
            raise NotFoundError("card not found")
        if card.status == "removed":
            raise ConflictError("the card is already removed")
        confirmed = False
        if self._cards is not None:
            port = self._cards
            try:
                confirmed = await asyncio.to_thread(port.delete_token, card.token)
            except OutsideSystemError:
                confirmed = False
        await self._store.save_card(
            replace(
                card,
                status="removed",
                removed_at=self._now(),
                removed_reason=clean_note(note) or "Removed by a person",
            )
        )
        for arrangement in await self._store.arrangements(tenant_id, card.contact_id):
            if arrangement.card_id != card.id or arrangement.status != "active":
                continue
            await self._stop(arrangement, "card_removed", by=by, everything=True)
            await self._raise(
                arrangement,
                CARD_REMOVED,
                "A saved card was removed: ask the patient how to pay what is left.",
                {"card": card.last4 or "card"},
            )
        if not confirmed:
            _log.warning("billing.card_removal_not_confirmed")
        return confirmed
