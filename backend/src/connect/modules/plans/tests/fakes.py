"""In-memory ports for billing tests."""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from uuid import UUID, uuid4

from connect.integrations.ports import ChargeOutcome, SavedCard
from connect.modules.plans.application.billing import BillingActor, BillingDesk, TenantBilling
from connect.modules.plans.application.charging import Charger
from connect.modules.plans.application.hiring import EmployeeDesk
from connect.modules.plans.domain.billing import Card, Invoice, Plan, Subscription
from connect.platform.common.errors import ServiceUnavailableError
from connect.platform.tenancy.directory import TenantLabel

NOW = datetime(2026, 11, 16, 15, 0, tzinfo=UTC)
REASON = "Agreed with the customer by phone"

STARTER = Plan(
    id=UUID("a1000000-0000-4000-8000-000000000001"),
    key="starter",
    name="Starter",
    description="",
    monthly_price_cents=29900,
    trial_days=14,
    active=True,
    sort=10,
)
SAM = Plan(
    id=UUID("a2000000-0000-4000-8000-000000000001"),
    key="outbound_sales",
    name="Sam (Outbound Sales)",
    description="",
    monthly_price_cents=19900,
    trial_days=0,
    active=True,
    sort=100,
    kind="employee",
)
BUSINESS = Plan(
    id=UUID("a1000000-0000-4000-8000-000000000002"),
    key="business",
    name="Business",
    description="",
    monthly_price_cents=79900,
    trial_days=0,
    active=True,
    sort=20,
)


def actor(*permissions: str) -> BillingActor:
    return BillingActor(
        user_id=UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"),
        email="billing@connectanswer.test",
        permissions=frozenset(permissions),
    )


MANAGER = actor("billing.read", "billing.manage")
READER = actor("billing.read")


class MemoryPlans:
    def __init__(self) -> None:
        self.rows: dict[UUID, Plan] = {STARTER.id: STARTER, BUSINESS.id: BUSINESS, SAM.id: SAM}

    async def list(self) -> list[Plan]:
        return sorted(self.rows.values(), key=lambda item: item.sort)

    async def get(self, plan_id: UUID) -> Plan | None:
        return self.rows.get(plan_id)

    async def by_key(self, key: str) -> Plan | None:
        return next((item for item in self.rows.values() if item.key == key), None)

    async def save(self, plan: Plan, *, now: datetime) -> None:
        self.rows[plan.id] = plan


class MemoryCards:
    def __init__(self) -> None:
        self.rows: dict[UUID, Card] = {}

    async def get(self, tenant_id: UUID) -> Card | None:
        return self.rows.get(tenant_id)

    async def for_tenants(self, tenant_ids: list[UUID]) -> dict[UUID, Card]:
        return {key: self.rows[key] for key in tenant_ids if key in self.rows}

    async def save(self, card: Card, *, by: UUID) -> None:
        self.rows[card.tenant_id] = card


class MemorySubscriptions:
    def __init__(self, cards: MemoryCards) -> None:
        # Each organization's own subscription, and its AI employee ones by key.
        self.rows: dict[UUID, Subscription] = {}
        self.hires: dict[tuple[UUID, str], Subscription] = {}
        self._cards = cards

    async def get(self, tenant_id: UUID, item: str = "") -> Subscription | None:
        return self.hires.get((tenant_id, item)) if item else self.rows.get(tenant_id)

    async def for_tenants(self, tenant_ids: list[UUID]) -> dict[UUID, Subscription]:
        return {key: self.rows[key] for key in tenant_ids if key in self.rows}

    async def employees(self, tenant_id: UUID) -> list[Subscription]:
        return [item for (owner, _key), item in self.hires.items() if owner == tenant_id]

    async def save(self, subscription: Subscription, *, now: datetime) -> None:
        if subscription.item:
            self.hires[(subscription.tenant_id, subscription.item)] = subscription
        else:
            self.rows[subscription.tenant_id] = subscription

    async def due(self, *, now: datetime, limit: int) -> list[Subscription]:
        found: list[Subscription] = []
        for item in [*self.rows.values(), *self.hires.values()]:
            if item.status in ("trialing", "active") and item.next_charge_at <= now:
                found.append(item)
            elif item.status == "past_due":
                card = await self._cards.get(item.tenant_id)
                newer_card = (
                    item.retry_at is None
                    and card is not None
                    and (item.last_attempt_at is None or card.updated_at > item.last_attempt_at)
                )
                if (item.retry_at is not None and item.retry_at <= now) or newer_card:
                    found.append(item)
        return found[:limit]


class MemoryInvoices:
    def __init__(self) -> None:
        self.rows: dict[UUID, Invoice] = {}

    async def get(self, invoice_id: UUID) -> Invoice | None:
        return self.rows.get(invoice_id)

    async def for_period(
        self, tenant_id: UUID, period_start: datetime, item: str = ""
    ) -> Invoice | None:
        return next(
            (
                found
                for found in self.rows.values()
                if found.tenant_id == tenant_id
                and found.period_start == period_start
                and found.item == item
            ),
            None,
        )

    async def save(self, invoice: Invoice) -> None:
        self.rows[invoice.id] = invoice

    def _matching(self, tenant_id: UUID | None, status: str | None) -> list[Invoice]:
        return sorted(
            (
                item
                for item in self.rows.values()
                if (tenant_id is None or item.tenant_id == tenant_id)
                and (status is None or item.status == status)
            ),
            key=lambda item: item.period_start,
            reverse=True,
        )

    async def list(
        self, *, tenant_id: UUID | None, status: str | None, limit: int, offset: int
    ) -> list[Invoice]:
        return self._matching(tenant_id, status)[offset : offset + limit]

    async def count(self, *, tenant_id: UUID | None, status: str | None) -> int:
        return len(self._matching(tenant_id, status))


