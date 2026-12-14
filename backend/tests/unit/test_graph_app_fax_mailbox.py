"""Reading a fax mailbox with our own Entra app, against a fake Microsoft: only GET
requests, immutable ids, newest first, never past the look-back window, retries on
throttling, refused reads, and which organizations may use it. Synthetic data only."""

from __future__ import annotations

import base64
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import httpx
import pytest

from connect.composition.intake import wiring as hosts_intake
from connect.composition.messaging.wiring import build_provider
from connect.integrations.email.graph_mailbox import GRAPH, GraphAppFaxMailbox
from connect.integrations.messaging.twilio import TwilioMessaging
from connect.integrations.ports import FaxMail, MailboxAuthError, ReadDenied
from connect.modules.intake.domain.workflow import Settings as IntakeSettings
from connect.modules.intake.domain.workflow import clean_settings
from connect.modules.intake.infrastructure.repository import settings_from_json, settings_json
from connect.modules.intake.infrastructure.simulators import Outbox
from connect.platform.common.errors import ServiceUnavailableError, ValidationError
from connect.platform.config.settings import Settings

NOW = datetime(2026, 11, 27, 12, 0, tzinfo=UTC)
MAILBOX = "faxes@contoso.test"
TENANT = UUID("00000000-0000-4000-8000-0000000000aa")
OTHER = UUID("00000000-0000-4000-8000-0000000000bb")


