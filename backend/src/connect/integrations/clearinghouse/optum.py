"""Claims through Optum's medical network APIs (formerly Change Healthcare).

From Optum's public developer documentation (developer.optum.com, Eligibility and Claims):

    POST {token_url}    client credentials (`client_id`, `client_secret`,
                        `grant_type=client_credentials`); a token lives about an hour and
                        is reused until shortly before it runs out
    POST {base}professionalclaims/v3/validation   checks a claim, sends nothing to a payer
    POST {base}professionalclaims/v3/submission   sends it to the payer
    POST {base}institutionalclaims/v1/raw-x12-validation   an 837I as `{"x12": "..."}`
    POST {base}institutionalclaims/v1/raw-x12-submission
    GET  {base}reports/v2                         the mailbox: `{"reports": [names]}`
    GET  {base}reports/v2/{name}                  one report, X12 by default (277 X3...,
                                                  835 R5...); others are Optum's own
                                                  pipe-delimited or text reports
    POST {base}claimstatus/v2/                    real-time claim status (276/277 as JSON)

A professional claim is sent as the documented v3 JSON (`controlNumber`,
`tradingPartnerServiceId`, `submitter`, `receiver`, `subscriber`, `dependent`, `billing`,
`referring`, `claimInformation` with `serviceLines`), built from `OutgoingClaim.details`.
An institutional claim is written as an 837I by the in-house X12 translator and sent to the
raw X12 endpoint. A claim without details is "not connected" for that claim. The answer's
`status` and `editStatus` say whether it was taken, and `claimReference` carries Optum's
numbers.

Not confirmed from the public pages (kept in one small function each, so the sandbox can
settle them):

- the professional JSON fields for a prior authorization number and for a service date
  range: a claim using them is checked in `validation` mode, and in `submission` mode it is
  held back with the reason (`unconfirmed_fields`);
- the shape of validation errors (`_edit_messages` reads `errors[]` with `field`,
  `description` and `code`);
- whether a raw report comes as plain text or wrapped in JSON (`_report_text` takes both);
- the ISA receiver id for the 837I (`x12_receiver_id`, default the id in Optum's sample).

Reports are never deleted from the mailbox here (Optum keeps them 30 days). `mode` is
`validation` by default: nothing reaches a payer until it is set to `submission`. Patient
data is never logged; only statuses, codes and counts.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, date, datetime
from typing import Any, Literal, cast
from urllib.parse import quote

import httpx
import structlog

from connect.integrations.ports import (
    ClaimAcknowledgement,
    ClaimBatchReceipt,
    ClaimDetails,
    ClaimPerson,
    ClaimStatusAnswer,
    ClaimStatusRequest,
    EdiEnvelope,
    EdiFile,
    EdiTranslator,
    NoAnswer,
    NotConnected,
    OutgoingClaim,
    OutsideSystemError,
    PostalAddress,
    Remittance,
)
from connect.integrations.x12 import X12Translator

_log = structlog.get_logger()

NAME = "optum"
SANDBOX_BASE = "https://sandbox-apigw.optum.com/medicalnetwork/"
SANDBOX_TOKEN_URL = "https://sandbox-apigw.optum.com/apip/auth/v2/token"
SAMPLE_RECEIVER_ID = "CLAIMSCH"
Mode = Literal["validation", "submission"]
_TIMEOUT_SECONDS = 30.0
_TOKEN_MARGIN_SECONDS = 120.0
_ATTEMPTS = 3
_RETRY = frozenset({429, 500, 502, 503, 504})
_FREQUENCY = {"original": "1", "corrected": "7", "void": "8"}
_REPORTS_PER_PASS = 50


def _json(answer: httpx.Response) -> Mapping[str, Any]:
    try:
        body = answer.json()
    except ValueError:
        return {}
    return cast(Mapping[str, Any], body) if isinstance(body, Mapping) else {}


def _rows(value: object) -> list[Mapping[str, Any]]:
    if isinstance(value, Mapping):
        return [cast(Mapping[str, Any], value)]
    if not isinstance(value, list):
        return []
    return [
        cast(Mapping[str, Any], row) for row in cast(list[Any], value) if isinstance(row, Mapping)
    ]


def _money(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    return f"{sign}{abs(cents) // 100}.{abs(cents) % 100:02d}"


def _cents(value: object) -> int | None:
    try:
        return round(float(str(value)) * 100)
    except TypeError, ValueError:
        return None


def _day(value: date | None) -> str:
    return value.strftime("%Y%m%d") if value else ""


def _address(value: PostalAddress) -> dict[str, str]:
    found = {
        "address1": value.line1,
        "city": value.city,
        "state": value.state,
        "postalCode": value.postal_code.replace("-", ""),
    }
    if value.line2:
        found["address2"] = value.line2
    return found


def _gender(person: ClaimPerson) -> str:
    return person.gender.upper() if person.gender.upper() in ("M", "F") else "U"


def _person(person: ClaimPerson) -> dict[str, Any]:
    found: dict[str, Any] = {
        "firstName": person.first_name,
        "lastName": person.last_name,
        "gender": _gender(person),
    }
    if person.middle_name:
        found["middleName"] = person.middle_name
    if person.birth_date:
        found["dateOfBirth"] = _day(person.birth_date)
    if person.address is not None:
        found["address"] = _address(person.address)
    return found


def control_number(reference: str) -> str:
    """Nine digits, the same for the same reference (never all zeros)."""
    total = 0
    for character in reference:
        total = (total * 131 + ord(character)) % 1_000_000_000
    return f"{total or 1:09d}"


def unconfirmed_fields(claim: OutgoingClaim) -> list[str]:
    """What a professional claim carries that the public v3 pages do not show a field for.
    Such a claim is checked in `validation` mode only until the sandbox confirms them."""
    found: list[str] = []
    if any(line.authorization_number for line in claim.lines):
        found.append("prior authorization number")
    if any(line.service_to != line.service_from for line in claim.lines):
        found.append("service date range")
    return found


def claim_body(claim: OutgoingClaim, details: ClaimDetails, *, control: str) -> dict[str, Any]:
    """One professional claim as Optum's documented Professional Claims v3 request."""
    lines: list[dict[str, Any]] = []
    for line in claim.lines:
        service: dict[str, Any] = {
            "procedureIdentifier": "HC",
            "procedureCode": line.code,
            "lineItemChargeAmount": _money(line.amount_cents),
            "measurementUnit": "UN",
            "serviceUnitCount": str(line.units),
            "compositeDiagnosisCodePointers": {
                "diagnosisCodePointers": [
                    str(pointer) for pointer in (line.diagnosis_pointers or (1,))
                ][:4]
            },
        }
        if line.modifiers:
            service["procedureModifiers"] = list(line.modifiers[:4])
        row: dict[str, Any] = {
            "serviceDate": _day(line.service_from),
            "professionalService": service,
        }
        if line.note:
            row["additionalNotes"] = line.note[:80]
        lines.append(row)
    information: dict[str, Any] = {
        "claimFilingCode": details.claim_filing_code or "CI",
        "patientControlNumber": claim.claim_number[:20],
        "claimChargeAmount": _money(claim.total_cents),
        "placeOfServiceCode": details.place_of_service,
        "claimFrequencyCode": _FREQUENCY[claim.frequency],
        "signatureIndicator": "Y",
        "planParticipationCode": "A",
        "benefitsAssignmentCertificationIndicator": "Y",
        "releaseInformationCode": "Y",
        "healthCareCodeInformation": [
            {
                "diagnosisTypeCode": "ABK" if index == 0 else "ABF",
                "diagnosisCode": code.replace(".", ""),
            }
            for index, code in enumerate(claim.diagnoses[:12])
        ],
        "serviceLines": lines,
    }
    if claim.frequency != "original" and claim.original_reference:
        information["claimSupplementalInformation"] = {
            "claimControlNumber": claim.original_reference
        }
    if details.note:
        information["claimNote"] = {"additionalInformation": details.note[:80]}
    self_patient = details.relationship in ("", "18")
    subscriber: dict[str, Any] = {
        "memberId": claim.member_id,
        "paymentResponsibilityLevelCode": claim.level or "P",
        **_person(details.subscriber),
    }
    if details.group_number:
        subscriber["groupNumber"] = details.group_number
    submitter_name = details.submitter_name or claim.billing_name
    billing: dict[str, Any] = {
        "providerType": "BillingProvider",
        "npi": claim.billing_npi,
        "employerId": claim.billing_tax_id.replace("-", ""),
        "organizationName": claim.billing_name,
        "address": _address(details.billing_address),
    }
    if details.billing_taxonomy:
        billing["taxonomyCode"] = details.billing_taxonomy
    if details.billing_phone:
        billing["contactInformation"] = {
            "name": claim.billing_name,
            "phoneNumber": details.billing_phone,
        }
    body: dict[str, Any] = {
        "controlNumber": control,
        "tradingPartnerServiceId": details.payer_claim_id or claim.payer_id,
        "submitter": {
            "organizationName": submitter_name,
            "contactInformation": {
                "name": details.submitter_contact or submitter_name,
                "phoneNumber": details.submitter_phone,
            },
        },
        "receiver": {"organizationName": details.payer_name or claim.payer_id},
        "subscriber": subscriber,
        "billing": billing,
        "claimInformation": information,
    }
    if not self_patient:
        body["dependent"] = {
            **_person(details.patient),
            "relationshipToSubscriberCode": details.relationship,
        }
    if claim.prescriber_npi and details.referring is not None:
        body["referring"] = {
            "providerType": "ReferringProvider",
            "npi": claim.prescriber_npi,
            "firstName": details.referring.first_name,
            "lastName": details.referring.last_name,
        }
    return body


