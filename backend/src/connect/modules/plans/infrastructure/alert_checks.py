"""Checks on billing for staff alerts. Run them as the staff session kind."""

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from connect.modules.plans.domain.billing import format_money
from connect.modules.plans.infrastructure.models import (
    InvoiceRow,
    PaymentMethodRow,
    SubscriptionRow,
)
from connect.platform.alerts.alerts import Finding


def past_due_subscriptions(session: Session) -> list[Finding]:
    rows = session.scalars(select(SubscriptionRow).where(SubscriptionRow.status == "past_due"))
    return [
        Finding(
            rule="payment.past_due",
            # One alert per thing paid for: the plan, and each AI employee.
            key=f"{row.tenant_id}:{row.item}" if row.item else str(row.tenant_id),
            severity="warning",
            title="A subscription payment failed",
            detail=f"{row.plan_name} at {format_money(row.monthly_price_cents)} a month is past "
            + (
                f"due. The next automatic try is on {row.retry_at:%d %b %Y}."
                if row.retry_at
                else "due and will not be tried again until the customer saves a card or "
                "staff ask for a retry."
            ),
            tenant_id=row.tenant_id,
        )
        for row in rows
    ]


def uncertain_charges(session: Session, *, started_before: datetime) -> list[Finding]:
    """Charges with an unknown result. One still marked `charging` after a while means the
    process stopped mid-charge."""
    rows = session.scalars(
        select(InvoiceRow).where(
            (InvoiceRow.status == "uncertain")
            | ((InvoiceRow.status == "charging") & (InvoiceRow.last_attempt_at < started_before))
        )
    )
    return [
        Finding(
            rule="payment.uncertain",
            key=str(row.id),
            severity="critical",
            title="A charge has an unknown result",
            detail=f"We do not know whether {format_money(row.amount_cents)} for "
            f"{row.plan_name} was taken. Look the payment up in FluidPay, then settle the "
            "invoice on the Billing page. It will not be charged again until you do.",
            tenant_id=row.tenant_id,
        )
        for row in rows
    ]


def trials_ending_without_card(session: Session, *, ending_before: datetime) -> list[Finding]:
    rows = session.scalars(
        select(SubscriptionRow)
        .outerjoin(PaymentMethodRow, PaymentMethodRow.tenant_id == SubscriptionRow.tenant_id)
        .where(
            SubscriptionRow.status == "trialing",
            SubscriptionRow.monthly_price_cents > 0,
            SubscriptionRow.next_charge_at < ending_before,
            PaymentMethodRow.tenant_id.is_(None),
        )
    )
    return [
        Finding(
            rule="trial.ending",
            key=str(row.tenant_id),
            severity="info",
            title="A trial is ending with no card on file",
            detail=f"The {row.plan_name} trial ends on {row.next_charge_at:%d %b %Y} and the "
            "organization has not saved a card. The first charge will fail.",
            tenant_id=row.tenant_id,
        )
        for row in rows
    ]
