"""Claims through Availity: batch X12 files, and claim status.

Availity takes claims as batch X12 files (its Batch EDI Standard Companion Guide, 005010).
Of the connections it publishes (SFTP mailbox, CAQH CORE Phase II and Phase IV), this
adapter speaks CAQH CORE Phase II Connectivity (public CAQH rule v2.2.0), HTTP MIME
multipart, the one that needs nothing beyond httpx:

    POST {core_url}  multipart/form-data with ProcessingMode=Batch, PayloadType, PayloadID,
                     PayloadLength, TimeStamp, UserName, Password, SenderID, ReceiverID,
                     CORERuleVersion=2.2.0, Checksum (SHA-1 of the payload) and Payload

    batch submission        X12_837_Request_005010X222A1 / X12_837_Request_005010X223A2,
                            X12_276_Request_005010X212; answered X12_BatchReceiptConfirmation
    acknowledgement pick-up X12_999_RetrievalRequest_005010X231A1
    results pick-up         X12_277CA_Request_Batch_Results_005010X214E1_2,
                            X12_835_Request_005010X221A1, X12_005010_Request_Batch_Results_277;
                            answered with the file, or X12_005010_Response_NoBatchAckFile /
                            X12_005010_Response_NoBatchResultsFile when none is waiting

(payload types from CAQH's published Processing Mode and Payload Type table). The 837 and 276
are written by the in-house X12 translator. The ISA receiver id defaults to Availity's
widely published 030240928 (qualifier 01).

Claim status: Availity's REST Claim Statuses API (Availity API Guide, Claim Statuses 1.0.0)
when its URL is set: `POST {status_url}` form encoded with `X-HTTP-Method-Override: GET`
(`payer.id`, `providers.npi`, `subscriber.memberId`, `fromDate`, `toDate`...), a 202 is
polled at `GET {status_url}/{id}` until `statusCode` "4" (complete); `claimStatuses[]` with
`statusDetails[]` (`categoryCode`, `statusCode`, `effectiveDate`, `paymentAmount`) and
`claimControlNumber`. It signs in with the same client credentials as eligibility. Without
that URL a 276 batch is sent and the 277 answers come back as response files.

Not confirmed from public pages (needs the owner's Availity EDI account): the CORE endpoint
URL (no default), whether Availity's pick-up hands a file once or until acknowledged (files
are named by Availity's PayloadID, so billing keeps each once either way), and whether the
CORE answer comes as multipart or form encoded (`_answer_fields` reads both). Patient data
is never logged; only payload types, codes and counts.
"""

from __future__ import annotations

import hashlib
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, date, datetime
from email import message_from_bytes
from email.message import Message
from typing import Any
from urllib.parse import parse_qs

import httpx
import structlog

from connect.integrations.availity.connection import AvailityConnection, body_of, rows_of
from connect.integrations.ports import (
    ClaimAcknowledgement,
    ClaimBatchReceipt,
    ClaimStatusAnswer,
    ClaimStatusRequest,
    EdiEnvelope,
    EdiFile,
    EdiTranslator,
    EdiUsage,
    NoAnswer,
    NotConnected,
    OutgoingClaim,
    OutsideSystemError,
    Remittance,
)
from connect.integrations.x12 import X12Translator

_log = structlog.get_logger()

NAME = "availity"
AVAILITY_RECEIVER_ID = "030240928"
CORE_RULE_VERSION = "2.2.0"
_TIMEOUT_SECONDS = 60.0
_SUCCESS = "Success"
_NOTHING_WAITING = frozenset(
    {"X12_005010_Response_NoBatchAckFile", "X12_005010_Response_NoBatchResultsFile"}
)
_SUBMISSION = {
    "professional": "X12_837_Request_005010X222A1",
    "institutional": "X12_837_Request_005010X223A2",
}
_STATUS_SUBMISSION = "X12_276_Request_005010X212"
_PICK_UPS = (
    ("999", "X12_999_RetrievalRequest_005010X231A1"),
    ("277CA", "X12_277CA_Request_Batch_Results_005010X214E1_2"),
    ("835", "X12_835_Request_005010X221A1"),
    ("277", "X12_005010_Request_Batch_Results_277"),
)
_PICK_UPS_PER_KIND = 20
_STATUS_IN_PROGRESS = "0"
_STATUS_COMPLETE = "4"


def control_number(reference: str) -> int:
    """1 to 999,999,999, the same for the same reference."""
    total = 0
    for character in reference:
        total = (total * 131 + ord(character)) % 1_000_000_000
    return total or 1


