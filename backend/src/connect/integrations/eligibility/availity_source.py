"""Availity as an `EligibilitySource`: coverages, the payer list and each payer's rules.

    POST {token_url}                      client credentials, scope `hipaa`, form encoded
    POST {coverages_url}                  form encoded; `serviceType` once per type
    GET  {coverages_url}/{id}             while the coverage is in progress
    DELETE {coverages_url}/{id}           to withdraw one
    GET  {configurations_url}?type=270[&payerId=...]
    GET  {payer_list_url}

The request is a form: the patient's first and last name and birth date (`YYYY-MM-DD`), the
member id, the payer id, the provider NPI, `asOfDate` (an ISO date-time; a future day is
accepted) and `serviceType`, one code per field, repeated. Some payers also ask for
`providerTaxId` and `submitterId`: they are sent only when the payer's rules ask.

The answer, on the POST and on every poll, as Availity shapes it (read here, field by
field, into the neutral coverage document of `connect.integrations.ports`):

- top level: `id`, `status` and `statusCode` ("0" in progress, "4" complete), `etaDate`
  (while in progress: when to look again), `expirationDate` (when Availity drops it),
  `asOfDate`, `requestedServiceType[]`, `subscriber`, `patient`, `payer`,
  `requestingProvider`, `supplementalInformation` and, once complete, `plans[]`;
- `patient` carries `subscriberRelationship(Code)` ("18" self, "01" spouse) and
  `updateYourRecords`; the subscriber may be another person;
- `payer` names the payer asked (`payerId`) and the one that answered
  (`responsePayerId`), which can differ, and a `thirdPartyAdministrator`;
- each plan has a status code (X12: "1" active), group and plan names and numbers, an
  insurance type (a supplement is "SP"), four pairs of dates (coverage, policy, plan,
  eligibility; "9999-12-31" means no end), `additionalPayers[]` (an entry may carry only a
  note that there is no other coverage), `contacts[]`, `payerNotes[]` and `benefits[]`;
- each benefit is one service type (`type`), with groups (`statusDetails`, `amounts` →
  `coPayment`, `coInsurance`, `deductibles`, `outOfPocket`, `benefitDescriptions`,
  `limitations`, `nonCovered`, `preexistingConditions`) each keyed by network bucket
  (`inNetwork`, `outOfNetwork`, `noNetwork`, `notApplicableNetwork`), each bucket a list of
  entries. An entry has an `amount` (for "Percent" units a fraction: ".3" is 30 %), periods
  (a "Year to Date" amount is what has been met), `total` and `remaining`, a `level`
  (IND, FAM), dates, a place of service, a quantity, authorization flags, `payerNotes[]`
  (plain text: the only thing telling apart entries of one bucket) and `contacts[]` (a
  vendor contact names who handles authorizations, with a phone). A plan with no network
  split gives totals under `notApplicableNetwork` and what is left under `noNetwork`.

Status codes, from the public guide: 0 in progress; 3 complete but not valid; 4 complete;
6 rejected by the payer; 7, 13, 14 communication errors; 15 maintenance; 18 a processing
error; 19 a request error with `validationMessages`; R1 retrying. An HTTP 400 carries
`errors[]`. `X-Api-Mock-Scenario-ID` picks a canned answer on a demo plan.

Limits: demo 5 calls a second and 500 a day, standard 100 and 100,000. Every call counts,
the token and each poll included, so every call takes one from the `CallBudget` first; a 429
is never retried here, the check waits for the budget. When a payer needs one request per
service type (`one_per_service_type`), one check sends several requests, polls each, counts
each call, and answers once with their benefits together.

Nothing from an answer is logged; only status codes, error codes and counts. A field not
known here stays in the raw answer (sealed by coverage) and is ignored, never an error.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import UTC, date, datetime
from typing import Any, cast

import httpx
import structlog

from connect.integrations.availity.configurations import configuration_of
from connect.integrations.ports import (
    CallBudget,
    CoverageAsk,
    CoverageReply,
    FieldProblem,
    NoAnswer,
    NotConnected,
    OutsideSystemError,
    OverBudget,
    PayerField,
    PayerListing,
    PayerRules,
    PayerRulesAnswer,
    SourcePayer,
)

_log = structlog.get_logger()

NAME = "availity"
PRIMARY = "primary"
"""A per-payer service type rule: send only the first (primary) service type."""
EACH = "each"
"""A per-payer service type rule: one request per service type, the replies merged."""
DEFAULT_TOKEN_URL = "https://api.availity.com/availity/v1/token"
DEFAULT_COVERAGES_URL = "https://api.availity.com/availity/v1/coverages"
DEFAULT_CONFIGURATIONS_URL = "https://api.availity.com/availity/v1/configurations"
DEFAULT_PAYER_LIST_URL = "https://api.availity.com/availity/v1/availity-payer-list"
_TIMEOUT_SECONDS = 30.0
_TOKEN_MARGIN_SECONDS = 30.0
_PAGES = 20
_SPLIT = "|"
"""Joins the references of one check sent as one request per service type."""

IN_PROGRESS = frozenset({"0", "R1"})
COMPLETE = "4"
COMMUNICATION = frozenset({"7", "13", "14"})
MAINTENANCE = "15"
REQUEST_ERROR = "19"
PAYER_REJECTED = "6"
MEMBER_NOT_FOUND = frozenset({"58", "64", "65", "67", "71", "72", "73", "75", "76"})
"""X12 AAA reject reasons, in a status 6 or 19 answer's `validationMessages[].code`, that
say this payer does not know the member as given: date of birth (58, 71), patient id or
name (64, 65), patient not found (67), subscriber id or name (72, 73), subscriber not found
(75), duplicate subscriber id (76). Any other code (50 provider ineligible, 79 invalid
participant, 42 payer down...) is about the request or the payer, never "not found". Seen
live: code 50 with status 19, 28 November 2026."""

PAYER_DOWN = frozenset({"42", "80"})
"""X12 AAA reject reasons that mean the payer could not answer now: unable to respond at the
current time (42), no response received (80). A rejection carrying one is tried again later,
never put to a person, unless it also says the member is not known."""

TO_AVAILITY: dict[str, str] = {
    "member_id": "memberId",
    "first_name": "patientFirstName",
    "last_name": "patientLastName",
    "birth_date": "patientBirthDate",
    "gender": "patientGender",
    "group_number": "groupNumber",
    "provider_npi": "providerNpi",
    "provider_name": "providerLastName",
    "provider_tax_id": "providerTaxId",
    "submitter_id": "submitterId",
    "service_date": "asOfDate",
    "service_type": "serviceType",
    "subscriber_member_id": "subscriberMemberId",
    "subscriber_first_name": "subscriberFirstName",
    "subscriber_last_name": "subscriberLastName",
    "subscriber_birth_date": "subscriberBirthDate",
    "subscriber_relationship": "subscriberRelationship",
}
"""Neutral name to Availity's form field. The subscriber fields follow the guide's naming
and have not been seen in a real request yet."""
FROM_AVAILITY: dict[str, str] = {
    **{availity.casefold(): neutral for neutral, availity in TO_AVAILITY.items()},
    "servicetype[]": "service_type",
}
_NOT_A_FIELD = frozenset({"payerid", "payername", "requestedservicetype"})


def neutral_field(name: str) -> str:
    """Availity's field name in neutral terms, or as it came when there is none."""
    return FROM_AVAILITY.get(name.strip().casefold(), name.strip())


