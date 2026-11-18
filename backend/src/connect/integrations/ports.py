"""Vendor-neutral integration ports.

Modules depend on these protocols. Vendor packages live beside them and are
constructed by the hosts.
"""

from collections.abc import Callable, Generator, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol


class ObjectStore(Protocol):
    def put(self, *, key: str, data: bytes, content_type: str) -> str: ...

    def get(self, *, key: str) -> bytes: ...


class EmailSender(Protocol):
    def send(self, *, to: str, subject: str, body: str) -> str: ...


@dataclass(frozen=True, slots=True)
class GoogleConnection:
    """What Google gives back when someone approves Sam to send from their mailbox."""

    # A long-lived secret that lets us ask Google for short-lived access. Store it
    # encrypted, never show it.
    refresh_token: str
    # The mailbox that approved. Email goes out from this address.
    address: str
    # Whether the person also approved reading replies.
    can_read: bool = False


@dataclass(frozen=True, slots=True)
class SentMail:
    message_id: str
    # The conversation the message is in. A reply lands in the same one.
    thread_id: str


@dataclass(frozen=True, slots=True)
class InboxMessage:
    """One message that arrived in the mailbox. Only these fields are read: never the
    full text."""

    message_id: str
    thread_id: str
    from_address: str
    subject: str
    # Google's short preview of the text, about a hundred characters.
    snippet: str
    received_at: datetime
    # Marked by the sender's mail system as automatic.
    automatic: bool


class MailboxAuthError(Exception):
    """Google refused the credentials: the person revoked access, the client secret is
    wrong, or the Gmail API is not turned on for their Google Cloud project. `str(error)`
    is a plain sentence for the customer. Sending cannot work until they connect again."""


class ReadDenied(MailboxAuthError):
    """The person did not approve reading replies, or has since withdrawn it. Sending is
    not affected."""


class SendAsDenied(MailboxAuthError):
    """The person signed in, but may not send as the shared mailbox they chose. Their IT
    team must give them "Send As" on it. Signing in again does not fix this."""


class AdminConsentNeeded(MailboxAuthError):
    """The organization lets only an administrator approve new apps. Someone in IT must
    approve Sam once; then anyone there can connect."""


class MailRejected(Exception):
    """Google refused this one message, for example an address that cannot receive mail.
    Other messages may still go."""


class GoogleMail(Protocol):
    """Sending email through a customer's own Google mailbox, with the customer's own
    Google Cloud OAuth client.

    Raises `MailboxAuthError`, `MailRejected`, or `ServiceUnavailableError` (Google could
    not be reached, or is limiting sending; try again later).
    """

    def consent_url(
        self, *, client_id: str, redirect_uri: str, state: str, login_hint: str = ""
    ) -> str:
        """Where to send the person so they can approve."""
        ...

    def connect(
        self, *, client_id: str, client_secret: str, redirect_uri: str, code: str
    ) -> GoogleConnection:
        """Trade the code Google returned for a refresh token and the mailbox address."""
        ...

    def send(
        self, *, client_id: str, client_secret: str, refresh_token: str, raw: bytes
    ) -> SentMail:
        """Send one complete RFC 822 message."""
        ...

    def inbox_since(
        self,
        *,
        client_id: str,
        client_secret: str,
        refresh_token: str,
        after: datetime,
        limit: int,
        folder: Literal["inbox", "sent"] = "inbox",
    ) -> list[InboxMessage]:
        """Messages in the inbox (or sent from the mailbox) after this time, newest
        first. Raises `ReadDenied` when reading was not approved."""
        ...


@dataclass(frozen=True, slots=True)
class MicrosoftConnection:
    """What Microsoft gives back when someone approves Sam to send from their mailbox."""

    refresh_token: str
    # The person who signed in.
    signed_in: str
    display_name: str
    # Whether reading replies was approved too.
    can_read: bool
    # A personal Outlook.com, Hotmail, Live or MSN account rather than a work one.
    personal: bool


