"""The Google adapter against a fake Google: what it asks for, how it reads the answers,
and that it never leaks a secret."""

import base64
import json
from collections.abc import Callable
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from connect.integrations.email.google import (
    SEND_URL,
    TOKEN_URL,
    USERINFO_URL,
    GoogleMailClient,
)
from connect.integrations.ports import MailboxAuthError, MailRejected
from connect.platform.common.errors import ServiceUnavailableError

CLIENT = "123-abc.apps.googleusercontent.com"
SECRET = "GOCSPX-not-a-real-secret"
REFRESH = "1//refresh-token"
REDIRECT = "https://api.example.test/api/v1/outreach/google/callback"
RAW = b"From: a@example.test\r\nTo: b@example.test\r\nSubject: Hi\r\n\r\nHello"

Handler = Callable[[httpx.Request], httpx.Response]


class Google:
    """A fake Google. `routes` maps a URL to what it answers, in order."""

    def __init__(self, **routes: list[httpx.Response]) -> None:
        self.routes = {url: list(answers) for url, answers in routes.items()}
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        answers = self.routes[str(request.url)]
        return answers.pop(0) if len(answers) > 1 else answers[0]

    def client(self) -> GoogleMailClient:
        return GoogleMailClient(client=httpx.Client(transport=httpx.MockTransport(self)))

    def sent(self, url: str) -> list[httpx.Request]:
        return [item for item in self.requests if str(item.url) == url]


def _token(access: str = "access-1") -> httpx.Response:
    return httpx.Response(200, json={"access_token": access, "expires_in": 3599})


def _sent(message_id: str = "msg-1") -> httpx.Response:
    return httpx.Response(
        200, json={"id": message_id, "threadId": f"t-{message_id}", "labelIds": ["SENT"]}
    )


def _error(status: int, reason: str = "", *, state: str = "") -> httpx.Response:
    return httpx.Response(status, json={"error": {"errors": [{"reason": reason}], "status": state}})


def test_consent_url_asks_to_send_and_to_see_replies_and_for_a_refresh_token() -> None:
    url = GoogleMailClient().consent_url(
        client_id=CLIENT, redirect_uri=REDIRECT, state="s1", login_hint="pat@example.test"
    )
    query = parse_qs(urlparse(url).query)
    assert url.startswith("https://accounts.google.com/o/oauth2/v2/auth?")
    assert query["client_id"] == [CLIENT]
    assert query["redirect_uri"] == [REDIRECT]
    assert query["access_type"] == ["offline"]
    assert query["prompt"] == ["consent"]
    assert query["state"] == ["s1"]
    assert query["login_hint"] == ["pat@example.test"]
    scopes = query["scope"][0].split()
    assert "https://www.googleapis.com/auth/gmail.send" in scopes
    # Reading is read only. It never asks to change or delete mail.
    assert "https://www.googleapis.com/auth/gmail.readonly" in scopes
    assert not any(
        "modify" in item or "compose" in item or "mail.google.com" in item for item in scopes
    )


def test_connect_returns_the_refresh_token_and_the_mailbox_address() -> None:
    google = Google(
        **{
            TOKEN_URL: [
                httpx.Response(
                    200,
                    json={
                        "access_token": "a",
                        "refresh_token": REFRESH,
                        "scope": "openid email https://www.googleapis.com/auth/gmail.send",
                    },
                )
            ],
            USERINFO_URL: [httpx.Response(200, json={"email": "Pat@Example.Test"})],
        }
    )
    connection = google.client().connect(
        client_id=CLIENT, client_secret=SECRET, redirect_uri=REDIRECT, code="the-code"
    )
    assert (connection.refresh_token, connection.address) == (REFRESH, "pat@example.test")
    form = google.sent(TOKEN_URL)[0].content.decode()
    assert "grant_type=authorization_code" in form and "code=the-code" in form


@pytest.mark.parametrize(
    ("answer", "words"),
    [
        (httpx.Response(401, json={"error": "invalid_client"}), "client secret"),
        (httpx.Response(400, json={"error": "redirect_uri_mismatch"}), "redirect address"),
        (httpx.Response(400, json={"error": "invalid_grant"}), "Connect your Google account"),
        (
            httpx.Response(200, json={"access_token": "a", "scope": "openid email"}),
            "permission to send",
        ),
        (
            httpx.Response(
                200,
                json={"access_token": "a", "refresh_token": "r", "scope": "openid email"},
            ),
            "Sending email was not approved",
        ),
    ],
)
def test_connect_explains_what_went_wrong(answer: httpx.Response, words: str) -> None:
    google = Google(**{TOKEN_URL: [answer]})
    with pytest.raises(MailboxAuthError, match=words):
        google.client().connect(
            client_id=CLIENT, client_secret=SECRET, redirect_uri=REDIRECT, code="c"
        )


def test_send_posts_the_message_and_reuses_one_access_token() -> None:
    google = Google(**{TOKEN_URL: [_token()], SEND_URL: [_sent("m1"), _sent("m2")]})
    mail = google.client()
    first = mail.send(client_id=CLIENT, client_secret=SECRET, refresh_token=REFRESH, raw=RAW)
    second = mail.send(client_id=CLIENT, client_secret=SECRET, refresh_token=REFRESH, raw=RAW)
    assert (first.message_id, second.message_id) == ("m1", "m2")
    assert len(google.sent(TOKEN_URL)) == 1
    request = google.sent(SEND_URL)[0]
    assert request.headers["authorization"] == "Bearer access-1"
    assert base64.urlsafe_b64decode(json.loads(request.content)["raw"]) == RAW