def as_of(value: str) -> str:
    """The day of service as the ISO date-time Availity takes."""
    try:
        day = date.fromisoformat(value.strip()[:10])
    except ValueError:
        return value
    return f"{day.isoformat()}T00:00:00.000Z"


def _rows(value: object) -> list[Mapping[str, Any]]:
    if isinstance(value, Mapping):
        return [cast(Mapping[str, Any], value)]
    if not isinstance(value, list):
        return []
    return [
        cast(Mapping[str, Any], row) for row in cast(list[Any], value) if isinstance(row, Mapping)
    ]


def _map(value: object) -> Mapping[str, Any]:
    return cast(Mapping[str, Any], value) if isinstance(value, Mapping) else {}


def _text(value: object) -> str:
    if isinstance(value, Mapping):
        found = cast(Mapping[str, Any], value)
        value = found.get("name") or found.get("value") or ""
    return "" if value is None else str(value).strip()


def _flag(value: object) -> bool | None:
    if isinstance(value, bool):
        return value
    text = _text(value).casefold()
    if text in ("yes", "y", "true", "1"):
        return True
    if text in ("no", "n", "false", "0"):
        return False
    return None


def _date(value: object) -> str:
    """An ISO date from Availity's `YYYY-MM-DD` (time dropped) or `MM/DD/YYYY`."""
    text = _text(value)[:10]
    if len(text) == 10 and text[4] == "-" and text[7] == "-":
        return text
    if len(text) == 10 and text[2] == "/" and text[5] == "/":
        return f"{text[6:]}-{text[:2]}-{text[3:5]}"
    return ""


