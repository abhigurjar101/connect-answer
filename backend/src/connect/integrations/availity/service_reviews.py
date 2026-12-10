"""Prior authorization through Availity's Service Reviews API (the X12 278 as JSON).

    GET  {configurations_url}?type=service-reviews&subtypeId=HS&payerId=...  the payer's rules
    POST {service_reviews_url}        submit one review; 202 and a Location when taken
    GET  {service_reviews_url}/{id}   its status; 202 while the payer works, 200 when done

The request is built from the payer's configuration (`configurations.py`), read before
every submission and kept for `CONFIGURATION_HOURS`:

- only fields the configuration allows are sent (plus `payer.id`, which it does not list),
  with conditions (`requiredWhen`, `allowedWhen`, `notAllowedWhen`, `valuesWhen`) worked
  out against the request being built;
- each coded field takes a code from the payer's own list: the request's own value, else a
  code known to fit (HS, 12, 18, ABK, HC...), else the payer's default. The quantity type of
  a line is the code the payer calls "Units" (X12 FL; `UN` was refused live), else the
  payer's default, else the request stops;
- `toDate` is the request's, else `fromDate` plus `DEFAULT_AUTHORIZATION_DAYS`, never past
  the payer's last allowed day;
- the servicing provider and the facility (`renderingProviders`) are the requesting
  supplier unless the request names others; each takes a role code of its kind from the
  payer's list, preferring one whose required details we hold (a person-type role needs a
  first name, which an organization has not);
- before anything is sent every required field must be filled and fit the payer's pattern,
  length, list and dates. If one cannot be, `RequestIncomplete` names the missing details by
  neutral key (no values) and nothing is sent. A configuration that cannot be read stops the
  submission too: an outside error, tried again later; no configuration for the payer is
  `NotConnected`.

Proven live on 28 November 2026 (payer BCBSF, a live plan that ignores demo scenarios): the
configuration's shape; that the body is not wrapped in `serviceReview` (wrapped, Availity
answers "Please enter a valid Payer ID"); that line quantities are
`procedures[].serviceQuantity` and `serviceQuantityTypeCode`; and that this payer requires
`serviceLevelCode`, `toDate`, the requesting provider's address, specialty (taxonomy),
`submitterId` and `roleCode`, and a service provider and a facility. Not proven: an accepted
review (none was), so the 202, the `Location`, the status codes and the answer's field names
below are still from the public reference. A 400 for `patient.conditionCode` came back even
when it was not sent; this payer's configuration marks the field `requiredWhen` the service
type is 12 or 18 (DME), so it is now asked of a person, but no request with it was tried.

From Availity's public Service Reviews 2.0.0 reference and API guide:

- the same token as every Availity API (scope `hipaa`); the same call limits;
- a refused request answers 400 with `errors[]` or `validationMessages[]` (`field`, `code`,
  `errorMessage`); we keep only the codes, never the words;
- a review carries `id`, `status`, `statusCode`, `certificationNumber`,
  `certificationEffectiveDate`, `certificationExpirationDate`, `statusReasons[]` (`code`,
  `value`), `payerNotes[]` (`message`) and `procedures[]` with their own `statusCode` and
  quantity;
- `X-Api-Mock-Scenario-ID` picks a canned answer on a demo plan only; a live plan ignores it.

How a status code is read (X12 health care services review decision codes):

- A1 certified in total, every line certified: approved;
- A3 not certified: denied, with the payer's reasons;
- A4 pended, or 0 / BR / empty (still being built or worked): pending;
- A2 partly certified, A6 modified, CT contact the payer, NA no action needed,
  C cancelled, or any other code: review, a person reads it.

Code never guesses past this table: an answer it cannot place goes to a person.

The patient is sent as the subscriber (relationship 18); a dependant's request needs the
subscriber's own name, which intake does not hold yet.

A submission is sent once. A timeout or a server error after the POST means the review may
exist, so it is raised as `NoAnswer` ("not known"); the engine then asks a person instead
of submitting twice. A refusal before anything was sent (sign-in, the call limit, the
configuration, a 400) is an ordinary `OutsideSystemError`, safe to try again.

Nothing Availity sends back is logged (it holds patient data); only statuses and codes.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, cast

import httpx
import structlog

from connect.integrations.availity.configurations import (
    AvailityConfigurations,
    Configuration,
    Element,
    EntryKind,
    in_range,
    met,
)
from connect.integrations.availity.connection import (
    AvailityConnection,
    CallLimitReached,
    body_of,
    codes_of,
    rows_of,
)
from connect.integrations.ports import (
    AuthorizationParty,
    AuthorizationRequest,
    AuthorizationStatus,
    NoAnswer,
    NotConnected,
    OutsideSystemError,
    RequestIncomplete,
)

_log = structlog.get_logger()

DEFAULT_SERVICE_REVIEWS_URL = "https://api.availity.com/availity/v2/service-reviews"

CONFIGURATION_TYPE = "service-reviews"
REQUEST_TYPE = "HS"
"""Health services review: an outpatient service or item, as DME is. Also the
configuration's subtype."""
SERVICE_TYPE = "12"
"""Durable medical equipment purchase."""
PLACE_OF_SERVICE = "12"
"""The patient's home."""
SELF = "18"
"""The patient is the subscriber."""
ELECTIVE = "E"
PRINCIPAL_DIAGNOSIS = "ABK"
OTHER_DIAGNOSIS = "ABF"
HCPCS = "HC"
UNITS = "UN"
UNIT_WORDS = ("units", "unit")
"""How a payer's list names the quantity type for a count of items (BCBSF: FL "Units")."""
REQUESTER_ROLES = ("1P", "FA")
"""The requesting supplier: a provider, else a facility."""
SERVICE_PROVIDER_ROLES = ("SJ", "77", "QB", "QV")
"""The servicing supplier: service provider, else service location, purchased service
provider, group practice. The first whose required details we hold is used."""
FACILITY_ROLES = ("FA", "G3")

