"""The Microsoft Graph mail adapter against a fake Microsoft: the sign-in link, the code
exchange with PKCE, sending as base64 MIME, saving rotated refresh tokens, reading replies,
how every failure is explained, and that no secret leaks."""

import base64
import json
from datetime import UTC, datetime
from email import message_from_bytes
from email.policy import SMTP
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from connect.integrations.email.microsoft import (
    CONSUMER_TENANT,
    MicrosoftMailClient,
    granted_names,
    root_message_id,
    scopes,
)
from connect.integrations.ports import (
    AdminConsentNeeded,
    MailboxAuthError,
    MailRejected,
    ReadDenied,
    SendAsDenied,
)
from connect.modules.outreach.domain.sending import compose
from connect.platform.common.errors import ServiceUnavailableError

CLIENT = "11111111-aaaa-4bbb-8ccc-222222222222"
SECRET = "ms-client-secret-value-123"
REFRESH = "refresh-token-1"
AFTER = datetime(2026, 11, 18, 9, 0, tzinfo=UTC)


def _id_token(tenant: str) -> str:
    def part(value: dict[str, str]) -> str:
        return base64.urlsafe_b64encode(json.dumps(value).encode()).decode().rstrip("=")

    return f"{part({'alg': 'none'})}.{part({'tid': tenant})}.sig"