def _when(value: object) -> datetime | None:
    text = _text(value)
    if not text:
        return None
    try:
        found = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return found if found.tzinfo is not None else found.replace(tzinfo=UTC)


def _contacts(value: object, where: str) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for index, row in enumerate(_rows(value)):
        info = _rows(row.get("contactInformation"))
        found.append(
            {
                "type": _text(row.get("type")),
                "type_code": _text(row.get("typeCode")),
                "category": _text(row.get("category")),
                "name": _text(row.get("name") or row.get("organizationName")),
                "phones": [p for p in (_text(i.get("phone")) for i in info) if p],
                "urls": [u for u in (_text(i.get("url")) for i in info) if u],
                "where": f"{where}[{index}]",
            }
        )
    return found


def _payer_notes(value: object, where: str) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for index, note in enumerate(cast(list[Any], value) if isinstance(value, list) else []):
        if isinstance(note, Mapping):
            row = cast(Mapping[str, Any], note)
            text = _text(row.get("message") or row.get("text") or row.get("description"))
            found.append(
                {
                    "text": text,
                    "type": _text(row.get("type")),
                    "type_code": _text(row.get("typeCode")),
                    "where": f"{where}[{index}]",
                }
            )
        else:
            found.append({"text": _text(note), "where": f"{where}[{index}]"})
    return [n for n in found if n["text"]]


def _note_texts(value: object) -> list[str]:
    """An entry's notes: plain strings in the real shape, objects tolerated."""
    found: list[str] = []
    for note in cast(list[Any], value) if isinstance(value, list) else []:
        if isinstance(note, Mapping):
            row = cast(Mapping[str, Any], note)
            note = row.get("message") or row.get("text") or row.get("description")
        text = _text(note)
        if text:
            found.append(text)
    return found


def _level(entry: Mapping[str, Any]) -> str:
    code = _text(entry.get("levelCode")).upper()
    words = _text(entry.get("level")).casefold()
    if code in ("IND", "EMP") or words in ("individual", "employee", "employee only", "ind"):
        return "individual"
    if code == "FAM" or words.startswith("family"):
        return "family"
    return ""


GROUPS: tuple[tuple[str, str, bool], ...] = (
    ("statusDetails", "status", False),
    ("coPayment", "copay", True),
    ("coInsurance", "coinsurance", True),
    ("deductibles", "deductible", True),
    ("outOfPocket", "out_of_pocket", True),
    ("benefitDescriptions", "description", False),
    ("limitations", "limitation", False),
    ("nonCovered", "non_covered", False),
    ("preexistingConditions", "pre_existing", False),
)
"""Availity's groups of a benefit, the neutral name, and whether it sits under `amounts`."""
BUCKETS: tuple[tuple[str, str], ...] = (
    ("inNetwork", "in"),
    ("outOfNetwork", "out"),
    ("noNetwork", "none"),
    ("notApplicableNetwork", "not_applicable"),
)
_ENTRY_FIELDS: tuple[tuple[str, str], ...] = (
    ("amount", "amount"),
    ("units", "units"),
    ("amountTimePeriod", "amount_period"),
    ("amountTimePeriodCode", "amount_period_code"),
    ("total", "total"),
    ("totalTimePeriod", "total_period"),
    ("remaining", "remaining"),
    ("remainingTimePeriod", "remaining_period"),
    ("remainingTimePeriodCode", "remaining_period_code"),
    ("levelCode", "level_code"),
    ("placeOfService", "place_of_service"),
    ("placeOfServiceCode", "place_of_service_code"),
    ("quantity", "quantity"),
    ("quantityQualifier", "quantity_qualifier"),
    ("quantityQualifierCode", "quantity_qualifier_code"),
    ("insuranceType", "insurance_type"),
    ("insuranceTypeCode", "insurance_type_code"),
    ("description", "description"),
    ("status", "status"),
    ("statusCode", "status_code"),
)