DEFAULT_AUTHORIZATION_DAYS = 90
"""Days an authorization is asked for when the order gives no length of need (the engine
sends `to_date` from the length of need when it knows one). Ninety days covers a purchase
and the first months of a rental; the payer sets the real period in its answer."""

ALWAYS_SENT = ("payer",)
"""Top-level fields the configuration does not list but the API requires."""

APPROVED = "A1"
DENIED = "A3"
IN_PROGRESS = frozenset({"", "0", "BR"})
"""Availity or the payer is still working: worth another look in a few seconds."""
WAITING = IN_PROGRESS | {"A4"}
"""Pending. A4 is the payer's own "pended": it is decided later, so the next scheduled
status check asks, not a look a few seconds on."""
_REVIEW_WORDS = {
    "A2": "Approved in part.",
    "A6": "Approved with changes.",
    "CT": "Contact the payer.",
    "NA": "The payer says no action is needed.",
    "C": "Cancelled.",
}
_DATE = re.compile(r"^(\d{4}-\d{2}-\d{2})")
_REFUSED_KEYS = ("validationMessages",)
_NOT_DIGIT = re.compile(r"\D")


def _text(value: object) -> str:
    return str(value or "").strip()


def _digits(value: str) -> str:
    return _NOT_DIGIT.sub("", value)


def _date(value: object) -> str:
    """An ISO date from Availity's date or date-time text; empty when it is neither."""
    found = _DATE.match(_text(value))
    return found.group(1) if found else ""


def _quantity(value: object) -> int | None:
    try:
        number = int(float(_text(value)))
    except ValueError:
        return None
    return number if number > 0 else None


def _reasons(review: Mapping[str, Any]) -> str:
    """The payer's reasons and notes in its own words, for the person who reads the order.
    Never logged."""
    parts: list[str] = []
    for reason in rows_of(review.get("statusReasons")):
        words = _text(reason.get("value"))
        code = _text(reason.get("code"))
        if words or code:
            parts.append(f"{words} ({code})" if words and code else words or code)
    for note in rows_of(review.get("payerNotes")):
        message = _text(note.get("message"))
        if message:
            parts.append(message)
    return " ".join(dict.fromkeys(parts))[:2000]


