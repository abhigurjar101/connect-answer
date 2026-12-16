"""Vendor-neutral integration ports.

Modules depend on these protocols. Vendor packages live beside them and are
constructed by the hosts.
"""

from collections.abc import Callable, Generator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Literal, Protocol, runtime_checkable
from uuid import UUID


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
    # The message's own `Message-ID` header, when the provider showed it. An answer names
    # it in `In-Reply-To` so it lands in the same conversation (t_0065).
    header_id: str = ""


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
        self,
        *,
        client_id: str,
        client_secret: str,
        refresh_token: str,
        raw: bytes,
        thread_id: str = "",
    ) -> SentMail:
        """Send one complete RFC 822 message. `thread_id` (Gmail's conversation id) puts
        it in that conversation; the message's own `In-Reply-To` and `References` headers
        and a matching subject say the same to the person's mail app."""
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
class OutboundCall:
    """A call a voice assistant makes for a business: whom to ring, what it says first and
    the instructions it follows on this call. The words are code's fixed scripts."""

    to: str
    """E.164."""
    first_message: str
    instructions: str
    reference: str
    """Our id of the call. Logs carry it; never a number or a name."""
    phone_number_id: str = ""
    """The provider's id of the number to call from. Empty: the adapter's own."""
    metadata: Mapping[str, str] = field(default_factory=dict[str, str])
    """Plain labels kept with the call at the provider (purpose, script version). No
    patient detail."""
    rehearsal: Mapping[str, str] = field(default_factory=dict[str, str])
    """Only a local simulator reads this: the synthetic answers it plays back. An adapter to
    a real provider never sends it anywhere."""


CallProgress = Literal["in_progress", "ended", "no_answer", "failed"]


@dataclass(frozen=True, slots=True)
class CallLine:
    """One turn of a call's transcript."""

    speaker: Literal["assistant", "callee"]
    text: str


@dataclass(frozen=True, slots=True)
class CallReport:
    """How a call stands at the provider and, once it ended, what was said."""

    progress: CallProgress
    lines: tuple[CallLine, ...] = ()
    recording: str = ""
    """The provider's reference to the recording, never fetched by us."""
    ended_reason: str = ""


class OutboundVoice(Protocol):
    """Places business calls that a voice assistant carries out, and reads how they went.

    `start` returns the provider's call id. Both raise `IntegrationNotConfigured` without
    credentials and `ServiceUnavailableError` when the provider cannot be reached."""

    def start(self, call: OutboundCall) -> str: ...

    def report(self, provider_call_id: str) -> CallReport: ...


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
    images: tuple[bytes, ...] = ()
    """PNG images sent after the text, in order, for a model that looks at pictures. Only
    a user message carries them. An adapter that cannot send images raises `LlmError`
    rather than leave them out."""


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
class LlmUsage:
    """What one turn cost in tokens, as the vendor counted it. Never any text."""

    model: str
    """The model the vendor says answered (it may add a date to the name asked for)."""
    input_tokens: int
    """Every input token, those read from the vendor's cache included."""
    output_tokens: int
    cached_tokens: int = 0
    """The part of `input_tokens` read from the vendor's prompt cache."""


@dataclass(frozen=True, slots=True)
class LlmTurnEnd:
    """Last item of a turn. `tool_calls` is set only when `stop_reason` is `tool_use`."""

    stop_reason: LlmStopReason
    tool_calls: tuple[LlmToolCall, ...] = ()
    usage: LlmUsage | None = None
    """The tokens the turn used, when the vendor said. The AI usage meter records it."""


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

    def stream_turn(self) -> Generator[LlmTextDelta | LlmTurnEnd]:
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


@dataclass(frozen=True, slots=True)
class PageBox:
    """A rectangle on a page, as fractions of its width and height from the top left."""

    left: float
    top: float
    right: float
    bottom: float


@dataclass(frozen=True, slots=True)
class PageLine:
    text: str
    box: PageBox
    confidence: float | None = None
    """How sure the document reader is of the words on this line, 0 to 1: the lowest score
    of its words. None when the reader gives no score."""


@dataclass(frozen=True, slots=True)
class PageContent:
    number: int
    """Page number, starting at 1."""
    lines: tuple[PageLine, ...]


@dataclass(frozen=True, slots=True)
class DocumentText:
    """What is printed or written on a document, with where each line sits."""

    pages: tuple[PageContent, ...]
    barcodes: tuple[str, ...] = ()
    """The values of the barcodes the reader found, in page order. Empty when the reader
    looks for none."""


class DocumentReadError(Exception):
    """The document could not be read. Nothing may be assumed about its content."""


class DocumentReader(Protocol):
    """Reads the words on a scanned document and where they are. It does not interpret them."""

    def read(self, *, data: bytes, content_type: str) -> DocumentText: ...


@dataclass(frozen=True, slots=True)
class FieldQuestion:
    name: str
    description: str
    many: bool = False
    """True when a document may hold several values, as with procedure codes."""


@dataclass(frozen=True, slots=True)
class ProposedValue:
    """One value a model says it found. It is a claim until the quote is checked on the page."""

    name: str
    value: str
    page: int
    quote: str


class FieldReader(Protocol):
    """A model that proposes field values from a document.

    `text` is given to a reader that works from the words already read. A reader that looks
    at the pages itself gets `None`, so its answer does not depend on the first reading.
    """

    def propose(
        self,
        *,
        data: bytes,
        content_type: str,
        text: DocumentText | None,
        fields: Sequence[FieldQuestion],
        pages: Sequence[int] | None = None,
    ) -> Sequence[ProposedValue]:
        """`pages` limits the reading to those page numbers. None means every page."""
        ...


PAGE_FILE_TYPES = frozenset({"application/pdf", "image/tiff", "image/png", "image/jpeg"})
"""The kinds of file page images can be made from, and page tools work on."""


class PageImages(Protocol):
    """Pictures of the pages of a scanned document: a PDF, TIFF, PNG or JPEG file.

    Raises `DocumentReadError` for a file it cannot open, or a page that is not in it.
    """

    def count(self, data: bytes, content_type: str) -> int:
        """How many pages the file has."""
        ...

    def render(self, data: bytes, content_type: str, page: int, *, width: int) -> bytes:
        """One page, numbered from 1, as a PNG this many pixels wide, upright as it is
        shown."""
        ...


@dataclass(frozen=True, slots=True)
class EditedDocument:
    """A new file made by a page edit. The file it was made from is not changed."""

    data: bytes
    content_type: str
    page_count: int


class PageEditor(Protocol):
    """Changes to the pages of a scanned document. Each returns a new PDF file.

    Pages are numbered from 1. Raises `DocumentReadError` for a file it cannot open, or a
    page that is not in it.
    """

    def rotate(self, data: bytes, content_type: str, *, page: int, degrees: int) -> EditedDocument:
        """Turn one page clockwise by 90, 180 or 270 degrees."""
        ...

    def remove(self, data: bytes, content_type: str, *, pages: Sequence[int]) -> EditedDocument:
        """The file without these pages."""
        ...

    def keep(self, data: bytes, content_type: str, *, pages: Sequence[int]) -> EditedDocument:
        """A file with only these pages, in the order of the file."""
        ...

    def append(
        self, data: bytes, content_type: str, *, other: bytes, other_type: str
    ) -> EditedDocument:
        """The file with every page of another file after its own."""
        ...

    def redact(
        self, data: bytes, content_type: str, *, page: int, boxes: Sequence[PageBox]
    ) -> EditedDocument:
        """Paint these areas of one page black. The page becomes a picture, so the words
        under the areas are gone from the new file."""
        ...

    def crop(self, data: bytes, content_type: str, *, page: int, box: PageBox) -> EditedDocument:
        """Keep only this area of one page, as it is shown (upright). The page becomes a
        picture of the area; the other pages stay as they are."""
        ...


@dataclass(frozen=True, slots=True)
class SortedPage:
    page: int
    kind: str
    patient: int = 1
    """1 for the first patient named in the document, 2 for the next."""
    sure: bool = True
    """False when the sorter's own rule did not decide the page and a fallback did, such
    as a word found anywhere on the page instead of in its heading."""
    name: str = ""
    """The patient's name as the page writes it, when the sorter read one. A claim: it
    counts only when its words are on the page."""
    birth_date: str = ""
    """The patient's birth date as the page writes it, when the sorter read one. A claim,
    like `name`."""


class PageSorter(Protocol):
    """Says what each page of a document is, and which patient it belongs to."""

    def sort(self, *, text: DocumentText, kinds: Sequence[str]) -> Sequence[SortedPage]: ...


class OutsideSystemError(Exception):
    """A system outside Connect Answer did not do what was asked. The step may be retried."""


class NotConnected(OutsideSystemError):
    """The client has not connected this system yet."""


class NoAnswer(OutsideSystemError):
    """The outside system was reached but did not answer in time."""


class RequestIncomplete(OutsideSystemError):
    """The outside system requires details Connect Answer does not hold for this request.
    Nothing was sent. Trying again unchanged fails the same way, so a person adds the
    details (or does the step by hand) first.

    `missing` holds neutral keys (see `REQUEST_DETAILS`), never values. A field the adapter
    has no neutral key for is named `payer:<the provider's own field path>`."""

    def __init__(self, message: str, *, missing: Sequence[str]) -> None:
        super().__init__(message)
        self.missing: tuple[str, ...] = tuple(dict.fromkeys(missing))


REQUEST_DETAILS: tuple[str, ...] = (
    "provider_name",
    "provider_npi",
    "provider_address",
    "provider_city",
    "provider_state",
    "provider_zip",
    "provider_taxonomy",
    "submitter_id",
    "servicing_name",
    "servicing_first_name",
    "servicing_npi",
    "servicing_address",
    "servicing_city",
    "servicing_state",
    "servicing_zip",
    "servicing_taxonomy",
    "facility_name",
    "facility_npi",
    "facility_address",
    "facility_city",
    "facility_state",
    "facility_zip",
    "facility_taxonomy",
    "member_id",
    "patient_name",
    "birth_date",
    "patient_condition",
    "diagnoses",
    "hcpcs",
    "units",
    "service_level",
    "dates",
)
"""The neutral keys a `RequestIncomplete` may name. `provider_*` is the requesting
provider (the billing branch), also used for the servicing provider and the facility when
the request leaves them as "the same"."""


@dataclass(frozen=True, slots=True)
class EligibilityRequest:
    payer_id: str
    member_id: str
    first_name: str
    last_name: str
    birth_date: str
    hcpcs: tuple[str, ...]
    provider_npi: str = ""


@dataclass(frozen=True, slots=True)
class EligibilityAnswer:
    found: bool
    """False when this payer does not know the member. Another payer may."""
    active: bool = False
    covered: bool | None = None
    in_network: bool | None = None
    copay_cents: int | None = None
    coinsurance_percent: float | None = None
    deductible_remaining_cents: int | None = None
    plan_name: str = ""
    reference: str = ""
    simulated: bool = False
    """True when no payer system answered: a stand-in made the answer up."""
    out_of_pocket_remaining_cents: int | None = None
    """What is left of the patient's out-of-pocket limit, when the payer says."""
    raw: str = ""
    """The payer's whole answer as it came, for a person to read. It holds patient data."""


