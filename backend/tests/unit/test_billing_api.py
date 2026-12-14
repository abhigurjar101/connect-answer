"""Billing over HTTP, with the records in memory: the routes, the permission each needs,
`legacy_id` never returned, and the role defaults; and Intake's own fee schedule lookup
gives the same answer as billing's for the same lines. All names are invented."""

from __future__ import annotations

from datetime import date
from typing import Any
from uuid import UUID, uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from connect.composition.billing.wiring import IntakeFees
from connect.hosts.api.app import create_app
from connect.modules.billing.api import permissions
from connect.modules.billing.api.dependencies import BillingClient, get_billing
from connect.modules.billing.application.claims import ClaimService
from connect.modules.billing.application.payments import PatientAccountService
from connect.modules.billing.application.ports import PolicyFacts
from connect.modules.billing.application.pricing import PricingService
from connect.modules.billing.application.remittance import RemittanceService
from connect.modules.billing.domain.orders import BillingOrder, OrderLine
from connect.modules.billing.domain.pricing import PriceAsk
from connect.modules.billing.tests.fakes import (
    NOW,
    TENANT,
    USER,
    KnownBranches,
    KnownContacts,
    KnownCoverage,
    KnownOrders,
    KnownShareRules,
    MemoryClaimStore,
    MemoryPaymentStore,
    MemoryPricingStore,
    MemoryRemittanceStore,
    PriceTypeList,
)
from connect.modules.intake.domain.orders import OrderItem
from connect.modules.intake.domain.rules import FeeLine as IntakeFeeLine
from connect.modules.intake.domain.rules import price as intake_price
from connect.platform.common.errors import PermissionDeniedError
from connect.platform.config.settings import Settings
from connect.platform.security.catalog import (
    BILLING_CLAIMS_CHANGE,
    BILLING_CLAIMS_SUBMIT,
    BILLING_PAYMENTS_POST,
    BILLING_PAYMENTS_REFUND,
    BILLING_PRICING_CHANGE,
    BILLING_SEE,
    BILLING_SETTINGS_CHANGE,
    INTAKE_SETTINGS,
    ROLE_DEFAULTS,
    Level,
)

BASE = f"/api/v1/tenants/{TENANT}/billing"
DENIED = "your permissions in this organization do not allow this"
CONTACT = UUID("55555555-5555-4555-8555-555555555555")

GATES: dict[str, Any] = {
    "see": permissions.SEE,
    "pricing": permissions.PRICING,
    "claims": permissions.CLAIMS,
    "submit": permissions.SUBMIT,
    "settings": permissions.SETTINGS,
    "payments": permissions.PAYMENTS,
    "refund": permissions.REFUND,
}


class Rig:
    def __init__(self) -> None:
        self.app: FastAPI = create_app(
            Settings(env="local", auth_dev_bypass=True, anthropic_api_key="")
        )
        self.allowed = dict.fromkeys(GATES, True)
        self.client = TestClient(self.app)
        self.orders = KnownOrders()
        self.coverage = KnownCoverage()
        self.pricing = PricingService(
            MemoryPricingStore(),
            orders=self.orders,
            coverage=self.coverage,
            contacts=KnownContacts(),
            rules=KnownShareRules(),
            branches=KnownBranches(),
            lists=PriceTypeList(),
            now=lambda: NOW,
        )
        self.claim_store = MemoryClaimStore()
        self.claims = ClaimService(
            self.claim_store, self.pricing, coverage=self.coverage, now=lambda: NOW
        )
        self.payments = PatientAccountService(
            MemoryPaymentStore(), self.claim_store, now=lambda: NOW
        )
        self.remittances = RemittanceService(
            MemoryRemittanceStore(), self.claim_store, self.claims, now=lambda: NOW
        )

        async def billing() -> BillingClient:
            return BillingClient(
                tenant_id=TENANT,
                user_id=USER,
                pricing=self.pricing,
                claims=self.claims,
                remittances=self.remittances,
                payments=self.payments,
            )

        def gate(name: str) -> Any:
            async def check() -> None:
                if not self.allowed[name]:
                    raise PermissionDeniedError(DENIED)

            return check

        self.app.dependency_overrides[get_billing] = billing
        for name, needed in GATES.items():
            self.app.dependency_overrides[needed["dependencies"][0].dependency] = gate(name)

    def call(self, method: str, path: str, body: Any = None) -> Any:
        headers = {
            "x-connect-dev-kind": "client",
            "x-connect-dev-user-id": str(USER),
            "x-connect-dev-email": "person@example.test",
            "x-connect-dev-tenant-ids": str(TENANT),
        }
        return self.client.request(method, BASE + path, json=body, headers=headers)