def _message(number: int, hours_ago: float) -> dict[str, object]:
    when = (NOW - timedelta(hours=hours_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {
        "id": f"immutable-{number}",
        "subject": "Fax from 5550100199",
        "from": {"emailAddress": {"address": "Fax@FaxService.test"}},
        "receivedDateTime": when,
        "hasAttachments": True,
    }


class FakeGraph:
    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.token_status = 200
        self.read_statuses: list[int] = []
        """Statuses to answer reads with first, one per read, before the normal answer."""
        self.pages: list[list[dict[str, object]]] = [[_message(1, 1), _message(2, 5)]]

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if path.endswith("/oauth2/v2.0/token"):
            if self.token_status != 200:
                return httpx.Response(
                    self.token_status,
                    json={"error": "invalid_client", "error_codes": [7000215]},
                )
            return httpx.Response(200, json={"access_token": "app-token", "expires_in": 3599})
        if self.read_statuses:
            status = self.read_statuses.pop(0)
            return httpx.Response(
                status, headers={"Retry-After": "1"}, json={"error": {"code": "Throttled"}}
            )
        if path.endswith("/attachments"):
            return httpx.Response(
                200,
                json={
                    "value": [
                        {
                            "@odata.type": "#microsoft.graph.fileAttachment",
                            "id": "att-1",
                            "name": "fax.pdf",
                            "contentType": "application/pdf",
                            "contentBytes": base64.b64encode(b"%PDF-1.7 synthetic").decode(),
                            "isInline": False,
                        },
                        {
                            "@odata.type": "#microsoft.graph.fileAttachment",
                            "id": "att-2",
                            "name": "logo.png",
                            "contentType": "image/png",
                            "contentBytes": base64.b64encode(b"png").decode(),
                            "isInline": True,
                        },
                        {"@odata.type": "#microsoft.graph.itemAttachment", "id": "x"},
                    ]
                },
            )
        if path.endswith("/messages"):
            page = int(request.url.params.get("page", "0"))
            body: dict[str, Any] = {"value": self.pages[page]}
            if page + 1 < len(self.pages):
                body["@odata.nextLink"] = (
                    f"{GRAPH}/users/{MAILBOX}/mailFolders/Inbox/messages?page={page + 1}"
                )
            return httpx.Response(200, json=body)
        return httpx.Response(404, json={"error": {"code": "ErrorItemNotFound"}})


def _inbox(fake: FakeGraph, *, slept: list[float] | None = None, **more: Any) -> GraphAppFaxMailbox:
    return GraphAppFaxMailbox(
        tenant_id="contoso-tenant",
        client_id="app-id",
        client_secret="app-secret",
        mailbox=MAILBOX,
        client=httpx.Client(transport=httpx.MockTransport(fake)),
        clock=lambda: NOW,
        sleep=(slept.append if slept is not None else lambda _seconds: None),
        **more,
    )


def test_it_signs_in_as_the_app_and_only_ever_reads() -> None:
    fake = FakeGraph()
    inbox = _inbox(fake)

    mails = inbox.fetch(after=NOW - timedelta(days=30), limit=50)
    files = inbox.files(mails[0])

    token = fake.requests[0]
    assert token.method == "POST"
    assert token.url.path == "/contoso-tenant/oauth2/v2.0/token"
    form = dict(httpx.QueryParams(token.content.decode()))
    assert form["grant_type"] == "client_credentials"
    assert form["scope"] == "https://graph.microsoft.com/.default"
    reads = fake.requests[1:]
    assert reads and all(request.method == "GET" for request in reads)
    assert all(request.headers["Prefer"] == 'IdType="ImmutableId"' for request in reads)
    assert reads[0].url.path == f"/v1.0/users/{MAILBOX}/mailFolders/Inbox/messages"
    # Never further back than the window, however old `after` is; newest first.
    where = reads[0].url.params["$filter"]
    assert where == "receivedDateTime ge 2026-11-25T12:00:00Z and hasAttachments eq true"
    assert reads[0].url.params["$orderby"] == "receivedDateTime desc"
    assert [mail.message_id for mail in mails] == ["immutable-1", "immutable-2"]
    assert mails[0].ref == "immutable-1"
    assert mails[0].from_address == "fax@faxservice.test"
    assert [item.name for item in files] == ["fax.pdf"]


def test_a_later_start_than_the_window_is_kept() -> None:
    fake = FakeGraph()
    _inbox(fake).fetch(after=NOW - timedelta(hours=3), limit=50)
    assert (
        fake.requests[1]
        .url.params["$filter"]
        .startswith("receivedDateTime ge 2026-11-27T09:00:00Z")
    )


def test_the_look_back_is_a_setting_in_days() -> None:
    fake = FakeGraph()
    _inbox(fake, lookback_days=5).fetch(after=NOW - timedelta(days=30), limit=50)
    assert "2026-11-22T12:00:00Z" in fake.requests[1].url.params["$filter"]


def test_paging_stops_at_the_window_and_at_the_limit() -> None:
    fake = FakeGraph()
    fake.pages = [[_message(1, 1)], [_message(2, 2), _message(3, 80)], [_message(4, 90)]]
    mails = _inbox(fake).fetch(after=NOW - timedelta(days=30), limit=50)
    assert [mail.message_id for mail in mails] == ["immutable-1", "immutable-2"]
    listings = [request for request in fake.requests if request.url.path.endswith("/messages")]
    assert len(listings) == 2

    fake = FakeGraph()
    fake.pages = [[_message(1, 1), _message(2, 2)], [_message(3, 3)]]
    assert len(_inbox(fake).fetch(after=NOW - timedelta(days=1), limit=1)) == 1
    assert len([r for r in fake.requests if r.url.path.endswith("/messages")]) == 1


def test_counting_every_message_leaves_out_the_attachment_filter() -> None:
    fake = FakeGraph()
    _inbox(fake).messages(after=NOW - timedelta(days=9), limit=10, with_files=False)
    assert fake.requests[1].url.params["$filter"] == "receivedDateTime ge 2026-11-25T12:00:00Z"


def test_a_throttled_read_is_tried_again_a_bounded_number_of_times() -> None:
    fake = FakeGraph()
    fake.read_statuses = [429, 503]
    slept: list[float] = []
    mails = _inbox(fake, slept=slept).fetch(after=NOW - timedelta(days=1), limit=5)
    assert len(mails) == 2
    assert slept == [1.0, 1.0]

    fake = FakeGraph()
    fake.read_statuses = [503, 503, 503]
    with pytest.raises(ServiceUnavailableError):
        _inbox(fake).fetch(after=NOW, limit=5)


def test_a_refused_read_and_refused_credentials_are_named() -> None:
    fake = FakeGraph()
    fake.read_statuses = [403]
    with pytest.raises(ReadDenied):
        _inbox(fake).fetch(after=NOW, limit=5)

    fake = FakeGraph()
    fake.token_status = 401
    with pytest.raises(MailboxAuthError):
        _inbox(fake).fetch(after=NOW, limit=5)


def test_the_token_is_kept_until_near_its_end() -> None:
    fake = FakeGraph()
    inbox = _inbox(fake)
    inbox.fetch(after=NOW, limit=5)
    inbox.files(FaxMail("immutable-1", "", "", NOW, (), ref="immutable-1"))
    tokens = [r for r in fake.requests if r.url.path.endswith("/token")]
    assert len(tokens) == 1


def _settings(**values: Any) -> Settings:
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        graph_tenant_id="contoso-tenant",
        graph_client_id="app-id",
        graph_client_secret="app-secret",
        **values,
    )


def test_only_a_mailbox_staff_allowed_for_the_organization_is_read_by_the_app() -> None:
    listed = _settings(env="dev", intake_fax_app_mailboxes=f"{TENANT}={MAILBOX.upper()}")
    assert hosts_intake.app_fax_inbox(listed, TENANT, MAILBOX) is not None
    assert hosts_intake.app_fax_inbox(listed, OTHER, MAILBOX) is None
    assert hosts_intake.app_fax_inbox(listed, TENANT, "someone@contoso.test") is None
    # Outside a developer's machine nothing is read without the list.
    assert hosts_intake.app_fax_inbox(_settings(env="dev"), TENANT, MAILBOX) is None
    assert hosts_intake.app_fax_inbox(_settings(env="local"), TENANT, MAILBOX) is not None
    # Without the app's credentials there is no reader.
    bare = Settings(_env_file=None, env="local")  # type: ignore[call-arg]
    assert hosts_intake.app_fax_inbox(bare, TENANT, MAILBOX) is None


def test_the_fax_source_is_kept_with_the_settings_and_checked() -> None:
    chosen = IntakeSettings(fax_mailbox=MAILBOX, fax_source="app")
    assert settings_from_json(settings_json(chosen)).fax_source == "app"
    assert settings_from_json({}).fax_source == "connected"
    with pytest.raises(ValidationError):
        clean_settings(IntakeSettings(fax_source="imap"))  # type: ignore[arg-type]


def test_on_a_developers_machine_texts_and_doctor_emails_are_held() -> None:

    twilio = {
        "twilio_account_sid": "AC-not-real",
        "twilio_auth_token": "not-real",
        "twilio_from_number": "+15550100100",
        "email_from": "sender@contoso.test",
    }
    held = _settings(env="local", **twilio)
    sender, _delivery = build_provider(held)
    assert isinstance(sender, Outbox)
    outside = hosts_intake.build_outside(held)
    assert outside.email is None and outside.email_files is None
    assert isinstance(outside.fax, Outbox)

    live = _settings(env="local", local_live_sends=True, **twilio)
    assert isinstance(build_provider(live)[0], TwilioMessaging)
    assert build_provider(_settings(env="dev", **twilio))[0] is not None
    assert not _settings(env="dev", **twilio).sends_held