def _payload_id(reference: str) -> str:
    """A stable PayloadID: the same batch sent again carries the same id."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"connect-answer:availity:{reference}"))


def _answer_fields(answer: httpx.Response) -> dict[str, str]:
    """The CORE answer's fields: multipart/form-data per the rule, form encoded as a
    fallback."""
    kind = answer.headers.get("content-type", "")
    if "multipart" in kind:
        raw = b"Content-Type: " + kind.encode("latin-1") + b"\r\n\r\n" + answer.content
        message: Message = message_from_bytes(raw)
        found: dict[str, str] = {}
        for part in message.walk():
            if part.is_multipart():
                continue
            name = part.get_param("name", header="content-disposition")
            if not isinstance(name, str):
                continue
            body = part.get_payload(decode=True)
            found[name] = (
                body.decode("utf-8", "replace") if isinstance(body, bytes) else str(body or "")
            )
        return found
    if "x-www-form-urlencoded" in kind:
        return {key: values[0] for key, values in parse_qs(answer.text).items() if values}
    return {}


def _iso(value: date) -> str:
    return value.isoformat()


class AvailityClaims:
    """Implements `Clearinghouse`, `ResponseFiles` and `ClaimStatusChecker` with Availity."""

    def __init__(
        self,
        *,
        core_url: str,
        username: str,
        password: str,
        submitter_id: str,
        receiver_id: str = AVAILITY_RECEIVER_ID,
        receiver_qualifier: str = "01",
        sender_qualifier: str = "ZZ",
        usage: EdiUsage = "test",
        status_url: str = "",
        connection: AvailityConnection | None = None,
        translator: EdiTranslator | None = None,
        client: httpx.Client | None = None,
        wait: Callable[[float], None] = time.sleep,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        status_polls: int = 5,
    ) -> None:
        self._core_url = core_url.strip()
        self._username = username.strip()
        self._password = password
        self._submitter = submitter_id.strip()
        self._receiver = receiver_id.strip()
        self._receiver_qualifier = receiver_qualifier.strip() or "01"
        self._sender_qualifier = sender_qualifier.strip() or "ZZ"
        self._usage: EdiUsage = usage
        self._status_url = status_url.strip().rstrip("/")
        self._connection = connection
        self._translator: EdiTranslator = translator or X12Translator()
        self._client = client
        self._wait = wait
        self._now = now
        self._polls = max(1, status_polls)
        self._receipts: dict[str, ClaimBatchReceipt] = {}

    @property
    def configured(self) -> bool:
        return bool(
            self._core_url
            and self._username
            and self._password
            and self._submitter
            and self._receiver
        )

    @property
    def checks_status_live(self) -> bool:
        return bool(self._status_url and self._connection and self._connection.configured)

    def _require(self) -> None:
        if not self.configured:
            raise NotConnected("Availity claims are not connected yet")

    # ---- CORE envelope -------------------------------------------------------------------

    def _core(self, payload_type: str, payload: str, payload_id: str) -> dict[str, str]:
        """One CORE Phase II batch call. Not retried: a submission may have been taken."""
        body = payload.encode("utf-8")
        fields = {
            "PayloadType": payload_type,
            "ProcessingMode": "Batch",
            "PayloadID": payload_id,
            "PayloadLength": str(len(body)),
            "TimeStamp": self._now().astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "UserName": self._username,
            "Password": self._password,
            "SenderID": self._submitter,
            "ReceiverID": self._receiver,
            "CORERuleVersion": CORE_RULE_VERSION,
            "Checksum": hashlib.sha1(body).hexdigest(),
        }
        files = {"Payload": ("payload.x12", body, "text/plain")}
        try:
            if self._client is not None:
                answer = self._client.post(
                    self._core_url, data=fields, files=files, timeout=_TIMEOUT_SECONDS
                )
            else:
                with httpx.Client() as client:
                    answer = client.post(
                        self._core_url, data=fields, files=files, timeout=_TIMEOUT_SECONDS
                    )
        except httpx.TimeoutException as exc:
            raise NoAnswer("Availity did not answer in time.") from exc
        except httpx.HTTPError as exc:
            raise OutsideSystemError("Availity could not be reached.") from exc
        found = _answer_fields(answer)
        code = found.get("ErrorCode", "")
        _log.info(
            "availity.core_answer",
            payload_type=payload_type,
            http=answer.status_code,
            answer_type=found.get("PayloadType", ""),
            code=code,
        )
        if answer.status_code in (401, 403) or code in ("UnAuthorized", "AuthenticationFailed"):
            raise NotConnected("Availity refused our EDI credentials")
        if answer.status_code >= 500 or answer.status_code == 429:
            raise OutsideSystemError(f"Availity did not answer the batch ({answer.status_code}).")
        if answer.status_code != 200:
            found.setdefault("ErrorCode", f"HTTP {answer.status_code}")
        return found

    def _envelope(self, reference: str) -> EdiEnvelope:
        return EdiEnvelope(
            sender_id=self._submitter,
            receiver_id=self._receiver,
            control_number=control_number(reference),
            created_at=self._now(),
            usage=self._usage,
            sender_qualifier=self._sender_qualifier,
            receiver_qualifier=self._receiver_qualifier,
            receiver_name="AVAILITY",
        )

    # ---- claims --------------------------------------------------------------------------

    def submit(
        self, *, account: str, reference: str, claims: Sequence[OutgoingClaim]
    ) -> ClaimBatchReceipt:
        """One 837 file per claim form, each a CORE batch submission. The same reference
        gives back the same receipt; the same file sent again carries the same PayloadID."""
        known = self._receipts.get(reference)
        if known is not None:
            return known
        self._require()
        missing = [claim.claim_number for claim in claims if claim.details is None]
        if missing:
            return ClaimBatchReceipt(
                reference=reference,
                accepted=False,
                message=f"Not sent: the details of {', '.join(missing)} are missing"[:300],
            )
        forms = {claim.details.form for claim in claims if claim.details is not None}
        files: list[str] = []
        refused: list[str] = []
        for form in sorted(forms):
            group = [c for c in claims if c.details is not None and c.details.form == form]
            key = f"{reference}:{form}"
            try:
                text = self._translator.write_claims(group, envelope=self._envelope(key))
            except ValueError as exc:
                refused.append(str(exc))
                continue
            files.append(text)
            answer = self._core(_SUBMISSION[form], text, _payload_id(key))
            if answer.get("ErrorCode", "") != _SUCCESS:
                said = answer.get("ErrorCode") or "no answer code"
                refused.append(f"{form} claims refused by Availity ({said})")
        sent_file = "\n".join(files)
        if refused:
            receipt = ClaimBatchReceipt(
                reference=reference,
                accepted=False,
                message="; ".join(refused)[:300],
                sent_file=sent_file,
            )
        else:
            receipt = ClaimBatchReceipt(reference=reference, accepted=True, sent_file=sent_file)
            self._receipts[reference] = receipt
        return receipt

    def acknowledgements(self, *, account: str) -> Sequence[ClaimAcknowledgement]:
        """Read through `responses` (999 and 277CA files) instead."""
        return []

    def remittances(self, *, account: str, after: str) -> Sequence[Remittance]:
        """Read through `responses` (835 files) instead."""
        return []

    # ---- response files ------------------------------------------------------------------

    def responses(self, *, account: str, after: str) -> Sequence[EdiFile]:
        """Every 999, 277CA, 835 and 277 waiting at Availity, picked up kind by kind until
        none is waiting. Each file is named by Availity's PayloadID, so a file handed twice
        has one name and billing keeps it once; `after` is not needed by a pick-up."""
        self._require()
        files: list[EdiFile] = []
        seen: set[str] = set()
        for kind, payload_type in _PICK_UPS:
            for attempt in range(_PICK_UPS_PER_KIND):
                request_id = _payload_id(f"pickup:{kind}:{self._now().isoformat()}:{attempt}")
                answer = self._core(payload_type, "", request_id)
                if answer.get("ErrorCode", "") != _SUCCESS:
                    break
                if answer.get("PayloadType", "") in _NOTHING_WAITING:
                    break
                content = answer.get("Payload", "")
                if not content.strip():
                    break
                ident = answer.get("PayloadID") or hashlib.sha256(content.encode()).hexdigest()[:24]
                name = f"availity-{kind}-{ident}"
                if name in seen:
                    break
                seen.add(name)
                files.append(EdiFile(name=name, content=content, received_at=self._now()))
        _log.info("availity.files_picked_up", files=len(files))
        return files

    # ---- claim status --------------------------------------------------------------------

    def request_status(
        self, *, account: str, requests: Sequence[ClaimStatusRequest]
    ) -> Sequence[ClaimStatusAnswer]:
        """Live through the REST Claim Statuses API when its URL is set; otherwise one 276
        batch, with the answers coming back later as 277 response files (empty answer)."""
        if not requests:
            return []
        if self.checks_status_live:
            found: list[ClaimStatusAnswer] = []
            for request in requests:
                found.extend(self._live_status(request))
            return found
        self._require()
        reference = "276:" + ",".join(sorted(request.claim_number for request in requests))
        reference += ":" + self._now().strftime("%Y%m%d%H%M")
        text = self._translator.write_status_requests(requests, envelope=self._envelope(reference))
        answer = self._core(_STATUS_SUBMISSION, text, _payload_id(reference))
        if answer.get("ErrorCode", "") != _SUCCESS:
            raise OutsideSystemError(
                f"Availity refused the status requests ({answer.get('ErrorCode') or 'no code'})."
            )
        return []

    def _status_form(self, request: ClaimStatusRequest) -> dict[str, str]:
        form = {
            "payer.id": request.payer_id,
            "submitter.lastName": request.billing_name,
            "submitter.id": self._submitter,
            "providers.npi": request.billing_npi,
            "providers.lastName": request.billing_name,
            "subscriber.memberId": request.member_id,
            "subscriber.lastName": request.subscriber.last_name,
            "subscriber.firstName": request.subscriber.first_name,
            "fromDate": _iso(request.service_from),
            "toDate": _iso(request.service_to),
            "claimAmount": f"{request.total_cents / 100:.2f}",
        }
        if request.billing_tax_id:
            form["providers.taxId"] = request.billing_tax_id.replace("-", "")
        if request.payer_claim_number:
            form["claimNumber"] = request.payer_claim_number
        patient = request.patient or request.subscriber
        form["patient.lastName"] = patient.last_name
        form["patient.firstName"] = patient.first_name
        if patient.birth_date:
            form["patient.birthDate"] = _iso(patient.birth_date)
        form["patient.genderCode"] = patient.gender.upper() if patient.gender else "U"
        form["patient.subscriberRelationshipCode"] = "19" if request.patient else "18"
        return {key: value for key, value in form.items() if value}

    def _live_status(self, request: ClaimStatusRequest) -> list[ClaimStatusAnswer]:
        connection = self._connection
        assert connection is not None
        answer = connection.call(
            "POST",
            self._status_url,
            retry_server_errors=False,
            data=self._status_form(request),
            headers={
                "X-HTTP-Method-Override": "GET",
                "Accept": "application/json",
            },
        )
        if answer.status_code in (401, 403):
            raise NotConnected("Availity would not answer claim status")
        if answer.status_code not in (200, 202):
            _log.info("availity.status_unanswered", http=answer.status_code)
            return []
        body = body_of(answer)
        ident = str(body.get("id") or "")
        if not ident:
            location = answer.headers.get("location", "")
            ident = location.rstrip("/").rsplit("/", 1)[-1] if location else ""
        for _poll in range(self._polls):
            done = [row for row in rows_of(body.get("claimStatuses")) if row]
            state = str(body.get("statusCode") or "")
            if state == _STATUS_COMPLETE or (done and state != _STATUS_IN_PROGRESS):
                return self._answers(request, body)
            if not ident:
                return []
            self._wait(1.0)
            polled = connection.call(
                "GET", f"{self._status_url}/{ident}", headers={"Accept": "application/json"}
            )
            if polled.status_code == 404:
                return []
            if polled.status_code not in (200, 202):
                _log.info("availity.status_poll_failed", http=polled.status_code)
                return []
            body = body_of(polled)
        _log.info("availity.status_still_pending")
        return []

    def _answers(
        self, request: ClaimStatusRequest, body: Mapping[str, Any]
    ) -> list[ClaimStatusAnswer]:
        claims = rows_of(body.get("claimStatuses"))
        found: list[ClaimStatusAnswer] = []
        for claim in claims:
            ours = str(claim.get("patientControlNumber") or "")
            if ours and ours != request.claim_number:
                continue
            if not ours and len(claims) > 1:
                continue
            for detail in rows_of(claim.get("statusDetails")):
                category = str(detail.get("categoryCode") or "")
                if not category:
                    continue
                stamp = str(detail.get("effectiveDate") or "")[:10]
                try:
                    at = datetime.fromisoformat(stamp).replace(tzinfo=UTC)
                except ValueError:
                    at = self._now()
                paid = detail.get("paymentAmount")
                try:
                    paid_cents = round(float(paid) * 100) if paid not in (None, "") else None
                except TypeError, ValueError:
                    paid_cents = None
                found.append(
                    ClaimStatusAnswer(
                        claim_number=request.claim_number,
                        category=category,
                        status_code=str(detail.get("statusCode") or ""),
                        at=at,
                        payer_claim_number=str(claim.get("claimControlNumber") or ""),
                        paid_cents=paid_cents,
                        message=str(detail.get("category") or "")[:200],
                    )
                )
        _log.info("availity.status_answered", claims=len(claims), statuses=len(found))
        return found