def test_fee_schedules_and_prices_over_http() -> None:
    rig = Rig()
    made = rig.call("POST", "/pricing/schedules", {"name": "Payer one", "payer_id": "PAYER1"})
    assert made.status_code == 200, made.text
    assert "legacy_id" not in made.json()
    schedule = made.json()["id"]
    lines = [
        {"code": "e0601", "price_type": "RENT", "charge_cents": 9000, "rental_month_to": 3},
        {"code": "E0601", "price_type": "RENT", "charge_cents": 7000, "rental_month_from": 4},
    ]
    version = rig.call("POST", f"/pricing/schedules/{schedule}/versions", {"lines": lines})
    assert version.status_code == 200, version.text
    assert version.json()["version"]["number"] == 1
    assert version.json()["lines"][0]["code"] == "E0601"
    overlap = rig.call(
        "POST",
        f"/pricing/schedules/{schedule}/versions",
        {"lines": [lines[0], {**lines[1], "rental_month_from": 3}]},
    )
    assert overlap.status_code == 400
    assert (
        rig.call("GET", f"/pricing/schedules/{schedule}/versions").json()["versions"][0]["number"]
        == 1
    )
    order = BillingOrder(
        id=uuid4(),
        tenant_id=TENANT,
        contact_id=CONTACT,
        number="ORD-9",
        status="open",
        items=(OrderLine(uuid4(), "E0601", price_type="RENT"),),
    )
    rig.orders.orders[order.id] = order
    rig.coverage.policies.append(
        PolicyFacts(id=uuid4(), contact_id=CONTACT, level="P", payer_id="PAYER1", active=True)
    )
    priced = rig.call("GET", f"/pricing/orders/{order.id}?rental_month=5")
    assert priced.status_code == 200, priced.text
    quote = priced.json()["items"][0]["quote"]
    assert (quote["charge_cents"], quote["reason"]) == (7000, "payer")
    estimate = rig.call(
        "POST",
        "/pricing/share-estimates",
        {"contact_id": str(CONTACT), "order_id": str(order.id)},
    )
    assert estimate.status_code == 200, estimate.text
    assert estimate.json()["allowed_cents"] == 9000
    listed = rig.call("GET", f"/pricing/share-estimates?contact_id={CONTACT}").json()
    assert listed["total"] == 1
    assert rig.call("GET", f"/pricing/schedules/{uuid4()}").status_code == 404


def test_each_route_needs_its_permission() -> None:
    rig = Rig()
    rig.allowed["pricing"] = False
    assert rig.call("POST", "/pricing/schedules", {"name": "X"}).status_code == 403
    estimate = {"contact_id": str(CONTACT), "allowed_cents": 100}
    assert rig.call("POST", "/pricing/share-estimates", estimate).status_code == 403
    assert rig.call("GET", "/pricing/schedules").status_code == 200
    rig.allowed["see"] = False
    assert rig.call("GET", "/pricing/schedules").status_code == 403
    assert rig.call("GET", "/pricing/share-estimates").status_code == 403


def test_role_defaults_take_nothing_away_from_intake_users() -> None:
    member = ROLE_DEFAULTS["member"]
    # As Intake's settings, where the fee schedule was kept: members look, admins change.
    assert member[INTAKE_SETTINGS] == Level.READ
    assert member[BILLING_SEE] == Level.READ
    assert member[BILLING_PRICING_CHANGE] == Level.DENY
    for role in ("owner", "admin"):
        assert ROLE_DEFAULTS[role][BILLING_PRICING_CHANGE] == Level.WRITE


async def test_intake_and_billing_price_the_same_lines_alike() -> None:
    """Parity: the lookup used by Intake and billing gives the same answer for the same
    inputs (a payer's line over the default, the latest start, days in force)."""
    intake_lines = [
        IntakeFeeLine("", "E0601", 90000, True),
        IntakeFeeLine("PAYER1", "E0601", 80000, False, begins="2026-01-01"),
        IntakeFeeLine("PAYER1", "E0601", 82000, False, begins="2026-06-01"),
        IntakeFeeLine("", "A7030", 4000, False, ends="2026-03-31"),
        IntakeFeeLine("", "A7030", 4500, False, begins="2026-04-01"),
        IntakeFeeLine("PAYER1", "E0562", 30000, True, ends="2026-05-31"),
    ]
    pricing = PricingService(MemoryPricingStore(), now=lambda: NOW)
    fees = IntakeFees.__new__(IntakeFees)
    fees._pricing = pricing  # pyright: ignore[reportPrivateUsage]
    await fees.replace(TENANT, intake_lines)
    shown = await fees.lines(TENANT)

    def shape(line: IntakeFeeLine) -> tuple[str, str, int, str, str]:
        return (line.payer_id, line.hcpcs, line.charge_cents, line.begins, line.ends)

    assert sorted(map(shape, shown)) == sorted(map(shape, intake_lines))
    for payer in ("", "PAYER1", "PAYER2"):
        for day in ("2026-02-01", "2026-07-01"):
            for code in ("E0601", "A7030", "E0562", "E9999"):
                items = (OrderItem(hcpcs=code),)
                theirs = intake_price(items, payer, day, intake_lines)[0]
                ours = (
                    await pricing.price(
                        TENANT, [PriceAsk(code=code, day=date.fromisoformat(day))], payer_id=payer
                    )
                )[0]
                assert (theirs.charge_cents, theirs.authorization_required) == (
                    ours.charge_cents,
                    ours.authorization_required,
                ), (payer, day, code)


