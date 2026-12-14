"""The staff mailbox adapter against a fake Microsoft Graph: the calls it makes, text
bodies, files, a delete that only moves to Deleted Items, refusals, and which mailboxes an
organization may use. Synthetic data only; nothing leaves the machine."""

from __future__ import annotations

import base64
import json
from datetime import UTC, datetime

import httpx
import pytest

from connect.composition.messaging.staff_mailbox import build_staff_mailbox
from connect.integrations.email.fake_staff_mailbox import FakeStaffMailbox
from connect.integrations.email.graph_mailbox import GRAPH
from connect.integrations.email.graph_staff_mailbox import GraphAppStaffMailbox
from connect.integrations.ports import MailboxAuthError, MailDraft, MailFile
from connect.platform.common.errors import NotFoundError, ServiceUnavailableError
from connect.platform.config.settings import Settings

NOW = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)
BOX = "office@contoso.test"


class FakeGraph:
    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.status = 200

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if path.endswith("/oauth2/v2.0/token"):
            return httpx.Response(200, json={"access_token": "app-token", "expires_in": 3599})
        if self.status != 200:
            return httpx.Response(self.status, json={"error": {"code": "Denied"}})
        if "/mailFolders/" in path and path.rsplit("/", 1)[-1] in (
            "inbox",
            "sentitems",
            "drafts",
            "deleteditems",
            "junkemail",
            "archive",
        ):
            return httpx.Response(200, json={"id": f"id-{path.rsplit('/', 1)[-1]}"})
        if path.endswith("/mailFolders"):
            return httpx.Response(
                200,
                json={
                    "value": [
                        {
                            "id": "id-custom",
                            "displayName": "Orders",
                            "unreadItemCount": 0,
                            "totalItemCount": 3,
                        },
                        {
                            "id": "id-inbox",
                            "displayName": "Inbox",
                            "unreadItemCount": 2,
                            "totalItemCount": 9,
                        },
                    ]
                },
            )
        if path.endswith("/messages") and request.method == "GET":
            return httpx.Response(
                200,
                json={
                    "value": [
                        {
                            "id": "m/1",
                            "subject": "Hello",
                            "from": {"emailAddress": {"address": "A@Example.test", "name": "A"}},
                            "receivedDateTime": "2026-12-03T10:00:00Z",
                            "bodyPreview": "Hi",
                            "isRead": False,
                            "hasAttachments": True,
                            "flag": {"flagStatus": "flagged"},
                        }
                    ],
                    "@odata.nextLink": f"{GRAPH}/users/{BOX}/messages?$skip=1",
                },
            )
        if path.endswith("/attachments") and request.method == "GET":
            return httpx.Response(
                200,
                json={
                    "value": [
                        {
                            "id": "a1",
                            "name": "x.pdf",
                            "contentType": "application/pdf",
                            "size": 10,
                            "isInline": False,
                        },
                        {
                            "id": "a2",
                            "name": "logo.png",
                            "contentType": "image/png",
                            "size": 5,
                            "isInline": True,
                        },
                    ]
                },
            )
        if "/attachments/" in path:
            return httpx.Response(
                200,
                json={
                    "@odata.type": "#microsoft.graph.fileAttachment",
                    "name": "x.pdf",
                    "contentType": "application/pdf",
                    "contentBytes": base64.b64encode(b"%PDF synthetic").decode(),
                },
            )
        if path.endswith("/move"):
            return httpx.Response(201, json={"id": "moved-1"})
        if request.method == "GET":
            return httpx.Response(
                200,
                json={
                    "id": "m/1",
                    "subject": "Hello",
                    "from": {"emailAddress": {"address": "a@example.test"}},
                    "toRecipients": [{"emailAddress": {"address": BOX}}],
                    "ccRecipients": [{"emailAddress": {"address": "c@example.test"}}],
                    "bccRecipients": [],
                    "receivedDateTime": "2026-12-03T10:00:00Z",
                    "body": {"contentType": "text", "content": "Plain words"},
                    "isRead": False,
                    "parentFolderId": "id-inbox",
                    "conversationId": "conv",
                    "hasAttachments": True,
                },
            )
        return httpx.Response(202)


def _mailbox(graph: FakeGraph) -> GraphAppStaffMailbox:
    return GraphAppStaffMailbox(
        tenant_id="contoso-tenant",
        client_id="app-id",
        client_secret="app-secret",
        client=httpx.Client(transport=httpx.MockTransport(graph)),
        clock=lambda: NOW,
        sleep=lambda _s: None,
    )


