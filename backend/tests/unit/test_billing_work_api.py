"""Working claims and statements over HTTP, with the records in memory: holds, notes,
the work list, write-offs a second person decides, printing, statement cycles, facility
invoices and provider-level adjustments, and the permission each route needs. All names
are invented."""

from __future__ import annotations

from typing import Any
from uuid import UUID, uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from connect.hosts.api.app import create_app
from connect.integrations.ports import Remittance
from connect.modules.billing.api import permissions
from connect.modules.billing.api.dependencies import BillingClient, get_billing
from connect.modules.billing.application.claim_work import ClaimWorkService
from connect.modules.billing.application.claims import ClaimService
from connect.modules.billing.application.payments import PatientAccountService
from connect.modules.billing.application.ports import PolicyFacts
from connect.modules.billing.application.pricing import PricingService
from connect.modules.billing.application.remittance import RemittanceService
from connect.modules.billing.application.statements import StatementService
from connect.modules.billing.domain.orders import BillingOrder, OrderLine
from connect.modules.billing.domain.pricing import FeeLine
from connect.modules.billing.infrastructure.pdf import PdfPrinter
from connect.modules.billing.tests.fakes import (
    NOW,
    TENANT,
    USER,
    KnownCoverage,
    KnownOrders,
    MemoryClaimStore,
    MemoryPaymentStore,
    MemoryPricingStore,
    MemoryRemittanceStore,
)
from connect.modules.billing.tests.work_fakes import (
    KeptDocuments,
    KnownFormFacts,
    KnownMailing,
    KnownMembers,
    MemoryStatementStore,
    MemoryWorkStore,
)
from connect.platform.common.errors import PermissionDeniedError
from connect.platform.config.settings import Settings
from connect.platform.security.catalog import BILLING_WRITEOFFS_APPROVE, ROLE_DEFAULTS, Level

BASE = f"/api/v1/tenants/{TENANT}/billing"
DENIED = "your permissions in this organization do not allow this"
CONTACT = UUID("55555555-5555-4555-8555-555555555555")
SECOND = UUID("44444444-4444-4444-8444-444444444444")

GATES: dict[str, Any] = {
    "see": permissions.SEE,
    "claims": permissions.CLAIMS,
    "settings": permissions.SETTINGS,
    "payments": permissions.PAYMENTS,
    "approve": permissions.APPROVE_WRITE_OFFS,
}