def read_review(review: Mapping[str, Any], reference: str = "") -> AuthorizationStatus:
    """Turn one service review into what the engine needs. Anything code cannot place is
    `review`, for a person."""
    reference = _text(review.get("id")) or reference
    code = _text(review.get("statusCode")).upper()
    detail = _reasons(review)
    procedures = rows_of(review.get("procedures"))
    if code in WAITING:
        return AuthorizationStatus("pending", reference, detail=detail)
    if code == DENIED:
        return AuthorizationStatus("denied", reference, detail=detail)
    if code == APPROVED:
        lines = [_text(line.get("statusCode")).upper() for line in procedures]
        if any(line and line != APPROVED for line in lines):
            # Certified overall but not every line: a person checks which.
            said = "Not every item was approved."
            return AuthorizationStatus("review", reference, detail=f"{said} {detail}".strip())
        units = None
        if len(procedures) == 1:
            line = procedures[0]
            units = _quantity(line.get("serviceQuantity") or line.get("quantity"))
        return AuthorizationStatus(
            "approved",
            reference,
            number=_text(review.get("certificationNumber")),
            detail=detail,
            starts=_date(review.get("certificationEffectiveDate")),
            expires=_date(review.get("certificationExpirationDate")),
            units=units,
        )
    said = _REVIEW_WORDS.get(code) or _text(review.get("status")) or f"Status {code}."
    return AuthorizationStatus("review", reference, detail=f"{said} {detail}".strip())


# ---- building the request from the payer's configuration ------------------------------


@dataclass(frozen=True, slots=True)
class Pick:
    """A coded value chosen from the payer's list: the first of `first` it has, else a code
    whose words are one of `words`, else its default (when `default`), else the first of
    `then` it has. With no list, the first given code, else the default."""

    first: tuple[str, ...] = ()
    words: tuple[str, ...] = ()
    default: bool = False
    then: tuple[str, ...] = ()


_PARTY = "_party"
"""A marker on a provider entry: whose details it holds (`provider`, `servicing`,
`facility`). Never sent: only fields the configuration names are."""

_PARTY_FIELDS = {
    "lastName": "name",
    "firstName": "first_name",
    "npi": "npi",
    "addressLine1": "address",
    "city": "city",
    "stateCode": "state",
    "zipCode": "zip",
    "specialtyCode": "taxonomy",
}
_KEYS = {
    "requestingProvider.submitterId": "submitter_id",
    "subscriber.memberId": "member_id",
    "patient.firstName": "patient_name",
    "patient.lastName": "patient_name",
    "patient.birthDate": "birth_date",
    "patient.conditionCode": "patient_condition",
    "diagnoses": "diagnoses",
    "diagnoses.code": "diagnoses",
    "procedures": "hcpcs",
    "procedures.code": "hcpcs",
    "procedures.serviceQuantity": "units",
    "procedures.quantity": "units",
    "serviceLevelCode": "service_level",
    "fromDate": "dates",
    "toDate": "dates",
    "procedures.fromDate": "dates",
    "procedures.toDate": "dates",
}


def missing_key(path: str, party: str = "") -> str:
    """The neutral key of a field the payer requires (`ports.REQUEST_DETAILS`), or
    `payer:<path>` when Connect Answer has none for it."""
    if path in _KEYS:
        return _KEYS[path]
    head, _, field = path.rpartition(".")
    if head in ("requestingProvider", "renderingProviders") and field in _PARTY_FIELDS:
        who = "provider" if head == "requestingProvider" else party or "provider"
        return f"{who}_{_PARTY_FIELDS[field]}"
    return f"payer:{path}"


def _fits(element: Element, value: str) -> bool:
    if element.max_length and len(value) > element.max_length:
        return False
    if element.pattern:
        try:
            if re.fullmatch(element.pattern, value) is None:
                return False
        except re.error:
            # A pattern Python cannot read is left to Availity.
            return True
    if element.kind == "Date":
        return in_range(value, element)
    return True


def _choose(pick: Pick, choices: tuple[tuple[str, str], ...], default: str) -> str:
    if not choices:
        return next((c for c in (*pick.first, *pick.then) if c), default if pick.default else "")
    codes = {code for code, _words in choices}
    for code in pick.first:
        if code in codes:
            return code
    for wanted in pick.words:
        for code, words in choices:
            if words.casefold() == wanted:
                return code
    if pick.default and default in codes:
        return default
    return next((code for code in pick.then if code in codes), "")