class MicrosoftMail(Protocol):
    """Sending through, and reading replies in, a customer's Microsoft 365 or Outlook
    mailbox, with our own multi-tenant Entra app and the person's delegated permission.

    `mailbox` is "" for the person's own mailbox, or the address of a shared mailbox they
    may send as. `rotated` is called with a new refresh token whenever Microsoft hands one
    out, so it can be saved: the old one expires.

    Raises `MailboxAuthError` (and its kinds), `MailRejected`, or `ServiceUnavailableError`.
    """

    @property
    def configured(self) -> bool: ...

    def consent_url(
        self,
        *,
        redirect_uri: str,
        state: str,
        code_challenge: str,
        read: bool,
        shared: bool,
        login_hint: str = "",
        again: bool = False,
    ) -> str: ...

    def admin_consent_url(self, *, redirect_uri: str, state: str) -> str: ...

    def refusal(self, error: str, description: str) -> MailboxAuthError:
        """What it means when Microsoft sends the person back with an error instead
        of a code: cancelled, or `AdminConsentNeeded`."""
        ...

    def connect(
        self, *, redirect_uri: str, code: str, code_verifier: str, shared: bool
    ) -> MicrosoftConnection: ...

    def send(
        self,
        *,
        refresh_token: str,
        raw: bytes,
        mailbox: str = "",
        rotated: Callable[[str], None] | None = None,
    ) -> SentMail: ...

    def inbox_since(
        self,
        *,
        refresh_token: str,
        after: datetime,
        limit: int,
        folder: Literal["inbox", "sent"] = "inbox",
        mailbox: str = "",
        rotated: Callable[[str], None] | None = None,
    ) -> list[InboxMessage]: ...


@dataclass(frozen=True, slots=True)
class PageText:
    url: str
    title: str
    text: str
    # Addresses the page links to, made absolute.
    links: tuple[str, ...] = ()


class PageError(Exception):
    """A page could not be read. `str(error)` is a sentence for the customer."""


class PageReader(Protocol):
    def read(self, url: str, *, raw: bool = False) -> PageText:
        """The visible text of a public web page and its links. With `raw`, the body as
        it came (for robots.txt and sitemaps). Raises `PageError`."""
        ...


class Telephony(Protocol):
    def place_call(self, *, to: str, from_number: str) -> str: ...


class VoiceAgent(Protocol):
    """Places an outbound call that a voice assistant carries out.

    Returns the provider call id. Raises `IntegrationNotConfigured` when it has no
    credentials, and `ServiceUnavailableError` when the provider cannot place the call.
    """

    def place_call(self, *, to: str, first_message: str, reference: str) -> str: ...


@dataclass(frozen=True, slots=True)
class SavedCard:
    """A card the payment provider holds for us. We keep its ids, never its number."""

    customer_id: str
    payment_method_id: str
    brand: str
    last4: str
    expires: str


@dataclass(frozen=True, slots=True)
class ChargeOutcome:
    transaction_id: str
    approved: bool
    # The provider's result code, for choosing what to tell the customer.
    code: int


class Payments(Protocol):
    def save_card(self, *, token: str, description: str, email: str) -> SavedCard:
        """Exchange a token from the provider's card form for a saved card."""
        ...

    def forget_card(self, *, customer_id: str) -> None: ...

    def charge(
        self,
        *,
        customer_id: str,
        payment_method_id: str,
        amount_cents: int,
        currency: str,
        reference: str,
        idempotency_key: str,
    ) -> ChargeOutcome:
        """Charge a saved card once. Returns a clear approval or decline. Raises when
        the result is unknown, and then the caller must not charge again by itself."""
        ...


LlmRole = Literal["user", "assistant"]
LlmStopReason = Literal["end", "tool_use", "refusal", "truncated"]


@dataclass(frozen=True, slots=True)
class LlmMessage:
    role: LlmRole
    content: str


@dataclass(frozen=True, slots=True)
class LlmToolSpec:
    name: str
    description: str
    input_schema: Mapping[str, object]


@dataclass(frozen=True, slots=True)
class LlmTextDelta:
    text: str


@dataclass(frozen=True, slots=True)
class LlmToolCall:
    id: str
    name: str
    arguments: Mapping[str, object]


@dataclass(frozen=True, slots=True)
class LlmTurnEnd:
    """Last item of a turn. `tool_calls` is set only when `stop_reason` is `tool_use`."""

    stop_reason: LlmStopReason
    tool_calls: tuple[LlmToolCall, ...] = ()


@dataclass(frozen=True, slots=True)
class LlmToolResult:
    call_id: str
    content: str
    is_error: bool = False


class LlmError(Exception):
    """The model could not produce a turn."""


class LlmRateLimited(LlmError):
    """The vendor is throttling requests."""


class LlmMalformedOutput(LlmError):
    """The model produced a tool call that could not be parsed. The turn may be re-issued."""


class LlmConversation(Protocol):
    """One conversation. The adapter keeps the vendor's own message history."""

    def stream_turn(self) -> Generator[LlmTextDelta | LlmTurnEnd, None, None]:
        """Yield text as it is generated, then exactly one `LlmTurnEnd`."""
        ...

    def add_tool_results(self, results: Sequence[LlmToolResult]) -> None:
        """Answer every tool call of the last turn before the next `stream_turn`."""
        ...


class LanguageModel(Protocol):
    def start(
        self,
        *,
        system: str,
        tools: Sequence[LlmToolSpec],
        messages: Sequence[LlmMessage],
    ) -> LlmConversation: ...