class MemoryTenants:
    def __init__(self) -> None:
        self.rows: dict[UUID, TenantLabel] = {}

    async def add(self, name: str = "Example Clinic", status: str = "active") -> UUID:
        tenant_id = uuid4()
        self.rows[tenant_id] = TenantLabel(
            tenant_id=tenant_id, name=name, code="CA-7KQ2M9XA", lifecycle_status=status
        )
        return tenant_id

    async def describe(self, tenant_ids: list[UUID]) -> dict[UUID, TenantLabel]:
        return {key: self.rows[key] for key in tenant_ids if key in self.rows}

    async def page(self, *, query: str, limit: int, offset: int) -> tuple[list[TenantLabel], int]:
        found = sorted(
            (item for item in self.rows.values() if query.lower() in item.name.lower()),
            key=lambda item: item.name,
        )
        return found[offset : offset + limit], len(found)


@dataclass(frozen=True, slots=True)
class AuditLine:
    actor_email: str
    action: str
    tenant_id: UUID | None
    subject: str
    reason: str


class MemoryAudit:
    def __init__(self) -> None:
        self.rows: list[AuditLine] = []

    async def record(
        self,
        *,
        actor_id: UUID,
        actor_email: str,
        action: str,
        tenant_id: UUID | None,
        subject: str,
        reason: str,
        now: datetime,
    ) -> None:
        self.rows.append(AuditLine(actor_email, action, tenant_id, subject, reason))


class FakePayments:
    """Approves by default. Set `code` to decline, or `broken` to give no answer."""

    def __init__(self) -> None:
        self.code = 100
        self.broken = False
        self.charges: list[tuple[str, int, str]] = []
        self.saved: list[str] = []
        self.forgotten: list[str] = []

    def save_card(self, *, token: str, description: str, email: str) -> SavedCard:
        self.saved.append(token)
        number = len(self.saved)
        return SavedCard(
            customer_id=f"cus_{number}",
            payment_method_id=f"pm_{number}",
            brand="visa",
            last4="1111",
            expires="12/30",
        )

    def forget_card(self, *, customer_id: str) -> None:
        self.forgotten.append(customer_id)

    def charge(
        self,
        *,
        customer_id: str,
        payment_method_id: str,
        amount_cents: int,
        currency: str,
        reference: str,
        idempotency_key: str,
    ) -> ChargeOutcome:
        self.charges.append((customer_id, amount_cents, idempotency_key))
        if self.broken:
            raise ServiceUnavailableError("the payment provider did not answer")
        return ChargeOutcome(
            transaction_id=f"txn_{len(self.charges)}", approved=self.code == 100, code=self.code
        )


@dataclass
class World:
    plans: MemoryPlans = field(default_factory=MemoryPlans)
    cards: MemoryCards = field(default_factory=MemoryCards)
    invoices: MemoryInvoices = field(default_factory=MemoryInvoices)
    tenants: MemoryTenants = field(default_factory=MemoryTenants)
    audit: MemoryAudit = field(default_factory=MemoryAudit)
    payments: FakePayments = field(default_factory=FakePayments)
    subscriptions: MemorySubscriptions = field(init=False)
    now: datetime = NOW
    checkpoints: int = 0
    # The invoice statuses seen at each checkpoint, to prove the order of steps.
    saved_states: list[list[str]] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.subscriptions = MemorySubscriptions(self.cards)

    async def _checkpoint(self) -> None:
        self.checkpoints += 1
        self.saved_states.append([item.status for item in self.invoices.rows.values()])

    @property
    def desk(self) -> BillingDesk:
        return BillingDesk(
            plans=self.plans,
            subscriptions=self.subscriptions,
            cards=self.cards,
            invoices=self.invoices,
            tenants=self.tenants,
            audit=self.audit,
            clock=lambda: self.now,
        )

    @property
    def tenant_billing(self) -> TenantBilling:
        return TenantBilling(
            subscriptions=self.subscriptions,
            cards=self.cards,
            invoices=self.invoices,
            payments=self.payments,
            clock=lambda: self.now,
        )

    @property
    def charger(self) -> Charger:
        return Charger(
            subscriptions=self.subscriptions,
            cards=self.cards,
            invoices=self.invoices,
            tenants=self.tenants,
            payments=self.payments,
            checkpoint=self._checkpoint,
        )

    @property
    def employees(self) -> EmployeeDesk:
        return EmployeeDesk(
            plans=self.plans,
            subscriptions=self.subscriptions,
            cards=self.cards,
            invoices=self.invoices,
            charger=self.charger,
            clock=lambda: self.now,
        )

    async def save_card(self, tenant_id: UUID, token: str = "tok_test") -> Card:
        return await self.tenant_billing.save_card(
            tenant_id,
            administrator=True,
            by=uuid4(),
            email="owner@example.test",
            organization="Example Clinic",
            token=token,
        )