class EligibilityCheck(Protocol):
    def check(self, request: EligibilityRequest) -> EligibilityAnswer: ...


# ---- eligibility sources: the provider-neutral port coverage checks through ---------------
#
# A source is an eligibility provider (Availity now; another clearinghouse later). It speaks
# the neutral `CoverageAsk` and answers with a neutral coverage document (`COVERAGE_DOCUMENT`
# below): the payer's answer with the provider's field names and codes translated, every part
# saying where in the provider's answer it was read. Coverage reads its business answers from
# the document; nothing provider specific crosses this line. Every call a source makes to its
# provider (sign-in and polling included) first takes one call from the `CallBudget` it has.

COVERAGE_FIELDS: tuple[str, ...] = (
    "member_id",
    "first_name",
    "last_name",
    "birth_date",
    "gender",
    "group_number",
    "provider_npi",
    "provider_name",
    "provider_tax_id",
    "submitter_id",
    "service_type",
    "service_date",
    "subscriber_member_id",
    "subscriber_first_name",
    "subscriber_last_name",
    "subscriber_birth_date",
    "subscriber_relationship",
)
"""The neutral names of what can be sent. A provider's own field names stay in its adapter.
`provider_tax_id` and `submitter_id` are sent only when the payer's requirements ask."""

COVERAGE_DOCUMENT = """
The neutral coverage document, a JSON-able mapping. Every object may carry `where`: the
path in the provider's answer it was read from. A value the payer did not give is empty or
null; nothing is made up. Amounts stay as the payer gave them (decimal text).

  reference, status_code, as_of (ISO date), expires, eta (ISO date-times)
  requested_service_types [{code, name}]
  payer {name, payer_id (asked), response_name, response_payer_id (who answered),
         third_party_administrator}
  subscriber, patient {first_name, middle_name, last_name, member_id, gender, birth_date}
  patient also {relationship, relationship_code ("18" self), update_your_records (bool)}
  supplemental {eligible_for_cob, out_of_area (bool or null), care_summary_reason, flags}
  plans [{status, status_code, group_number, group_name, plan_number, plan_name,
          insurance_type, insurance_type_code,
          dates {coverage_start, coverage_end, policy_effective, policy_expiration,
                 plan_start, plan_end, eligibility_start, eligibility_end},
          additional_payers [{name, payer_id, member_id, insurance_type,
                              insurance_type_code, third_party_administrator,
                              last_update, notes [text]}],
          contacts [contact], notes [{type, type_code, text}],
          benefits [{name, service_type, status, status_code, contacts [contact],
                     notes [{type, type_code, text}], entries [entry]}]}]
  entry {group: status | copay | coinsurance | deductible | out_of_pocket | description |
                limitation | non_covered | pre_existing,
         network: in | out | none | not_applicable,
         amount, units (USD, or Percent as a fraction), amount_period, amount_period_code,
         total, total_period, remaining, remaining_period, remaining_period_code,
         level (individual, family or empty), level_code, begin, end,
         place_of_service, place_of_service_code, quantity, quantity_qualifier,
         quantity_qualifier_code, authorization_required (bool or null),
         authorization_unknown (bool), insurance_type, insurance_type_code,
         description, status, status_code, notes [text], contacts [contact]}
  contact {type, type_code (PR payer, VN vendor, P3 primary care), category, name,
           phones [text], urls [text]}
"""


@dataclass(frozen=True, slots=True)
class CoverageAsk:
    """One eligibility request in neutral terms. Holds patient data: never logged."""

    payer_id: str
    """The provider's own id for the payer."""
    fields: Mapping[str, str]
    """Values by neutral name (`COVERAGE_FIELDS`), or a provider's own field name a payer's
    requirements asked for. Empty values are not sent."""
    service_types: tuple[str, ...]
    """X12 service type codes, such as 12 (durable medical equipment purchase)."""
    key: str = ""
    """Our check's id, for the provider's logs and a stand-in's choice of answer."""


@dataclass(frozen=True, slots=True)
class FieldProblem:
    """What a provider or a payer said is wrong with a request: the neutral field name when
    known (else the provider's), and a code. Never the provider's words, which may repeat
    what was sent."""

    field: str
    code: str = ""


CoverageState = Literal[
    "in_progress",
    "complete",
    "rejected",
    "payer_error",
    "maintenance",
    "communication_error",
]
"""`rejected`: the request will not be answered as sent (by the payer, or as a bad request);
never retried unchanged. `payer_error`, `maintenance` and `communication_error` are tried
again later."""


@dataclass(frozen=True, slots=True)
class CoverageReply:
    state: CoverageState
    reference: str = ""
    """The provider's id for this request, to poll or cancel it."""
    status_code: str = ""
    """The provider's own status code, for the log and the record."""
    document: Mapping[str, Any] | None = None
    """The answer as a neutral coverage document (`COVERAGE_DOCUMENT`) once complete."""
    eta: datetime | None = None
    """While in progress: when the provider says to look again, when it says."""
    expires: datetime | None = None
    """When the provider drops its copy of the answer: after it, a poll asks anew."""
    raw: str = ""
    """The provider's whole answer as it came. Holds patient data: sealed, never logged."""
    problems: tuple[FieldProblem, ...] = ()
    rejected_by: Literal["", "payer", "request"] = ""
    calls: int = 0
    """Provider calls this step made, sign-in included."""
    simulated: bool = False
    """True when no payer system answered: a stand-in made the answer up."""


@dataclass(frozen=True, slots=True)
class SourcePayer:
    payer_id: str
    name: str
    eligibility: bool | None = None
    """Whether the provider reaches this payer for eligibility. None: it did not say."""


@dataclass(frozen=True, slots=True)
class PayerField:
    name: str
    """The neutral name when the adapter knows it, else the provider's own field name."""
    required: bool = False
    label: str = ""
    pattern: str = ""
    max_length: int = 0
    values: tuple[str, ...] = ()
    """The allowed values, when the payer lists them."""
    known: bool = True
    """False when Connect Answer has no neutral field for it."""


@dataclass(frozen=True, slots=True)
class PayerRules:
    """A payer's required fields and validation rules for an eligibility request."""

    payer_id: str
    fields: tuple[PayerField, ...] = ()
    alternatives: tuple[tuple[str, ...], ...] = ()
    """Sets of fields of which one set must be complete, when the payer gives such sets."""
    service_types: tuple[str, ...] = ()
    """The service types the payer accepts, when it lists them."""


@dataclass(frozen=True, slots=True)
class PayerListing:
    payers: tuple[SourcePayer, ...]
    calls: int = 0


@dataclass(frozen=True, slots=True)
class PayerRulesAnswer:
    rules: PayerRules | None
    """None when the provider has no configuration for this payer."""
    calls: int = 0


class OverBudget(NoAnswer):
    """No provider call may be made now: the per-second or the daily budget is used. The
    work waits and is tried later; nothing is dropped."""

    def __init__(self, message: str, *, calls: int = 0) -> None:
        super().__init__(message)
        self.calls = calls


class CallBudget(Protocol):
    """Every call to a provider takes one call first. False: none is left now."""

    async def take(self, source: str) -> bool: ...


class EligibilitySource(Protocol):
    name: str

    @property
    def configured(self) -> bool: ...

    async def start(self, ask: CoverageAsk) -> CoverageReply:
        """Send the request. The reply may already be final, or `in_progress`."""
        ...

    async def poll(self, reference: str, ask: CoverageAsk) -> CoverageReply: ...

    async def cancel(self, reference: str) -> int:
        """Withdraw a request still in progress. Returns the calls made."""
        ...

    async def payers(self) -> PayerListing: ...

    async def payer_rules(self, payer_id: str) -> PayerRulesAnswer: ...


@dataclass(frozen=True, slots=True)
class SameOrSimilarAnswer:
    similar_found: bool
    detail: str = ""
    reference: str = ""
    source: str = ""
    """Where the answer came from, in a few words: "Noridian Medicare Portal", "myCGS",
    "Simulator". Empty when the checker did not say."""


@dataclass(frozen=True, slots=True)
class OrderingEnrollment:
    """Whether a practitioner may order DMEPOS for Medicare patients, from CMS's public
    "Order and Referring" file (PECOS)."""

    npi: str
    enrolled: bool
    """True when the NPI is in the file with DME eligibility "Y"."""
    first_name: str = ""
    last_name: str = ""
    source: str = ""
    """Where the answer came from, such as "CMS Order and Referring file"."""


class PractitionerEnrollment(Protocol):
    """Medicare enrollment of an ordering practitioner. Only reads public data."""

    def ordering(self, npi: str) -> OrderingEnrollment: ...


@dataclass(frozen=True, slots=True)
class NpiRecord:
    """What the public NPI registry (NPPES) holds for one NPI."""

    npi: str
    found: bool
    active: bool = False
    individual: bool = True
    first_name: str = ""
    last_name: str = ""
    organization: str = ""


class NpiRegistry(Protocol):
    """The public NPI registry (NPPES). Only reads public data about practitioners."""

    def lookup(self, npi: str) -> NpiRecord: ...


@dataclass(frozen=True, slots=True)
class ExclusionQuery:
    """Who to look for on a public exclusion list: a practitioner's NPI and name. Nothing
    about a patient is ever part of it."""

    npi: str = ""
    first_name: str = ""
    last_name: str = ""
    organization: str = ""


@dataclass(frozen=True, slots=True)
class ExclusionEntry:
    """One entry of a public exclusion list that may be the practitioner asked about. The
    list's own public values only; a birth date the list holds is never kept."""

    last_name: str = ""
    first_name: str = ""
    organization: str = ""
    npi: str = ""
    specialty: str = ""
    state: str = ""
    exclusion_type: str = ""
    """The list's own code, such as "1128a1" on the OIG list."""
    excluded_on: str = ""
    reinstated_on: str = ""
    matched_by: str = ""
    """"npi" when the list gives the same NPI, "name" when only the name is the same."""


@dataclass(frozen=True, slots=True)
class ExclusionAnswer:
    """What a list said. An empty `entries` means nobody on the list as read matched; it
    is not a statement that the practitioner may bill. A match is for a person to review:
    a name match may be someone else."""

    source: str
    """"oig_leie" or "sam"."""
    entries: tuple[ExclusionEntry, ...] = ()
    list_date: str = ""
    """When the list read was published or fetched, as the adapter knows it."""


class ExclusionList(Protocol):
    """A public list of providers excluded from federal health care programs (the OIG's
    LEIE, SAM.gov). Only public data is read; only an NPI and a name are looked up. A
    failed lookup raises `OutsideSystemError` (or `NotConnected`), never an answer."""

    @property
    def source(self) -> str:
        """ "oig_leie" or "sam"."""
        ...

    def screen(self, query: ExclusionQuery) -> ExclusionAnswer: ...