class _Shaper:
    """Fits a candidate request to a configuration: keeps the allowed fields, chooses
    codes, and notes every required field it cannot fill."""

    def __init__(self, configuration: Configuration, root: Mapping[str, Any]) -> None:
        self.configuration = configuration
        self.root = root
        self.missing: list[str] = []

    def _plain(self, element: Element, value: object, look: Callable[[str], str]) -> str:
        """The value a field would take, from its candidate."""
        choices = self._choices(element, look)
        if isinstance(value, Pick):
            return _choose(value, choices, element.default)
        found = _text(value) if isinstance(value, str) else ""
        if found and choices and found not in {code for code, _words in choices}:
            return ""  # not a code this payer takes: asked of a person when required
        return found

    def _choices(self, element: Element, look: Callable[[str], str]) -> tuple[tuple[str, str], ...]:
        for condition, choices in element.choices_when:
            if met((condition,), look):
                return choices
        return element.choices

    def _looker(
        self, elements: Sequence[Element], candidate: Mapping[str, Any]
    ) -> Callable[[str], str]:
        """Finds the value a condition names: a sibling first, then a path from the top.
        Conditions inside a value's own choices are not followed (no loops)."""

        def none(_name: str) -> str:
            return ""

        def look(name: str) -> str:
            sibling = next((e for e in elements if e.name == name), None)
            if sibling is not None and sibling.kind not in ("Object", "ObjectArray"):
                return self._plain(sibling, candidate.get(name), none)
            element = self.configuration.element(name)
            value: object = self.root
            for part in name.split("."):
                holder: Mapping[str, Any] = value if isinstance(value, Mapping) else {}
                value = holder.get(part)
            if element is None:
                return _text(value) if isinstance(value, str) else ""
            return self._plain(element, value, none)

        return look

    def shape(
        self, elements: Sequence[Element], candidate: Mapping[str, Any], party: str = ""
    ) -> dict[str, Any]:
        look = self._looker(elements, candidate)
        party = _text(candidate.get(_PARTY)) or party
        out: dict[str, Any] = {}
        for element in elements:
            allowed = element.allowed or met(element.allowed_when, look)
            if met(element.not_allowed_when, look):
                allowed = False
            required = element.required or met(element.required_when, look)
            if not allowed and not required:
                continue
            value = candidate.get(element.name)
            if element.kind == "Object":
                inner = self.shape(
                    element.children,
                    cast(Mapping[str, Any], value) if isinstance(value, Mapping) else {},
                    party,
                )
                if inner:
                    out[element.name] = inner
                continue
            if element.kind == "ObjectArray":
                shaped = self._array(element, value, party)
                if shaped:
                    out[element.name] = shaped
                continue
            found = self._plain(element, value, look)
            if found and element.kind == "Date" and element.name == "toDate" and element.latest:
                found = min(found, element.latest)
            if found and _fits(element, found):
                out[element.name] = found
            elif required:
                self.missing.append(missing_key(element.path, party))
        return out

    def _array(self, element: Element, value: object, party: str) -> list[dict[str, Any]]:
        items = [
            cast(Mapping[str, Any], row)
            for row in (cast(list[Any], value) if isinstance(value, list) else [])
            if isinstance(row, Mapping)
        ]
        if element.max_repeats:
            items = items[: element.max_repeats]
        needed = element.required or any(kind.required for kind in element.entry_kinds)
        if not items:
            if needed:
                self.missing.append(missing_key(element.path, party))
            return []
        shaped = [self.shape(element.children, item, party) for item in items]
        for kind in element.entry_kinds:
            if kind.required and not any(_is_kind(kind, row) for row in shaped):
                self.missing.append(f"payer:{element.path}.{kind.name}")
        return shaped


def _is_kind(kind: EntryKind, row: Mapping[str, Any]) -> bool:
    """Whether an entry is of this kind (a kind with no rule takes any entry)."""
    if not kind.field_values:
        return True

    def look(name: str) -> str:
        return _text(row.get(name))

    return met(kind.field_values, look)


