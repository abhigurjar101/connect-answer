"""Resupply's final parity routes over HTTP, with the records in memory: the primary mask
and tubing, the audience from a filter (preview, then a confirmed move), a draft broadcast
to it, question sets per order type, and the contact's page on a secure link (public, no
sign-in). All names are invented."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import UUID

import anyio
from fastapi import FastAPI
from fastapi.testclient import TestClient

from connect.hosts.api.app import create_app
from connect.modules.resupply.api.dependencies import ResupplyClient, get_resupply
from connect.modules.resupply.api.permissions import BROADCAST, CHANGE, SEE, SETTINGS
from connect.modules.resupply.api.public_routes import get_public_resupply
from connect.modules.resupply.application.ports import ContactState
from connect.modules.resupply.application.service import ResupplyService
from connect.modules.resupply.tests.fakes import (
    DraftBroadcasts,
    FixedBranches,
    FixedCoverage,
    KnownContacts,
    MemoryLinks,
    MemoryOrders,
    MemoryQuestionStore,
    MemoryResupplyStore,
    RaisedItems,
    SentAsks,
)
from connect.platform.config.settings import Settings

TENANT = UUID("11111111-1111-4111-8111-111111111111")
USER = UUID("33333333-3333-4333-8333-333333333333")
CONTACT = UUID("55555555-5555-4555-8555-555555555555")
BASE = f"/api/v1/tenants/{TENANT}/resupply"
PUBLIC = f"/api/v1/public/resupply/{TENANT}"
NOW = datetime(2026, 11, 26, 15, 0, tzinfo=UTC)
TODAY = date(2026, 11, 26)
HEADERS = {
    "x-connect-dev-kind": "client",
    "x-connect-dev-user-id": str(USER),
    "x-connect-dev-email": "person@example.test",
    "x-connect-dev-tenant-ids": str(TENANT),
}


def test_final_resupply_routes() -> None:
    app: FastAPI = create_app(Settings(env="local", auth_dev_bypass=True, anthropic_api_key=""))
    orders = MemoryOrders()
    links = MemoryLinks()
    broadcasts = DraftBroadcasts()
    service = ResupplyService(
        MemoryResupplyStore(),
        contacts=KnownContacts({CONTACT: ContactState(found=True)}),
        orders=orders,
        coverage=FixedCoverage(),
        branches=FixedBranches(),
        outreach=SentAsks(),
        queue=RaisedItems(),
        questions=MemoryQuestionStore(),
        links=links,
        broadcasts=broadcasts,
        now=lambda: NOW,
    )

    async def resupply() -> ResupplyClient:
        return ResupplyClient(tenant_id=TENANT, user_id=USER, resupply=service)

    async def public() -> AsyncIterator[ResupplyService]:
        yield service

    async def allowed() -> None:
        return None

    app.dependency_overrides[get_resupply] = resupply
    app.dependency_overrides[get_public_resupply] = public
    for needed in (SEE, CHANGE, SETTINGS, BROADCAST):
        for dependency in needed["dependencies"]:
            app.dependency_overrides[dependency.dependency] = allowed
    client = TestClient(app)

    def call(method: str, path: str, body: Any = None) -> Any:
        return client.request(method, BASE + path, json=body, headers=HEADERS)

    program = call(
        "POST",
        "/programs",
        {
            "name": "Masks",
            "items": [
                {"code": "A7030", "label": "Full face mask", "every_days": 30, "role": "mask"},
                {"code": "A7034", "label": "Nasal mask", "every_days": 30, "role": "mask"},
            ],
        },
    )
    assert program.status_code == 200, program.text
    assert program.json()["items"][1]["role"] == "mask"
    for code in ("A7030", "A7034"):
        orders.deliveries[(CONTACT, code)] = TODAY - timedelta(days=28)
    enrolment = call(
        "POST", "/enrolments", {"program_id": program.json()["id"], "contact_id": str(CONTACT)}
    ).json()

    primary = call(
        "PUT",
        f"/enrolments/{enrolment['id']}/primary/mask",
        {"code": "A7034", "product": "Nasal N1", "size": "Small", "reason": "fitted"},
    )
    assert primary.status_code == 200, primary.text
    assert primary.json()["primary"][0]["code"] == "A7034"
    history = call("GET", f"/enrolments/{enrolment['id']}/primary/history").json()
    assert history[0]["after"]["product"] == "Nasal N1" and history[0]["reason"] == "fitted"
    wrong = call("PUT", f"/enrolments/{enrolment['id']}/primary/hose", {"code": "A7034"})
    assert wrong.status_code == 400

    questions = call(
        "POST",
        "/question-sets",
        {
            "name": "Before we send",
            "order_types": ["resupply", ""],
            "questions": [{"key": "fits", "text": "Does it fit?", "kind": "yes_no"}],
        },
    )
    assert questions.status_code == 200, questions.text
    assert questions.json()["order_types"] == ["RESUPPLY"]

    preview = call("POST", "/enrolments/audience", {"statuses": ["active"]})
    assert preview.status_code == 200, preview.text
    assert preview.json()["count"] == 1 and preview.json()["contacts"] == 1
    drafted = call(
        "POST",
        "/enrolments/audience/broadcast",
        {
            "filter": {"statuses": ["active"]},
            "name": "Closed Friday",
            "body": "We are closed Friday. Reply STOP to opt out.",
            "expected": 1,
        },
    )
    assert drafted.status_code == 200, drafted.text
    assert drafted.json()["contacts"] == 1 and broadcasts.drafts

    # The ask carries a link; the contact's page is public.
    anyio.run(service.run, TENANT)
    cycle = call("GET", "/cycles").json()["cycles"][0]
    assert [i["code"] for i in cycle["items"]] == ["A7034"]
    assert cycle["items"][0]["product"] == "Nasal N1, Small"
    token = links.token_of(UUID(cycle["id"]))
    page = client.post(f"{PUBLIC}/link", json={"token": token})
    assert page.status_code == 200, page.text
    assert page.json()["state"] == "open" and page.json()["items"][0]["product"]
    assert page.json()["question"] is None  # the set is for another order type
    bad = client.post(f"{PUBLIC}/link", json={"token": "x" * 30})
    assert bad.status_code == 404
    done = client.post(
        f"{PUBLIC}/link/confirm", json={"token": token, "items": [{"code": "A7034", "quantity": 1}]}
    )
    assert done.status_code == 200, done.text
    assert done.json()["outcome"] == "confirmed" and orders.made
    again = client.post(f"{PUBLIC}/link", json={"token": token}).json()
    assert again["state"] == "used" and again["items"] == []

    moved = call(
        "POST",
        "/enrolments/audience/status",
        {"filter": {"statuses": ["active"]}, "to": "paused", "reason": "Recall", "expected": 2},
    )
    assert moved.status_code == 409
    moved = call(
        "POST",
        "/enrolments/audience/status",
        {"filter": {"statuses": ["active"]}, "to": "paused", "reason": "Recall", "expected": 1},
    )
    assert moved.status_code == 200 and moved.json()["done"] == 1