@dataclass(frozen=True, slots=True)
class NpiSearchQuery:
    """A search of the public NPI registry. Names may end in `*` (at least two letters
    before it). `kind` is `person` (NPI-1), `place` (NPI-2) or empty for both."""

    number: str = ""
    first_name: str = ""
    last_name: str = ""
    organization: str = ""
    city: str = ""
    state: str = ""
    postal_code: str = ""
    taxonomy: str = ""
    kind: str = ""
    limit: int = 50


@dataclass(frozen=True, slots=True)
class NpiListing:
    """One provider as the public NPI registry lists them: the practice location's address
    and numbers, and the primary taxonomy."""

    npi: str
    individual: bool
    active: bool = True
    first_name: str = ""
    last_name: str = ""
    credential: str = ""
    organization: str = ""
    line1: str = ""
    line2: str = ""
    city: str = ""
    state: str = ""
    postal_code: str = ""
    phone: str = ""
    fax: str = ""
    taxonomy: str = ""
    """The primary taxonomy's description, such as "Sleep Medicine"."""


class NpiSearch(Protocol):
    """Searching the public NPI registry (NPPES). Only what a person typed in the search
    goes out: never anything about a patient."""

    def search(self, query: NpiSearchQuery) -> list[NpiListing]: ...


class SameOrSimilarCheck(Protocol):
    """Whether the payer already paid for the same or a similar item for this patient."""

    def lookup(
        self, *, payer_id: str, member_id: str, birth_date: str, hcpcs: Sequence[str]
    ) -> SameOrSimilarAnswer: ...


@runtime_checkable
class ClientSameOrSimilar(Protocol):
    """A Same or Similar check that works per client: it signs in to a portal with the
    client's own login (the browser worker), so it needs the client, whether the payer is
    Medicare, and the patient's state (which picks the Medicare contractor). A checker that
    has this is asked through it; others through `SameOrSimilarCheck.lookup`."""

    async def lookup_for(
        self,
        *,
        tenant_id: UUID,
        case_id: UUID | None,
        medicare: bool,
        state: str,
        first_name: str,
        last_name: str,
        payer_id: str,
        member_id: str,
        birth_date: str,
        hcpcs: Sequence[str],
    ) -> SameOrSimilarAnswer: ...


AuthorizationState = Literal["pending", "approved", "denied", "more_info", "review"]
"""`more_info`: the payer needs more before it decides; `detail` says what, in its words.
`review`: the payer answered, but not with a plain yes, no or "send more" that code may act
on (approved in part or changed, "contact us", cancelled, "no authorization needed", or a
code we do not know). A person reads it; `detail` says what the payer said."""


@dataclass(frozen=True, slots=True)
class AuthorizationParty:
    """A provider named on an authorization request other than the requester."""

    name: str
    """The organization's name, or a person's last name."""
    npi: str = ""
    first_name: str = ""
    """Only for a person."""
    taxonomy: str = ""
    address_line1: str = ""
    address_line2: str = ""
    city: str = ""
    state: str = ""
    zip: str = ""
    phone: str = ""


@dataclass(frozen=True, slots=True)
class AuthorizationRequest:
    route: str
    payer_id: str
    member_id: str
    first_name: str
    last_name: str
    birth_date: str
    hcpcs: tuple[str, ...]
    diagnoses: tuple[str, ...]
    provider_npi: str
    idempotency_key: str
    units: tuple[int, ...] = ()
    """Units asked for, one per code in `hcpcs`. Empty: one each."""
    from_date: str = ""
    """ISO date the equipment is wanted from. Empty: the day it is sent."""
    provider_name: str = ""
    """The billing provider (the branch) asking."""
    provider_tax_id: str = ""
    provider_address_line1: str = ""
    provider_address_line2: str = ""
    provider_city: str = ""
    provider_state: str = ""
    """Two letters."""
    provider_zip: str = ""
    provider_phone: str = ""
    provider_taxonomy: str = ""
    """The provider's specialty as a taxonomy code (for a DME supplier often 332B00000X)."""
    submitter_id: str = ""
    """The id the payer or clearinghouse knows the submitter by, when the payer asks."""
    servicing: AuthorizationParty | None = None
    """Who delivers the items. None: the requesting provider (the usual case for DME)."""
    facility: AuthorizationParty | None = None
    """Where the service is given from. None: the requesting provider."""
    service_level: str = ""
    """X12 level of service: E elective, U urgent, 03 emergency. Empty: the payer's default,
    else elective."""
    to_date: str = ""
    """ISO date the authorization is asked to run to. Empty: the adapter's default."""
    patient_condition: str = ""
    """An X12 patient condition code, when a person gave one. Some payers require it for
    DME."""


@dataclass(frozen=True, slots=True)
class AuthorizationStatus:
    state: AuthorizationState
    reference: str
    number: str = ""
    detail: str = ""
    expires: str = ""
    """ISO date the approval runs out, when the payer gives one."""
    starts: str = ""
    """ISO date the approval starts, when the payer gives one."""
    units: int | None = None
    """Units approved, when the payer gives them."""


class PriorAuthorization(Protocol):
    def submit(self, request: AuthorizationRequest) -> AuthorizationStatus: ...

    def status(self, *, route: str, reference: str) -> AuthorizationStatus: ...


class PatientMessaging(Protocol):
    def send(self, *, channel: str, to: str, body: str, idempotency_key: str) -> str:
        """Send one text or email to a patient. Returns the vendor's message id."""
        ...


DeliveryState = Literal["queued", "sent", "delivered", "failed"]


class DeliveryStatus(Protocol):
    """Optional beside `PatientMessaging`: what the provider said about a message it took.

    This is what the provider answered at send time. Later changes come by the provider's
    signed status callback (`/api/v1/messaging/provider/{tenant_id}/status`), checked by
    `WebhookSignature` and recorded by messaging's `delivery_update`."""

    def delivery_state(self, message_id: str) -> DeliveryState | None: ...


@runtime_checkable
class CallbackMessaging(Protocol):
    """Optional beside `PatientMessaging`: a send that names where the provider reports
    the text's later delivery states (the organization's own status callback address)."""

    def send_with_callback(
        self, *, channel: str, to: str, body: str, idempotency_key: str, status_callback: str
    ) -> str: ...


@dataclass(frozen=True, slots=True)
class InboundText:
    """A text that came in, as the provider's webhook gives it."""

    sender: str
    body: str
    reference: str
    """The provider's id of the text, so one sent twice is kept once."""


@dataclass(frozen=True, slots=True)
class DeliveryReport:
    """A provider's later report on a text it took."""

    reference: str
    state: DeliveryState | None
    """None for a step messaging does not track."""
    error_code: str = ""


class ProviderWebhooks(Protocol):
    """The text provider's webhooks: whether a request that says it came from the provider
    really did (the provider signs the address it called and the form fields it sent;
    nothing is called outside, it is arithmetic with a secret both hold), and what its
    form says, in messaging's words."""

    @property
    def signature_header(self) -> str:
        """The request header the provider puts its signature in."""
        ...

    def valid(self, *, url: str, params: Mapping[str, str], signature: str) -> bool: ...

    def inbound(self, params: Mapping[str, str]) -> InboundText: ...

    def report(self, params: Mapping[str, str]) -> DeliveryReport: ...


PhoneLineType = Literal["mobile", "landline", "voip", "unknown"]


@dataclass(frozen=True, slots=True)
class PhoneLine:
    """What a phone-number lookup says about one number."""

    number: str
    """The number as the lookup gives it back (E.164)."""
    valid: bool
    line_type: PhoneLineType = "unknown"
    carrier: str = ""


class PhoneLookup(Protocol):
    """Looking up a phone number: whether it is a mobile (it takes texts), a landline or
    an internet number, and its carrier. A paid add-on of the text provider: off until a
    client pays for it."""

    def lookup(self, number: str) -> PhoneLine: ...


@dataclass(frozen=True, slots=True)
class Attachment:
    name: str
    content_type: str
    data: bytes


class FaxSender(Protocol):
    def send(
        self,
        *,
        to_number: str,
        subject: str,
        body: str,
        idempotency_key: str,
        attachment: Attachment | None = None,
    ) -> str: ...


class EmailWithAttachment(Protocol):
    """Plain email with one file attached. Carries a doctor request and its form to a
    client's email-to-fax service."""

    def send_with_attachment(
        self, *, to: str, subject: str, body: str, attachment: Attachment
    ) -> str: ...


@dataclass(frozen=True, slots=True)
class DmeOrderLine:
    hcpcs: str
    units: int
    diagnoses: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class DmeDocument:
    """A file to attach to the order in the client's system. The name carries no patient
    detail (the order number and the kind of document)."""

    name: str
    content_type: str
    data: bytes = field(repr=False)
    kind: str = ""
    folder: str = field(default="", compare=False)
    """Where the client files this kind of document in its system: the folder or label
    from Intake's document filing map. Empty when not known; a connector that cannot file
    by folder ignores it."""


@dataclass(frozen=True, slots=True)
class DmeOrder:
    """A finished order as the client's own system holds it."""

    first_name: str
    last_name: str
    birth_date: str
    member_id: str
    payer_id: str
    physician_npi: str
    lines: tuple[DmeOrderLine, ...]
    authorization_number: str = ""
    same_or_similar: str = ""
    documents: tuple[DmeDocument, ...] = field(default=(), compare=False, repr=False)
    """Files to attach, when the system takes them. Not part of the read-back compare: a
    system gives back the order's fields, not the files."""
    notes: tuple[str, ...] = field(default=(), compare=False, repr=False)
    """Notes to put on the order, when the system takes them: the insurance verification
    note saved on the order. Patient data, so never logged. Not part of the read-back
    compare."""


class DmeSystem(Protocol):
    """The client's own order and billing system.

    `tenant_id` names the client, for a system reached with each client's own login. A
    system that is the same for every client ignores it."""

    def enter_order(
        self, order: DmeOrder, *, idempotency_key: str, tenant_id: UUID | None = None
    ) -> str:
        """Enter the order. Returns its id there. The same key never enters it twice."""
        ...

    def read_order(self, external_id: str, *, tenant_id: UUID | None = None) -> DmeOrder: ...


@dataclass(frozen=True, slots=True)
class DmeEntry:
    """What a DME connector did for one order, for the "what was done" list. No patient
    detail: only what happened and where."""

    external_id: str = ""
    patient: Literal["found", "created", ""] = ""
    documents_attached: int = 0
    already_entered: bool = False
    """True when the order was already there under our key, so nothing new was made."""
    url: str = ""
    """The order's page in the client's system, when its address is known."""
    screenshots: tuple[bytes, ...] = field(default=(), repr=False)
    """Pictures of the screens, which may show patient data. Kept only through sealed
    file storage, never on disk or in logs."""
    problem: str = ""
    patient_id: str = ""
    """The patient's id in the client's system, when the connector read it (GF16). Empty
    when it did not: a connector is never asked to make one up."""


@runtime_checkable
class DmeEntryReport(Protocol):
    """Optional beside `DmeSystem`: a connector that attaches documents and says what it
    did. The last entry for a key is kept in memory only."""

    def entry(self, idempotency_key: str) -> DmeEntry | None: ...