@dataclass(frozen=True, slots=True)
class _Party:
    key: str
    name: str
    npi: str = ""
    first_name: str = ""
    taxonomy: str = ""
    line1: str = ""
    line2: str = ""
    city: str = ""
    state: str = ""
    zip: str = ""
    phone: str = ""
    tax_id: str = ""

    def fields(self) -> dict[str, Any]:
        return {
            _PARTY: self.key,
            "lastName": self.name.strip(),
            "firstName": self.first_name.strip(),
            "npi": _digits(self.npi),
            "taxId": _digits(self.tax_id),
            "specialtyCode": self.taxonomy.strip().upper(),
            "addressLine1": self.line1.strip(),
            "addressLine2": self.line2.strip(),
            "city": self.city.strip(),
            "stateCode": self.state.strip().upper(),
            "zipCode": _digits(self.zip),
            "phone": _digits(self.phone),
        }


def _requester(request: AuthorizationRequest) -> _Party:
    return _Party(
        "provider",
        request.provider_name,
        npi=request.provider_npi,
        taxonomy=request.provider_taxonomy,
        line1=request.provider_address_line1,
        line2=request.provider_address_line2,
        city=request.provider_city,
        state=request.provider_state,
        zip=request.provider_zip,
        phone=request.provider_phone,
        tax_id=request.provider_tax_id,
    )


def _other(key: str, party: AuthorizationParty | None, requester: _Party) -> _Party:
    if party is None:
        return requester
    return _Party(
        key,
        party.name,
        npi=party.npi,
        first_name=party.first_name,
        taxonomy=party.taxonomy,
        line1=party.address_line1,
        line2=party.address_line2,
        city=party.city,
        state=party.state,
        zip=party.zip,
        phone=party.phone,
    )


def _role_entry(
    configuration: Configuration,
    root: Mapping[str, Any],
    party: _Party,
    kind_name: str,
    preferred: Sequence[str],
) -> dict[str, Any]:
    """One `renderingProviders` entry, with the first role code of its kind the payer
    allows whose required details we hold (else the first allowed, and the details are
    asked for)."""
    element = configuration.element("renderingProviders")
    entry = party.fields()
    if element is None:
        return {**entry, "roleCode": preferred[0]}
    role = next((e for e in element.children if e.name == "roleCode"), None)
    kind = next((k for k in element.entry_kinds if k.name == kind_name), None)
    allowed = list(preferred)
    if kind is not None:
        listed = next((c.values for c in kind.field_values if c.field == "roleCode"), ())
        if listed:
            allowed = [code for code in preferred if code in listed]
    if role is not None and role.values:
        allowed = [code for code in allowed if code in role.values]
    if not allowed:
        return {**entry, "roleCode": ""}
    gaps: list[int] = []
    for code in allowed:
        trial = _Shaper(configuration, root)
        trial.shape(element.children, {**entry, "roleCode": code})
        if not trial.missing:
            return {**entry, "roleCode": code}
        gaps.append(len(trial.missing))
    # None can be filled: the one missing least, so a person is asked for the fewest
    # details (never a first name for an organization when another role needs none).
    return {**entry, "roleCode": allowed[gaps.index(min(gaps))]}


def _dates(request: AuthorizationRequest, today: date) -> tuple[str, str]:
    start = request.from_date or today.isoformat()
    if request.to_date:
        return start, request.to_date
    try:
        first = date.fromisoformat(start)
    except ValueError:
        return start, ""
    return start, (first + timedelta(days=DEFAULT_AUTHORIZATION_DAYS)).isoformat()


