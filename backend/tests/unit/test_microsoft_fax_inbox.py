"""Reading emailed faxes from a Microsoft mailbox, against a fake Microsoft: which messages
are asked for, which attached files are kept, a shared mailbox, a named folder, paging, and
a refused read."""

import base64
from datetime import UTC, datetime

import httpx
import pytest

from connect.integrations.email.microsoft import GRAPH, MicrosoftMailClient
from connect.integrations.ports import ReadDenied
from connect.platform.common.errors import ServiceUnavailableError

AFTER = datetime(2026, 11, 23, 9, 0, tzinfo=UTC)
PDF = b"%PDF-1.7 synthetic"
MAILBOX = "faxes@contoso.com"


def _file(name: str, data: bytes, **more: object) -> dict[str, object]:
    return {
        "@odata.type": "#microsoft.graph.fileAttachment",
        "id": f"att-{name}",
        "name": name,
        "contentType": "application/pdf",
        "contentBytes": base64.b64encode(data).decode(),
        "isInline": False,
        **more,
    }


def _message(number: int, minute: int = 0) -> dict[str, object]:
    return {
        "id": f"graph-{number}",
        "internetMessageId": f"<fax-{number}@faxservice.test>",
        "subject": "Fax from 5550100199",
        "from": {"emailAddress": {"address": "Fax@FaxService.test"}},
        "receivedDateTime": f"2026-11-23T10:{minute:02d}:00Z",
    }


class FakeMicrosoft:
    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.read_status = 200
        self.messages: list[dict[str, object]] = [_message(1, 0), _message(2, 5)]
        self.files: dict[str, list[dict[str, object]]] = {
            "graph-1": [
                _file("fax.pdf", PDF),
                _file("logo.png", b"png", isInline=True),
                {"@odata.type": "#microsoft.graph.itemAttachment", "id": "x", "name": "mail"},
                _file("broken.pdf", b"", contentBytes="not base64 !!"),
            ],
            "graph-2": [_file("logo.png", b"png", isInline=True)],
        }
        self.top_folders: list[dict[str, object]] = []
        self.inbox_folders: list[dict[str, object]] = []
        self.page_size = 0
        """0 gives every message on one page; otherwise pages of this many, with a link."""

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if path.endswith("/oauth2/v2.0/token"):
            return httpx.Response(
                200,
                json={
                    "access_token": "access-1",
                    "refresh_token": "refresh-2",
                    "scope": "Mail.Read",
                },
            )
        if self.read_status != 200:
            return httpx.Response(self.read_status, json={"error": {"code": "ErrorAccessDenied"}})
        if path.endswith("/mailFolders/Inbox/childFolders"):
            return httpx.Response(200, json={"value": self.inbox_folders})
        if path.endswith("/mailFolders"):
            return httpx.Response(200, json={"value": self.top_folders})
        if path.endswith("/messages") and "/mailFolders/" in path:
            if not self.page_size:
                return httpx.Response(200, json={"value": self.messages})
            start = int(request.url.params.get("skip", "0"))
            page = self.messages[start : start + self.page_size]
            body: dict[str, object] = {"value": page}
            if start + self.page_size < len(self.messages):
                body["@odata.nextLink"] = f"{GRAPH}{path}?skip={start + self.page_size}"
            return httpx.Response(200, json=body)
        if path.endswith("/attachments"):
            return httpx.Response(200, json={"value": self.files[path.split("/")[-2]]})
        return httpx.Response(404, json={"error": {"code": "NotFound"}})


def _client(fake: FakeMicrosoft) -> MicrosoftMailClient:
    return MicrosoftMailClient(
        client_id="11111111-aaaa-4bbb-8ccc-222222222222",
        client_secret="ms-client-secret-value-123",
        client=httpx.Client(transport=httpx.MockTransport(fake)),
    )


def test_messages_are_listed_without_their_files_and_files_are_loaded_one_by_one() -> None:
    fake = FakeMicrosoft()
    rotated: list[str] = []
    client = _client(fake)
    first, second = client.attachments_since(
        refresh_token="refresh-1", after=AFTER, limit=20, mailbox=MAILBOX, rotated=rotated.append
    )
    assert first.message_id == "<fax-1@faxservice.test>"
    assert first.from_address == "fax@faxservice.test"
    assert first.received_at == datetime(2026, 11, 23, 10, 0, tzinfo=UTC)
    assert (first.ref, second.ref) == ("graph-1", "graph-2")
    # Listing downloads nothing: a message already taken is never fetched again.
    assert first.attachments == ()
    assert not any(r.url.path.endswith("/attachments") for r in fake.requests)
    listing = next(r for r in fake.requests if r.url.path.endswith("/Inbox/messages"))
    assert listing.url.path == f"/v1.0/users/{MAILBOX}/mailFolders/Inbox/messages"
    assert listing.url.params["$filter"] == (
        "receivedDateTime ge 2026-11-23T09:00:00Z and hasAttachments eq true"
    )
    assert listing.url.params["$orderby"] == "receivedDateTime asc"
    files = client.fax_files(refresh_token="refresh-1", mailbox=MAILBOX, message=first.ref)
    assert [(a.name, a.data) for a in files] == [("fax.pdf", PDF)]
    assert fake.requests[-1].url.path == f"/v1.0/users/{MAILBOX}/messages/graph-1/attachments"
    assert rotated == ["refresh-2"]


def test_a_named_folder_is_found_by_its_name_and_only_it_is_read() -> None:
    fake = FakeMicrosoft()
    fake.inbox_folders = [{"id": "folder-77", "displayName": "Faxes"}]
    _client(fake).attachments_since(
        refresh_token="refresh-1", after=AFTER, limit=5, mailbox=MAILBOX, folder="faxes"
    )
    paths = [r.url.path for r in fake.requests if "/users/" in r.url.path]
    assert paths == [
        f"/v1.0/users/{MAILBOX}/mailFolders",
        f"/v1.0/users/{MAILBOX}/mailFolders/Inbox/childFolders",
        f"/v1.0/users/{MAILBOX}/mailFolders/folder-77/messages",
    ]
    assert fake.requests[1].url.params["$filter"] == "displayName eq 'faxes'"


def test_a_folder_that_is_not_there_reads_nothing_rather_than_the_inbox() -> None:
    fake = FakeMicrosoft()
    with pytest.raises(ServiceUnavailableError, match="fax folder"):
        _client(fake).attachments_since(
            refresh_token="refresh-1", after=AFTER, limit=5, mailbox=MAILBOX, folder="Faxes"
        )
    assert not any(r.url.path.endswith("/messages") for r in fake.requests)


def test_a_busy_mailbox_is_read_page_by_page_up_to_the_limit() -> None:
    fake = FakeMicrosoft()
    fake.messages = [_message(number, number % 60) for number in range(1, 8)]
    fake.page_size = 3
    found = _client(fake).attachments_since(
        refresh_token="refresh-1", after=AFTER, limit=5, mailbox=MAILBOX
    )
    assert [mail.ref for mail in found] == [f"graph-{n}" for n in range(1, 6)]
    pages = [r for r in fake.requests if r.url.path.endswith("/Inbox/messages")]
    assert len(pages) == 2
    # The next page's link carries its own query.
    assert pages[1].url.params.get("skip") == "3"


def test_a_refused_read_says_so() -> None:
    fake = FakeMicrosoft()
    fake.read_status = 403
    with pytest.raises(ReadDenied):
        _client(fake).attachments_since(refresh_token="refresh-1", after=AFTER, limit=5)
