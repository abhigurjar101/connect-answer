"""Messaging over HTTP, with the records in memory: the routes, the permission each needs,
a tenant in the path the person does not belong to, a message of another organization,
`legacy_id` never returned, nothing deleted; Intake's templates listed under their owner;
and the role defaults. A fake provider sends nothing. All names are invented."""

from __future__ import annotations

import asyncio
import contextlib
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from connect.composition.messaging.wiring import TEMPLATES
from connect.hosts.api.app import create_app
from connect.integrations.ports import OutsideSystemError
from connect.modules.messaging.api.dependencies import MessagingClient, get_messaging
from connect.modules.messaging.api.permissions import (
    CHANGE_SETTINGS,
    CHANGE_TEMPLATES,
    SEE,
    SEND,
)
from connect.modules.messaging.application.service import MessagingService
from connect.modules.messaging.domain.messages import Outgoing, Reach
from connect.modules.messaging.tests.fakes import FakeProvider, FixedReach, MemoryMessagingStore
from connect.platform.common.errors import PermissionDeniedError
from connect.platform.config.settings import Settings
from connect.platform.security.catalog import (
    MESSAGING_SEE,
    MESSAGING_SEND,
    MESSAGING_SETTINGS_CHANGE,
    MESSAGING_TEMPLATES_CHANGE,
    ROLE_DEFAULTS,
    Level,
)

TENANT = UUID("11111111-1111-4111-8111-111111111111")
OTHER = UUID("22222222-2222-4222-8222-222222222222")
USER = UUID("33333333-3333-4333-8333-333333333333")
PERSON = UUID("44444444-4444-4444-8444-444444444441")
RECORD = UUID("77777777-7777-4777-8777-777777777771")
PHONE = "5550100142"
NOW = datetime(2026, 11, 23, 15, 0, tzinfo=UTC)
BASE = f"/api/v1/tenants/{TENANT}/messaging"
DENIED = "your permissions in this organization do not allow this"


def _headers(tenant_ids: str = str(TENANT)) -> dict[str, str]:
    return {
        "x-connect-dev-kind": "client",
        "x-connect-dev-user-id": str(USER),
        "x-connect-dev-email": "person@example.test",
        "x-connect-dev-tenant-ids": tenant_ids,
    }


class Rig:
    def __init__(self) -> None:
        self.app: FastAPI = create_app(
            Settings(env="local", auth_dev_bypass=True, anthropic_api_key="")
        )
        self.store = MemoryMessagingStore()
        self.provider = FakeProvider()
        self.allowed = {"see": True, "send": True, "templates": True, "settings": True}
        self.client = TestClient(self.app)
        self.service = MessagingService(
            self.store,
            FixedReach({PERSON: Reach(found=True, text=True, phone=PHONE)}),
            provider=self.provider,
            delivery=self.provider,
            templates=TEMPLATES,
            self_retrying=("intake",),
            # 10:00 in New York: outside the quiet hours, whatever the time of the run.
            now=lambda: NOW,
        )

        async def messaging() -> MessagingClient:
            return MessagingClient(tenant_id=TENANT, user_id=USER, messaging=self.service)

        def gate(name: str) -> Any:
            async def check() -> None:
                if not self.allowed[name]:
                    raise PermissionDeniedError(DENIED)

            return check

        self.app.dependency_overrides[get_messaging] = messaging
        for name, needs in (
            ("see", SEE),
            ("send", SEND),
            ("templates", CHANGE_TEMPLATES),
            ("settings", CHANGE_SETTINGS),
        ):
            self.app.dependency_overrides[needs["dependencies"][0].dependency] = gate(name)

    def call(self, method: str, path: str, body: Any = None, **headers: str) -> Any:
        return self.client.request(method, BASE + path, json=body, headers=_headers(**headers))


def test_templates_are_listed_changed_and_reset() -> None:
    rig = Rig()
    listed = rig.call("GET", "/templates?owner=intake").json()["templates"]
    assert {t["owner"] for t in listed} == {"intake"}
    first = next(t for t in listed if (t["key"], t["channel"]) == ("order_received", "text"))
    assert first["version"] == 0 and first["purpose"] == "care" and first["limit"] == 1600
    path = "/templates/intake/order_received/text"
    saved = rig.call("PUT", path, {"body": "{client_name}: got it. Reply STOP to stop."})
    assert saved.status_code == 200, saved.text
    assert saved.json()["version"] == 1 and "legacy_id" not in saved.json()
    refused = rig.call("PUT", path, {"body": "{doctor_name} has it. Reply STOP"})
    assert refused.status_code == 422 or refused.status_code == 400
    reset = rig.call("POST", f"{path}/reset").json()
    assert (reset["version"], reset["body"]) == (2, "")
    assert rig.call("GET", "/templates/intake/order_received/fax").status_code == 404
    assert rig.call("DELETE", path).status_code == 405