def _entry(row: Mapping[str, Any], group: str, network: str, where: str) -> dict[str, Any]:
    found: dict[str, Any] = {"group": group, "network": network, "where": where}
    for availity, neutral in _ENTRY_FIELDS:
        value = _text(row.get(availity))
        if value:
            found[neutral] = value
    found["level"] = _level(row)
    found["begin"] = _date(row.get("benefitBeginDate"))
    found["end"] = _date(row.get("benefitEndDate"))
    found["authorization_required"] = _flag(row.get("authorizationRequired"))
    found["authorization_unknown"] = bool(_flag(row.get("authorizationRequiredUnknown")))
    found["notes"] = _note_texts(row.get("payerNotes"))
    found["contacts"] = _contacts(row.get("contacts"), f"{where}.contacts")
    return found


def _entries(benefit: Mapping[str, Any], where: str) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    amounts = _map(benefit.get("amounts"))
    for key, group, under_amounts in GROUPS:
        holder = amounts if under_amounts else benefit
        block = holder.get(key)
        at = f"{where}.amounts.{key}" if under_amounts else f"{where}.{key}"
        if isinstance(block, list):
            # Tolerated: a group given as one list, with no bucket.
            for index, row in enumerate(_rows(block)):
                found.append(_entry(row, group, "not_applicable", f"{at}[{index}]"))
            continue
        for bucket, network in BUCKETS:
            for index, row in enumerate(_rows(_map(block).get(bucket))):
                found.append(_entry(row, group, network, f"{at}.{bucket}[{index}]"))
    return found


def _person(row: Mapping[str, Any], where: str, *, patient: bool) -> dict[str, Any]:
    found: dict[str, Any] = {
        "first_name": _text(row.get("firstName")),
        "middle_name": _text(row.get("middleName")),
        "last_name": _text(row.get("lastName")),
        "member_id": _text(row.get("memberId")),
        "gender": _text(row.get("gender") or row.get("genderCode")),
        "birth_date": _date(row.get("birthDate")),
        "where": where,
    }
    if patient:
        found["relationship"] = _text(row.get("subscriberRelationship"))
        found["relationship_code"] = _text(row.get("subscriberRelationshipCode"))
        found["update_your_records"] = bool(_flag(row.get("updateYourRecords")))
    return found


_DATES: tuple[tuple[str, str], ...] = (
    ("coverageStartDate", "coverage_start"),
    ("coverageEndDate", "coverage_end"),
    ("policyEffectiveDate", "policy_effective"),
    ("policyExpirationDate", "policy_expiration"),
    ("planStartDate", "plan_start"),
    ("planEndDate", "plan_end"),
    ("eligibilityStartDate", "eligibility_start"),
    ("eligibilityEndDate", "eligibility_end"),
)


def _plan(plan: Mapping[str, Any], where: str) -> dict[str, Any]:
    benefits: list[dict[str, Any]] = []
    for index, benefit in enumerate(_rows(plan.get("benefits"))):
        at = f"{where}.benefits[{index}]"
        codes = [c.strip().upper() for c in _text(benefit.get("type")).split(",") if c.strip()]
        for code in codes or [""]:
            benefits.append(
                {
                    "service_type": code,
                    "name": _text(benefit.get("name")),
                    "status": _text(benefit.get("status")),
                    "status_code": _text(benefit.get("statusCode")),
                    "entries": _entries(benefit, at),
                    "notes": _payer_notes(benefit.get("payerNotes"), f"{at}.payerNotes"),
                    "contacts": _contacts(benefit.get("contacts"), f"{at}.contacts"),
                    "where": at,
                }
            )
    payers: list[dict[str, Any]] = []
    for index, row in enumerate(_rows(plan.get("additionalPayers"))):
        at = f"{where}.additionalPayers[{index}]"
        payers.append(
            {
                "name": _text(row.get("name") or row.get("payerName")),
                "payer_id": _text(row.get("payerId") or row.get("id")),
                "member_id": _text(row.get("memberId")),
                "insurance_type": _text(row.get("insuranceType")),
                "insurance_type_code": _text(row.get("insuranceTypeCode")),
                "third_party_administrator": _text(row.get("thirdPartyAdministrator")),
                "last_update": _date(row.get("lastUpdateDate")),
                "notes": _note_texts(row.get("payerNotes")),
                "where": at,
            }
        )
    return {
        "status": _text(plan.get("status")),
        "status_code": _text(plan.get("statusCode")),
        "group_number": _text(plan.get("groupNumber")),
        "group_name": _text(plan.get("groupName")),
        "plan_number": _text(plan.get("planNumber")),
        "plan_name": _text(plan.get("planName") or plan.get("description")),
        "insurance_type": _text(plan.get("insuranceType")),
        "insurance_type_code": _text(plan.get("insuranceTypeCode")),
        "dates": {neutral: _date(plan.get(availity)) for availity, neutral in _DATES},
        "additional_payers": payers,
        "benefits": benefits,
        "contacts": _contacts(plan.get("contacts"), f"{where}.contacts"),
        "notes": _payer_notes(plan.get("payerNotes"), f"{where}.payerNotes"),
        "where": where,
    }