def candidate_of(
    request: AuthorizationRequest, today: date, configuration: Configuration
) -> dict[str, Any]:
    """Everything we could send, in Availity's field names, before the payer's rules are
    applied. A coded value is a `Pick` until the payer's list is known."""
    start, end = _dates(request, today)
    units = list(request.units) + [1] * (len(request.hcpcs) - len(request.units))
    requester = _requester(request)
    root: dict[str, Any] = {
        "payer": {"id": request.payer_id},
        "requestTypeCode": Pick(first=(REQUEST_TYPE,)),
        "serviceTypeCode": Pick(first=(SERVICE_TYPE,)),
        "placeOfServiceCode": Pick(first=(PLACE_OF_SERVICE,)),
        "serviceLevelCode": Pick(
            first=(request.service_level,) if request.service_level else (),
            default=True,
            then=(ELECTIVE,),
        ),
        "fromDate": start,
        "toDate": end,
        "subscriber": {"memberId": request.member_id.strip()},
        "patient": {
            "firstName": request.first_name.strip(),
            "lastName": request.last_name.strip(),
            "birthDate": request.birth_date.strip(),
            "subscriberRelationshipCode": Pick(first=(SELF,)),
            "conditionCode": request.patient_condition.strip().upper(),
        },
        "requestingProvider": {
            **requester.fields(),
            "submitterId": request.submitter_id.strip(),
            "roleCode": Pick(first=REQUESTER_ROLES),
        },
        "diagnoses": [
            {
                "qualifierCode": Pick(
                    first=(PRINCIPAL_DIAGNOSIS if index == 0 else OTHER_DIAGNOSIS,)
                ),
                "code": code.replace(".", "").strip().upper(),
            }
            for index, code in enumerate(request.diagnoses)
        ],
        "procedures": [
            {
                "qualifierCode": Pick(first=(HCPCS,)),
                "code": code.strip().upper(),
                # Both spellings: the payer's configuration keeps the one it has.
                "serviceQuantity": str(max(1, count)),
                "quantity": str(max(1, count)),
                "serviceQuantityTypeCode": Pick(first=(UNITS,), words=UNIT_WORDS, default=True),
                "quantityTypeCode": Pick(first=(UNITS,), words=UNIT_WORDS, default=True),
                "fromDate": start,
                "toDate": end,
            }
            for code, count in zip(request.hcpcs, units, strict=False)
        ],
    }
    servicing = _other("servicing", request.servicing, requester)
    facility = _other("facility", request.facility, requester)
    root["renderingProviders"] = [
        _role_entry(configuration, root, servicing, "serviceProvider", SERVICE_PROVIDER_ROLES),
        _role_entry(configuration, root, facility, "facility", FACILITY_ROLES),
    ]
    return root


def request_body(
    request: AuthorizationRequest, today: date, configuration: Configuration
) -> dict[str, Any]:
    """The service review we send, fitted to the payer's configuration. Raises
    `RequestIncomplete` naming what is missing, and sends nothing, when a required field
    cannot be filled."""
    root = candidate_of(request, today, configuration)
    shaper = _Shaper(configuration, root)
    body = shaper.shape(configuration.elements, root)
    for name in ALWAYS_SENT:
        if name in root and configuration.element(name) is None:
            body = {name: root[name], **body}
    if shaper.missing:
        keys = tuple(dict.fromkeys(shaper.missing))
        raise RequestIncomplete(
            "Availity's rules for this payer need details Connect Answer does not hold: "
            f"{', '.join(keys)}. Nothing was sent.",
            missing=keys,
        )
    return body


def _id_from(answer: httpx.Response, body: Mapping[str, Any]) -> str:
    found = _text(body.get("id"))
    if found:
        return found
    location = answer.headers.get("location", "").rstrip("/")
    return location.rsplit("/", 1)[-1] if location else ""


