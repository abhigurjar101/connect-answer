"""Stand-ins for the outside systems, for local development and tests.

They let the whole workflow run on a developer's machine with synthetic faxes and no
account anywhere. A synthetic fax is plain text: one "Label: value" per line, with a form
feed between pages. None of this reads a real fax, and none of it runs outside `local`.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from uuid import UUID

from connect.integrations.ports import (
    Attachment,
    AuthorizationRequest,
    AuthorizationStatus,
    DeliveryState,
    DmeOrder,
    DocumentReadError,
    DocumentText,
    EligibilityAnswer,
    EligibilityRequest,
    FieldQuestion,
    NoAnswer,
    OutsideSystemError,
    PageBox,
    PageContent,
    PageLine,
    ProposedValue,
    SameOrSimilarAnswer,
    SortedPage,
)

TEXT_FAX = "text/plain"


class TextWords:
    """Reads a synthetic text fax. A real fax needs the document reader service."""

    def read(self, *, data: bytes, content_type: str) -> DocumentText:
        if content_type.split(";")[0].strip() != TEXT_FAX:
            raise DocumentReadError(
                "Only synthetic text faxes can be read until the document reader is connected."
            )
        pages: list[PageContent] = []
        for number, page in enumerate(data.decode("utf-8", errors="replace").split("\f"), start=1):
            lines = [line.rstrip() for line in page.splitlines() if line.strip()]
            step = 1 / (len(lines) + 1)
            pages.append(
                PageContent(
                    number,
                    tuple(
                        PageLine(text, PageBox(0.08, step * row, 0.92, step * row + step * 0.8))
                        for row, text in enumerate(lines, start=1)
                    ),
                )
            )
        return DocumentText(tuple(pages))


_KIND_WORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("cover_sheet", ("fax cover", "cover sheet")),
    (
        "authorization_reply",
        ("authorization approved", "authorization denied", "prior authorization decision"),
    ),
    ("cmn", ("certificate of medical necessity",)),
    ("prescription", ("prescription", "order form", "dme order", "written order")),
    ("chart_notes", ("chart note", "progress note", "office visit", "clinical note")),
    ("study", ("sleep study", "polysomnography", "test result", "oximetry")),
    ("face_sheet", ("face sheet", "demographics")),
    ("insurance", ("insurance card", "insurance information")),
)

_INBOX_WORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "records_request",
        (
            "records request",
            "request for records",
            "request for medical records",
            "medical records request",
            "additional documentation request",
            "documentation request",
        ),
    ),
    (
        "signed_form",
        (
            "signed and returned",
            "returned signed",
            "signed copy attached",
            "signed copy enclosed",
            "please find the signed",
        ),
    ),
    (
        "remittance",
        (
            "explanation of benefits",
            "remittance advice",
            "provider remittance",
            "electronic remittance",
            "payment voucher",
        ),
    ),
    (
        "payer_letter",
        (
            "provider notice",
            "notice to providers",
            "provider bulletin",
            "overpayment notice",
            "recoupment notice",
            "credentialing",
        ),
    ),
    (
        "marketing_junk",
        (
            "unsubscribe",
            "special offer",
            "limited time offer",
            "to be removed from",
            "remove your fax number",
            "opt out",
        ),
    ),
)
"""Documents that are not part of an order. Words of an order's own kinds in a page's
heading come first; these words in the heading come before an order's words found only in
the body, which were never sure."""

_PATIENT_LINE = re.compile(r"^\s*patient(?: name)?\s*:\s*(.+?)(?:\s{2,}|$)", re.I)


def _first(words: tuple[tuple[str, tuple[str, ...]], ...], text: str) -> str | None:
    return next((name for name, phrases in words if any(p in text for p in phrases)), None)


class KeywordSorter:
    """Labels a page by the words in its heading, then by the words anywhere on it."""

    def sort(self, *, text: DocumentText, kinds: Sequence[str]) -> Sequence[SortedPage]:
        found: list[SortedPage] = []
        patients: list[str] = []
        for page in text.pages:
            lines = [line.text for line in page.lines]
            heading = " ".join(lines[:2]).casefold()
            body = " ".join(lines).casefold()
            by_heading = _first(_KIND_WORDS, heading) or _first(_INBOX_WORDS, heading)
            kind = by_heading or _first(_KIND_WORDS, body) or _first(_INBOX_WORDS, body) or "other"
            for line in lines:
                match = _PATIENT_LINE.match(line)
                if match:
                    name = " ".join(match[1].casefold().split())
                    if name not in patients:
                        patients.append(name)
                    break
            else:
                name = patients[-1] if patients else ""
            patient = patients.index(name) + 1 if name in patients else 1
            found.append(
                SortedPage(
                    page.number,
                    kind if kind in kinds else "other",
                    patient,
                    sure=by_heading is not None,
                )
            )
        return found


_SEGMENT = re.compile(
    r"([A-Za-z][A-Za-z0-9 #/\-]{1,40}?)\s*:\s*(.+?)(?=\s{2,}[A-Za-z][A-Za-z0-9 #/\-]{1,40}?\s*:|$)"
)
_ADDRESS = re.compile(r"^(.*?),\s*(.*?),\s*([A-Za-z]{2})\s+(\d{5})(?:-\d{4})?$")
_CODE = re.compile(r"[A-Za-z]\d[\dA-Za-z.]{2,7}")

_LABELS: dict[str, str] = {
    "dob": "patient_dob",
    "date of birth": "patient_dob",
    "phone": "patient_phone",
    "patient phone": "patient_phone",
    "insurance": "payer_name",
    "payer": "payer_name",
    "member id": "member_id",
    "member number": "member_id",
    "group": "group_number",
    "group number": "group_number",
    "order date": "order_date",
    "npi": "physician_npi",
    "fax": "physician_fax",
    "office fax": "physician_fax",
    "office phone": "physician_phone",
    "facility": "facility_name",
    "facility npi": "facility_npi",
    "signed": "signed_date",
    "date signed": "signed_date",
    "signature": "practitioner_signature",
    "signed by": "practitioner_signature",
    "length of need": "length_of_need",
    "lon": "length_of_need",
    "referring provider": "referring_name",
    "referring npi": "referring_npi",
    "pcp": "pcp_name",
    "primary care": "pcp_name",
    "pcp npi": "pcp_npi",
}


class LabelReader:
    """Finds values written as "Label: value". It never guesses: no label, no value."""

    method = "label_rules"
    """Fixed rules on the words. Two of these are one reading, not two."""

    def propose(
        self,
        *,
        data: bytes,
        content_type: str,
        text: DocumentText | None,
        fields: Sequence[FieldQuestion],
        pages: Sequence[int] | None = None,
    ) -> Sequence[ProposedValue]:
        document = (
            text if text is not None else TextWords().read(data=data, content_type=content_type)
        )
        wanted = {question.name for question in fields}
        findings = {
            question.description.split(":", 1)[1].split(".")[0].strip().casefold(): question.name
            for question in fields
            if question.name.startswith("finding:")
        }
        found: list[ProposedValue] = []

        def add(name: str, value: str, page: int, quote: str) -> None:
            if name in wanted and value.strip():
                found.append(ProposedValue(name, value.strip(), page, quote.strip()))

        for page in document.pages:
            if pages is not None and page.number not in pages:
                continue
            for line in page.lines:
                for match in _SEGMENT.finditer(line.text):
                    label, value, quote = match[1].strip().casefold(), match[2].strip(), match[0]
                    number = page.number
                    if label in ("patient", "patient name"):
                        first, _, last = value.partition(" ")
                        add("patient_first_name", first, number, quote)
                        add("patient_last_name", last, number, quote)
                    elif label == "address":
                        parts = _ADDRESS.match(value)
                        if parts:
                            add("patient_address", parts[1], number, quote)
                            add("patient_city", parts[2], number, quote)
                            add("patient_state", parts[3], number, quote)
                            add("patient_zip", parts[4], number, quote)
                    elif label in ("hcpcs", "item", "items"):
                        for code in _CODE.findall(value):
                            add("hcpcs_codes", code, number, quote)
                    elif label in ("diagnosis", "dx", "icd-10", "icd10"):
                        for code in _CODE.findall(value):
                            add("icd10_codes", code, number, quote)
                    elif label in ("physician", "ordering physician", "doctor"):
                        add(
                            "physician_name",
                            re.sub(r"^dr\.?\s+", "", value, flags=re.I),
                            number,
                            quote,
                        )
                    elif label in _LABELS:
                        add(_LABELS[label], value, number, quote)
                    elif label in findings:
                        add(findings[label], value, number, quote)
        return found


class SimulatedEligibility:
    """A member ID starting with UNKNOWN is not found; one starting with LAPSED is inactive;
    one starting with NOANSWER gets no answer. A member ID starting with OOP has $100 left
    of the out-of-pocket limit."""

    def check(self, request: EligibilityRequest) -> EligibilityAnswer:
        member = request.member_id.upper()
        if member.startswith("NOANSWER"):
            raise NoAnswer("The simulated payer did not answer.")
        if not member or member.startswith("UNKNOWN"):
            return EligibilityAnswer(
                found=False, raw=json.dumps({"payer": request.payer_id, "plans": []})
            )
        active = not member.startswith("LAPSED")
        out_of_pocket = 10000 if member.startswith("OOP") else None
        reference = f"SIM-EB-{member[-6:]}"
        raw = {
            "id": reference,
            "payer": request.payer_id,
            "simulated": True,
            "plans": [
                {
                    "status": "active" if active else "inactive",
                    "planName": "Simulated plan",
                    "inPlanNetwork": "Yes",
                    "coInsurance": "0.2",
                    "deductibleRemaining": "0",
                    "outOfPocketRemaining": None if out_of_pocket is None else "100.00",
                }
            ],
        }
        return EligibilityAnswer(
            found=True,
            active=active,
            covered=True,
            in_network=True,
            coinsurance_percent=20.0,
            deductible_remaining_cents=0,
            plan_name="Simulated plan",
            reference=reference,
            simulated=True,
            out_of_pocket_remaining_cents=out_of_pocket,
            raw=json.dumps(raw, sort_keys=True),
        )


class SimulatedSameOrSimilar:
    """A member ID ending in SS has a similar item on record."""

    def lookup(
        self, *, payer_id: str, member_id: str, birth_date: str, hcpcs: Sequence[str]
    ) -> SameOrSimilarAnswer:
        if member_id.upper().endswith("SS"):
            return SameOrSimilarAnswer(
                True,
                f"A similar item to {hcpcs[0] if hcpcs else 'this'} was paid before.",
                source="Simulator",
            )
        return SameOrSimilarAnswer(False, "None found.", source="Simulator")


@dataclass
class SimulatedAuthorization:
    """Pending when submitted, approved at the first status check. A member ID starting
    with DENY is denied, one starting with PEND stays pending, one starting with REVIEW
    gets an answer code cannot place (approved in part), and one starting with MOREINFO
    needs more information until it is submitted a second time."""

    submitted: dict[str, AuthorizationRequest] = field(
        default_factory=dict[str, AuthorizationRequest]
    )
    checks: int = 0

    def submit(self, request: AuthorizationRequest) -> AuthorizationStatus:
        reference = f"SIM-PA-{hashlib.sha256(request.idempotency_key.encode()).hexdigest()[:8]}"
        self.submitted[reference] = request
        return AuthorizationStatus("pending", reference)

    def status(self, *, route: str, reference: str) -> AuthorizationStatus:
        self.checks += 1
        request = self.submitted.get(reference)
        if request is None:
            raise OutsideSystemError("the payer does not know this request")
        member = request.member_id.upper()
        if member.startswith("DENY"):
            return AuthorizationStatus("denied", reference, detail="Not medically necessary.")
        if member.startswith("PEND"):
            return AuthorizationStatus("pending", reference)
        if member.startswith("REVIEW"):
            return AuthorizationStatus(
                "review", reference, detail="Approved in part. E0562 not certified."
            )
        tries = sum(1 for sent in self.submitted.values() if sent.member_id == request.member_id)
        if member.startswith("MOREINFO") and tries < 2:
            return AuthorizationStatus(
                "more_info", reference, detail="Send the full sleep study report."
            )
        return AuthorizationStatus(
            "approved",
            reference,
            number=f"AUTH{reference[-6:].upper()}",
            starts="2026-12-01",
            expires="2027-11-30",
            units=1,
        )


@dataclass(frozen=True, slots=True)
class Sent:
    channel: str
    to: str
    subject: str
    body: str
    attachment: Attachment | None = None


@dataclass
class Outbox:
    """Keeps what would have been sent. The same key is never sent twice. Everything it
    takes is reported delivered."""

    sent: dict[str, Sent] = field(default_factory=dict[str, Sent])

    def send(
        self,
        *,
        idempotency_key: str,
        body: str,
        channel: str = "fax",
        to: str = "",
        to_number: str = "",
        subject: str = "",
        attachment: Attachment | None = None,
    ) -> str:
        self.sent.setdefault(
            idempotency_key, Sent(channel, to or to_number, subject, body, attachment)
        )
        return f"SIM-MSG-{list(self.sent).index(idempotency_key) + 1}"

    def sent_reference(self, idempotency_key: str) -> str | None:
        """The reference of what was sent with this key, or None when nothing was."""
        if idempotency_key not in self.sent:
            return None
        return f"SIM-MSG-{list(self.sent).index(idempotency_key) + 1}"

    def delivery_state(self, message_id: str) -> DeliveryState | None:
        return "delivered" if message_id.startswith("SIM-MSG-") else None

    def all(self, channel: str) -> list[Sent]:
        return [item for item in self.sent.values() if item.channel == channel]


@dataclass
class SimulatedDme:
    orders: dict[str, DmeOrder] = field(default_factory=dict[str, DmeOrder])
    by_key: dict[str, str] = field(default_factory=dict[str, str])

    def enter_order(
        self, order: DmeOrder, *, idempotency_key: str, tenant_id: UUID | None = None
    ) -> str:
        if idempotency_key not in self.by_key:
            external = f"SIM-ORD-{len(self.orders) + 1:05d}"
            self.orders[external] = order
            self.by_key[idempotency_key] = external
        return self.by_key[idempotency_key]

    def read_order(self, external_id: str, *, tenant_id: UUID | None = None) -> DmeOrder:
        try:
            return self.orders[external_id]
        except KeyError:
            raise OutsideSystemError("the order is not in the system") from None