def status_body(request: ClaimStatusRequest, *, control: str) -> dict[str, Any]:
    """One claim as Optum's documented Claim Status v2 request."""
    billing: dict[str, Any] = {
        "organizationName": request.billing_name,
        "providerType": "BillingProvider",
    }
    if request.billing_tax_id:
        billing["taxId"] = request.billing_tax_id.replace("-", "")
    subscriber: dict[str, Any] = {"memberId": request.member_id, **_person(request.subscriber)}
    subscriber.pop("address", None)
    body: dict[str, Any] = {
        "controlNumber": control,
        "tradingPartnerServiceId": request.payer_id,
        "providers": [
            billing,
            {
                "organizationName": request.billing_name,
                "npi": request.billing_npi,
                "providerType": "ServiceProvider",
            },
        ],
        "subscriber": subscriber,
        "encounter": {
            "beginningDateOfService": _day(request.service_from),
            "endDateOfService": _day(request.service_to),
        },
    }
    if request.patient is not None:
        dependent = _person(request.patient)
        dependent.pop("address", None)
        body["dependent"] = dependent
    return body


def _edit_messages(body: Mapping[str, Any]) -> list[str]:
    """Optum's reasons a claim did not pass (shape not confirmed from the public pages)."""
    found: list[str] = []
    for error in _rows(body.get("errors")):
        field = str(error.get("field") or "").strip()
        said = str(error.get("description") or error.get("message") or "").strip()
        code = str(error.get("code") or "").strip()
        text = ": ".join(part for part in (field, said) if part) or "Optum refused the claim"
        found.append((text + (f" ({code})" if code else ""))[:300])
    return found