def test_a_rejected_access_token_is_replaced_once() -> None:
    google = Google(
        **{
            TOKEN_URL: [_token("old"), _token("new")],
            SEND_URL: [httpx.Response(401, json={}), _sent("m1")],
        }
    )
    sent = google.client().send(
        client_id=CLIENT, client_secret=SECRET, refresh_token=REFRESH, raw=RAW
    )
    assert sent.message_id == "m1"
    assert [item.headers["authorization"] for item in google.sent(SEND_URL)] == [
        "Bearer old",
        "Bearer new",
    ]


@pytest.mark.parametrize(
    ("answer", "error", "words"),
    [
        (_error(403, "accessNotConfigured"), MailboxAuthError, "Gmail API is not turned on"),
        (_error(403, "insufficientPermissions"), MailboxAuthError, "would not let us send"),
        (_error(403, "dailyLimitExceeded"), ServiceUnavailableError, "limiting"),
        (_error(429, ""), ServiceUnavailableError, "limiting"),
        (_error(503, ""), ServiceUnavailableError, "Try again later"),
        (_error(400, "invalidArgument"), MailRejected, "would not send this message"),
    ],
)
def test_send_sorts_failures_into_the_kinds_the_caller_handles(
    answer: httpx.Response, error: type[Exception], words: str
) -> None:
    google = Google(**{TOKEN_URL: [_token()], SEND_URL: [answer]})
    with pytest.raises(error, match=words):
        google.client().send(client_id=CLIENT, client_secret=SECRET, refresh_token=REFRESH, raw=RAW)


def test_a_revoked_refresh_token_asks_the_person_to_connect_again() -> None:
    google = Google(**{TOKEN_URL: [httpx.Response(400, json={"error": "invalid_grant"})]})
    with pytest.raises(MailboxAuthError, match="Connect your Google account again"):
        google.client().send(client_id=CLIENT, client_secret=SECRET, refresh_token=REFRESH, raw=RAW)


def test_an_unreachable_google_is_a_try_again_error_that_leaks_nothing() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("no answer")

    mail = GoogleMailClient(client=httpx.Client(transport=httpx.MockTransport(refuse)))
    with pytest.raises(ServiceUnavailableError) as caught:
        mail.send(client_id=CLIENT, client_secret=SECRET, refresh_token=REFRESH, raw=RAW)
    assert SECRET not in str(caught.value) and REFRESH not in str(caught.value)


def test_send_returns_the_conversation_so_a_reply_can_be_matched() -> None:
    google = Google(**{TOKEN_URL: [_token()], SEND_URL: [_sent("m9")]})
    sent = google.client().send(
        client_id=CLIENT, client_secret=SECRET, refresh_token=REFRESH, raw=RAW
    )
    assert (sent.message_id, sent.thread_id) == ("m9", "t-m9")


MESSAGES = "https://gmail.googleapis.com/gmail/v1/users/me/messages"


def _inbox(*, listing: httpx.Response, messages: dict[str, httpx.Response]) -> GoogleMailClient:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == TOKEN_URL:
            return _token()
        path = url.split("?")[0]
        if path == MESSAGES:
            return listing
        return messages[path.rsplit("/", 1)[1]]

    return GoogleMailClient(client=httpx.Client(transport=httpx.MockTransport(handler)))


def _message(
    message_id: str, *, sender: str, subject: str, snippet: str, auto: str = ""
) -> httpx.Response:
    headers = [
        {"name": "From", "value": sender},
        {"name": "Subject", "value": subject},
    ]
    if auto:
        headers.append({"name": "Auto-Submitted", "value": auto})
    return httpx.Response(
        200,
        json={
            "id": message_id,
            "threadId": f"t-{message_id}",
            "snippet": snippet,
            "internalDate": "1795000000000",
            "payload": {"headers": headers},
        },
    )


def test_inbox_since_reads_only_the_sender_subject_preview_and_conversation() -> None:
    from datetime import UTC, datetime

    google = _inbox(
        listing=httpx.Response(200, json={"messages": [{"id": "a"}, {"id": "b"}]}),
        messages={
            "a": _message(
                "a", sender="Lee <lee@acme.test>", subject="Re: Hi", snippet="Sounds good"
            ),
            "b": _message(
                "b",
                sender="x@acme.test",
                subject="Out of office",
                snippet="Back Monday",
                auto="auto-replied",
            ),
        },
    )
    found = google.inbox_since(
        client_id=CLIENT,
        client_secret=SECRET,
        refresh_token=REFRESH,
        after=datetime(2026, 11, 1, tzinfo=UTC),
        limit=50,
    )
    assert [item.message_id for item in found] == ["a", "b"]
    assert found[0].from_address == "lee@acme.test"
    assert found[0].thread_id == "t-a"
    assert found[0].snippet == "Sounds good"
    assert found[0].automatic is False
    assert found[1].automatic is True


def test_an_empty_inbox_gives_nothing() -> None:
    from datetime import UTC, datetime

    google = _inbox(listing=httpx.Response(200, json={"resultSizeEstimate": 0}), messages={})
    assert (
        google.inbox_since(
            client_id=CLIENT,
            client_secret=SECRET,
            refresh_token=REFRESH,
            after=datetime(2026, 11, 1, tzinfo=UTC),
            limit=50,
        )
        == []
    )


def test_reading_without_permission_is_told_apart_from_a_broken_sign_in() -> None:
    from datetime import UTC, datetime

    from connect.integrations.ports import ReadDenied

    google = _inbox(listing=_error(403, "insufficientPermissions"), messages={})
    with pytest.raises(ReadDenied, match="approve every box"):
        google.inbox_since(
            client_id=CLIENT,
            client_secret=SECRET,
            refresh_token=REFRESH,
            after=datetime(2026, 11, 1, tzinfo=UTC),
            limit=50,
        )