# ---- optional operations of the client's own system (GF16) --------------------------------
# `DmeSystem` stays one bundled write (`enter_order`) and a read-back (`read_order`); every
# connector has both. A connector may also offer the operations below, each through its own
# optional protocol, and says which it offers by `DmeCapabilities`. A client switches on only
# the operations it wants (all off by default; `modules/integrations` keeps the switches,
# the external ids, the field map and the history). An operation a connector does not offer
# is never attempted: the work goes to a person.

DmeOperation = Literal[
    "orders.enter",
    "orders.read",
    "patients.search",
    "patients.create",
    "patients.update",
    "documents.to_patient",
    "documents.to_order",
    "orders.status",
]
DME_OPERATIONS: tuple[DmeOperation, ...] = (
    "orders.enter",
    "orders.read",
    "patients.search",
    "patients.create",
    "patients.update",
    "documents.to_patient",
    "documents.to_order",
    "orders.status",
)
DME_BASE_OPERATIONS: frozenset[DmeOperation] = frozenset({"orders.enter", "orders.read"})
"""What every `DmeSystem` does. Not switched per client: the hand-over decides."""
DME_OPTIONAL_OPERATIONS: tuple[DmeOperation, ...] = tuple(
    op for op in DME_OPERATIONS if op not in DME_BASE_OPERATIONS
)


@dataclass(frozen=True, slots=True)
class DmePatient:
    """A patient the client's system is asked to find, add or change. Patient data: never
    logged."""

    first_name: str
    last_name: str
    birth_date: str
    """YYYY-MM-DD."""
    member_id: str = ""
    payer_id: str = ""
    fields: Mapping[str, str] = field(default_factory=dict[str, str], compare=False, repr=False)
    """Further values by the system's own field names, as the client's field map gives them.
    A connector that has no use for them ignores them."""


DmeMatchOutcome = Literal["found", "none", "partial", "several"]


@dataclass(frozen=True, slots=True)
class DmePatientMatch:
    """What a patient search found. `partial`: someone matches on some identifiers and not
    on others; `several`: more than one matches. Both are for a person: never a guess."""

    outcome: DmeMatchOutcome
    patient_id: str = ""
    """Only when `found`."""
    candidates: int = 0


DmeOrderStatusState = Literal["open", "in_progress", "done", "cancelled", "unknown"]


@dataclass(frozen=True, slots=True)
class DmeOrderStatus:
    state: DmeOrderStatusState
    label: str = ""
    """The system's own word for the status, as shown there. No patient detail."""


@runtime_checkable
class DmeCapabilities(Protocol):
    """Optional beside `DmeSystem`: which operations this connector offers, by name. A
    connector without it offers `DME_BASE_OPERATIONS` and whatever optional protocol it
    implements."""

    @property
    def system_name(self) -> str:
        """A short lower-case name of the system (`bonafide`, `fake`)."""
        ...

    def operations(self) -> frozenset[DmeOperation]: ...


@runtime_checkable
class DmePatients(Protocol):
    """Optional beside `DmeSystem`: patients on their own, without an order."""

    def find_patient(
        self, patient: DmePatient, *, tenant_id: UUID | None = None
    ) -> DmePatientMatch: ...

    def create_patient(
        self, patient: DmePatient, *, idempotency_key: str, tenant_id: UUID | None = None
    ) -> str:
        """Add the patient. Returns the patient's id there. The same key never adds twice."""
        ...

    def update_patient(
        self,
        patient_id: str,
        patient: DmePatient,
        *,
        idempotency_key: str,
        tenant_id: UUID | None = None,
    ) -> None:
        """Change the patient's details to these. The same key changes them once."""
        ...


@runtime_checkable
class DmeDocuments(Protocol):
    """Optional beside `DmeSystem`: a file on its own, to a patient or to one of the
    patient's orders."""

    def upload_document(
        self,
        document: DmeDocument,
        *,
        patient_id: str,
        order_id: str = "",
        idempotency_key: str,
        tenant_id: UUID | None = None,
    ) -> str:
        """Attach the file to the patient (`order_id` empty) or to that order. Returns the
        file's id there. The same key never attaches it twice."""
        ...


@runtime_checkable
class DmeStatus(Protocol):
    """Optional beside `DmeSystem`: how an order stands in the client's system."""

    def order_status(self, order_id: str, *, tenant_id: UUID | None = None) -> DmeOrderStatus: ...


def dme_system_name(system: object) -> str:
    """The connector's own name, or `order_system` when it does not say."""
    if isinstance(system, DmeCapabilities):
        return system.system_name
    return "order_system"


def dme_operations(system: object) -> frozenset[DmeOperation]:
    """What a connector offers: what it declares, else the base operations and those of the
    optional protocols it implements. A declared operation whose protocol is missing is
    left out: it could not be called."""
    implemented: set[DmeOperation] = set(DME_BASE_OPERATIONS)
    if isinstance(system, DmePatients):
        implemented |= {"patients.search", "patients.create", "patients.update"}
    if isinstance(system, DmeDocuments):
        implemented |= {"documents.to_patient", "documents.to_order"}
    if isinstance(system, DmeStatus):
        implemented.add("orders.status")
    if isinstance(system, DmeCapabilities):
        return frozenset(op for op in system.operations() if op in implemented)
    return frozenset(implemented)


PaymentState = Literal["pending", "paid", "failed", "expired"]
RefundState = Literal["refunded", "failed"]


@dataclass(frozen=True, slots=True)
class PaymentSession:
    """A payment page at the provider. The patient pays there: no card number ever
    reaches Connect Answer."""

    id: str
    url: str


@dataclass(frozen=True, slots=True)
class PaymentResult:
    """What the provider itself says about a session, read on the server. A payment is
    recorded only from this, never from what a browser says."""

    session_id: str
    state: PaymentState
    provider_ref: str = ""
    """The provider's own reference of the payment, once it is paid."""
    amount_cents: int = 0
    currency: str = "USD"
    method: str = "card"


@dataclass(frozen=True, slots=True)
class RefundResult:
    state: RefundState
    provider_ref: str = ""
    amount_cents: int = 0
    message: str = ""


@dataclass(frozen=True, slots=True)
class PaymentEvent:
    """A provider's notice, once its signature is verified."""

    session_id: str
    state: PaymentState


class PaymentPort(Protocol):
    """Takes a patient's payment on the provider's own page, captures it, refunds it and
    verifies the provider's notices. No provider is chosen yet, so there is no real
    adapter; a developer's machine uses a local fake."""

    def create_session(
        self, *, amount_cents: int, description: str, return_url: str, idempotency_key: str
    ) -> PaymentSession:
        """Make a payment link or session. The same key gives the same session."""
        ...

    def status(self, session_id: str) -> PaymentState: ...

    def result(self, session_id: str) -> PaymentResult:
        """The verified state of a session, with the provider's reference and the amount
        it took once paid."""
        ...

    def capture(self, session_id: str) -> PaymentResult:
        """Take an authorized payment. A session already paid answers as paid."""
        ...

    def refund(self, *, provider_ref: str, amount_cents: int, idempotency_key: str) -> RefundResult:
        """Give back part or all of a payment. The same key gives the same answer."""
        ...

    def verify_event(self, *, body: bytes, signature: str) -> PaymentEvent | None:
        """A notice from the provider, or None when its signature does not verify."""
        ...


TokenChargeState = Literal["approved", "declined", "unknown"]


@dataclass(frozen=True, slots=True)
class CardToken:
    """A card the payment provider keeps for us, read from the provider's own answer: its
    token and what may be shown of it. Never the card number."""

    token: str
    brand: str = ""
    last4: str = ""
    exp_month: int = 0
    exp_year: int = 0


@dataclass(frozen=True, slots=True)
class TokenCharge:
    """The provider's own answer to a charge of a saved card. `unknown`: no clear answer
    (a timeout, an answer that could not be read); the same key is asked again first."""

    state: TokenChargeState
    provider_ref: str = ""
    amount_cents: int = 0
    currency: str = "USD"
    code: str = ""
    """The provider's short result code, for a person. Never card data."""


@runtime_checkable
class StoredCardPort(Protocol):
    """Optional beside `PaymentPort` (decision P22, changed 30 November 2026): a card saved
    on the provider's own page for later charges. The card is typed only on the provider's
    page, so we receive a token and never a number (PCI SAQ A). We schedule the charges
    ourselves and charge the token on each due date, so the idempotency key, the retries
    and the receipts stay ours."""

    def create_card_session(
        self, *, description: str, return_url: str, idempotency_key: str
    ) -> PaymentSession:
        """The provider's page where the patient saves a card. Takes no money. The same
        key gives the same page."""
        ...

    def saved_card(self, session_id: str) -> CardToken | None:
        """The card saved on that page, read from the provider on the server. None while
        the patient has not finished."""
        ...

    def charge_token(
        self, *, token: str, amount_cents: int, description: str, idempotency_key: str
    ) -> TokenCharge:
        """Charge a saved card once. The same key never charges twice."""
        ...

    def charge_result(self, *, idempotency_key: str, amount_cents: int) -> TokenCharge:
        """What the provider says of the charge sent with this key: `unknown` when it has
        none. Asked before a charge whose answer was unknown is sent again."""
        ...

    def delete_token(self, token: str) -> bool:
        """Remove the saved card at the provider. False when the provider did not confirm."""
        ...


# ---- device usage (wave 5, step 2; makers' adapters 3 December 2026) ---------------------
# Adapters: a local fake (`connect.integrations.usage.fake`), wired on a developer's
# machine, and one per maker written against the maker's partner API (`usage.airview`,
# `usage.react_health`), each set up per client by a named secret in the secret store. No
# browser automation of a maker's site, no credentials here.


@dataclass(frozen=True, slots=True)
class UsageDevice:
    """A device the maker's system knows for a patient."""

    reference: str
    """The maker's own id of the device."""
    serial: str = ""


@dataclass(frozen=True, slots=True)
class UsageReading:
    """One day's use of a device, on the device's local day."""

    day: date
    minutes: int


@dataclass(frozen=True, slots=True)
class TherapyDay:
    """One day's therapy detail from the maker's system, on the device's local day. Any
    figure the maker does not give is None."""

    day: date
    minutes: int
    ahi: float | None = None
    """Apnoea and hypopnoea events an hour of use."""
    leak_median: float | None = None
    """Litres a minute."""
    leak_95: float | None = None
    pressure_median: float | None = None
    """cm H2O."""
    pressure_95: float | None = None
    pressure_max: float | None = None
    hourly: tuple[int, ...] = ()
    """Minutes of use in each hour from midnight: 24 values, or none when not given."""
    settings: Mapping[str, str] = field(default_factory=dict[str, str])
    """The device's settings that day as the maker names them (mode, pressures, ramp)."""
    central_ai: float | None = None
    """Central apnoea events an hour of use."""
    obstructive_ai: float | None = None
    unknown_ai: float | None = None
    rera_index: float | None = None
    """Respiratory effort related arousals an hour of use."""