class Rig:
    def __init__(self) -> None:
        self.app: FastAPI = create_app(
            Settings(env="local", auth_dev_bypass=True, anthropic_api_key="")
        )
        self.allowed = dict.fromkeys(GATES, True)
        self.user = USER
        self.client = TestClient(self.app)
        self.orders = KnownOrders()
        self.coverage = KnownCoverage()
        self.pricing = PricingService(
            MemoryPricingStore(), orders=self.orders, coverage=self.coverage, now=lambda: NOW
        )
        self.store = MemoryClaimStore()
        self.work_store = MemoryWorkStore(self.store)
        self.claims = ClaimService(
            self.store,
            self.pricing,
            coverage=self.coverage,
            holds=self.work_store,
            now=lambda: NOW,
        )
        self.payment_store = MemoryPaymentStore()
        self.payments = PatientAccountService(self.payment_store, self.store, now=lambda: NOW)
        self.remittances = RemittanceService(
            MemoryRemittanceStore(), self.store, self.claims, now=lambda: NOW
        )
        self.documents = KeptDocuments()
        self.work = ClaimWorkService(
            self.work_store,
            self.claims,
            files=self.documents,
            printer=PdfPrinter(),
            form_facts=KnownFormFacts(),
            members=KnownMembers({USER, SECOND}),
            now=lambda: NOW,
        )
        self.statements = StatementService(
            MemoryStatementStore(self.store, self.payment_store),
            self.payment_store,
            self.store,
            self.payments,
            work_store=self.work_store,
            files=self.documents,
            printer=PdfPrinter(),
            mailing=KnownMailing(),
            now=lambda: NOW,
        )

        async def billing() -> BillingClient:
            return BillingClient(
                tenant_id=TENANT,
                user_id=self.user,
                pricing=self.pricing,
                claims=self.claims,
                remittances=self.remittances,
                payments=self.payments,
                work_service=self.work,
                statement_service=self.statements,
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

    async def claim(self, *, self_pay: bool = False) -> UUID:
        schedule = await self.pricing.add_schedule(TENANT, USER, name="Default")
        await self.pricing.add_version(TENANT, USER, schedule.id, [FeeLine(uuid4(), "A7030", 4000)])
        self.coverage.policies.append(
            PolicyFacts(id=uuid4(), contact_id=CONTACT, level="P", payer_id="PAYER1", active=True)
        )
        order = BillingOrder(
            id=uuid4(),
            tenant_id=TENANT,
            contact_id=CONTACT,
            number="ORD-1",
            status="done",
            items=(OrderLine(uuid4(), "A7030"),),
            self_pay=self_pay,
            delivered_on=NOW.date(),
        )
        self.orders.orders[order.id] = order
        await self.claims.charge_order(TENANT, order.id, by=USER)
        made = await self.claims.create_claims(TENANT, order.id, by=USER)
        return made[0].id if made else uuid4()


async def test_holds_notes_and_the_work_list_over_http() -> None:
    rig = Rig()
    claim_id = await rig.claim()
    held = rig.call("POST", f"/claims/{claim_id}/holds", {"kind": "manual", "reason": "Check"})
    assert held.status_code == 200, held.text
    assert held.json()["label"] == "Manual hold" and held.json()["active"]
    assert rig.call("POST", f"/claims/{claim_id}/holds", {"kind": "manual"}).status_code == 400
    note = rig.call("POST", f"/claims/{claim_id}/notes", {"text": "Call the payer"})
    assert note.status_code == 200, note.text
    comment = rig.call("POST", f"/claim-notes/{note.json()['id']}/comments", {"text": "Done"})
    assert comment.json()["comments"][0]["text"] == "Done"
    work = rig.call("GET", f"/claims/{claim_id}/work").json()
    assert len(work["holds"]) == 1 and work["form"] == "cms1500"
    buckets = {b["bucket"]: b for b in rig.call("GET", "/work-list/buckets").json()["buckets"]}
    assert buckets["held"]["count"] == 1 and buckets["held"]["label"] == "On hold"
    listed = rig.call("GET", "/work-list?bucket=held").json()
    assert listed["total"] == 1 and listed["claims"][0]["holds"] == ["manual"]
    bulk = rig.call(
        "POST",
        "/work-list/bulk",
        {"claim_ids": [str(claim_id), str(uuid4())], "action": "assign", "assign_to": str(SECOND)},
    )
    assert bulk.json()["done"] == 1 and bulk.json()["failed"] == 1
    rig.allowed["claims"] = False
    assert rig.call("POST", f"/claims/{claim_id}/notes", {"text": "x"}).status_code == 403
    assert rig.call("GET", "/work-list").status_code == 200


async def test_printing_a_claim_keeps_a_pdf_and_its_history() -> None:
    rig = Rig()
    claim_id = await rig.claim()
    printed = rig.call("POST", f"/claims/{claim_id}/prints", {"data_only": False})
    assert printed.status_code == 200, printed.text
    assert printed.json()["form_label"] == "CMS-1500" and printed.json()["number"] == 1
    assert rig.documents.kept[-1][3].startswith(b"%PDF")
    again = rig.call("POST", f"/claims/{claim_id}/prints", {"data_only": True})
    assert again.status_code == 400, "a reprint needs a reason"
    assert len(rig.call("GET", f"/claims/{claim_id}/prints").json()) == 1
    rig.allowed["settings"] = False
    form = {"form": "ub04", "type_of_bill": "0331"}
    assert rig.call("PUT", "/payer-forms/PAYER1", form).status_code == 403
    rig.allowed["settings"] = True
    assert rig.call("PUT", "/payer-forms/PAYER1", form).json()["form_label"] == "UB-04"


async def test_write_offs_are_decided_by_a_second_person_with_its_own_permission() -> None:
    rig = Rig()
    charge_claim = await rig.claim(self_pay=True)
    del charge_claim
    rig.call(
        "PUT",
        "/work-settings",
        {
            "small_balance_cents": 5000,
            "small_balance_days": 0,
            "print_offset_x": 0,
            "print_offset_y": 0,
            "reminders_on": False,
            "reminder_days": [15],
            "reminder_minimum_cents": 500,
        },
    )
    found = rig.call("GET", "/write-offs/candidates").json()
    assert found["max_cents"] == 5000 and len(found["candidates"]) == 1
    pick = found["candidates"][0]
    made = rig.call(
        "POST",
        "/write-offs",
        {
            "items": [
                {
                    "contact_id": str(uuid4()),
                    "owed_cents": pick["owed_cents"],
                    "charge_id": pick["charge_id"],
                }
            ],
            "reason": "Small balance",
        },
    )
    assert made.status_code == 200, made.text
    batch = made.json()
    assert batch["items"][0]["contact_id"] == str(CONTACT), "the charge's own contact"
    same = rig.call("POST", f"/write-offs/{batch['id']}/decision", {"approve": True})
    assert same.status_code == 409, "the proposer does not decide"
    rig.user = SECOND
    rig.allowed["approve"] = False
    path = f"/write-offs/{batch['id']}/decision"
    assert rig.call("POST", path, {"approve": True}).status_code == 403
    rig.allowed["approve"] = True
    decided = rig.call("POST", path, {"approve": True})
    assert decided.status_code == 200, decided.text
    assert decided.json()["status"] == "approved" and decided.json()["posted_cents"] == 4000
    assert ROLE_DEFAULTS["member"][BILLING_WRITEOFFS_APPROVE] == Level.DENY
    assert ROLE_DEFAULTS["admin"][BILLING_WRITEOFFS_APPROVE] == Level.WRITE


async def test_statement_cycles_runs_and_facility_invoices_over_http() -> None:
    rig = Rig()
    await rig.claim(self_pay=True)
    cycle = {
        "name": "Monthly",
        "day_of_month": 1,
        "minimum_cents": 100,
        "max_statements": 0,
        "due_in_days": 30,
        "message": "Thank you.",
        "disclaimer": "Sample disclaimer.",
    }
    rig.allowed["settings"] = False
    assert rig.call("POST", "/statement-cycles", cycle).status_code == 403
    rig.allowed["settings"] = True
    made = rig.call("POST", "/statement-cycles", cycle).json()
    run = rig.call("POST", f"/statement-cycles/{made['id']}/runs")
    assert run.status_code == 200, run.text
    assert run.json()["run"]["statements"] == 1
    assert run.json()["details"][0]["aging"][0]["label"] == "Current"
    aging = rig.call("GET", f"/accounts/{CONTACT}/aging").json()
    assert aging["patient_total_cents"] == 4000
    assert rig.call("GET", "/statement-runs").json()["total"] == 1
    assert rig.call("POST", f"/accounts/{CONTACT}/apply-credit").json()["applied_cents"] == 0
    rig.allowed["payments"] = False
    invoice = {"facility_id": str(uuid4()), "charge_ids": [str(uuid4())]}
    assert rig.call("POST", "/facility-invoices", invoice).status_code == 403
    assert rig.call("GET", "/facility-invoices").json()["total"] == 0


async def test_a_provider_level_adjustment_over_http() -> None:
    rig = Rig()
    record = await rig.remittances.receive(
        TENANT,
        Remittance(
            reference="EFT-1", payer_id="PAYER1", paid_on=NOW.date(), total_cents=150, claims=()
        ),
        source="manual",
        by=USER,
    )
    path = f"/remittances/{record.id}/provider-adjustments"
    rig.allowed["payments"] = False
    assert rig.call("POST", path, {"code": "L6", "amount_cents": -150}).status_code == 403
    rig.allowed["payments"] = True
    added = rig.call("POST", path, {"code": "L6", "amount_cents": -150, "note": "Interest"})
    assert added.status_code == 200, added.text
    body = added.json()
    assert body["provider_adjustments"][0]["code"] == "L6"
    assert body["provider_adjustments"][0]["label"] and body["difference_cents"] == 0
    assert rig.call("POST", path, {"code": "!!", "amount_cents": 5}).status_code == 400
