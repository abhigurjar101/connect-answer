"""Checking a patient's coverage through Availity's Coverages API.

    POST {token_url}       client credentials, scope `hipaa`, form encoded
    POST {coverages_url}   form encoded; `serviceType` once per service type
    GET  {coverages_url}/{id}   while the payer has not answered yet

From Availity's public API guide:

- a token lives five minutes (`expires_in` 300); it is kept until shortly before then;
- a coverage's own `statusCode` is "0" (In Progress, or "R1" retrying) until the payer
  answers and "4" (Complete) when it has. "19" (Request Error) and "6" (rejected by the
  payer) carry `validationMessages[]` with X12 AAA codes: only a code in
  `availity_source.MEMBER_NOT_FOUND` means "this payer does not know the member"; any
  other (seen live: 50, provider ineligible) is `PayerRejected`. Any other code (for
  example "14", Communication Error) is retried later, never read as "not found";
- proven live on 28 November 2026: the field is `serviceType` (Availity answers
  `serviceType[]` with "Service Type is required"), a 202 carries `id`, `statusCode` "0"
  and a `Location`, a payer's refusal is HTTP 200 with status 19, and dates come back as
  date-times ("1957-03-04T05:00:00.000+0000"); some payers require `submitterId`, which
  this adapter does not send (coverage's `AvailitySource` does, from the payer's rules);
- a POST answers 200, 201 or 202; polling waits about two seconds between looks, and each
  look counts against the limits;
- limits: 5 calls a second and 500 a day on a demo plan, 100 a second and 100,000 a day on
  a standard one. A 429 is tried again after a second, a bounded number of times;
- an error answer carries `userMessage` and `errors[]` (with `code` and `errorMessage`, and
  on a refused field its `field`);
- `X-Api-Mock-Scenario-ID` picks a canned answer on a demo plan.

The rules for reading a complete answer follow the existing Connect Answer:

- a plan with status 1 to 5 is active; 0, 6, 7 or 8 means the member is known but not
  active; no plan at all means this payer does not know the member;
- benefits come from the first active plan that has a benefit for a requested service type;
- coinsurance comes as a fraction (0.2 is 20%); the deductible still to pay is `remaining`;
- the out-of-pocket limit still to reach is `remaining` under `outOfPocket`;
- `inPlanNetwork` on the benefit says whether we are in the plan's network ("Yes" or "No").

The last two follow Availity's published field names. They have not been seen in a real
answer yet. The whole answer is kept as text so a person can read what the payer said.
Nothing from an answer (it holds patient data) is logged; only statuses and codes.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Mapping, Sequence
from datetime import date
from typing import Any, cast

import httpx
import structlog

from connect.integrations.availity.connection import (
    DEFAULT_TOKEN_URL,
    AvailityConnection,
    body_of,
    codes_of,
    errors_of,
    rows_of,
)
from connect.integrations.eligibility.availity_source import (
    COMPLETE,
    IN_PROGRESS,
    MEMBER_NOT_FOUND,
    PAYER_DOWN,
    PAYER_REJECTED,
    REQUEST_ERROR,
)
from connect.integrations.ports import (
    EligibilityAnswer,
    EligibilityRequest,
    NoAnswer,
    NotConnected,
    OutsideSystemError,
)

_log = structlog.get_logger()

__all__ = [
    "DEFAULT_COVERAGES_URL",
    "DEFAULT_TOKEN_URL",
    "AvailityEligibility",
    "PayerNotSupported",
    "PayerRejected",
    "read_coverage",
]

ACTIVE = frozenset({"1", "2", "3", "4", "5"})
KNOWN_INACTIVE = frozenset({"0", "6", "7", "8"})
# Durable medical equipment purchase and rental, then the plan's general coverage.
DEFAULT_SERVICE_TYPES = ("12", "18", "30")
DEFAULT_COVERAGES_URL = "https://api.availity.com/availity/v1/coverages"
# The request fields a 400 can name when the payer does not know the member.
_MEMBER_FIELDS = frozenset(
    {
        "payerid",
        "memberid",
        "patientbirthdate",
        "patientfirstname",
        "patientlastname",
        "subscriberid",
    }
)


class PayerNotSupported(OutsideSystemError):
    """Availity does not reach this payer for coverage checks, or the payer is down."""


class PayerRejected(OutsideSystemError):
    """The payer (or Availity for it) refused the request for a reason that is not "member
    not found", such as the provider not being set up with the payer. `codes` are the AAA
    codes, never the words."""

    def __init__(self, message: str, *, codes: tuple[str, ...] = ()) -> None:
        super().__init__(message)
        self.codes = codes


_body = body_of
_codes = codes_of
_rows = rows_of


def _about_the_member(answer: httpx.Response) -> bool:
    """Whether a 400 says the member or the payer is not known, by the fields it names."""
    return any(
        str(error.get("field") or "").casefold() in _MEMBER_FIELDS for error in errors_of(answer)
    )


def _money(value: object) -> int | None:
    try:
        return round(float(str(value).replace("$", "").replace(",", "")) * 100)
    except ValueError:
        return None


def _first(benefit: Mapping[str, Any], kind: str, field: str) -> object:
    """The first in-network entry of one kind of amount that has this field."""
    amounts = cast(Mapping[str, Any], benefit.get("amounts") or {})
    entries = _rows(cast(Mapping[str, Any], amounts.get(kind) or {}).get("inNetwork"))
    individual = [
        e
        for e in entries
        if str(e.get("level") or "").casefold() in ("", "individual", "employee only")
    ]
    for entry in (*individual, *entries):
        if entry.get(field) not in (None, ""):
            return entry[field]
    return None


def _yes_no(value: object) -> bool | None:
    text = str(value or "").strip().casefold()
    if text in ("yes", "y", "true"):
        return True
    if text in ("no", "n", "false"):
        return False
    return None


def read_coverage(body: Mapping[str, Any], wanted: Sequence[str]) -> EligibilityAnswer:
    """Turn Availity's complete coverage answer into what intake needs."""
    plans = _rows(body.get("plans"))
    codes = [str(plan.get("statusCode") or "") for plan in plans]
    reference = str(body.get("id") or "")
    raw = json.dumps(body, sort_keys=True)
    if not any(code in ACTIVE or code in KNOWN_INACTIVE for code in codes):
        return EligibilityAnswer(found=False, reference=reference, raw=raw)
    active = [plan for plan in plans if str(plan.get("statusCode") or "") in ACTIVE]
    if not active:
        return EligibilityAnswer(found=True, active=False, reference=reference, raw=raw)

    def benefit_of(plan: Mapping[str, Any]) -> Mapping[str, Any] | None:
        for code in wanted:
            for benefit in _rows(plan.get("benefits")):
                if code in str(benefit.get("type") or "").split(","):
                    return benefit
        return None

    chosen = next(((plan, found) for plan in active if (found := benefit_of(plan))), None)
    plan = chosen[0] if chosen else active[0]
    benefit = chosen[1] if chosen else None
    covered: bool | None = None
    coinsurance: float | None = None
    copay: int | None = None
    remaining: int | None = None
    out_of_pocket: int | None = None
    in_network: bool | None = None
    if benefit is not None:
        in_network = _yes_no(benefit.get("inPlanNetwork"))
        limit_left = _first(benefit, "outOfPocket", "remaining")
        out_of_pocket = _money(limit_left) if limit_left is not None else None
        status = str(benefit.get("statusCode") or "")
        covered = True if status in ACTIVE else False if status in KNOWN_INACTIVE else None
        share = _first(benefit, "coInsurance", "amount")
        if share is not None:
            try:
                coinsurance = round(float(str(share)) * 100, 2)
            except ValueError:
                coinsurance = None
        paid = _first(benefit, "coPayment", "amount")
        copay = _money(paid) if paid is not None else None
        left = _first(benefit, "deductibles", "remaining")
        remaining = _money(left) if left is not None else None
    return EligibilityAnswer(
        found=True,
        active=True,
        covered=covered,
        in_network=in_network,
        copay_cents=copay,
        coinsurance_percent=coinsurance,
        deductible_remaining_cents=remaining,
        plan_name=str(plan.get("planName") or plan.get("groupName") or ""),
        reference=reference,
        out_of_pocket_remaining_cents=out_of_pocket,
        raw=raw,
    )