@dataclass(frozen=True, slots=True)
class UsagePatient:
    """What a maker's system is given to add a patient and the device. `reference` is our
    own id for the patient there; never a record number of the client."""

    reference: str
    first_name: str
    last_name: str
    birth_date: date | None
    serial: str
    item_code: str
    setup_on: date


@dataclass(frozen=True, slots=True)
class UsageEnrolment:
    """How the maker's system knows the patient and the device after adding them."""

    patient_reference: str
    device_reference: str


@dataclass(frozen=True, slots=True)
class UsageReport:
    """The maker's own compliance report for a patient's device, as a file."""

    name: str
    content_type: str
    data: bytes


class UsageData(Protocol):
    """A device maker's usage system. It returns daily use; whether a pattern was met is
    decided by our code, never taken from the maker. Every method raises
    `OutsideSystemError` when the system cannot answer, `NotConnected` when not set up."""

    def devices(self, *, patient_reference: str) -> Sequence[UsageDevice]:
        """The devices the maker's system knows for this patient reference."""
        ...

    def daily_usage(
        self, *, device_reference: str, start: date, end: date
    ) -> Sequence[UsageReading]:
        """Each day from `start` to `end` the maker has data for. Raises
        `OutsideSystemError` when the system cannot answer."""
        ...

    def therapy(self, *, device_reference: str, start: date, end: date) -> Sequence[TherapyDay]:
        """Each day's therapy detail from `start` to `end` the maker has data for."""
        ...

    def add_patient(self, patient: UsagePatient) -> UsageEnrolment:
        """Add the patient and the device (or find them when already there). Only a
        person asks for it."""
        ...

    def report(
        self, *, patient_reference: str, device_reference: str, start: date, end: date
    ) -> UsageReport:
        """The maker's compliance report for the days from `start` to `end`, as a PDF."""
        ...


@dataclass(frozen=True, slots=True)
class FaxAttachment:
    id: str
    name: str
    content_type: str
    data: bytes


@dataclass(frozen=True, slots=True)
class FaxMail:
    """One email that may carry a fax: who sent it, when, and its attached files."""

    message_id: str
    from_address: str
    subject: str
    received_at: datetime
    attachments: tuple[FaxAttachment, ...]
    """May be empty from `FaxInbox.fetch`: then `FaxInbox.files` loads them."""
    ref: str = ""
    """The mailbox's own id for the message, for loading its files."""
    body: str = ""
    """The start of the message's body as plain text (the mailbox's preview), read as the
    fax's cover note. Empty when the mailbox gives none."""


class FaxInbox(Protocol):
    """A mailbox faxes arrive in."""

    def fetch(self, *, after: datetime, limit: int) -> Sequence[FaxMail]:
        """Messages with attachments received after this time, oldest first. Their files
        may be left out, so a message already taken is not downloaded again."""
        ...

    def files(self, mail: FaxMail) -> Sequence[FaxAttachment]:
        """The attached files of one message `fetch` returned."""
        ...


@runtime_checkable
class FaxMarksHandled(Protocol):
    """Optional beside `FaxInbox`: a fax vendor that can mark a received fax as handled
    (`integrations/fax`). A mailbox is only read and never marks anything."""

    def mark_handled(self, mail: FaxMail) -> None: ...


# ---- staff mailboxes (parity: mail in the app) --------------------------------------------
# An organization's shared or personal Microsoft 365 mailbox, used by its people in the
# app. Read and written with the platform's Entra app (the same app and token code as the
# fax mailbox, `integrations/email/graph_mailbox.py`), needing Mail.ReadWrite and Mail.Send
# for the listed mailboxes only. A local fake answers on a developer's machine and in tests.


@dataclass(frozen=True, slots=True)
class MailFolder:
    id: str
    name: str
    unread: int
    total: int
    parent_id: str = ""
    well_known: str = ""
    """inbox, sentitems, drafts, deleteditems, junkemail, archive, or empty."""


@dataclass(frozen=True, slots=True)
class MailAddress:
    address: str
    name: str = ""


@dataclass(frozen=True, slots=True)
class MailFileInfo:
    id: str
    name: str
    content_type: str
    size: int


@dataclass(frozen=True, slots=True)
class MailSummary:
    id: str
    subject: str
    sender: MailAddress
    received_at: datetime
    preview: str
    read: bool
    has_attachments: bool
    flagged: bool = False


@dataclass(frozen=True, slots=True)
class MailMessage:
    id: str
    folder_id: str
    subject: str
    sender: MailAddress
    to: tuple[MailAddress, ...]
    cc: tuple[MailAddress, ...]
    bcc: tuple[MailAddress, ...]
    received_at: datetime
    body: str
    """Plain text: the mailbox is asked for text, so no page ever shows a message's HTML."""
    read: bool
    attachments: tuple[MailFileInfo, ...]
    conversation_id: str = ""


@dataclass(frozen=True, slots=True)
class MailFile:
    name: str
    content_type: str
    data: bytes


@dataclass(frozen=True, slots=True)
class MailDraft:
    to: tuple[str, ...]
    subject: str
    body: str
    """Plain text."""
    cc: tuple[str, ...] = ()
    bcc: tuple[str, ...] = ()
    attachments: tuple[MailFile, ...] = ()


@dataclass(frozen=True, slots=True)
class MailPage:
    messages: tuple[MailSummary, ...]
    next_token: str = ""


class StaffMailbox(Protocol):
    """One organization's mailboxes, each named by its address. Every call may raise
    `MailboxAuthError` (not allowed) or `ServiceUnavailableError` (not reached)."""

    @property
    def configured(self) -> bool: ...

    def folders(self, mailbox: str) -> Sequence[MailFolder]: ...

    def messages(
        self,
        mailbox: str,
        folder_id: str,
        *,
        limit: int,
        page_token: str = "",
        search: str = "",
        unread_only: bool = False,
    ) -> MailPage: ...

    def message(self, mailbox: str, message_id: str) -> MailMessage: ...

    def attachment(self, mailbox: str, message_id: str, attachment_id: str) -> MailFile: ...

    def send(self, mailbox: str, draft: MailDraft) -> None: ...

    def reply(
        self,
        mailbox: str,
        message_id: str,
        *,
        body: str,
        everyone: bool,
        attachments: Sequence[MailFile] = (),
    ) -> None: ...

    def forward(
        self,
        mailbox: str,
        message_id: str,
        *,
        to: Sequence[str],
        body: str,
        attachments: Sequence[MailFile] = (),
    ) -> None: ...

    def move(self, mailbox: str, message_id: str, folder_id: str) -> str:
        """The message's id in its new folder."""
        ...

    def delete(self, mailbox: str, message_id: str) -> None:
        """To the mailbox's Deleted Items, where it can be got back; never a hard delete."""
        ...

    def mark_read(self, mailbox: str, message_id: str, *, read: bool) -> None: ...


# ---- shipping (wave 3, step 3) -----------------------------------------------------------
# A local fake (`connect.integrations.shipping.fake`) on a developer's machine; elsewhere the
# UPS, FedEx and USPS adapters behind a router (`integrations/shipping`) and the VGM
# fulfilment adapter (`integrations/fulfilment`), each only when its account is set up, and
# "not connected" otherwise.

TrackStatus = Literal[
    "label_created", "in_transit", "out_for_delivery", "delivered", "exception", "returned"
]
FulfilmentState = Literal[
    "accepted", "backordered", "on_hold", "shipped", "delivered", "cancelled", "rejected"
]
SignatureType = Literal["none", "required", "adult"]
"""What the carrier asks for at the door: nothing, anyone's signature, an adult's."""
SIGNATURE_TYPES: tuple[SignatureType, ...] = ("none", "required", "adult")


@dataclass(frozen=True, slots=True)
class ShipAddress:
    name: str
    line1: str
    city: str
    state: str
    postal_code: str
    line2: str = ""
    country: str = "US"
    phone: str = ""


@dataclass(frozen=True, slots=True)
class Parcel:
    weight_grams: int
    length_mm: int = 0
    width_mm: int = 0
    height_mm: int = 0
    declared_cents: int = 0
    """The value declared to the carrier for its liability; 0 leaves the carrier's default."""


@dataclass(frozen=True, slots=True)
class ShipRate:
    carrier: str
    service: str
    amount_cents: int
    days: int | None = None
    currency: str = "USD"


@dataclass(frozen=True, slots=True)
class ShipLabel:
    carrier: str
    service: str
    tracking_number: str
    label_pdf: bytes
    amount_cents: int
    provider_ref: str = ""


@dataclass(frozen=True, slots=True)
class TrackEvent:
    at: datetime
    status: TrackStatus
    detail: str = ""
    place: str = ""


@dataclass(frozen=True, slots=True)
class Tracking:
    status: TrackStatus
    events: tuple[TrackEvent, ...] = ()
    delivered_at: datetime | None = None
    signed_by: str = ""


class Shipper(Protocol):
    """A carrier or a shipping service: rates, labels, tracking and voiding a label."""

    def rates(
        self, *, ship_from: ShipAddress, ship_to: ShipAddress, parcels: Sequence[Parcel]
    ) -> Sequence[ShipRate]: ...

    def create_label(
        self,
        *,
        ship_from: ShipAddress,
        ship_to: ShipAddress,
        parcels: Sequence[Parcel],
        carrier: str,
        service: str,
        reference: str,
        idempotency_key: str,
        signature: SignatureType = "none",
        return_label: bool = False,
    ) -> ShipLabel:
        """The same idempotency key gives back the same label. A return label is an
        inbound one the contact uses to send equipment back: `ship_from` is where it is
        picked up (the contact) and `ship_to` the client's location; the client pays."""
        ...

    def track(self, *, carrier: str, tracking_number: str) -> Tracking: ...

    def void(self, *, carrier: str, tracking_number: str) -> bool:
        """Whether the carrier voided the label (refused once it was scanned)."""
        ...


@dataclass(frozen=True, slots=True)
class FulfilmentLine:
    code: str
    quantity: int
    description: str = ""


@dataclass(frozen=True, slots=True)
class FulfilmentOrder:
    reference: str
    """The client's own order number. No health details are sent."""
    ship_to: ShipAddress
    lines: tuple[FulfilmentLine, ...]


@dataclass(frozen=True, slots=True)
class FulfilmentStatus:
    state: FulfilmentState
    partner_ref: str
    carrier: str = ""
    tracking_number: str = ""
    detail: str = ""


class Fulfilment(Protocol):
    """An outside fulfilment partner that picks, packs and ships an order for the client."""

    def submit(self, order: FulfilmentOrder, *, idempotency_key: str) -> FulfilmentStatus:
        """The same idempotency key gives back the same partner order."""
        ...

    def status(self, *, partner_ref: str) -> FulfilmentStatus: ...

    def cancel(self, *, partner_ref: str, reason: str) -> FulfilmentStatus:
        """Ask the partner to cancel the order. `cancelled` when it did; any other state
        means it refused, with the partner's words in `detail` (already shipped, say)."""
        ...


