"""The monthly charge. The scheduler runs it.

The order of steps is what keeps a customer from being charged twice:

1. The invoice is marked `charging` and saved before FluidPay is called.
2. FluidPay is called once, with an idempotency key made from the invoice and attempt.
3. The result is saved.

If the process dies between 1 and 3, or FluidPay does not answer, the invoice is left
`charging` or `uncertain`. Neither is ever charged again by this code: staff look the
payment up in FluidPay and settle the invoice by hand.
"""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from datetime import datetime
from uuid import NAMESPACE_URL, uuid5

import structlog

from connect.integrations.ports import Payments
from connect.modules.plans.application.ports import CardStore, InvoiceStore, SubscriptionStore
from connect.modules.plans.domain.billing import (
    CURRENCY,
    Invoice,
    Subscription,
    add_month,
    decline_message,
    retry_after,
)
from connect.platform.common.ids import new_id
from connect.platform.tenancy.directory import ACCESSIBLE_STATUSES, TenantCatalog

_log = structlog.get_logger()

NO_CARD = "There is no card on file."


@dataclass(frozen=True, slots=True)
class ChargeRun:
    paid: int = 0
    failed: int = 0
    uncertain: int = 0
    skipped: int = 0


class Charger:
    def __init__(
        self,
        *,
        subscriptions: SubscriptionStore,
        cards: CardStore,
        invoices: InvoiceStore,
        tenants: TenantCatalog,
        payments: Payments,
        checkpoint: Callable[[], Awaitable[None]],
    ) -> None:
        """`checkpoint` commits what has been saved so far and leaves the session ready
        for more work."""
        self._subscriptions = subscriptions
        self._cards = cards
        self._invoices = invoices
        self._tenants = tenants
        self._payments = payments
        self._checkpoint = checkpoint

    async def charge_due(self, *, now: datetime, limit: int = 200) -> ChargeRun:
        due = await self._subscriptions.due(now=now, limit=limit)
        tenants = await self._tenants.describe([item.tenant_id for item in due])
        counts = {"paid": 0, "failed": 0, "uncertain": 0, "skipped": 0}
        for subscription in due:
            tenant = tenants.get(subscription.tenant_id)
            if tenant is None or tenant.lifecycle_status not in ACCESSIBLE_STATUSES:
                # A suspended or archived organization is not charged.
                counts["skipped"] += 1
                continue
            counts[await self.charge(subscription, now=now)] += 1
        return ChargeRun(**counts)

    async def charge(self, subscription: Subscription, *, now: datetime) -> str:
        """Charge one subscription for the period it is due for. Returns `paid`,
        `failed`, `uncertain`, or `skipped` when there was nothing to charge."""
        period_start = subscription.next_charge_at
        if subscription.monthly_price_cents == 0:
            await self._advance(subscription, period_start, now=now)
            await self._checkpoint()
            return "skipped"
        invoice = await self._invoices.for_period(
            subscription.tenant_id, period_start, subscription.item
        )
        if invoice is not None and invoice.status in ("charging", "uncertain"):
            return "skipped"
        if invoice is not None and invoice.status == "paid":
            await self._advance(subscription, period_start, now=now)
            await self._checkpoint()
            return "skipped"
        if invoice is None or invoice.status == "void":
            invoice = Invoice(
                id=new_id(),
                tenant_id=subscription.tenant_id,
                plan_name=subscription.plan_name,
                amount_cents=subscription.monthly_price_cents,
                period_start=period_start,
                period_end=add_month(period_start),
                status="failed",
                attempts=0,
                transaction_id="",
                failure="",
                created_at=now,
                last_attempt_at=None,
                paid_at=None,
                item=subscription.item,
            )
        card = await self._cards.get(subscription.tenant_id)
        if card is None:
            await self._invoices.save(replace(invoice, status="failed", failure=NO_CARD))
            # No retry date: there is nothing to retry until a card is saved.
            await self._subscriptions.save(
                replace(subscription, status="past_due", retry_at=None, last_attempt_at=now),
                now=now,
            )
            await self._checkpoint()
            return "failed"

        attempt = invoice.attempts + 1
        invoice = replace(
            invoice, status="charging", attempts=attempt, last_attempt_at=now, failure=""
        )
        await self._invoices.save(invoice)
        await self._checkpoint()

        try:
            outcome = await asyncio.to_thread(
                self._payments.charge,
                customer_id=card.customer_id,
                payment_method_id=card.payment_method_id,
                amount_cents=invoice.amount_cents,
                currency=CURRENCY,
                reference=str(invoice.id),
                idempotency_key=str(uuid5(NAMESPACE_URL, f"{invoice.id}:{attempt}")),
            )
        except Exception:
            # We do not know whether the money moved. Never guess.
            _log.exception("billing.charge_uncertain", invoice_id=str(invoice.id))
            await self._invoices.save(
                replace(
                    invoice,
                    status="uncertain",
                    failure="The payment provider did not answer. Check the payment in "
                    "FluidPay, then settle this invoice.",
                )
            )
            await self._checkpoint()
            return "uncertain"

        if outcome.approved:
            await self._invoices.save(
                replace(
                    invoice,
                    status="paid",
                    paid_at=now,
                    transaction_id=outcome.transaction_id,
                )
            )
            await self._advance(subscription, period_start, now=now)
            await self._checkpoint()
            return "paid"

        failures = subscription.failed_attempts + 1
        await self._invoices.save(
            replace(
                invoice,
                status="failed",
                transaction_id=outcome.transaction_id,
                failure=decline_message(outcome.code),
            )
        )
        await self._subscriptions.save(
            replace(
                subscription,
                status="past_due",
                failed_attempts=failures,
                retry_at=retry_after(failures, now=now),
                last_attempt_at=now,
            ),
            now=now,
        )
        await self._checkpoint()
        return "failed"

    async def _advance(
        self, subscription: Subscription, period_start: datetime, *, now: datetime
    ) -> None:
        await self._subscriptions.save(
            replace(
                subscription,
                status="active",
                next_charge_at=add_month(period_start),
                retry_at=None,
                failed_attempts=0,
                last_attempt_at=now,
            ),
            now=now,
        )