def test_messages_are_listed_seen_with_their_attempts_and_resent() -> None:
    rig = Rig()
    rig.provider.down = True

    async def failed() -> UUID:
        with contextlib.suppress(OutsideSystemError):
            await rig.service.send(
                Outgoing(
                    tenant_id=TENANT,
                    channel="text",
                    contact_id=PERSON,
                    address=PHONE,
                    body="Your order is ready. Reply STOP to stop.",
                    purpose="care",
                    module="",
                    idempotency_key="k1",
                    record_type="order",
                    record_id=RECORD,
                    sent_by=USER,
                )
            )
        return next(iter(rig.store.rows))

    message_id = asyncio.run(failed())
    rig.provider.down = False
    listed = rig.call("GET", f"/messages?contact_id={PERSON}").json()
    assert listed["total"] == 1 and listed["messages"][0]["status"] == "failed"
    assert "legacy_id" not in listed["messages"][0]
    by_record = rig.call("GET", f"/messages?record_type=order&record_id={RECORD}").json()
    assert by_record["total"] == 1
    assert rig.call("GET", "/messages").status_code in (400, 422)
    one = rig.call("GET", f"/messages/{message_id}").json()
    assert [a["status"] for a in one["attempts"]] == ["failed"]
    again = rig.call("POST", f"/messages/{message_id}/resend")
    assert again.status_code == 200, again.text
    assert again.json()["message"]["status"] == "queued"
    assert [a["status"] for a in again.json()["attempts"]] == ["failed", "queued"]
    assert rig.call("POST", f"/messages/{message_id}/resend").status_code == 409
    assert rig.call("GET", f"/messages/{uuid4()}").status_code == 404
    assert rig.call("DELETE", f"/messages/{message_id}").status_code == 405


def test_the_quiet_hours_are_seen_and_changed() -> None:
    rig = Rig()
    assert rig.call("GET", "/settings").json()["quiet_start"] == "21:00"
    saved = rig.call("PUT", "/settings", {"quiet_start": "20:30", "quiet_end": "08:30"})
    assert saved.status_code == 200, saved.text
    assert (saved.json()["quiet_start"], saved.json()["quiet_end"]) == ("20:30", "08:30")
    bad = rig.call("PUT", "/settings", {"quiet_start": "08:30", "quiet_end": "08:30"})
    assert bad.status_code in (400, 422)


def test_each_route_needs_its_permission_and_the_persons_organization() -> None:
    rig = Rig()
    rig.allowed["see"] = False
    assert rig.call("GET", "/templates").status_code == 403
    assert rig.call("GET", f"/messages?contact_id={PERSON}").status_code == 403
    assert rig.call("GET", "/settings").status_code == 403
    rig.allowed["see"] = True
    rig.allowed["templates"] = False
    assert rig.call("PUT", "/templates/intake/order_received/text", {"body": ""}).status_code == (
        403
    )
    rig.allowed["settings"] = False
    body = {"quiet_start": "20:00", "quiet_end": "08:00"}
    assert rig.call("PUT", "/settings", body).status_code == 403
    rig.allowed["send"] = False
    assert rig.call("POST", f"/messages/{uuid4()}/resend").status_code == 403
    rig.app.dependency_overrides.pop(get_messaging)
    assert rig.call("GET", "/templates", tenant_ids=str(OTHER)).status_code == 403


def test_members_see_and_send_and_administrators_change_the_wording_and_hours() -> None:
    member = ROLE_DEFAULTS["member"]
    assert member[MESSAGING_SEE] == Level.READ and member[MESSAGING_SEND] == Level.WRITE
    assert member[MESSAGING_TEMPLATES_CHANGE] == Level.DENY
    assert member[MESSAGING_SETTINGS_CHANGE] == Level.DENY
    for role in ("owner", "admin"):
        assert all(
            ROLE_DEFAULTS[role][code] == Level.WRITE
            for code in (
                MESSAGING_SEE,
                MESSAGING_SEND,
                MESSAGING_TEMPLATES_CHANGE,
                MESSAGING_SETTINGS_CHANGE,
            )
        )


def test_each_template_carries_made_up_values_for_its_own_fields_only() -> None:
    rig = Rig()
    listed = rig.call("GET", "/templates?owner=intake").json()["templates"]
    for template in listed:
        assert set(template["sample"]) <= set(template["fields"]), template["key"]
        assert set(template["field_labels"]) == set(template["fields"])
    received = next(t for t in listed if (t["key"], t["channel"]) == ("order_received", "text"))
    assert received["sample"]["client_name"] == "Sample Medical Supply"
    one = rig.call("GET", "/templates/intake/order_received/text").json()
    assert one["sample"] == received["sample"]


def test_intakes_wording_is_checked_on_the_messaging_routes() -> None:
    rig = Rig()
    listed = rig.call("GET", "/templates?owner=intake").json()["templates"]
    # 13 from batch 3, 6 more from batch 4, the appeal letter from batch 5, and the
    # reminder the day before the setup by text and email, and the note on the cover sheet
    # of a request to the doctor, and the order-delayed notice by text and email (wave 3).
    assert len(listed) == 25
    path = "/templates/intake/order_received/text"
    refused = rig.call("PUT", path, {"body": "Your {diagnosis} order. Reply STOP"})
    assert refused.status_code == 400 and "is not a merge field" in refused.text
    long = "I agree to the terms of this sample document. " * 120  # about 5,500 characters
    paper = "/templates/intake/privacy_notice/document"
    saved = rig.call("PUT", paper, {"body": long})
    assert saved.status_code == 200, saved.text
    assert saved.json()["body"] == long.strip()
    assert rig.call("PUT", paper, {"body": "x" * 8001}).status_code in (400, 422)