# ---- address checks ----------------------------------------------------------------------
# A local fake (`connect.integrations.address.fake`) on a developer's machine; elsewhere the
# USPS Addresses API v3 (`connect.integrations.address.usps`) when its account is set up.
# A check never changes a record: it suggests, and a person accepts the suggestion.

AddressVerdict = Literal["confirmed", "corrected", "ambiguous", "not_found"]


@dataclass(frozen=True, slots=True)
class PostalAddress:
    line1: str
    city: str
    state: str
    postal_code: str
    line2: str = ""


@dataclass(frozen=True, slots=True)
class CityState:
    postal_code: str
    city: str
    state: str


@dataclass(frozen=True, slots=True)
class AddressCheckResult:
    verdict: AddressVerdict
    """`confirmed`: deliverable as given (perhaps written the postal way); `corrected`:
    deliverable once the suggestion's changes are taken; `ambiguous`: the building is known
    but more is needed (often the apartment or suite number); `not_found`: no such address."""
    suggestion: PostalAddress | None = None
    changed: tuple[str, ...] = ()
    """The fields the suggestion changes: line1, line2, city, state, postal_code."""
    notes: tuple[str, ...] = ()
    """Plain-English remarks, such as "the apartment or suite number is missing"."""
    deliverable: bool | None = None
    """Whether mail is delivered there. None: not said."""
    simulated: bool = False
    """True when no postal service answered: the local stand-in made the answer up."""


class AddressCheck(Protocol):
    """City and state from a ZIP code, and checking and standardising a US address."""

    def city_state(self, *, postal_code: str) -> CityState | None:
        """None when the ZIP code is not known."""
        ...

    def check(self, address: PostalAddress) -> AddressCheckResult: ...


# ---- clearinghouse (wave 4, step 3) ------------------------------------------------------
#
# A neutral, in-house shape of a claim and of a remittance. No file format of any kind is
# built here: an adapter for a real clearinghouse turns these into the format it takes and
# back. Every call names the client's account at the clearinghouse (the organization).

ClaimFrequency = Literal["original", "corrected", "void"]
AckState = Literal["accepted", "rejected"]
RemittanceKind = Literal["payment", "reversal"]


@dataclass(frozen=True, slots=True)
class OutgoingClaimLine:
    number: int
    code: str
    units: int
    service_from: date
    service_to: date
    amount_cents: int
    modifiers: tuple[str, ...] = ()
    authorization_number: str = ""
    diagnosis_pointers: tuple[int, ...] = ()
    revenue_code: str = ""
    """Institutional claims only: the UB-04 revenue code (0291 rental, 0292 purchase)."""
    note: str = ""
    """The line's narrative, sent as its note (NTE)."""


ClaimFormKind = Literal["professional", "institutional"]


@dataclass(frozen=True, slots=True)
class ClaimPerson:
    """A person on a claim, as the payer needs them. Never logged."""

    last_name: str
    first_name: str = ""
    middle_name: str = ""
    birth_date: date | None = None
    gender: str = "U"
    """M, F or U."""
    address: PostalAddress | None = None


@dataclass(frozen=True, slots=True)
class ClaimPaperwork:
    """One piece of paperwork sent apart from a claim (X12 PWK)."""

    report_type: str
    """PWK01: CT certification, DB equipment prescription, OX oxygen certification..."""
    sent_by: str
    """PWK02: BM mail, FX fax, EL electronically, EM email, FT file transfer, AA on request."""
    control: str = ""
    """PWK06: the attachment control number the paperwork carries."""


@dataclass(frozen=True, slots=True)
class ClaimDetails:
    """What a claim needs on its way to a payer beyond what billing keeps: the patient and
    subscriber, addresses, the client's submitter identity at the clearinghouse. Read from
    the modules around billing at the moment a claim is sent (or written to a file), and
    never kept by billing."""

    patient: ClaimPerson
    subscriber: ClaimPerson
    billing_address: PostalAddress
    relationship: str = "18"
    """The patient's relationship to the subscriber (X12 code): 18 self, 01 spouse,
    19 child, G8 other."""
    billing_phone: str = ""
    billing_taxonomy: str = ""
    payer_name: str = ""
    claim_filing_code: str = "CI"
    """SBR09: MB Medicare part B, MC Medicaid, CI commercial, BL Blue Cross, HM HMO, VA,
    CH Tricare, WC workers' compensation, ZZ unknown."""
    group_number: str = ""
    place_of_service: str = "12"
    form: ClaimFormKind = "professional"
    type_of_bill: str = ""
    """Institutional claims: four digits such as 0331 (facility type and frequency)."""
    admission_date: date | None = None
    referring: ClaimPerson | None = None
    """The ordering doctor by name; their NPI is `OutgoingClaim.prescriber_npi`."""
    note: str = ""
    """The claim's narrative (NTE)."""
    submitter_id: str = ""
    """The client's id at the clearinghouse (ISA06, GS02 and the 1000A submitter)."""
    submitter_name: str = ""
    submitter_contact: str = ""
    submitter_phone: str = ""
    payer_claim_id: str = ""
    """The payer's id at this clearinghouse when it differs from billing's payer id."""
    onset_date: date | None = None
    """When the condition began (837P DTP*431)."""
    last_seen_date: date | None = None
    """When the doctor last saw the patient (837P DTP*304)."""
    paperwork: tuple[ClaimPaperwork, ...] = ()
    """Paperwork sent apart from the claim (PWK)."""


@dataclass(frozen=True, slots=True)
class OutgoingClaim:
    claim_number: str
    payer_id: str
    frequency: ClaimFrequency
    billing_name: str
    billing_npi: str
    billing_tax_id: str
    member_id: str
    patient_reference: str
    """The contact's id. Names and birth dates are left to the adapter to ask for."""
    lines: tuple[OutgoingClaimLine, ...]
    total_cents: int
    currency: str = "USD"
    original_reference: str = ""
    """For a corrected or void claim: the payer's number of the claim it replaces."""
    diagnoses: tuple[str, ...] = ()
    prescriber_npi: str = ""
    level: str = "P"
    details: ClaimDetails | None = None
    """Filled by billing as the claim is sent; None from a sender that has none."""


@dataclass(frozen=True, slots=True)
class ClaimBatchReceipt:
    reference: str
    accepted: bool
    message: str = ""
    sent_file: str = ""
    """The file sent (an X12 837), when the clearinghouse takes files: kept by billing so a
    person can download exactly what went out."""


@dataclass(frozen=True, slots=True)
class ClaimAcknowledgement:
    claim_number: str
    state: AckState
    at: datetime
    payer_claim_number: str = ""
    codes: tuple[str, ...] = ()
    message: str = ""


@dataclass(frozen=True, slots=True)
class RemittanceAdjustment:
    group: str
    """CO contractual, PR patient responsibility, OA other, PI payer initiated, CR correction."""
    reason: str
    amount_cents: int


@dataclass(frozen=True, slots=True)
class RemittanceLine:
    code: str
    service_from: date
    billed_cents: int
    paid_cents: int
    modifiers: tuple[str, ...] = ()
    service_to: date | None = None
    units: int = 1
    adjustments: tuple[RemittanceAdjustment, ...] = ()


@dataclass(frozen=True, slots=True)
class RemittanceClaim:
    claim_number: str
    kind: RemittanceKind
    lines: tuple[RemittanceLine, ...]
    payer_claim_number: str = ""
    adjustments: tuple[RemittanceAdjustment, ...] = ()
    """Claim-level adjustments (an 835 CAS before any service line)."""
    billed_cents: int | None = None
    paid_cents: int | None = None
    """The claim's totals as the payer states them (CLP03, CLP04); None when not stated."""
    status: str = ""
    """The payer's claim status code (CLP02): 1 primary, 2 secondary, 4 denied, 22 reversal."""


@dataclass(frozen=True, slots=True)
class ProviderLevelAdjustment:
    """An 835 PLB amount: taken from (positive) or added to (negative) the whole payment,
    not any claim: interest, an overpayment recovery, a forwarded balance."""

    code: str
    amount_cents: int
    reference: str = ""


@dataclass(frozen=True, slots=True)
class Remittance:
    reference: str
    """The clearinghouse's id of the remittance: posting it twice posts it once."""
    payer_id: str
    paid_on: date
    total_cents: int
    claims: tuple[RemittanceClaim, ...]
    trace_number: str = ""
    currency: str = "USD"
    provider_adjustments: tuple[ProviderLevelAdjustment, ...] = ()


class Clearinghouse(Protocol):
    """Sends claims to payers and brings back what they say and pay."""

    def submit(
        self, *, account: str, reference: str, claims: Sequence[OutgoingClaim]
    ) -> ClaimBatchReceipt:
        """Send one batch. The same reference gives back the same receipt."""
        ...

    def acknowledgements(self, *, account: str) -> Sequence[ClaimAcknowledgement]:
        """Every acknowledgement not given before."""
        ...

    def remittances(self, *, account: str, after: str) -> Sequence[Remittance]:
        """Remittances after the reference given (empty: from the start), oldest first."""
        ...


# ---- EDI files, status requests and enrollment (billing parity, final round) ------------
#
# X12 is written and read only in `connect.integrations.x12` (the `EdiTranslator`), so a
# module sees neutral shapes. A clearinghouse that exchanges files hands billing the raw
# response files (`ResponseFiles`); billing keeps every file sent and received, lets a
# person download them or upload one by hand, and reads them through the translator.

EdiUsage = Literal["test", "production"]
FunctionalState = Literal["accepted", "accepted_with_errors", "partially_accepted", "rejected"]


@dataclass(frozen=True, slots=True)
class EdiEnvelope:
    """The interchange and group headers of a file we write."""

    sender_id: str
    receiver_id: str
    control_number: int
    """1 to 999,999,999; unique per sender (ISA13, GS06 and ST02 are made from it)."""
    created_at: datetime
    usage: EdiUsage = "production"
    sender_qualifier: str = "ZZ"
    receiver_qualifier: str = "ZZ"
    receiver_name: str = ""
    """The 1000B receiver's name (the clearinghouse)."""


@dataclass(frozen=True, slots=True)
class FunctionalAck:
    """A 999: whether the clearinghouse could read a file we sent."""

    group_control: str
    """GS06 of the file it answers."""
    state: FunctionalState
    transaction_controls: tuple[str, ...] = ()
    errors: tuple[str, ...] = ()
    """Plain-English error lines: segment, element and code, never data values."""


@dataclass(frozen=True, slots=True)
class ClaimStatusRequest:
    """One claim asked about (a 276)."""

    claim_number: str
    payer_id: str
    billing_name: str
    billing_npi: str
    member_id: str
    subscriber: ClaimPerson
    total_cents: int
    service_from: date
    service_to: date
    payer_name: str = ""
    payer_claim_number: str = ""
    billing_tax_id: str = ""
    patient: ClaimPerson | None = None
    """Only when the patient is not the subscriber."""


@dataclass(frozen=True, slots=True)
class ClaimStatusAnswer:
    """What a payer says of a claim (a 277 answering a 276, or a 277CA)."""

    claim_number: str
    category: str
    """The claim status category code (A1, A2, A3, F1, P1...)."""
    status_code: str
    at: datetime
    payer_claim_number: str = ""
    paid_cents: int | None = None
    entity: str = ""
    message: str = ""