def coverage_document(body: Mapping[str, Any]) -> dict[str, Any]:
    """Availity's coverage answer as the neutral coverage document
    (`connect.integrations.ports.COVERAGE_DOCUMENT`). A field it does not know stays in the
    raw answer and is ignored here."""
    payer = _map(body.get("payer"))
    supplemental = _map(body.get("supplementalInformation"))
    flags = {
        str(k): v
        for k, v in supplemental.items()
        if isinstance(v, bool) and k not in ("eligibleForCOB", "outOfArea")
    }
    eta = _when(body.get("etaDate"))
    expires = _when(body.get("expirationDate"))
    return {
        "reference": _text(body.get("id")),
        "status_code": _text(body.get("statusCode")),
        "as_of": _date(body.get("asOfDate")),
        "expires": expires.isoformat() if expires else "",
        "eta": eta.isoformat() if eta else "",
        "requested_service_types": [
            {"code": _text(r.get("code")), "name": _text(r.get("value"))}
            for r in _rows(body.get("requestedServiceType"))
        ],
        "payer": {
            "name": _text(payer.get("name")),
            "payer_id": _text(payer.get("payerId")),
            "response_name": _text(payer.get("responseName")),
            "response_payer_id": _text(payer.get("responsePayerId")),
            "third_party_administrator": _text(payer.get("thirdPartyAdministrator")),
            "where": "payer",
        },
        "subscriber": _person(_map(body.get("subscriber")), "subscriber", patient=False),
        "patient": _person(_map(body.get("patient")), "patient", patient=True),
        "supplemental": {
            "eligible_for_cob": _flag(supplemental.get("eligibleForCOB")),
            "out_of_area": _flag(supplemental.get("outOfArea")),
            "care_summary_reason": _text(supplemental.get("patientCareSummaryReason")),
            "flags": flags,
            "where": "supplementalInformation",
        },
        "plans": [_plan(p, f"plans[{i}]") for i, p in enumerate(_rows(body.get("plans")))],
    }


def _payer_down(rows: Sequence[Mapping[str, Any]]) -> bool:
    """Whether a rejection only says the payer could not answer now (see `PAYER_DOWN`)."""
    codes = {_text(row.get("code") or row.get("errorCode")) for row in rows}
    return bool(codes & PAYER_DOWN) and not codes & MEMBER_NOT_FOUND


def _problems(rows: Sequence[Mapping[str, Any]]) -> tuple[FieldProblem, ...]:
    found: list[FieldProblem] = []
    for row in rows[:20]:
        name = _text(row.get("field"))
        found.append(
            FieldProblem(
                field=neutral_field(name) if name else "",
                code=_text(row.get("code") or row.get("errorCode"))[:20],
            )
        )
    return tuple(found)


def _body(answer: httpx.Response) -> Mapping[str, Any]:
    try:
        body = answer.json()
    except ValueError:
        return {}
    return cast(Mapping[str, Any], body) if isinstance(body, Mapping) else {}