def test_folders_come_in_outlook_order_with_counts() -> None:
    graph = FakeGraph()
    folders = _mailbox(graph).folders(BOX)
    assert [(f.name, f.well_known, f.unread) for f in folders] == [
        ("Inbox", "inbox", 2),
        ("Orders", "", 0),
    ]


def test_messages_message_and_files() -> None:
    graph = FakeGraph()
    box = _mailbox(graph)
    page = box.messages(BOX, "id-inbox", limit=25, unread_only=True)
    assert page.messages[0].sender.address == "a@example.test"
    assert page.messages[0].flagged and page.next_token.startswith(GRAPH)
    listed = graph.requests[-1]
    assert listed.url.params["$filter"] == "isRead eq false"
    assert listed.url.params["$orderby"] == "receivedDateTime desc"
    with pytest.raises(NotFoundError):
        box.messages(BOX, "id-inbox", limit=5, page_token="https://elsewhere.test/x")

    found = box.message(BOX, "m/1")
    asked = next(
        r for r in graph.requests if r.url.raw_path.split(b"?")[0].endswith(b"/messages/m%2F1")
    )
    assert 'outlook.body-content-type="text"' in asked.headers["Prefer"]
    assert found.body == "Plain words" and [f.id for f in found.attachments] == ["a1"]
    assert box.attachment(BOX, "m/1", "a1").data == b"%PDF synthetic"


def test_writing_and_a_delete_that_only_moves() -> None:
    graph = FakeGraph()
    box = _mailbox(graph)
    box.send(
        BOX,
        MailDraft(
            to=("a@example.test",),
            bcc=("b@example.test",),
            subject="S",
            body="B",
            attachments=(MailFile("n.txt", "text/plain", b"hi"),),
        ),
    )
    sent = json.loads(graph.requests[-1].content)
    assert graph.requests[-1].url.path.endswith("/sendMail")
    assert sent["message"]["bccRecipients"] == [{"emailAddress": {"address": "b@example.test"}}]
    assert sent["message"]["body"]["contentType"] == "Text"
    assert sent["message"]["attachments"][0]["contentBytes"] == base64.b64encode(b"hi").decode()

    box.reply(BOX, "m/1", body="ok", everyone=True)
    assert graph.requests[-1].url.path.endswith("/replyAll")
    box.forward(BOX, "m/1", to=["d@example.test"], body="fyi")
    assert graph.requests[-1].url.path.endswith("/forward")
    box.mark_read(BOX, "m/1", read=True)
    assert graph.requests[-1].method == "PATCH"
    box.delete(BOX, "m/1")
    last = graph.requests[-1]
    assert last.url.path.endswith("/move")
    assert json.loads(last.content) == {"destinationId": "deleteditems"}
    assert not any(r.method == "DELETE" for r in graph.requests)


def test_refusals_say_what_is_wrong() -> None:
    graph = FakeGraph()
    graph.status = 403
    with pytest.raises(MailboxAuthError, match=r"Mail.ReadWrite"):
        _mailbox(graph).message(BOX, "m/1")
    graph.status = 500
    with pytest.raises(ServiceUnavailableError):
        _mailbox(graph).mark_read(BOX, "m/1", read=True)
    with pytest.raises(NotFoundError):
        _mailbox(FakeGraph()).folders("not-a-mailbox")


def test_which_adapter_and_which_mailboxes() -> None:
    unset = Settings(env="dev", graph_tenant_id="", graph_client_id="", graph_client_secret="")
    assert build_staff_mailbox(unset) is None
    local = Settings(env="local", graph_tenant_id="", graph_client_id="", graph_client_secret="")
    assert isinstance(build_staff_mailbox(local), FakeStaffMailbox)
    built = build_staff_mailbox(
        Settings(env="dev", graph_tenant_id="t", graph_client_id="c", graph_client_secret="s")
    )
    assert isinstance(built, GraphAppStaffMailbox)

    tenant = "00000000-0000-4000-8000-0000000000aa"
    listed = Settings(env="dev", staff_mailbox_app_mailboxes=f"{tenant}=Office@Contoso.test")
    assert listed.staff_mailbox_allowed(tenant, "office@contoso.test")
    assert not listed.staff_mailbox_allowed(tenant, "other@contoso.test")
    assert not Settings(env="dev").staff_mailbox_allowed(tenant, BOX)
    assert Settings(env="local").staff_mailbox_allowed(tenant, BOX)