@dataclass(frozen=True, slots=True)
class EnrollmentMember:
    """One member of an 834 enrollment file."""

    member_id: str
    last_name: str
    first_name: str = ""
    birth_date: date | None = None
    gender: str = "U"
    maintenance: str = "021"
    """INS03: 001 change, 021 add, 024 cancel or end, 025 reinstate, 030 audit."""
    subscriber: bool = True
    relationship: str = "18"
    group_number: str = ""
    plan_code: str = ""
    coverage_start: date | None = None
    coverage_end: date | None = None
    address: PostalAddress | None = None
    phone: str = ""
    sponsor_name: str = ""
    payer_name: str = ""
    payer_id: str = ""


@dataclass(frozen=True, slots=True)
class EdiReadout:
    """What one X12 file says, in neutral shapes."""

    kind: str
    """837P, 837I, 835, 999, 277, 277CA, 276, 834, TA1 or unknown."""
    control_number: str = ""
    acknowledgements: tuple[ClaimAcknowledgement, ...] = ()
    functional: tuple[FunctionalAck, ...] = ()
    remittances: tuple[Remittance, ...] = ()
    statuses: tuple[ClaimStatusAnswer, ...] = ()
    enrollments: tuple[EnrollmentMember, ...] = ()
    claims: int = 0
    """How many claims a claim file holds (837P or 837I)."""
    problems: tuple[str, ...] = ()
    """What could not be read, in plain English; never data values."""


class EdiTranslator(Protocol):
    """Writes and reads X12 (005010). Pure: no network, no clock of its own."""

    def write_claims(self, claims: Sequence[OutgoingClaim], *, envelope: EdiEnvelope) -> str:
        """An 837P, or an 837I when the claims' details say institutional. Every claim must
        carry its details, and all must be of one form (ValueError otherwise)."""
        ...

    def write_status_requests(
        self, requests: Sequence[ClaimStatusRequest], *, envelope: EdiEnvelope
    ) -> str:
        """A 276."""
        ...

    def read(self, text: str) -> EdiReadout:
        """Any X12 file we know; one that cannot be read gives `problems`, never raises."""
        ...


@dataclass(frozen=True, slots=True)
class EdiFile:
    """A file a clearinghouse holds for us (a 999, 277 or 835), as it came."""

    name: str
    """The clearinghouse's own name or id of the file: fetched once per name."""
    content: str
    received_at: datetime


@runtime_checkable
class ResponseFiles(Protocol):
    """Optional beside `Clearinghouse`: the raw response files after the name given (empty:
    from the start), oldest first. Billing keeps and reads them, so a person can download
    them and run one again."""

    def responses(self, *, account: str, after: str) -> Sequence[EdiFile]: ...


@runtime_checkable
class ClaimStatusChecker(Protocol):
    """Optional beside `Clearinghouse`: ask payers about claims (276/277). An empty answer
    means the answers come later as response files."""

    def request_status(
        self, *, account: str, requests: Sequence[ClaimStatusRequest]
    ) -> Sequence[ClaimStatusAnswer]: ...


@runtime_checkable
class ClaimValidator(Protocol):
    """Optional beside `Clearinghouse`: the clearinghouse's own scrub of one claim before it
    is sent, sending nothing to a payer. Plain-English problems; empty when it passes."""

    def validate(self, *, account: str, claim: OutgoingClaim) -> Sequence[str]: ...


@runtime_checkable
class FileMailbox(Protocol):
    """A clearinghouse's file mailbox (an SFTP account): claim files are put in one folder
    and the clearinghouse's response files picked up from another. Bytes as they are; no
    format is read here."""

    @property
    def configured(self) -> bool: ...

    def put(self, *, folder: str, name: str, content: bytes) -> None:
        """Put one file. Putting the same name again replaces it."""
        ...

    def names(self, *, folder: str) -> Sequence[str]:
        """The names of the files waiting in a folder."""
        ...

    def get(self, *, folder: str, name: str) -> bytes: ...

    def remove(self, *, folder: str, name: str) -> None: ...


# ---- partner feeds (wave 7, step 1) ------------------------------------------------------
#
# A neutral, in-house shape of a record exchanged with an outside system (a health system,
# a partner portal, a lab). No message format of any kind is built here: no HL7, no EDI,
# no parser. An adapter for a real feed turns its format into these shapes and back, and
# reads its own secret from the secret store by the name the connection keeps. The only
# adapter is a local fake (`connect.integrations.partners.fake`), wired on a developer's
# machine.


@dataclass(frozen=True, slots=True)
class PartnerMessage:
    """One record from or to an outside system."""

    kind: str
    """What the record is, in the connection's words (`person`, `order`, `result`...)."""
    external_id: str
    """The outside system's own id of this message: receiving it twice keeps it once."""
    payload: Mapping[str, object]
    """Plain structured data: text, numbers, true or false, lists and objects."""
    at: datetime
    """When the outside system sent it (inbound) or when it was made (outbound)."""


@dataclass(frozen=True, slots=True)
class PartnerBatch:
    messages: tuple[PartnerMessage, ...]
    cursor: str
    """Where the next `receive` starts. The same cursor gives the same messages."""


@dataclass(frozen=True, slots=True)
class PartnerFile:
    """A file a message names by reference, fetched from the outside system."""

    name: str
    content_type: str
    data: bytes


@dataclass(frozen=True, slots=True)
class PartnerSendOutcome:
    accepted: bool
    """False: the outside system refused the message for good (no retry helps)."""
    reference: str = ""
    """The outside system's own id of what it took."""
    detail: str = ""


class PartnerFeed(Protocol):
    """An outside system a client exchanges records with. `connection` is the id of the
    client's connection, from which the adapter knows where to reach and which secret to
    use. Raises `OutsideSystemError` (`NotConnected`, `NoAnswer`) when it cannot answer."""

    def receive(self, *, connection: str, after: str, limit: int) -> PartnerBatch:
        """Messages after the cursor given (empty: from the start), oldest first."""
        ...

    def send(self, *, connection: str, message: PartnerMessage) -> PartnerSendOutcome:
        """Send one message. The same external id gives back the same outcome."""
        ...

    def file(self, *, connection: str, reference: str) -> PartnerFile:
        """The file a received message named by this reference."""
        ...


# HL7 version 2 (integrations' HL7 connections). A partner's HL7 v2 feed: messages sent to
# it over MLLP (TCP, with TLS unless the connection says not) or posted over HTTPS, each
# answered by the partner's acknowledgement. The message text is written and read by the
# integrations module; an adapter only carries it. Messages a partner sends are taken by the
# MLLP listener host (`connect-hl7-listener`) or the HTTPS route, never by an adapter. Where
# to reach a partner is the connection's settings; its secret (a bearer token, a client
# certificate) is the secret-store entry the connection names. The real adapters are in
# `connect.integrations.hl7`; on a developer's machine a local fake answers, and no partner
# is reached in tests.


@dataclass(frozen=True, slots=True)
class Hl7Endpoint:
    tenant_id: UUID
    connection_id: UUID
    transport: Literal["mllp", "https"]
    host: str = ""
    port: int = 0
    tls: bool = True
    url: str = ""
    secret_ref: str = ""
    """The name of the connection's secret-store entry, never the secret."""
    timeout_seconds: float = 30.0


class Hl7Transport(Protocol):
    def send(self, endpoint: Hl7Endpoint, message: str) -> str:
        """Send one message and return the partner's acknowledgement as text. Raises
        `NotConnected` when the endpoint is not set up (no address, or its secret is
        missing) and `NoAnswer` when the partner did not answer in time."""
        ...


@dataclass(frozen=True, slots=True)
class SpokenLine:
    """One phrase heard in a recording. `speaker` is the service's own number for a voice
    (1, 2, ...) when it tells voices apart, else 0. `offset_ms` is from the start."""

    speaker: int
    text: str
    offset_ms: int


class SpeechToText(Protocol):
    """Turns a recording into words, telling the voices apart where it can. Raises
    `NotConnected` when the service is not set up and `NoAnswer` when it did not answer.
    An adapter never invents words: a recording with no speech gives no lines."""

    @property
    def configured(self) -> bool: ...

    def transcribe(
        self, *, audio: bytes, content_type: str, locales: Sequence[str] = ()
    ) -> Sequence[SpokenLine]:
        """`locales` are the languages spoken in the recording (for example `es-US`,
        `en-US`); empty means the adapter's own default."""
        ...


class TextTranslator(Protocol):
    """Machine translation of text that may hold PHI. Raises `NotConnected` when the service
    is not set up (nothing is sent) and `NoAnswer` when it did not answer. The answer has
    one text per text given, in order; an adapter never logs the words."""

    @property
    def configured(self) -> bool: ...

    def translate(
        self, *, texts: Sequence[str], to: str, source: str | None = None
    ) -> Sequence[str]:
        """`to` and `source` are language codes ("es", "en"); `source` None lets the service
        detect each text's language."""
        ...


class TextToSpeech(Protocol):
    """Turns text that may hold PHI into spoken audio (mp3). Raises `NotConnected` when the
    service is not set up and `NoAnswer` when it did not answer. Never logs the words or
    the audio."""

    @property
    def configured(self) -> bool: ...

    def speak(self, *, text: str, voice: str) -> bytes:
        """`voice` is the service's voice name, such as `en-US-JennyNeural`."""
        ...


# E-prescribing (Scribe's e-Prescribe tab). The clinician prescribes on the e-prescribing
# vendor's own screen (DrFirst for the first client), opened beside the note for this
# patient. Connect Answer never writes a prescription itself: it hands over who the patient
# is and opens the vendor's screen; the vendor signs the prescriber in (single sign-on, set
# up with the vendor) and does identity proofing and the second factor for controlled
# substances (EPCS). No adapter for a real vendor exists until there is a contract.


@dataclass(frozen=True, slots=True)
class PrescribingPatient:
    """Who the prescription is for, as the practice knows them. Only what the practice
    holds is sent; the vendor's screen asks for the rest (date of birth, address) and
    matches its own patient record."""

    ref: str
    """The practice's own id for the patient, so the vendor finds the same patient again."""
    name: str
    date_of_birth: date | None = None
    medications: tuple[str, ...] = ()
    """Generic names of the medicines in the note, for the prescriber to see. Nothing is
    prescribed from it."""


@dataclass(frozen=True, slots=True)
class Prescriber:
    """The signed-in clinician. The vendor decides whether they may prescribe (enrolment,
    licence, identity proofing); Connect Answer only says who they are."""

    ref: str
    """The person's Connect Answer user id."""
    tenant_ref: str
    """The practice's organization id."""


@dataclass(frozen=True, slots=True)
class PrescriberScreen:
    """Where the vendor's prescriber screen for this patient opens, shown in the note's
    e-Prescribe tab. A short-lived address: it is fetched each time the tab opens and
    never stored."""

    url: str
    expires_at: datetime | None = None