def reply_of(body: Mapping[str, Any], calls: int) -> CoverageReply:
    """A coverage body (from the POST or a poll) as a neutral reply."""
    status = _text(body.get("statusCode"))
    reference = _text(body.get("id"))
    raw = json.dumps(body, sort_keys=True)
    common: dict[str, Any] = {
        "reference": reference,
        "status_code": status,
        "raw": raw,
        "calls": calls,
        "expires": _when(body.get("expirationDate")),
    }
    if status in IN_PROGRESS:
        return CoverageReply("in_progress", eta=_when(body.get("etaDate")), **common)
    if status == COMPLETE:
        return CoverageReply("complete", document=coverage_document(body), **common)
    messages = _rows(body.get("validationMessages"))
    if status in (REQUEST_ERROR, PAYER_REJECTED) and _payer_down(messages):
        return CoverageReply("payer_error", **common)
    if status == REQUEST_ERROR:
        return CoverageReply(
            "rejected", problems=_problems(messages), rejected_by="request", **common
        )
    if status == PAYER_REJECTED:
        return CoverageReply(
            "rejected", problems=_problems(messages), rejected_by="payer", **common
        )
    if status in COMMUNICATION:
        return CoverageReply("communication_error", **common)
    if status == MAINTENANCE:
        return CoverageReply("maintenance", **common)
    # 3 (the payer's answer was not valid), 18 (Availity's processing error) and anything
    # not in the guide: tried again later, never read as an answer.
    return CoverageReply("payer_error", **common)


def requirements_of(body: Mapping[str, Any], payer_id: str) -> PayerRules | None:
    """A payer's configuration for a 270: its elements, which are required, their rules,
    and the sets of fields one of which must be complete."""
    config = configuration_of(body)
    if config is None:
        return None
    fields: list[PayerField] = []
    for element in config.elements:
        name = element.name
        if name.casefold() in _NOT_A_FIELD:
            continue
        neutral = neutral_field(name)
        fields.append(
            PayerField(
                name=neutral,
                required=element.required,
                label=element.label[:120],
                pattern=element.pattern[:300],
                max_length=element.max_length,
                values=element.values[:200],
                known=neutral != name or name.casefold() in FROM_AVAILITY,
            )
        )
    alternatives: list[tuple[str, ...]] = []
    for combo in config.combinations:
        names = tuple(neutral_field(item) for item in combo if item.casefold() not in _NOT_A_FIELD)
        if names:
            alternatives.append(names)
    service = next((f for f in fields if f.name == "service_type"), None)
    return PayerRules(
        payer_id=payer_id,
        fields=tuple(f for f in fields if f.name != "service_type"),
        alternatives=tuple(alternatives[:20]),
        service_types=service.values if service else (),
    )


def _first(row: Mapping[str, Any], *names: str) -> tuple[str, object]:
    """The first of several spellings that has a value, and its name."""
    for name in names:
        value = row.get(name)
        if value not in (None, "", [], {}):
            return name, value
    return "", None


def payers_of(body: Mapping[str, Any]) -> list[SourcePayer]:
    found: list[SourcePayer] = []
    for row in _rows(body.get("payers") or body.get("availityPayerList")):
        _key, payer_id = _first(row, "payerId", "id")
        _key, name = _first(row, "payerName", "name", "displayName")
        if not _text(payer_id):
            continue
        routes = _rows(row.get("processingRoutes") or row.get("transactions"))
        eligibility: bool | None = None
        if routes:
            eligibility = any(
                "270" in json.dumps(route) or "eligibility" in json.dumps(route).casefold()
                for route in routes
            )
        found.append(SourcePayer(_text(payer_id)[:80], _text(name)[:200], eligibility))
    return found


class _Counter:
    def __init__(self) -> None:
        self.calls = 0