class AvailityServiceReviews:
    """Implements `PriorAuthorization` for payers whose route is Availity."""

    def __init__(
        self,
        *,
        connection: AvailityConnection,
        service_reviews_url: str = DEFAULT_SERVICE_REVIEWS_URL,
        configurations: AvailityConfigurations | None = None,
        enabled: bool = False,
        mock_scenario: str = "",
        poll_seconds: float = 2.0,
        polls: int = 2,
        today: Callable[[], date] = date.today,
        wait: Callable[[float], None] | None = None,
    ) -> None:
        """`enabled` stays off until the plan includes service reviews: Availity sells
        them apart from coverage checks. `configurations` reads each payer's rules through
        the same connection; without it, Availity's own Configurations API is used.
        `mock_scenario` works on a demo plan only: a live plan ignores the header."""
        self._connection = connection
        self._url = service_reviews_url.strip().rstrip("/")
        self._configurations = configurations or AvailityConfigurations(connection=connection)
        self._enabled = enabled
        self._mock = mock_scenario.strip()
        self._poll_seconds = poll_seconds
        self._polls = polls
        self._today = today
        self._wait = wait or connection.wait or time.sleep

    @property
    def configured(self) -> bool:
        return self._enabled and bool(self._url) and self._connection.configured

    def _need(self) -> None:
        if not self.configured:
            raise NotConnected("Availity service reviews are not connected yet")

    def _refused(self, answer: httpx.Response, what: str) -> OutsideSystemError:
        if answer.status_code in (401, 403):
            _log.warning("availity.service_review_forbidden", status=answer.status_code)
            return NotConnected(
                "Availity would not take service reviews: check the plan includes them"
            )
        codes = codes_of(answer, *_REFUSED_KEYS)
        _log.warning("availity.service_review_refused", status=answer.status_code, codes=codes)
        return OutsideSystemError(
            f"Availity refused the {what} ({answer.status_code}"
            f"{f', codes {codes}' if codes else ''})."
        )

    def _follow(self, review: Mapping[str, Any], reference: str) -> AuthorizationStatus:
        """Look again a few times while the payer works; then leave it to the next check."""
        for _ in range(self._polls):
            if _text(review.get("statusCode")).upper() not in IN_PROGRESS or not reference:
                break
            self._wait(self._poll_seconds)
            review = self._get(reference)
        return read_review(review, reference)

    def _get(self, reference: str) -> Mapping[str, Any]:
        answer = self._connection.call("GET", f"{self._url}/{reference}", mock_scenario=self._mock)
        # A payer that is down (504) or a server error is tried again by the connection,
        # then raised as an outside error: the next status check asks again.
        if answer.status_code in (200, 202):
            return body_of(answer)
        if answer.status_code == 404:
            raise OutsideSystemError("Availity has no service review with this reference.")
        raise self._refused(answer, "status check")

    def _configuration(self, payer_id: str) -> Configuration:
        """The payer's rules. Nothing is sent yet, so a timeout or the call limit here is an
        ordinary outside error (safe to try again), never "not known"."""
        try:
            return self._configurations.get(CONFIGURATION_TYPE, payer_id, REQUEST_TYPE)
        except NotConnected:
            raise
        except NoAnswer as error:
            raise OutsideSystemError(str(error)) from error

    def body(self, request: AuthorizationRequest) -> dict[str, Any]:
        """The body `submit` would send, after reading the payer's rules. For checking a
        request without sending it."""
        self._need()
        return request_body(request, self._today(), self._configuration(request.payer_id))

    def submit(self, request: AuthorizationRequest) -> AuthorizationStatus:
        self._need()
        try:
            body = request_body(request, self._today(), self._configuration(request.payer_id))
        except RequestIncomplete as error:
            _log.info("availity.service_review_incomplete", missing=",".join(error.missing))
            raise
        try:
            # Signing in first: a failure here means nothing was sent.
            self._connection.access(fresh=False)
            answer = self._connection.call(
                "POST",
                self._url,
                mock_scenario=self._mock,
                retry_server_errors=False,
                json=body,
            )
        except CallLimitReached as error:
            raise OutsideSystemError(str(error)) from error
        if answer.status_code >= 500:
            # It may have been created: not known.
            _log.warning("availity.service_review_unknown", status=answer.status_code)
            raise NoAnswer(f"Availity did not confirm the submission ({answer.status_code}).")
        if answer.status_code not in (200, 201, 202):
            raise self._refused(answer, "authorization request")
        reply: Mapping[str, Any] = body_of(answer) if answer.content else {}
        reference = _id_from(answer, reply)
        if not reference:
            # Taken, but we cannot find it again: a person looks for it in the portal.
            raise NoAnswer("Availity took the request but gave no reference.")
        _log.info("availity.service_review_submitted", status=answer.status_code)
        return self._follow(reply or {"id": reference}, reference)

    def status(self, *, route: str, reference: str) -> AuthorizationStatus:
        self._need()
        if not reference.strip():
            raise OutsideSystemError("There is no Availity reference to check.")
        review = self._get(reference.strip())
        return self._follow(review, reference.strip())
