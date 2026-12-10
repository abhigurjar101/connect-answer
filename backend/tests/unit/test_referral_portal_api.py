"""The referral portal over HTTP, with the records in memory: sign-in by emailed code, the
session handed back only as the portal's HttpOnly cookie and the BFF's header, the referral
source's routes refused without a session, a registration with a file, and the staff routes
with the permission each needs. All people are invented."""

from __future__ import annotations

import base64
from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from connect.hosts.api.app import create_app
from connect.integrations.captcha.fake import FAKE_PASS
from connect.modules.intake.api.referral_portal_routes import (
    CHANGE_SETTINGS,
    CHANGE_SOURCES,
    SEE_SETTINGS,
    SEE_SOURCES,
    SESSION_HEADER,
    SET_SESSION_HEADER,
    Door,
    Source,
    StaffClient,
    get_referral_door,
    get_referral_source,
    get_referral_staff,
)
from connect.modules.intake.tests.test_referral_portal import HOSPITAL, NORTH, PDF, TENANT, Portal
from connect.platform.common.errors import PermissionDeniedError
from connect.platform.config.settings import Settings
from connect.platform.security.catalog import (
    INTAKE_REFERRAL_SOURCES,
    ROLE_DEFAULTS,
    Level,
)

USER = UUID("33333333-3333-4333-8333-333333333333")
PUBLIC = f"/api/v1/public/portal/{TENANT}/referrals"
STAFF = f"/api/v1/tenants/{TENANT}/intake/referral-portal"
DENIED = "your permissions in this organization do not allow this"
PATIENT = {
    "first_name": "Testa",
    "last_name": "Sampleton",
    "dob": "1957-03-04",
    "zip": "75001",
    "needed": "Oxygen at home",
}


class Api:
    def __init__(self) -> None:
        self.settings = Settings(env="local", auth_dev_bypass=True, anthropic_api_key="")
        self.app: FastAPI = create_app(self.settings)
        self.portal = Portal()
        self.allowed = {"see_settings": True, "settings": True, "see": True, "change": True}
        self.client = TestClient(self.app)
        portal = self.portal

        async def door(request: Request) -> Door:
            return Door(TENANT, portal.sign_in, portal.desk, "203.0.113.9")

        async def source(request: Request) -> AsyncIterator[Source]:
            token = request.headers.get(SESSION_HEADER, "")
            _, user = await portal.sign_in.session(TENANT, token)
            yield Source(TENANT, user, portal.desk)

        async def staff() -> StaffClient:
            return StaffClient(TENANT, USER, portal.staff)

        def gate(name: str) -> Any:
            async def check() -> None:
                if not self.allowed[name]:
                    raise PermissionDeniedError(DENIED)

            return check

        self.app.dependency_overrides[get_referral_door] = door
        self.app.dependency_overrides[get_referral_source] = source
        self.app.dependency_overrides[get_referral_staff] = staff
        for name, needed in (
            ("see_settings", SEE_SETTINGS),
            ("settings", CHANGE_SETTINGS),
            ("see", SEE_SOURCES),
            ("change", CHANGE_SOURCES),
        ):
            self.app.dependency_overrides[needed["dependencies"][0].dependency] = gate(name)

    def staff_call(self, method: str, path: str, body: Any = None) -> Any:
        headers = {
            "x-connect-dev-kind": "client",
            "x-connect-dev-user-id": str(USER),
            "x-connect-dev-email": "person@example.test",
            "x-connect-dev-tenant-ids": str(TENANT),
        }
        return self.client.request(method, STAFF + path, json=body, headers=headers)

    def sign_in(self) -> str:
        assert self.staff_call("PUT", "/settings", {"enabled": True}).status_code == 200
        invited = self.staff_call(
            "POST",
            "/sources",
            {
                "place_id": str(HOSPITAL),
                "first_name": "Jamie",
                "last_name": "Navigator",
                "email": "nurse.sample@hospital.example",
            },
        )
        assert invited.status_code == 200, invited.text
        started = self.client.post(
            f"{PUBLIC}/sign-in",
            json={"email": "nurse.sample@hospital.example", "captcha": FAKE_PASS},
        )
        assert started.status_code == 200, started.text
        verified = self.client.post(
            f"{PUBLIC}/sign-in/{started.json()['challenge_id']}/verify",
            json={"code": self.portal.mail.codes[-1][1]},
        )
        assert verified.status_code == 200, verified.text
        token = verified.headers[SET_SESSION_HEADER]
        assert token and token not in verified.text
        cookie = verified.headers["set-cookie"]
        assert "HttpOnly" in cookie and "connect-portal=" in cookie
        self.client.cookies.clear()
        return token