class AvailitySource:
    """Implements `EligibilitySource` with Availity. One instance per process; the token is
    shared by every check it makes."""

    name = NAME

    def __init__(
        self,
        *,
        token_url: str,
        coverages_url: str,
        client_id: str,
        client_secret: str,
        configurations_url: str = "",
        payer_list_url: str = "",
        mock_scenario: str = "",
        one_per_service_type: bool = False,
        service_type_rules: Mapping[str, str] | None = None,
        budget: CallBudget | None = None,
        client: httpx.AsyncClient | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._token_url = token_url.strip()
        self._coverages_url = coverages_url.strip().rstrip("/")
        base = self._coverages_url.rsplit("/", 1)[0] if self._coverages_url else ""
        self._configurations_url = configurations_url.strip() or (
            f"{base}/configurations" if base else ""
        )
        self._payer_list_url = payer_list_url.strip() or (
            f"{base}/availity-payer-list" if base else ""
        )
        self._client_id = client_id.strip()
        self._secret = client_secret.strip()
        self._mock = mock_scenario.strip()
        self._split = one_per_service_type
        self._type_rules = {k.casefold(): v for k, v in (service_type_rules or {}).items()}
        self._budget = budget
        self._client = client
        self._clock = clock
        self._lock = asyncio.Lock()
        self._token = ""
        self._token_until = 0.0

    @property
    def configured(self) -> bool:
        return bool(self._token_url and self._coverages_url and self._client_id and self._secret)

    async def _once(
        self, counter: _Counter, method: str, url: str, **options: Any
    ) -> httpx.Response:
        if self._budget is not None and not await self._budget.take(NAME):
            raise OverBudget(
                "Availity's call budget is used for now. The check waits.", calls=counter.calls
            )
        counter.calls += 1
        try:
            if self._client is not None:
                answer = await self._client.request(
                    method, url, timeout=_TIMEOUT_SECONDS, **options
                )
            else:
                async with httpx.AsyncClient() as client:
                    answer = await client.request(method, url, timeout=_TIMEOUT_SECONDS, **options)
        except httpx.TimeoutException as exc:
            raise NoAnswer("Availity did not answer in time.") from exc
        except httpx.HTTPError as exc:
            raise OutsideSystemError("Availity could not be reached.") from exc
        if answer.status_code == 429:
            _log.info("availity.limited", status=429)
            raise OverBudget(
                "Availity's call limit is reached. The check waits.", calls=counter.calls
            )
        return answer

    async def _access(self, counter: _Counter, *, fresh: bool) -> str:
        async with self._lock:
            if self._token and not fresh and self._clock() < self._token_until:
                return self._token
            answer = await self._once(
                counter,
                "POST",
                self._token_url,
                data={
                    "grant_type": "client_credentials",
                    "client_id": self._client_id,
                    "client_secret": self._secret,
                    "scope": "hipaa",
                },
            )
            if answer.status_code in (400, 401, 403):
                _log.warning("availity.token_refused", status=answer.status_code)
                raise NotConnected("Availity refused our credentials")
            if answer.status_code != 200:
                raise OutsideSystemError(f"Availity sign-in failed ({answer.status_code}).")
            body = _body(answer)
            token = _text(body.get("access_token"))
            if not token:
                raise OutsideSystemError("Availity sign-in returned no token.")
            try:
                lives = float(body.get("expires_in") or 300)
            except TypeError, ValueError:
                lives = 300.0
            self._token = token
            self._token_until = self._clock() + max(0.0, lives - _TOKEN_MARGIN_SECONDS)
            return token

    async def _call(
        self, counter: _Counter, method: str, url: str, **options: Any
    ) -> httpx.Response:
        if not self.configured:
            raise NotConnected("Eligibility is not connected yet")

        async def attempt(*, fresh: bool) -> httpx.Response:
            headers = {"Authorization": f"Bearer {await self._access(counter, fresh=fresh)}"}
            if self._mock:
                headers["X-Api-Mock-Scenario-ID"] = self._mock
            return await self._once(counter, method, url, headers=headers, **options)

        answer = await attempt(fresh=False)
        answer = await attempt(fresh=True) if answer.status_code == 401 else answer
        if answer.status_code in (401, 403):
            raise NotConnected("Availity would not let us check coverage")
        return answer

    def _form(self, ask: CoverageAsk, types: Sequence[str]) -> dict[str, str | list[str]]:
        form: dict[str, str | list[str]] = {"payerId": ask.payer_id}
        for name, value in ask.fields.items():
            if not value or name == "service_type":
                continue
            form[TO_AVAILITY.get(name, name)] = as_of(value) if name == "service_date" else value
        form["serviceType"] = list(types)
        return form

    def _answered(self, answer: httpx.Response, counter: _Counter) -> CoverageReply:
        if answer.status_code == 400:
            problems = _problems(_rows(_body(answer).get("errors")))
            _log.warning(
                "availity.refused",
                status=400,
                codes=",".join(p.code for p in problems if p.code)[:100],
            )
            return CoverageReply(
                "rejected", problems=problems, rejected_by="request", calls=counter.calls
            )
        if answer.status_code == 404:
            return CoverageReply("payer_error", status_code="404", calls=counter.calls)
        if answer.status_code not in (200, 201, 202):
            return CoverageReply(
                "communication_error", status_code=str(answer.status_code), calls=counter.calls
            )
        reply = reply_of(_body(answer), counter.calls)
        if reply.state != "complete":
            _log.info("availity.coverage", state=reply.state, status_code=reply.status_code)
        return reply

    async def _post(
        self, counter: _Counter, ask: CoverageAsk, types: Sequence[str]
    ) -> CoverageReply:
        answer = await self._call(counter, "POST", self._coverages_url, data=self._form(ask, types))
        return self._answered(answer, counter)

    async def _get(self, counter: _Counter, reference: str) -> CoverageReply:
        answer = await self._call(counter, "GET", f"{self._coverages_url}/{reference}")
        return self._answered(answer, counter)

    async def start(self, ask: CoverageAsk) -> CoverageReply:
        counter = _Counter()
        rule = self._type_rules.get(ask.payer_id.casefold(), "")
        if rule == PRIMARY:
            return await self._post(counter, ask, ask.service_types[:1])
        if not (self._split or rule == EACH) or len(ask.service_types) <= 1:
            return await self._post(counter, ask, ask.service_types)
        parts = [await self._post(counter, ask, (code,)) for code in ask.service_types]
        return together(parts, counter.calls)

    async def poll(self, reference: str, ask: CoverageAsk) -> CoverageReply:
        counter = _Counter()
        references = reference.split(_SPLIT)
        if len(references) == 1:
            return await self._get(counter, reference)
        parts = [await self._get(counter, ref) for ref in references]
        return together(parts, counter.calls)

    async def cancel(self, reference: str) -> int:
        counter = _Counter()
        for one in reference.split(_SPLIT):
            answer = await self._call(counter, "DELETE", f"{self._coverages_url}/{one}")
            _log.info("availity.cancelled", status=answer.status_code)
        return counter.calls

    async def payers(self) -> PayerListing:
        counter = _Counter()
        found: list[SourcePayer] = []
        offset = 0
        for _ in range(_PAGES):
            answer = await self._call(
                counter, "GET", self._payer_list_url, params={"offset": offset, "limit": 500}
            )
            if answer.status_code != 200:
                raise OutsideSystemError(f"Availity's payer list failed ({answer.status_code}).")
            body = _body(answer)
            page = payers_of(body)
            found.extend(page)
            try:
                total = int(body.get("totalCount") or 0)
            except TypeError, ValueError:
                total = 0
            offset += len(page)
            if not page or offset >= total:
                break
        return PayerListing(tuple(found), calls=counter.calls)

    async def payer_rules(self, payer_id: str) -> PayerRulesAnswer:
        counter = _Counter()
        answer = await self._call(
            counter,
            "GET",
            self._configurations_url,
            params={"type": "270", "payerId": payer_id},
        )
        if answer.status_code == 404:
            return PayerRulesAnswer(None, calls=counter.calls)
        if answer.status_code != 200:
            raise OutsideSystemError(f"Availity's payer rules failed ({answer.status_code}).")
        return PayerRulesAnswer(requirements_of(_body(answer), payer_id), calls=counter.calls)


def together(parts: Sequence[CoverageReply], calls: int) -> CoverageReply:
    """Several requests of one check (one per service type) as one reply: rejected when one
    was, an error while one is, in progress while one is, else complete with every part's
    benefits on its plans."""
    references = _SPLIT.join(p.reference for p in parts)
    for state in ("rejected", "communication_error", "maintenance", "payer_error"):
        found = next((p for p in parts if p.state == state), None)
        if found is not None:
            return replace(found, reference=references, calls=calls)
    if any(p.state == "in_progress" for p in parts):
        etas = [p.eta for p in parts if p.eta is not None]
        return CoverageReply(
            "in_progress",
            reference=references,
            status_code="0",
            eta=max(etas) if etas else None,
            calls=calls,
        )
    bodies = [cast(Mapping[str, Any], json.loads(p.raw)) for p in parts if p.raw]
    merged: dict[str, Any] = dict(bodies[0]) if bodies else {}
    plans = [dict(p) for p in _rows(merged.get("plans"))]
    for body in bodies[1:]:
        for index, plan in enumerate(_rows(body.get("plans"))):
            if index < len(plans):
                plans[index]["benefits"] = [
                    *_rows(plans[index].get("benefits")),
                    *_rows(plan.get("benefits")),
                ]
            else:
                plans.append(dict(plan))
    merged["plans"] = plans
    merged["id"] = references
    expiries = [p.expires for p in parts if p.expires is not None]
    return CoverageReply(
        "complete",
        reference=references,
        status_code=COMPLETE,
        document=coverage_document(merged),
        raw=json.dumps(merged, sort_keys=True),
        calls=calls,
        expires=min(expiries) if expiries else None,
    )