def test_charges_and_claims_over_http_and_their_permissions() -> None:
    rig = Rig()
    schedule = rig.call("POST", "/pricing/schedules", {"name": "Default"}).json()["id"]
    lines = {"lines": [{"code": "A7030", "charge_cents": 4000}]}
    assert rig.call("POST", f"/pricing/schedules/{schedule}/versions", lines).status_code == 200
    item = OrderLine(uuid4(), "A7030")
    order = BillingOrder(
        id=uuid4(),
        tenant_id=TENANT,
        contact_id=CONTACT,
        number="ORD-7",
        status="done",
        items=(item,),
        delivered_on=NOW.date(),
    )
    rig.orders.orders[order.id] = order
    rig.coverage.policies.append(
        PolicyFacts(id=uuid4(), contact_id=CONTACT, level="P", payer_id="PAYER1", active=True)
    )
    charged = rig.call("POST", f"/charges/orders/{order.id}")
    assert charged.status_code == 200, charged.text
    assert charged.json()["made"][0]["amount_cents"] == 4000
    made = rig.call("POST", f"/claims/orders/{order.id}")
    assert made.status_code == 200, made.text
    claim = made.json()["claims"][0]
    assert "legacy_id" not in claim and "diagnoses" not in claim
    ready = rig.call("POST", f"/claims/{claim['id']}/ready")
    assert ready.status_code == 200 and ready.json()["moved"] is False
    keys = {f["key"] for f in ready.json()["findings"]}
    assert "subscriber_id_present" in keys and "diagnosis_present" in keys
    assert (
        rig.call("GET", f"/claims/{claim['id']}/history").json()["moves"][0]["to_status"] == "draft"
    )
    ledger = rig.call("GET", f"/claims/{claim['id']}/ledger").json()
    assert ledger["balance_cents"] == 4000
    assert rig.call("GET", f"/claims/{claim['id']}/medical").json() == {"diagnoses": []}
    rig.allowed["submit"] = False
    sent = rig.call("POST", f"/claims/{claim['id']}/submit", {"how": "paper"})
    assert sent.status_code == 403
    rig.allowed["claims"] = False
    assert rig.call("POST", f"/claims/orders/{order.id}").status_code == 403
    assert rig.call("GET", f"/claims/{claim['id']}/medical").status_code == 403
    rig.allowed["settings"] = False
    assert rig.call("PUT", "/settings", {"rental_cap_months": 3}).status_code == 403
    assert rig.call("GET", "/claims").json()["total"] == 1
    assert rig.call("GET", "/scrub-checks").status_code == 200


def test_members_have_no_claim_or_submit_right() -> None:
    member = ROLE_DEFAULTS["member"]
    for code in (BILLING_CLAIMS_CHANGE, BILLING_CLAIMS_SUBMIT, BILLING_SETTINGS_CHANGE):
        assert member[code] == Level.DENY
        assert ROLE_DEFAULTS["admin"][code] == Level.WRITE


def test_posting_payments_needs_its_permission() -> None:
    rig = Rig()
    rig.allowed["payments"] = False
    body = {
        "reference": "EOB-1",
        "paid_on": "2026-11-26",
        "lines": [{"claim_line_id": str(uuid4()), "paid_cents": 100}],
    }
    assert rig.call("POST", "/remittances", body).status_code == 403
    assert rig.call("POST", "/deposits", {"deposited_on": "2026-11-26"}).status_code == 403
    assert rig.call("GET", "/remittances").json()["total"] == 0
    assert rig.call("GET", "/batches").json()["total"] == 0
    assert ROLE_DEFAULTS["member"][BILLING_PAYMENTS_POST] == Level.DENY


def test_the_patient_account_and_refunds_need_their_permissions() -> None:
    rig = Rig()
    cash = {"contact_id": str(CONTACT), "amount_cents": 500, "method": "cash", "reference": "R"}
    made = rig.call("POST", "/payments", cash)
    assert made.status_code == 200, made.text
    account = rig.call("GET", f"/accounts/{CONTACT}").json()
    assert account["balance_cents"] == -500 and account["on_account_cents"] == 500
    rig.allowed["refund"] = False
    path = f"/payments/{made.json()['id']}/refunds"
    assert rig.call("POST", path, {"amount_cents": 100, "reason": "x"}).status_code == 403
    rig.allowed["refund"] = True
    assert rig.call("POST", path, {"amount_cents": 100, "reason": "x"}).status_code == 200
    assert rig.call("POST", path, {"amount_cents": 500, "reason": "x"}).status_code == 409
    rig.allowed["payments"] = False
    assert rig.call("POST", "/payments", {**cash, "reference": "R2"}).status_code == 403
    plan = {
        "contact_id": str(CONTACT),
        "total_cents": 100,
        "instalments": 2,
        "first_due": "2026-12-01",
    }
    assert rig.call("POST", "/payment-plans", plan).status_code == 403
    assert ROLE_DEFAULTS["member"][BILLING_PAYMENTS_REFUND] == Level.DENY