class AvailityEligibility:
    """Implements `EligibilityCheck`."""

    def __init__(
        self,
        *,
        token_url: str,
        coverages_url: str,
        client_id: str,
        client_secret: str,
        service_types: Sequence[str] = DEFAULT_SERVICE_TYPES,
        mock_scenario: str = "",
        client: httpx.Client | None = None,
        wait: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        poll_seconds: float = 2.0,
        polls: int = 2,
        today: Callable[[], date] = date.today,
        connection: AvailityConnection | None = None,
    ) -> None:
        """`connection` shares one sign-in with Availity's other APIs; without it the
        adapter makes its own from the credentials."""
        self._connection = connection or AvailityConnection(
            token_url=token_url,
            client_id=client_id,
            client_secret=client_secret,
            client=client,
            wait=wait,
            clock=clock,
        )
        self._coverages_url = coverages_url.strip().rstrip("/")
        self._service_types = tuple(service_types)
        self._mock = mock_scenario.strip()
        self._wait = self._connection.wait
        self._poll_seconds = poll_seconds
        self._polls = polls
        self._today = today

    @property
    def configured(self) -> bool:
        return bool(self._connection.configured and self._coverages_url)

    def check_access(self) -> None:
        """Get a token, and nothing else. For proving the credentials work."""
        if not self.configured:
            raise NotConnected("Eligibility is not connected yet")
        self._connection.access(fresh=True)

    def _call(self, method: str, url: str, **options: Any) -> httpx.Response:
        return self._connection.call(method, url, mock_scenario=self._mock, **options)

    def check(self, request: EligibilityRequest) -> EligibilityAnswer:
        if not self.configured:
            raise NotConnected("Eligibility is not connected yet")
        fields = {
            "payerId": request.payer_id,
            "memberId": request.member_id,
            "patientBirthDate": request.birth_date,
            "patientFirstName": request.first_name,
            "patientLastName": request.last_name,
            "asOfDate": self._today().isoformat(),
            "providerNpi": request.provider_npi,
        }
        # A list value is sent as the same field once per service type.
        form: dict[str, str | list[str]] = {name: value for name, value in fields.items() if value}
        form["serviceType"] = list(self._service_types)
        answer = self._call("POST", self._coverages_url, data=form)
        if answer.status_code == 400:
            if _about_the_member(answer):
                # Availity says the member or the payer is not known.
                return EligibilityAnswer(found=False)
            codes = _codes(answer)
            _log.warning("availity.refused", status=400, codes=codes)
            # Anything else wrong with the request is ours, not "not found".
            raise OutsideSystemError(
                f"Availity refused the coverage check (400{f', codes {codes}' if codes else ''})."
            )
        if answer.status_code in (401, 403):
            raise NotConnected("Availity would not let us check coverage")
        if answer.status_code not in (200, 201, 202):
            raise OutsideSystemError(
                f"Availity did not answer the coverage check ({answer.status_code})."
            )
        body = _body(answer)
        for _ in range(self._polls):
            if str(body.get("statusCode") or "") not in IN_PROGRESS or not body.get("id"):
                break
            self._wait(self._poll_seconds)
            again = self._call("GET", f"{self._coverages_url}/{body['id']}")
            if again.status_code not in (200, 202):
                raise OutsideSystemError(
                    f"Availity did not return the coverage ({again.status_code})."
                )
            body = _body(again)
        status = str(body.get("statusCode") or "")
        if status in IN_PROGRESS:
            raise NoAnswer("The payer has not answered yet.")
        if status in (REQUEST_ERROR, PAYER_REJECTED):
            codes = tuple(
                str(row.get("code") or "") for row in _rows(body.get("validationMessages"))
            )
            _log.warning("availity.coverage_rejected", status_code=status, codes=",".join(codes))
            if any(code in MEMBER_NOT_FOUND for code in codes):
                # The payer does not know the member as given. Another payer may.
                return EligibilityAnswer(found=False, reference=str(body.get("id") or ""))
            if any(code in PAYER_DOWN for code in codes):
                # The payer could not answer now: tried again later, not put to a person.
                raise PayerNotSupported("The payer could not answer now; it is tried again later.")
            shown = ",".join(c for c in codes if c)[:60]
            raise PayerRejected(
                f"The payer refused the coverage check (status {status}"
                f"{f', codes {shown}' if shown else ''}).",
                codes=codes,
            )
        if status and status != COMPLETE:
            _log.warning("availity.coverage_error", status_code=status)
            if not _rows(body.get("plans")):
                # Not a "member not found": the payer could not be asked. Tried again later.
                raise PayerNotSupported(
                    f"Availity could not get an answer from the payer (status {status})."
                )
        return read_coverage(body, self._service_types)