def test_the_door_says_whether_online_referrals_are_open() -> None:
    api = Api()
    closed = api.client.get(PUBLIC).json()
    assert closed["open"] is False and closed["captcha"] == "fake"
    api.staff_call("PUT", "/settings", {"enabled": True, "welcome": "Send us your referrals."})
    opened = api.client.get(PUBLIC).json()
    assert opened["open"] is True and opened["welcome"] == "Send us your referrals."
    assert opened["organization"] == "Sample Medical Supply"


def test_a_referral_source_signs_in_and_sends_a_referral_with_a_file() -> None:
    api = Api()
    token = api.sign_in()
    assert api.client.get(f"{PUBLIC}/me").status_code == 401
    me = api.client.get(f"{PUBLIC}/me", headers={SESSION_HEADER: token}).json()
    assert me["facility"] == "Sample General Hospital"
    api.staff_call("PUT", f"/locations/{NORTH}", {"listed": True, "services": ["Oxygen"]})
    found = api.client.get(
        f"{PUBLIC}/locations", params={"zip": "75001"}, headers={SESSION_HEADER: token}
    ).json()
    assert [item["name"] for item in found["locations"]] == ["North Office"]
    sent = api.client.post(
        f"{PUBLIC}/submissions",
        headers={SESSION_HEADER: token},
        json={
            "patient": PATIENT,
            "branch_id": str(NORTH),
            "service": "Oxygen",
            "files": [
                {
                    "name": "order.pdf",
                    "kind": "order",
                    "content_type": "application/pdf",
                    "data": base64.b64encode(PDF).decode(),
                }
            ],
        },
    )
    assert sent.status_code == 200, sent.text
    body = sent.json()
    assert body["progress_label"] == "Received" and body["patient_name"] == "Testa Sampleton"
    mine = api.client.get(f"{PUBLIC}/submissions", headers={SESSION_HEADER: token}).json()
    assert mine["total"] == 1
    listed = api.staff_call("GET", "/submissions").json()
    # Staff lists show initials; the full registration is on the detail.
    assert listed["items"][0]["patient_name"] == "T. S."
    detail = api.staff_call("GET", f"/submissions/{body['id']}").json()
    assert {"name": "first_name", "label": "Patient first name", "value": "Testa"} in detail[
        "patient"
    ]
    file_id = detail["submission"]["files"][0]["id"]
    download = api.staff_call("GET", f"/submissions/{body['id']}/files/{file_id}")
    assert download.status_code == 200 and download.content == PDF


def test_a_file_that_is_not_a_document_is_refused() -> None:
    api = Api()
    token = api.sign_in()
    sent = api.client.post(
        f"{PUBLIC}/submissions",
        headers={SESSION_HEADER: token},
        json={
            "patient": PATIENT,
            "files": [
                {
                    "name": "order.pdf",
                    "kind": "order",
                    "content_type": "application/pdf",
                    "data": base64.b64encode(b"MZ not a pdf").decode(),
                }
            ],
        },
    )
    assert sent.status_code == 400
    assert "PDF files or pictures" in sent.text


def test_each_staff_route_asks_for_its_permission() -> None:
    api = Api()
    api.allowed["change"] = False
    refused = api.staff_call(
        "POST",
        "/sources",
        {
            "place_id": str(HOSPITAL),
            "first_name": "A",
            "last_name": "B",
            "email": "a@hospital.example",
        },
    )
    assert refused.status_code == 403
    assert api.staff_call("GET", "/sources").status_code == 200
    api.allowed["settings"] = False
    assert api.staff_call("PUT", "/settings", {"enabled": True}).status_code == 403
    api.allowed["see"] = False
    assert api.staff_call("GET", "/submissions").status_code == 403


def test_members_look_and_administrators_invite() -> None:
    assert ROLE_DEFAULTS["member"][INTAKE_REFERRAL_SOURCES] == Level.READ
    assert ROLE_DEFAULTS["admin"][INTAKE_REFERRAL_SOURCES] == Level.WRITE
    assert ROLE_DEFAULTS["owner"][INTAKE_REFERRAL_SOURCES] == Level.WRITE
