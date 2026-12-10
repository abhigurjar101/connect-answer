"""The work around a monitored device over HTTP, with the records in memory: the bucket
counts, the makers, adding the patient at the maker, the maker's report, therapy detail,
a report read and accepted, notes, an email, follow-ups, an order made once, a second
trial, out of the bucket and error, and the permission each route needs. The serial and
the maker's references are never returned. All names and numbers are invented."""

from __future__ import annotations

import base64
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import UUID

from fastapi import FastAPI
from fastapi.testclient import TestClient

from connect.hosts.api.app import create_app
from connect.modules.compliance.api.dependencies import ComplianceClient, get_compliance
from connect.modules.compliance.api.permissions import CHANGE, SEE, SETTINGS
from connect.modules.compliance.application.ports import (
    ContactState,
    DeliveredOrder,
    PatientFacts,
)
from connect.modules.compliance.application.service import ComplianceService
from connect.modules.compliance.domain.rules import UsageRule
from connect.modules.compliance.domain.work import ProposedDay
from connect.modules.compliance.tests.fakes import (
    FixedBranches,
    FixedRules,
    KnownContacts,
    KnownOrders,
    KnownPatients,
    KnownSerials,
    MadeOrders,
    MakerSystem,
    MemoryComplianceStore,
    MemoryFiles,
    RaisedItems,
    ScriptedReader,
    SentEmails,
)
from connect.platform.common.errors import PermissionDeniedError
from connect.platform.config.settings import Settings

TENANT = UUID("11111111-1111-4111-8111-111111111111")
USER = UUID("33333333-3333-4333-8333-333333333333")
CONTACT = UUID("55555555-5555-4555-8555-555555555555")
ORDER = UUID("66666666-6666-4666-8666-666666666666")
BASE = f"/api/v1/tenants/{TENANT}/compliance"
SETUP = date(2026, 9, 1)


class Rig:
    def __init__(self) -> None:
        self.app: FastAPI = create_app(
            Settings(env="local", auth_dev_bypass=True, anthropic_api_key="")
        )
        self.allowed = {"see": True, "change": True, "settings": True}
        self.client = TestClient(self.app)
        self.clock = datetime(2026, 9, 25, 15, 0, tzinfo=UTC)
        self.maker = MakerSystem()
        self.reader = ScriptedReader([[ProposedDay(SETUP + timedelta(days=2), 330, 1, "q")]])
        self.service = ComplianceService(
            MemoryComplianceStore(),
            contacts=KnownContacts({CONTACT: ContactState(found=True)}),
            orders=KnownOrders(
                {
                    ORDER: DeliveredOrder(
                        id=ORDER, contact_id=CONTACT, codes=frozenset({"E0601"}), delivered_on=SETUP
                    )
                }
            ),
            rules=FixedRules(UsageRule(240, 70, 30, 90)),
            serials=KnownSerials({(ORDER, "E0601"): "SN-FIXTURE-1"}),
            branches=FixedBranches(),
            usage=self.maker,
            queue=RaisedItems(),
            patients=KnownPatients({CONTACT: PatientFacts("Riley", "Fixture")}),
            files=MemoryFiles(),
            reader=self.reader,
            order_maker=MadeOrders(),
            email=SentEmails(),
            now=lambda: self.clock,
        )

        async def compliance() -> ComplianceClient:
            return ComplianceClient(tenant_id=TENANT, user_id=USER, compliance=self.service)

        def gate(name: str) -> Any:
            async def check() -> None:
                if not self.allowed[name]:
                    raise PermissionDeniedError("not allowed")

            return check

        self.app.dependency_overrides[get_compliance] = compliance
        for name, needed in (("see", SEE), ("change", CHANGE), ("settings", SETTINGS)):
            self.app.dependency_overrides[needed["dependencies"][0].dependency] = gate(name)

    def call(self, method: str, path: str, body: Any = None) -> Any:
        headers = {
            "x-connect-dev-kind": "client",
            "x-connect-dev-user-id": str(USER),
            "x-connect-dev-email": "person@example.test",
            "x-connect-dev-tenant-ids": str(TENANT),
        }
        return self.client.request(method, BASE + path, json=body, headers=headers)


