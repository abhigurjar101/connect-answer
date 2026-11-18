"""What the billing use cases need from storage and from the rest of the system."""

from datetime import datetime
from typing import Protocol
from uuid import UUID

from connect.modules.plans.domain.billing import Card, Invoice, Plan, Subscription


class PlanStore(Protocol):
    def list(self) -> list[Plan]: ...

    def get(self, plan_id: UUID) -> Plan | None: ...

    def by_key(self, key: str) -> Plan | None: ...

    def save(self, plan: Plan, *, now: datetime) -> None: ...


class SubscriptionStore(Protocol):
    def get(self, tenant_id: UUID, item: str = "") -> Subscription | None:
        """The organization's own subscription, or with `item` the one for that AI
        employee."""
        ...

    def for_tenants(self, tenant_ids: list[UUID]) -> dict[UUID, Subscription]:
        """Each organization's own subscription. AI employees are not included."""
        ...

    def employees(self, tenant_id: UUID) -> list[Subscription]:
        """The organization's AI employee subscriptions."""
        ...

    def save(self, subscription: Subscription, *, now: datetime) -> None: ...

    def due(self, *, now: datetime, limit: int) -> list[Subscription]:
        """Subscriptions to charge now: a period that has started, a retry that has come
        due, or a past-due one whose customer saved a card after the last attempt."""
        ...


class CardStore(Protocol):
    def get(self, tenant_id: UUID) -> Card | None: ...

    def for_tenants(self, tenant_ids: list[UUID]) -> dict[UUID, Card]: ...

    def save(self, card: Card, *, by: UUID) -> None: ...


class InvoiceStore(Protocol):
    def get(self, invoice_id: UUID) -> Invoice | None: ...

    def for_period(
        self, tenant_id: UUID, period_start: datetime, item: str = ""
    ) -> Invoice | None: ...

    def save(self, invoice: Invoice) -> None:
        """Adds the invoice, or updates the one with this id."""
        ...

    def list(
        self, *, tenant_id: UUID | None, status: str | None, limit: int, offset: int
    ) -> list[Invoice]: ...

    def count(self, *, tenant_id: UUID | None, status: str | None) -> int: ...


class AuditRecorder(Protocol):
    """The staff audit log. The tenants module owns it."""

    def record(
        self,
        *,
        actor_id: UUID,
        actor_email: str,
        action: str,
        tenant_id: UUID | None,
        subject: str,
        reason: str,
        now: datetime,
    ) -> None: ...