def _report_text(answer: httpx.Response) -> str:
    """A raw report: X12 as plain text by default; wrapped in JSON on some accounts."""
    kind = answer.headers.get("content-type", "")
    if "json" in kind:
        body = _json(answer)
        for key in ("x12", "report", "content", "data"):
            value = body.get(key)
            if isinstance(value, str):
                return value
    return answer.text


class OptumClearinghouse:
    """Implements `Clearinghouse`, `ResponseFiles`, `ClaimValidator` and
    `ClaimStatusChecker` with Optum's medical network APIs."""

    def __init__(
        self,
        *,
        client_id: str,
        client_secret: str,
        token_url: str = SANDBOX_TOKEN_URL,
        base_url: str = SANDBOX_BASE,
        mode: Mode = "validation",
        translator: EdiTranslator | None = None,
        x12_receiver_id: str = SAMPLE_RECEIVER_ID,
        client: httpx.Client | None = None,
        wait: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._client_id = client_id.strip()
        self._secret = client_secret.strip()
        self._token_url = token_url.strip()
        self._base = base_url.strip().rstrip("/") + "/"
        self._mode: Mode = mode
        self._translator: EdiTranslator = translator or X12Translator()
        self._receiver = x12_receiver_id.strip() or SAMPLE_RECEIVER_ID
        self._client = client
        self._wait = wait
        self._clock = clock
        self._now = now
        self._lock = threading.Lock()
        self._token = ""
        self._token_until = 0.0
        self._receipts: dict[str, ClaimBatchReceipt] = {}
        self._taken: dict[str, str] = {}

    @property
    def configured(self) -> bool:
        return bool(self._client_id and self._secret and self._token_url and self._base)

    # ---- calls ---------------------------------------------------------------------------

    def _once(self, method: str, url: str, **options: Any) -> httpx.Response:
        try:
            if self._client is not None:
                return self._client.request(method, url, timeout=_TIMEOUT_SECONDS, **options)
            with httpx.Client() as client:
                return client.request(method, url, timeout=_TIMEOUT_SECONDS, **options)
        except httpx.TimeoutException as exc:
            raise NoAnswer("Optum did not answer in time.") from exc
        except httpx.HTTPError as exc:
            raise OutsideSystemError("Optum could not be reached.") from exc

    def _retried(self, method: str, url: str, **options: Any) -> httpx.Response:
        """Only for calls that change nothing (the token, reading reports)."""
        answer: httpx.Response | None = None
        for attempt in range(_ATTEMPTS):
            answer = self._once(method, url, **options)
            if answer.status_code not in _RETRY or attempt + 1 == _ATTEMPTS:
                return answer
            self._wait(1.0 + attempt)
        assert answer is not None
        return answer

    def _access(self, *, fresh: bool = False) -> str:
        if not self.configured:
            raise NotConnected("Optum is not connected yet")
        with self._lock:
            if self._token and not fresh and self._clock() < self._token_until:
                return self._token
            answer = self._retried(
                "POST",
                self._token_url,
                data={
                    "grant_type": "client_credentials",
                    "client_id": self._client_id,
                    "client_secret": self._secret,
                },
            )
            body = _json(answer)
            token = str(body.get("access_token") or "")
            if answer.status_code in (400, 401, 403):
                _log.warning("optum.token_refused", status=answer.status_code)
                raise NotConnected("Optum refused our credentials")
            if answer.status_code != 200 or not token:
                raise OutsideSystemError(f"Optum sign-in failed ({answer.status_code}).")
            try:
                lives = float(body.get("expires_in") or 3600)
            except TypeError, ValueError:
                lives = 3600.0
            self._token = token
            self._token_until = self._clock() + max(0.0, lives - _TOKEN_MARGIN_SECONDS)
            return token

    def _call(
        self, method: str, url: str, *, retried: bool = False, **options: Any
    ) -> httpx.Response:
        """A call with the token; a 401 (refused before anything was done) is sent once
        more with a new token."""

        def send(fresh: bool) -> httpx.Response:
            headers = {
                "Authorization": f"Bearer {self._access(fresh=fresh)}",
                "Accept": "application/json",
            }
            if retried:
                return self._retried(method, url, headers=headers, **options)
            return self._once(method, url, headers=headers, **options)

        answer = send(False)
        return send(True) if answer.status_code == 401 else answer

    def check_access(self) -> None:
        """Get a token, and nothing else."""
        self._access(fresh=True)

    # ---- claims --------------------------------------------------------------------------

    def _x12(self, claim: OutgoingClaim, details: ClaimDetails, control: str) -> str:
        if not details.submitter_id.strip():
            raise NotConnected("The client's submitter id at Optum is not set")
        envelope = EdiEnvelope(
            sender_id=details.submitter_id,
            receiver_id=self._receiver,
            control_number=int(control),
            created_at=self._now(),
            usage="test" if "sandbox" in self._base else "production",
            receiver_name="OPTUM",
        )
        return self._translator.write_claims([claim], envelope=envelope)

    def _post_claim(
        self, claim: OutgoingClaim, *, control: str, mode: Mode
    ) -> tuple[httpx.Response, str]:
        """One claim to Optum, and the X12 sent when it went as a file."""
        details = claim.details
        assert details is not None
        if details.form == "institutional":
            text = self._x12(claim, details, control)
            url = f"{self._base}institutionalclaims/v1/raw-x12-{mode}"
            return self._call("POST", url, json={"x12": text}), text
        url = f"{self._base}professionalclaims/v3/{mode}"
        return self._call("POST", url, json=claim_body(claim, details, control=control)), ""

    def _send_one(self, reference: str, claim: OutgoingClaim) -> tuple[bool, str, str]:
        """Whether Optum took the claim, its number or why not, and any X12 sent."""
        if claim.details is None:
            return False, "not connected: the claim's details are missing", ""
        missing = unconfirmed_fields(claim) if claim.details.form == "professional" else []
        if missing and self._mode == "submission":
            return False, "needs fields not yet confirmed with Optum: " + ", ".join(missing), ""
        control = control_number(f"{reference}:{claim.claim_number}")
        try:
            answer, sent = self._post_claim(claim, control=control, mode=self._mode)
        except ValueError as exc:
            return False, str(exc), ""
        found = _json(answer)
        status = str(found.get("status") or "")
        edit = str(found.get("editStatus") or "")
        claim_ref = cast(Mapping[str, Any], found.get("claimReference") or {})
        number = str(claim_ref.get("correlationId") or claim_ref.get("rhclaimNumber") or "")
        _log.info(
            "optum.claim_answer", mode=self._mode, http=answer.status_code, status=status, edit=edit
        )
        if answer.status_code in (401, 403):
            raise NotConnected("Optum would not take our claims")
        if answer.status_code >= 500 or answer.status_code == 429:
            # Unknown whether it was taken: not tried again here, a person checks.
            raise OutsideSystemError(f"Optum did not answer the claim ({answer.status_code}).")
        if answer.status_code == 200 and status.upper() == "SUCCESS":
            return True, number, sent
        reasons = _edit_messages(found)
        said = reasons[0] if reasons else f"{answer.status_code}, {status or 'no status'}"
        return False, said, sent

    def submit(
        self, *, account: str, reference: str, claims: Sequence[OutgoingClaim]
    ) -> ClaimBatchReceipt:
        """Each claim of the batch on its own call (Optum's APIs take one). A claim already
        taken under this reference is not sent again. In `validation` mode the batch is never
        reported as sent: the claims stay ready, with Optum's verdict."""
        known = self._receipts.get(reference)
        if known is not None:
            return known
        if not self.configured:
            raise NotConnected("Optum is not connected yet")
        taken: list[str] = []
        refused: list[str] = []
        files: list[str] = []
        for claim in claims:
            key = f"{reference}:{claim.claim_number}"
            done = self._taken.get(key)
            if done is None:
                ok, said, sent = self._send_one(reference, claim)
                if sent:
                    files.append(sent)
                if not ok:
                    refused.append(f"{claim.claim_number} ({said})")
                    continue
                done = said or claim.claim_number
                if self._mode == "submission":
                    self._taken[key] = done
            taken.append(done)
        sent_file = "\n".join(files)
        if self._mode == "validation":
            receipt = ClaimBatchReceipt(
                reference=reference,
                accepted=False,
                message=(
                    f"Checked with Optum only, not sent to the payer: {len(taken)} passed"
                    + (f", refused {'; '.join(refused)}" if refused else "")
                )[:300],
                sent_file=sent_file,
            )
        elif refused:
            receipt = ClaimBatchReceipt(
                reference=reference,
                accepted=False,
                message=f"Optum took {len(taken)}, refused {'; '.join(refused)}"[:300],
                sent_file=sent_file,
            )
        else:
            receipt = ClaimBatchReceipt(reference=reference, accepted=True, sent_file=sent_file)
        if receipt.accepted:
            self._receipts[reference] = receipt
        return receipt

    def validate(self, *, account: str, claim: OutgoingClaim) -> Sequence[str]:
        """Optum's own check of one claim (the validation endpoint): nothing reaches a payer."""
        if not self.configured:
            raise NotConnected("Optum is not connected yet")
        if claim.details is None:
            return ["The claim's patient, subscriber and address details are missing."]
        control = control_number(f"validate:{claim.claim_number}")
        try:
            answer, _sent = self._post_claim(claim, control=control, mode="validation")
        except ValueError as exc:
            return [str(exc)]
        if answer.status_code in (401, 403):
            raise NotConnected("Optum would not take our claims")
        if answer.status_code >= 500 or answer.status_code == 429:
            raise OutsideSystemError(f"Optum did not answer the check ({answer.status_code}).")
        found = _json(answer)
        status = str(found.get("status") or "")
        _log.info("optum.claim_checked", http=answer.status_code, status=status)
        if answer.status_code == 200 and status.upper() == "SUCCESS":
            return []
        return _edit_messages(found) or [
            f"Optum did not pass the claim ({status or answer.status_code})."
        ]

    def acknowledgements(self, *, account: str) -> Sequence[ClaimAcknowledgement]:
        """Read through `responses` (277 reports) instead."""
        return []

    def remittances(self, *, account: str, after: str) -> Sequence[Remittance]:
        """Read through `responses` (835 reports) instead."""
        return []

    # ---- the reports mailbox -------------------------------------------------------------

    def responses(self, *, account: str, after: str) -> Sequence[EdiFile]:
        """The mailbox's reports after the name given, in the mailbox's own order (oldest
        first). When that name is no longer there (Optum keeps 30 days), every report is
        given: billing fetches each name once. A report still being made (413) ends the
        pass so nothing after it is skipped. Never deletes."""
        listing = self._call("GET", f"{self._base}reports/v2", retried=True)
        if listing.status_code in (401, 403):
            raise NotConnected("Optum would not let us read the reports")
        if listing.status_code != 200:
            raise OutsideSystemError(
                f"Optum's reports could not be listed ({listing.status_code})."
            )
        names = [str(name) for name in cast(list[Any], _json(listing).get("reports") or [])]
        if after in names:
            names = names[names.index(after) + 1 :]
        files: list[EdiFile] = []
        for name in names[:_REPORTS_PER_PASS]:
            answer = self._call("GET", f"{self._base}reports/v2/{quote(name)}", retried=True)
            if answer.status_code == 413:
                break
            if answer.status_code != 200:
                _log.warning("optum.report_unread", status=answer.status_code)
                break
            files.append(EdiFile(name=name, content=_report_text(answer), received_at=self._now()))
        _log.info("optum.reports_read", listed=len(names), read=len(files))
        return files

    # ---- claim status --------------------------------------------------------------------

    def request_status(
        self, *, account: str, requests: Sequence[ClaimStatusRequest]
    ) -> Sequence[ClaimStatusAnswer]:
        """Each claim asked on its own real-time call. A claim the payer cannot answer now
        gives nothing (asked again later)."""
        if not self.configured:
            raise NotConnected("Optum is not connected yet")
        found: list[ClaimStatusAnswer] = []
        for request in requests:
            body = status_body(request, control=control_number(f"status:{request.claim_number}"))
            answer = self._call("POST", f"{self._base}claimstatus/v2/", json=body)
            if answer.status_code in (401, 403):
                raise NotConnected("Optum would not answer claim status")
            if answer.status_code != 200:
                _log.info("optum.status_unanswered", http=answer.status_code)
                continue
            found.extend(self._statuses(request, _json(answer)))
        return found

    def _statuses(
        self, request: ClaimStatusRequest, body: Mapping[str, Any]
    ) -> list[ClaimStatusAnswer]:
        claims = _rows(body.get("claims"))
        found: list[ClaimStatusAnswer] = []
        for claim in claims:
            for status in _rows(claim.get("claimStatus")):
                account = str(status.get("patientAccountNumber") or "")
                if account and account != request.claim_number:
                    continue
                if not account and len(claims) > 1:
                    continue
                category = str(status.get("statusCategoryCode") or "")
                if not category:
                    continue
                stamp = str(status.get("effectiveDate") or "")
                try:
                    at = datetime.strptime(stamp, "%Y%m%d").replace(tzinfo=UTC)
                except ValueError:
                    at = self._now()
                paid = status.get("amountPaid")
                found.append(
                    ClaimStatusAnswer(
                        claim_number=request.claim_number,
                        category=category,
                        status_code=str(status.get("statusCode") or ""),
                        at=at,
                        payer_claim_number=str(status.get("tradingPartnerClaimNumber") or ""),
                        paid_cents=_cents(paid) if paid not in (None, "") else None,
                        entity=str(status.get("entityCode") or ""),
                        message=str(status.get("statusCategoryCodeValue") or "")[:200],
                    )
                )
        _log.info("optum.status_answered", claims=len(claims), statuses=len(found))
        return found