def test_the_work_around_a_device_over_http() -> None:
    rig = Rig()
    body = {"contact_id": str(CONTACT), "order_id": str(ORDER), "item_code": "E0601"}
    device = rig.call("POST", "/devices", body).json()
    device_id = device["id"]
    assert device["maker"] == "default" and device["connected"] is False
    assert "serial" not in device and "device_reference" not in device

    makers = rig.call("GET", "/makers").json()
    assert makers[0]["set_up"] is True
    added = rig.call("POST", f"/devices/{device_id}/maker", {}).json()
    assert added["connected"] is True and added["enrolled_at"]
    report = rig.call("POST", f"/devices/{device_id}/maker-report", {}).json()
    assert report["origin"] == "maker" and report["read_status"] == "not_read"

    assert rig.call("GET", f"/devices/{device_id}/therapy").json() == []

    upload = {
        "title": "Faxed report",
        "content_type": "application/pdf",
        "data": base64.b64encode(b"%PDF-1.4 x").decode(),
    }
    read = rig.call("POST", f"/devices/{device_id}/reports", upload).json()
    assert read["read_status"] == "proposed" and read["proposed"][0]["minutes"] == 330
    accepted = rig.call(
        "POST",
        f"/reports/{read['id']}/accept",
        {"days": [{"day": str(SETUP + timedelta(days=2)), "minutes": 300}]},
    ).json()
    assert accepted["read_status"] == "accepted"
    assert rig.call("POST", f"/devices/{device_id}/reports", {"data": "%%%"}).status_code == 400
    assert len(rig.call("GET", f"/devices/{device_id}/reports").json()) == 2

    note = rig.call("POST", f"/devices/{device_id}/notes", {"body": "Called"}).json()
    assert note["open"] is True
    assert rig.call("POST", f"/notes/{note['id']}/close").json()["open"] is False
    assert rig.call("POST", f"/notes/{note['id']}/reopen").json()["open"] is True
    email = rig.call("POST", f"/devices/{device_id}/email", {"subject": "Hi", "body": "Call us"})
    assert email.json() == {"status": "sent"}

    follow = rig.call(
        "POST",
        f"/devices/{device_id}/follow-ups",
        {"due_on": "2026-09-20", "note": "Check in", "assignee_id": str(USER)},
    ).json()
    listed = rig.call("GET", "/follow-ups?mine=true").json()
    assert listed["total"] == 1 and listed["follow_ups"][0]["id"] == follow["id"]
    changed = rig.call(
        "PUT", f"/follow-ups/{follow['id']}", {"due_on": "2026-09-30", "note": "Later"}
    ).json()
    assert changed["due_on"] == "2026-09-30" and changed["assignee_id"] is None
    assert rig.call("POST", f"/follow-ups/{follow['id']}/done", {}).json()["open"] is False

    removed = rig.call("POST", f"/devices/{device_id}/remove", {"reason": "Open order"}).json()
    assert removed["removed"] is True
    counts = rig.call("GET", "/counts").json()
    assert counts["removed"] == 1 and counts["reports_to_review"] == 0
    assert rig.call("GET", "/devices?removed=false").json()["total"] == 0
    assert rig.call("POST", f"/devices/{device_id}/return").json()["removed"] is False
    error = rig.call("POST", f"/devices/{device_id}/error", {"reason": "Wrong serial"}).json()
    assert error["status"] == "error"
    assert rig.call("POST", f"/devices/{device_id}/restore").json()["status"] != "error"
    assert rig.call("POST", f"/devices/{device_id}/order").status_code == 409

    rig.clock = datetime(2026, 12, 15, 15, 0, tzinfo=UTC)
    rig.call("POST", f"/devices/{device_id}/evaluate")
    second = rig.call(
        "POST", f"/devices/{device_id}/second-trial", {"setup_on": "2026-12-01"}
    ).json()
    assert second["trial"] == 2 and second["first_trial_id"] == device_id

    settings = rig.call(
        "PUT",
        "/settings",
        {"coaching": False, "alerts": True, "follow_up_days": {"at_risk": 3}, "long_term": True},
    ).json()
    assert settings["follow_up_days"] == {"at_risk": 3} and settings["long_term"] is True
    assert settings["reads_reports"] is True
    bad = rig.call("PUT", "/settings", {"follow_up_days": {"ended": 1}})
    assert bad.status_code == 400


def test_each_work_route_needs_its_permission() -> None:
    rig = Rig()
    body = {"contact_id": str(CONTACT), "order_id": str(ORDER), "item_code": "E0601"}
    device_id = rig.call("POST", "/devices", body).json()["id"]
    rig.allowed["change"] = False
    for path, sent in (
        (f"/devices/{device_id}/notes", {"body": "x"}),
        (f"/devices/{device_id}/maker", {}),
        (f"/devices/{device_id}/order", None),
        (f"/devices/{device_id}/remove", {"reason": "x"}),
        (f"/devices/{device_id}/email", {"subject": "x", "body": "y"}),
    ):
        assert rig.call("POST", path, sent).status_code == 403
    assert rig.call("GET", "/counts").status_code == 200
    rig.allowed["see"] = False
    for path in ("/counts", "/follow-ups", f"/devices/{device_id}/therapy", "/makers"):
        assert rig.call("GET", path).status_code == 403