class EPrescribing(Protocol):
    """An e-prescribing vendor. Raises `NotConnected` when the practice is not connected
    to it (no agreement or details yet) and `NoAnswer` when the vendor did not answer.
    An adapter never reports a prescription as sent: prescribing happens on its screen."""

    @property
    def vendor(self) -> str:
        """The vendor's name as people say it, e.g. "DrFirst"."""
        ...

    @property
    def configured(self) -> bool: ...

    def prescriber_screen(
        self, *, prescriber: Prescriber, patient: PrescribingPatient
    ) -> PrescriberScreen: ...


# ---- vendor ordering (purchasing parity) -------------------------------------------------
#
# A neutral, in-house shape of a purchase order sent to a vendor. No format of any kind is
# built here: an adapter turns it into an email from the client's mail sender, an EDI
# purchase order (850) through the vendor's EDI network, or an order in a manufacturer's
# ordering portal. Each real adapter needs an outside account (the mail sender, an EDI
# trading-partner agreement, a portal login); the only adapter is a local fake
# (`connect.integrations.purchasing.fake`), wired on a developer's machine.

VendorOrderMethod = Literal["email", "edi", "portal"]


@dataclass(frozen=True, slots=True)
class VendorOrderLine:
    line_no: int
    description: str
    quantity: int
    unit_cost: int
    """Minor units of the order's currency."""
    vendor_part_number: str = ""
    our_code: str = ""
    """The client's own item code."""


@dataclass(frozen=True, slots=True)
class VendorOrder:
    number: str
    """The client's purchase order number."""
    vendor_name: str
    currency: str
    lines: tuple[VendorOrderLine, ...]
    total: int
    expected_on: date | None = None
    notes: str = ""


@dataclass(frozen=True, slots=True)
class VendorOrderReceipt:
    method: VendorOrderMethod
    sent_to: str
    reference: str
    """The outside system's reference: a mail id, an EDI control number, a portal order."""


class VendorOrdering(Protocol):
    """Sends a purchase order to a vendor. Raises `NotConnected` when the method is not set
    up for the client (no mail sender, no EDI agreement, no portal account)."""

    def send(
        self, order: VendorOrder, *, method: VendorOrderMethod, to: str, idempotency_key: str
    ) -> VendorOrderReceipt:
        """The same idempotency key gives back the same receipt and sends nothing again."""
        ...


# ---- maps and routes ---------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class GeoPoint:
    latitude: float
    longitude: float
    time_zone: str = ""
    """The place's time zone (IANA name), when the provider gives one."""


class Geocoder(Protocol):
    """Turns an address into a point on the map. The address is a person's: send it only
    to a provider the client agreed to, and never log it."""

    def locate(self, address: str) -> GeoPoint | None:
        """The point, or None when the address cannot be found."""
        ...


class RoutingProvider(Protocol):
    """Drive times between points, by road."""

    def drive_minutes(self, points: Sequence[GeoPoint]) -> Sequence[Sequence[int]]:
        """A square matrix: the minutes from each point to each other (0 to itself)."""
        ...


@dataclass(frozen=True, slots=True)
class MapBox:
    """A part of the map, by its edges in degrees."""

    west: float
    south: float
    east: float
    north: float


class MapPictures(Protocol):
    """A picture of a part of the map (roads and place names), to draw points on. Only the
    box is sent: never an address, a person or a position. Raises `NotConnected` when the
    map provider is not set up."""

    def picture(self, box: MapBox, *, width: int, height: int) -> tuple[bytes, str]:
        """The picture and its media type."""
        ...


@dataclass(frozen=True, slots=True)
class FeedStop:
    sequence: int
    order_reference: str
    """The client's own order number. No health details come through the feed."""


@dataclass(frozen=True, slots=True)
class FeedRoute:
    route_ref: str
    driver_ref: str
    """The driver's id in the feed, matched to a resource's route feed id."""
    day: date
    stops: tuple[FeedStop, ...]


class RouteFeed(Protocol):
    """A fleet routing system's planned routes (Omnitracs). Raises `NotConnected` when the
    client has no account set up."""

    def routes(self, *, day: date) -> Sequence[FeedRoute]: ...


# ---- push notices to a person's phone ------------------------------------------------------


@dataclass(frozen=True, slots=True)
class PushMessage:
    """One notice to one phone. The words never name a patient, an address or anything
    medical: a push notice shows on a locked screen."""

    token: str
    """The phone's Expo push token."""
    title: str
    body: str
    data: Mapping[str, str] = field(default_factory=dict[str, str])
    """Ids the app opens the right screen with; no words a person reads."""


PushOutcome = Literal["sent", "gone", "failed"]
"""`gone`: the phone no longer takes notices (the app was removed); forget its token."""


@dataclass(frozen=True, slots=True)
class PushTicket:
    token: str
    outcome: PushOutcome
    reference: str = ""
    """The push service's id for a sent notice."""


class PushNotices(Protocol):
    """Sends push notices through a push service (Expo's). Raises `NotConnected` when it is
    not set up, `OutsideSystemError` when the service cannot answer."""

    async def send(self, messages: Sequence[PushMessage]) -> Sequence[PushTicket]:
        """One ticket per message, in the same order."""
        ...


# ---- CAPTCHA (patient portal sign-in) ----------------------------------------------------
#
# Tells a person from a script on a public page. The page shows the vendor's widget, which
# gives a token; the server asks the vendor whether it is good. A real vendor needs an
# account; the only adapter is a local fake (`connect.integrations.captcha.fake`), wired on a
# developer's machine.


class Captcha(Protocol):
    @property
    def name(self) -> str:
        """The vendor, as the page names its widget: `fake`."""
        ...

    @property
    def site_key(self) -> str:
        """The public key the page's widget is shown with. Not a secret."""
        ...

    def verify(self, *, token: str, caller: str) -> bool:
        """Whether the token is good for this caller address. Raises `OutsideSystemError`
        when the vendor cannot answer."""
        ...


# ---- vector search (final parity) -----------------------------------------------------


@dataclass(frozen=True, slots=True)
class VectorHit:
    key: str
    """The caller's own id for the text (a fact id, a record id)."""
    score: float
    """Cosine similarity, -1 to 1; higher is closer."""


class EmbeddingModel(Protocol):
    """Turns text into vectors for search. The text may hold an organization's data: send it
    only to a provider in our own subscription, and never log it."""

    @property
    def dimensions(self) -> int: ...

    def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


class VectorIndex(Protocol):
    """Vectors kept per organization and per collection (`brain_facts`, `copilot_records`).
    A search never crosses organizations."""

    def upsert(
        self, tenant_id: UUID, collection: str, items: Sequence[tuple[str, Sequence[float]]]
    ) -> None: ...

    def remove(self, tenant_id: UUID, collection: str, keys: Sequence[str]) -> None: ...

    def search(
        self, tenant_id: UUID, collection: str, vector: Sequence[float], limit: int
    ) -> list[VectorHit]: ...


# ---- business intelligence embed (final parity) ---------------------------------------


@dataclass(frozen=True, slots=True)
class BiEmbed:
    """What a browser needs to show one report from the BI service: an address and a token
    that lasts a short while and is scoped to that one report."""

    report_id: str
    embed_url: str
    token: str
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class BiReport:
    report_id: str
    name: str


class BiReports(Protocol):
    """Reports kept in the owner's business intelligence workspace (Power BI). Read only:
    the list of reports and an embed token for one."""

    def reports(self) -> list[BiReport]: ...

    def embed(self, report_id: str, *, viewer: str) -> BiEmbed:
        """`viewer` is an opaque id for row-level security, never a name or email."""
        ...


@dataclass(frozen=True, slots=True)
class SmartenUser:
    """A person to keep in the owner's Smarten BI server: an opaque id, the user name to
    sign in with there, and the name shown."""

    user_id: str
    username: str
    name: str


class SmartenBi(Protocol):
    """The owner's Smarten business intelligence server (the old UI's Business
    Intelligence setup). Needs the owner's Smarten account; none is wired yet, so the
    host leaves it unset and the routes answer "not set up"."""

    def sync_users(self, users: list[SmartenUser]) -> int:
        """Create or update these users in Smarten; the number it now holds of them."""
        ...


# ---- an outside document store to load from (final parity) ----------------------------


@dataclass(frozen=True, slots=True)
class SourceFile:
    key: str
    size: int
    modified_at: datetime | None = None


class DocumentSource(Protocol):
    """A bucket of documents to load from (Amazon S3). Read only: list and fetch."""

    def list(self, prefix: str, *, limit: int = 1000) -> list[SourceFile]: ...

    def fetch(self, key: str) -> bytes: ...


# ---- calls to outside services, and mailboxes an organization sets up (final parity) -----

CallOutcome = Literal["ok", "failed", "refused", "not_set_up"]


@dataclass(frozen=True, slots=True)
class OutsideCall:
    """One call to an outside service, for the integration log. Never a payload, an
    address, a name, a token or any health detail: only what was called and how it went."""

    id: UUID
    called_at: datetime
    vendor: str
    """Such as `microsoft_graph`, `twilio`, `vapi`."""
    operation: str
    """Such as `mail.read`, `mail.send`, `token`."""
    outcome: CallOutcome
    duration_ms: int
    tenant_id: UUID | None = None
    correlation_id: str = ""
    """The request id the call was made in, when there is one."""
    status_code: int | None = None
    error_kind: str = ""
    """The error's type name only, never its message."""


class CallRecorder(Protocol):
    """Where adapters put their calls. Called from any thread; never waits and never
    raises."""

    def record(self, call: OutsideCall) -> None: ...


class MailboxProbe(Protocol):
    """Checks that the platform's mail app can read a mailbox, and lists its folders.
    Raises `MailboxAuthError` when the mailbox refuses, `IntegrationNotConfigured` when
    the app is not set up, and `ServiceUnavailableError` when the service does not answer."""

    @property
    def configured(self) -> bool: ...

    def folders(self, *, mailbox: str) -> list[str]:
        """The folder names of the mailbox: its top folders and those inside Inbox."""
        ...


# ---- video visits ---------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class VideoRoom:
    """A room for one video visit. The name carries no patient detail."""

    id: str
    name: str


class VideoRooms(Protocol):
    """Video visits: a room per visit and a short-lived pass to join it. Twilio Video when
    the owner's account is set up; a local fake otherwise."""

    def open_room(self, *, name: str, max_people: int) -> VideoRoom:
        """The room of this name, made when it does not exist yet."""
        ...

    def join_pass(self, *, room: str, identity: str, minutes: int) -> str:
        """A pass (an access token) for one person to join the room, good for `minutes`."""
        ...

    def close_room(self, room_id: str) -> None:
        """End the visit: everyone is disconnected."""
        ...


# ---- malware scanning -----------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class MalwareScanResult:
    """Outcome of scanning uploaded bytes before any parser reads them (ADR-011)."""

    clean: bool
    signature: str = ""
    engine: str = ""


class MalwareScanner(Protocol):
    """Scans untrusted upload bytes before parsing or download."""

    async def scan(self, *, data: bytes, filename: str) -> MalwareScanResult: ...
