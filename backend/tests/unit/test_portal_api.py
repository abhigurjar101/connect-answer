"""The patient portal over HTTP, with the records in memory: sign-in by code, the session
handed back only as an HttpOnly cookie and the BFF's header, patient routes refused
without a session, a caregiver choosing a patient, a request, the staff routes and the
permission each needs, and the role defaults. All people are invented."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from connect.hosts.api.app import create_app
from connect.integrations.captcha.fake import FAKE_PASS
from connect.modules.portal.api.dependencies import (
    SESSION_HEADER,
    SET_SESSION_HEADER,
    PatientClient,
    PortalClient,
    PortalDoor,
    get_door,
    get_patient,
    get_portal,
    session_token,
)
from connect.modules.portal.api.permissions import CHANGE, SEE, SETTINGS
from connect.modules.portal.domain.requests import PortalSettings
from connect.modules.portal.tests.test_portal import CAREGIVER, JORDAN, RILEY, TENANT, Rig
from connect.platform.common.errors import PermissionDeniedError
from connect.platform.config.settings import Settings
from connect.platform.security.catalog import (
    PORTAL_CHANGE,
    PORTAL_SEE,
    PORTAL_SETTINGS_CHANGE,
    ROLE_DEFAULTS,
    Level,
)

USER = UUID("33333333-3333-4333-8333-333333333333")
PUBLIC = f"/api/v1/public/portal/{TENANT}"
STAFF = f"/api/v1/tenants/{TENANT}/portal"
DENIED = "your permissions in this organization do not allow this"
ADDRESS = {"address": "1 Sample St", "city": "Springfield", "state": "IL", "zip": "62701"}


class Api:
    def __init__(self) -> None:
        self.settings = Settings(env="local", auth_dev_bypass=True, anthropic_api_key="")
        self.app: FastAPI = create_app(self.settings)
        self.rig = Rig()
        self.rig.store.portal_settings[TENANT] = PortalSettings(TENANT, everyone=True)
        self.allowed = {"see": True, "change": True, "settings": True}
        self.client = TestClient(self.app)
        rig = self.rig

        async def door(request: Request) -> PortalDoor:
            return PortalDoor(TENANT, rig.sign_in, "203.0.113.9")

        async def patient(request: Request) -> AsyncIterator[PatientClient]:
            token = session_token(request, self.settings)
            found = await rig.sign_in.session(TENANT, token)
            yield PatientClient(TENANT, found, rig.portal, rig.sign_in, token)

        async def staff() -> PortalClient:
            return PortalClient(TENANT, USER, rig.staff)

        def gate(name: str) -> Any:
            async def check() -> None:
                if not self.allowed[name]:
                    raise PermissionDeniedError(DENIED)

            return check

        self.app.dependency_overrides[get_door] = door
        self.app.dependency_overrides[get_patient] = patient
        self.app.dependency_overrides[get_portal] = staff
        for name, needed in (("see", SEE), ("change", CHANGE), ("settings", SETTINGS)):
            self.app.dependency_overrides[needed["dependencies"][0].dependency] = gate(name)

    def staff_call(self, method: str, path: str, body: Any = None) -> Any:
        headers = {
            "x-connect-dev-kind": "client",
            "x-connect-dev-user-id": str(USER),
            "x-connect-dev-email": "person@example.test",
            "x-connect-dev-tenant-ids": str(TENANT),
        }
        return self.client.request(method, STAFF + path, json=body, headers=headers)

    def sign_in(
        self, address: str = "5550100111", dob: str = "1950-03-04", kind: str = "text"
    ) -> str:
        started = self.client.post(
            f"{PUBLIC}/sign-in",
            json={"kind": kind, "address": address, "dob": dob, "captcha": FAKE_PASS},
        )
        assert started.status_code == 200, started.text
        verified = self.client.post(
            f"{PUBLIC}/sign-in/{started.json()['challenge_id']}/verify",
            json={"code": self.rig.sent.last_code()},
        )
        assert verified.status_code == 200, verified.text
        token = verified.headers[SET_SESSION_HEADER]
        assert token and token not in verified.text
        cookie = verified.headers["set-cookie"]
        assert "HttpOnly" in cookie and "connect-portal=" in cookie
        self.client.cookies.clear()
        return token


def test_sign_in_hands_the_session_to_the_bff_and_never_to_the_page() -> None:
    api = Api()
    token = api.sign_in()
    assert api.client.get(f"{PUBLIC}/home").status_code == 401
    me = api.client.get(f"{PUBLIC}/session", headers={SESSION_HEADER: token})
    assert me.status_code == 200
    assert me.json()["contact_id"] == str(RILEY)
    assert me.json()["patients"] == [{"contact_id": str(RILEY), "name": "Riley F."}]
    home = api.client.get(f"{PUBLIC}/home", headers={SESSION_HEADER: token})
    assert home.json()["open_orders"] == 0
    out = api.client.post(f"{PUBLIC}/sign-out", headers={SESSION_HEADER: token})
    assert out.status_code == 200
    assert out.headers[SET_SESSION_HEADER] == ""
    assert api.client.get(f"{PUBLIC}/home", headers={SESSION_HEADER: token}).status_code == 401


def test_a_stranger_gets_the_same_answer_and_the_captcha_is_needed() -> None:
    api = Api()
    known = api.client.post(
        f"{PUBLIC}/sign-in",
        json={"kind": "text", "address": "5550100111", "dob": "1950-03-04", "captcha": FAKE_PASS},
    ).json()
    unknown = api.client.post(
        f"{PUBLIC}/sign-in",
        json={"kind": "text", "address": "5550100999", "dob": "1950-03-04", "captcha": FAKE_PASS},
    ).json()
    assert known["message"] == unknown["message"]
    assert known["sent_to"] == "(***) ***-**11"
    refused = api.client.post(
        f"{PUBLIC}/sign-in",
        json={"kind": "text", "address": "5550100111", "dob": "1950-03-04", "captcha": ""},
    )
    assert refused.status_code == 400


def test_a_caregiver_chooses_and_asks_for_a_change() -> None:
    api = Api()
    token = api.sign_in("casey@example.test", "1950-03-04", "email")
    headers = {SESSION_HEADER: token}
    me = api.client.get(f"{PUBLIC}/session", headers=headers).json()
    assert me["contact_id"] is None
    assert {p["contact_id"] for p in me["patients"]} == {str(RILEY), str(JORDAN)}
    assert api.client.get(f"{PUBLIC}/orders", headers=headers).status_code == 403
    chosen = api.client.post(
        f"{PUBLIC}/session/patient", json={"contact_id": str(JORDAN)}, headers=headers
    )
    assert chosen.json()["contact_id"] == str(JORDAN)
    asked = api.client.post(
        f"{PUBLIC}/requests",
        json={"kind": "details", "values": ADDRESS},
        headers=headers,
    )
    assert asked.status_code == 200, asked.text
    assert asked.json()["status"] == "pending"
    assert api.rig.sent.codes[-1][0] == CAREGIVER

    listed = api.staff_call("GET", "/requests?status=pending")
    assert listed.json()["total"] == 1
    assert listed.json()["items"][0]["fields"] == []
    request_id = listed.json()["items"][0]["id"]
    one = api.staff_call("GET", f"/requests/{request_id}").json()
    assert {"name": "city", "label": "City", "value": "Springfield"} in one["request"]["fields"]
    assert one["on_file"]["first_name"] == "Riley"
    decided = api.staff_call(
        "POST", f"/requests/{request_id}/decision", {"approve": True, "reason": ""}
    )
    assert decided.json()["status"] == "approved"
    assert api.rig.records.applied == [(JORDAN, ADDRESS)]


def test_staff_routes_need_their_permission() -> None:
    api = Api()
    assert api.staff_call("GET", f"/contacts/{RILEY}").status_code == 200
    api.allowed["see"] = False
    assert api.staff_call("GET", f"/contacts/{RILEY}").status_code == 403
    api.allowed["change"] = False
    assert api.staff_call("PUT", f"/contacts/{RILEY}/access", {"enabled": False}).status_code == 403
    assert (
        api.staff_call("POST", f"/contacts/{RILEY}/invite", {"channel": "text"}).status_code == 403
    )
    api.allowed["settings"] = False
    assert (
        api.staff_call("PUT", "/settings", {"everyone": True, "document_kinds": []}).status_code
        == 403
    )
    api.allowed.update(see=True, change=True, settings=True)
    invited = api.staff_call("POST", f"/contacts/{RILEY}/invite", {"channel": "text", "days": 3})
    assert invited.status_code == 200, invited.text
    assert "token" not in invited.json()
    saved = api.staff_call("PUT", "/settings", {"everyone": False, "document_kinds": ["DT"]})
    assert saved.json()["document_kinds"] == ["DT"]
    assert {k["code"] for k in saved.json()["known_kinds"]} == {"DT", "INV"}


def test_the_openapi_names_each_staff_permission_and_none_on_the_patient_routes() -> None:
    api = Api()
    paths = api.app.openapi()["paths"]
    assert (
        paths["/api/v1/tenants/{tenant_id}/portal/settings"]["put"]["x-required-permission"]["code"]
        == PORTAL_SETTINGS_CHANGE
    )
    assert "x-required-permission" not in paths["/api/v1/public/portal/{tenant_id}/home"]["get"]


def test_members_see_and_work_the_portal_but_not_its_settings() -> None:
    member = ROLE_DEFAULTS["member"]
    assert member[PORTAL_SEE] == Level.READ
    assert member[PORTAL_CHANGE] == Level.WRITE
    assert member[PORTAL_SETTINGS_CHANGE] == Level.DENY
    assert ROLE_DEFAULTS["admin"][PORTAL_SETTINGS_CHANGE] == Level.WRITE