class FakeMicrosoft:
    """Answers like login.microsoftonline.com and graph.microsoft.com."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.granted = "openid profile email offline_access User.Read Mail.Send Mail.Read"
        self.tenant = "contoso-tenant"
        self.profile: dict[str, object] = {"displayName": "Pat Lee", "mail": "Pat@Contoso.com"}
        self.token_status = 200
        self.token_error: dict[str, object] = {}
        self.next_refresh = REFRESH
        self.send_answers: list[httpx.Response] = []
        self.inbox: list[dict[str, object]] = []
        self.conversation: list[dict[str, object]] = []
        self.read_status = 200
        self.tokens_issued = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        url = str(request.url)
        if url.endswith("/oauth2/v2.0/token"):
            if self.token_status != 200:
                return httpx.Response(self.token_status, json=self.token_error)
            self.tokens_issued += 1
            return httpx.Response(
                200,
                json={
                    "access_token": f"access-{self.tokens_issued}",
                    "refresh_token": self.next_refresh,
                    "scope": self.granted,
                    "id_token": _id_token(self.tenant),
                },
            )
        if request.url.path == "/v1.0/me" and request.method == "GET":
            return httpx.Response(200, json=self.profile)
        if request.url.path.endswith("/sendMail"):
            if self.send_answers:
                return self.send_answers.pop(0)
            return httpx.Response(202)
        if "/mailFolders/" in request.url.path:
            if self.read_status != 200:
                return httpx.Response(
                    self.read_status, json={"error": {"code": "ErrorAccessDenied"}}
                )
            return httpx.Response(200, json={"value": self.inbox})
        if request.url.path.endswith("/messages"):
            return httpx.Response(200, json={"value": self.conversation})
        return httpx.Response(404, json={"error": {"code": "NotFound"}})

    def last(self, part: str) -> httpx.Request:
        return [item for item in self.requests if part in str(item.url)][-1]


def _client(fake: FakeMicrosoft) -> MicrosoftMailClient:
    return MicrosoftMailClient(
        client_id=CLIENT,
        client_secret=SECRET,
        client=httpx.Client(transport=httpx.MockTransport(fake)),
    )


def _raw(sender: str = "pat@contoso.com") -> bytes:
    return compose(
        from_address=sender, from_name="Pat", to="lead@example.com", subject="Hi", body="Hello"
    )


# Signing in


def test_the_sign_in_link_uses_pkce_and_asks_only_for_what_is_needed() -> None:
    client = _client(FakeMicrosoft())
    url = client.consent_url(
        redirect_uri="https://api.example.test/cb",
        state="the-state",
        code_challenge="challenge",
        read=False,
        shared=False,
        login_hint="pat@contoso.com",
    )
    parts = urlparse(url)
    query = {key: value[0] for key, value in parse_qs(parts.query).items()}
    assert parts.netloc == "login.microsoftonline.com" and "/common/" in parts.path
    assert query["client_id"] == CLIENT and query["code_challenge_method"] == "S256"
    assert query["code_challenge"] == "challenge" and query["state"] == "the-state"
    assert query["login_hint"] == "pat@contoso.com" and query["prompt"] == "select_account"
    asked = query["scope"].split()
    assert "offline_access" in asked and "https://graph.microsoft.com/Mail.Send" in asked
    assert not any("Mail.Read" in item or "ReadWrite" in item for item in asked)
    assert SECRET not in url


def test_reading_and_shared_mailboxes_ask_for_their_own_permissions() -> None:
    assert scopes(read=True, shared=False)[-2:] == (
        "https://graph.microsoft.com/Mail.Send",
        "https://graph.microsoft.com/Mail.Read",
    )
    assert scopes(read=True, shared=True)[-2:] == (
        "https://graph.microsoft.com/Mail.Send.Shared",
        "https://graph.microsoft.com/Mail.Read.Shared",
    )
    again = _client(FakeMicrosoft()).consent_url(
        redirect_uri="r", state="s", code_challenge="c", read=True, shared=True, again=True
    )
    assert "prompt=consent" in again


def test_connecting_trades_the_code_with_the_verifier_and_learns_the_mailbox() -> None:
    fake = FakeMicrosoft()
    connection = _client(fake).connect(
        redirect_uri="https://api.example.test/cb",
        code="the-code",
        code_verifier="v" * 43,
        shared=False,
    )
    sent = parse_qs(fake.last("/token").content.decode())
    assert sent["grant_type"] == ["authorization_code"] and sent["code"] == ["the-code"]
    assert sent["code_verifier"] == ["v" * 43] and sent["client_secret"] == [SECRET]
    assert connection.refresh_token == REFRESH
    assert connection.signed_in == "pat@contoso.com" and connection.display_name == "Pat Lee"
    assert connection.can_read and not connection.personal


def test_a_personal_account_is_recognized() -> None:
    fake = FakeMicrosoft()
    fake.tenant = CONSUMER_TENANT
    fake.profile = {"displayName": "Pat", "userPrincipalName": "pat@outlook.com"}
    connection = _client(fake).connect(redirect_uri="r", code="c", code_verifier="v", shared=False)
    assert connection.personal and connection.signed_in == "pat@outlook.com"


def test_sending_must_have_been_approved() -> None:
    fake = FakeMicrosoft()
    fake.granted = "openid profile User.Read Mail.Read"
    with pytest.raises(MailboxAuthError, match="Sending email was not approved"):
        _client(fake).connect(redirect_uri="r", code="c", code_verifier="v", shared=False)
    fake.granted = "openid User.Read https://graph.microsoft.com/Mail.Send"
    with pytest.raises(MailboxAuthError):
        # A shared mailbox needs Mail.Send.Shared.
        _client(fake).connect(redirect_uri="r", code="c", code_verifier="v", shared=True)
    assert granted_names("https://graph.microsoft.com/Mail.Send.Shared openid") == frozenset(
        {"mail.send.shared", "openid"}
    )


def test_an_organization_that_needs_it_approval_is_told_so() -> None:
    client = _client(FakeMicrosoft())
    refusal = client.refusal(
        "access_denied", "AADSTS65001: The user or administrator has not consented"
    )
    assert isinstance(refusal, AdminConsentNeeded)
    assert isinstance(
        client.refusal("invalid_request", "AADSTS90094: admin approval"), AdminConsentNeeded
    )
    plain = client.refusal("access_denied", "AADSTS65004: User declined to consent")
    assert not isinstance(plain, AdminConsentNeeded) and "cancelled" in str(plain)
    fake = FakeMicrosoft()
    fake.token_status = 400
    fake.token_error = {"error": "invalid_grant", "error_codes": [65001]}
    with pytest.raises(AdminConsentNeeded):
        _client(fake).connect(redirect_uri="r", code="c", code_verifier="v", shared=False)


def test_a_bad_app_secret_is_our_problem_not_the_customers() -> None:
    fake = FakeMicrosoft()
    fake.token_status = 401
    fake.token_error = {"error": "invalid_client", "error_description": f"bad secret {SECRET}"}
    with pytest.raises(ServiceUnavailableError) as caught:
        _client(fake).connect(redirect_uri="r", code="c", code_verifier="v", shared=False)
    assert SECRET not in caught.value.message


# Sending


def test_a_message_goes_to_send_mail_as_base64_mime_with_our_message_id() -> None:
    fake = FakeMicrosoft()
    sent = _client(fake).send(refresh_token=REFRESH, raw=_raw())
    request = fake.last("/sendMail")
    assert str(request.url) == "https://graph.microsoft.com/v1.0/me/sendMail"
    assert request.headers["content-type"] == "text/plain"
    assert request.headers["authorization"] == "Bearer access-1"
    message = message_from_bytes(base64.b64decode(request.content), policy=SMTP)
    assert message["Message-ID"] == sent.message_id == sent.thread_id
    assert sent.message_id.startswith("<") and sent.message_id.endswith("@contoso.com>")
    assert message["Subject"] == "Hi"


def test_a_shared_mailbox_sends_from_its_own_address() -> None:
    fake = FakeMicrosoft()
    _client(fake).send(
        refresh_token=REFRESH, raw=_raw("sam@contoso.com"), mailbox="sam@contoso.com"
    )
    assert fake.last("/sendMail").url.path == "/v1.0/users/sam@contoso.com/sendMail"


def test_the_access_token_is_reused_and_a_rotated_refresh_token_is_handed_back() -> None:
    fake = FakeMicrosoft()
    fake.next_refresh = "refresh-token-2"
    saved: list[str] = []
    client = _client(fake)
    client.send(refresh_token=REFRESH, raw=_raw(), rotated=saved.append)
    client.send(refresh_token=REFRESH, raw=_raw(), rotated=saved.append)
    # The new token works without another refresh.
    client.send(refresh_token="refresh-token-2", raw=_raw(), rotated=saved.append)
    assert saved == ["refresh-token-2"]
    assert fake.tokens_issued == 1


def test_an_expired_access_token_is_replaced_once() -> None:
    fake = FakeMicrosoft()
    fake.send_answers = [
        httpx.Response(401, json={"error": {"code": "InvalidAuthenticationToken"}})
    ]
    _client(fake).send(refresh_token=REFRESH, raw=_raw())
    assert fake.tokens_issued == 2
    assert len([item for item in fake.requests if item.url.path.endswith("/sendMail")]) == 2


@pytest.mark.parametrize(
    ("answer", "kind", "words"),
    [
        (
            httpx.Response(403, json={"error": {"code": "ErrorSendAsDenied"}}),
            SendAsDenied,
            "Send As",
        ),
        (httpx.Response(429, json={}), ServiceUnavailableError, "limiting"),
        (
            httpx.Response(403, json={"error": {"code": "ErrorAccessDenied"}}),
            MailboxAuthError,
            "again",
        ),
        (
            httpx.Response(404, json={"error": {"code": "MailboxNotEnabledForRESTAPI"}}),
            MailboxAuthError,
            "no Exchange Online",
        ),
        (
            httpx.Response(400, json={"error": {"code": "ErrorInvalidRecipients"}}),
            MailRejected,
            "would not",
        ),
        (httpx.Response(503, text="down"), ServiceUnavailableError, "Try again"),
    ],
)
def test_every_send_failure_is_explained(
    answer: httpx.Response, kind: type[Exception], words: str
) -> None:
    fake = FakeMicrosoft()
    fake.send_answers = [answer, answer]
    with pytest.raises(kind) as caught:
        _client(fake).send(refresh_token=REFRESH, raw=_raw())
    shown = getattr(caught.value, "message", str(caught.value))
    assert words in shown and REFRESH not in shown and SECRET not in shown


def test_a_revoked_sign_in_needs_reconnecting() -> None:
    fake = FakeMicrosoft()
    fake.token_status = 400
    fake.token_error = {"error": "invalid_grant", "error_codes": [70008]}
    with pytest.raises(MailboxAuthError, match="Connect your Microsoft mailbox again"):
        _client(fake).send(refresh_token=REFRESH, raw=_raw())


def test_microsoft_unreachable_is_a_try_again_later() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route")

    client = MicrosoftMailClient(
        client_id=CLIENT,
        client_secret=SECRET,
        client=httpx.Client(transport=httpx.MockTransport(refuse)),
    )
    with pytest.raises(ServiceUnavailableError):
        client.send(refresh_token=REFRESH, raw=_raw())


def test_without_an_app_microsoft_is_not_configured() -> None:
    assert not MicrosoftMailClient(client_id="", client_secret="").configured
    assert not MicrosoftMailClient(client_id=CLIENT, client_secret=" ").configured


# Reading replies


def _message(**values: object) -> dict[str, object]:
    found: dict[str, object] = {
        "id": "graph-id",
        "conversationId": "conv-1",
        "internetMessageId": "<reply-1@example.com>",
        "subject": "Re: Hi",
        "from": {"emailAddress": {"address": "Lead@Example.com"}},
        "receivedDateTime": "2026-11-18T10:00:00Z",
        "bodyPreview": "Sounds good, call me Tuesday",
        "internetMessageHeaders": [
            {"name": "In-Reply-To", "value": "<sam-2@contoso.com>"},
            {"name": "References", "value": "<sam-1@contoso.com> <sam-2@contoso.com>"},
        ],
    }
    found.update(values)
    return found


def test_a_reply_is_matched_to_the_first_email_of_its_conversation() -> None:
    fake = FakeMicrosoft()
    fake.inbox = [_message()]
    [reply] = _client(fake).inbox_since(refresh_token=REFRESH, after=AFTER, limit=20)
    assert reply.thread_id == "<sam-1@contoso.com>"
    assert reply.message_id == "<reply-1@example.com>"
    assert reply.from_address == "lead@example.com"
    assert reply.snippet.startswith("Sounds good") and not reply.automatic
    assert reply.received_at == datetime(2026, 11, 18, 10, 0, tzinfo=UTC)
    listing = fake.last("/mailFolders/Inbox/messages")
    assert "receivedDateTime ge 2026-11-18T09:00:00Z" in listing.url.params["$filter"]
    assert listing.url.params["$top"] == "20"


def test_mail_without_headers_is_matched_through_its_conversation() -> None:
    fake = FakeMicrosoft()
    fake.inbox = [_message(internetMessageHeaders=None, internetMessageId="<team-1@contoso.com>")]
    fake.conversation = [
        {"internetMessageId": "<team-1@contoso.com>", "sentDateTime": "2026-11-18T10:00:00Z"},
        {"internetMessageId": "<sam-1@contoso.com>", "sentDateTime": "2026-11-17T10:00:00Z"},
    ]
    [found] = _client(fake).inbox_since(refresh_token=REFRESH, after=AFTER, limit=5, folder="sent")
    assert found.thread_id == "<sam-1@contoso.com>"
    assert "/mailFolders/SentItems/messages" in str(fake.requests[1].url)
    assert "conversationId eq 'conv-1'" in fake.last("/me/messages").url.params["$filter"]


def test_a_first_email_is_not_its_own_reply_and_auto_replies_are_marked() -> None:
    fake = FakeMicrosoft()
    fake.inbox = [
        _message(internetMessageHeaders=None, internetMessageId="<sam-1@contoso.com>"),
        _message(
            internetMessageHeaders=[
                {"name": "In-Reply-To", "value": "<sam-1@contoso.com>"},
                {"name": "Auto-Submitted", "value": "auto-replied"},
            ]
        ),
    ]
    fake.conversation = [
        {"internetMessageId": "<sam-1@contoso.com>", "sentDateTime": "2026-11-17T10:00:00Z"}
    ]
    first, auto = _client(fake).inbox_since(refresh_token=REFRESH, after=AFTER, limit=5)
    assert first.thread_id == ""
    assert auto.thread_id == "<sam-1@contoso.com>" and auto.automatic


def test_reading_that_was_not_approved_is_told_apart() -> None:
    fake = FakeMicrosoft()
    fake.read_status = 403
    with pytest.raises(ReadDenied):
        _client(fake).inbox_since(refresh_token=REFRESH, after=AFTER, limit=5)


def test_the_root_of_a_conversation_comes_from_its_headers() -> None:
    assert root_message_id(in_reply_to="<b@x>", references="<a@x> <b@x>") == "<a@x>"
    assert root_message_id(in_reply_to="<b@x>", references="") == "<b@x>"
    assert root_message_id(in_reply_to="", references="") == ""
