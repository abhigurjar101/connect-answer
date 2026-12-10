"""Digidms as a second `EligibilitySource`, for a client that checks coverage through it.

Needs the owner's account: nothing here has been tried against Digidms yet. Digidms
publishes its API to account holders only; the field names below are the ones its API
uses (as the existing product's integration sends and reads them, taken as behaviour, no
code). The sign-in grant and the token answer are assumed OAuth-shaped. Confirm both with
the first account and adjust the readers below, not coverage.

    POST {token_url}     form encoded `username`, `password`, `grant_type=password`;
                         answers `access_token`, `token_type`, `expires_in`
    POST {check_url}     JSON list of requests, bearer token; answers a list of results

A request, one per check:

    {"ExternalRequestId": our check key,
     "Patient": {"Demographics": {"FirstName", "LastName", "Birthdate", "Gender"}},
     "Provider": {"NPI", "EIN", "Demographic": {"LastName"}, "TypeQualifier": "2"},
     "Subscriber": {"MemberID", "PayerID", "GroupID", "SubscriberRelationship",
                    "SubscriberDemographic": {"FirstName", "LastName", "Birthdate"}},
     "Options": {"EligibilityDate", "ServiceTypeCode": [codes]}}

A result: `ExternalRequestId`, `InternalRequestId`, `Status`, `Errors[]` ({Section, Code,
Description, FollowUpAction}) and `Data` with the dependent and subscriber, plan and
eligibility dates, `ActiveCoverage`, `InsuTypeDescription` and `Eligibilities[]`: one X12
EB line each, with `BenefitInfo` (EB01: 1 active, 6 inactive, A co-insurance, B co-payment,
C deductible, G out of pocket, F limitation, I non-covered, D description),
`CoverageLevel`, `ServiceTypeCode(s)`, `InsuranceType`, `TimePeriodCode`, `Amount`,
`Percentage`, `Quantity`, `AuthorizationRequired`, `InPlanNetwork` and `Message[]`.

The answer comes back at once: there is no polling and nothing to withdraw. Digidms keeps
no payer list or per-payer rules through this API, so both answer empty and coverage uses
its own payer list. Every call takes one from the `CallBudget`. Nothing from an answer is
logged; only status codes and counts. Not set up (no address or credentials): not used.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable, Mapping
from typing import Any, cast

import httpx
import structlog

from connect.integrations.ports import (
    CallBudget,
    CoverageAsk,
    CoverageReply,
    FieldProblem,
    NoAnswer,
    NotConnected,
    OutsideSystemError,
    OverBudget,
    PayerListing,
    PayerRulesAnswer,
)

_log = structlog.get_logger()

NAME = "digidms"
_TIMEOUT_SECONDS = 45.0
_TOKEN_MARGIN_SECONDS = 30.0

GROUPS: dict[str, str] = {
    "1": "status",
    "6": "status",
    "A": "coinsurance",
    "B": "copay",
    "C": "deductible",
    "G": "out_of_pocket",
    "F": "limitation",
    "I": "non_covered",
    "D": "description",
}
"""X12 EB01 to the neutral entry group. Other codes are kept as a description."""
NETWORKS: dict[str, str] = {"Y": "in", "N": "out", "W": "not_applicable"}
LEVELS: dict[str, str] = {"IND": "individual", "FAM": "family"}
REMAINING_PERIODS = frozenset({"29"})
"""X12 time period 29 (remaining): the amount is what is left."""
MEMBER_NOT_FOUND = frozenset({"58", "64", "65", "67", "71", "72", "73", "75", "76"})
"""X12 AAA codes that say the payer does not know the member as sent."""
PAYER_DOWN = frozenset({"42", "80"})


def _text(value: object) -> str:
    return "" if value is None else str(value).strip()


def _day(value: object) -> str:
    """An ISO day from Digidms's date-times; empty when not given."""
    text = _text(value)
    return text[:10] if len(text) >= 10 else ""


def _yes_no(value: object) -> bool | None:
    text = _text(value).upper()
    return True if text in ("Y", "YES", "TRUE") else False if text in ("N", "NO", "FALSE") else None


def _list(value: object) -> list[Any]:
    return cast(list[Any], value) if isinstance(value, list) else []


def _map(value: object) -> Mapping[str, Any]:
    return cast(Mapping[str, Any], value) if isinstance(value, Mapping) else {}


def request_of(ask: CoverageAsk) -> dict[str, Any]:
    """One Digidms request from a neutral ask. Empty values are left out."""
    fields = ask.fields

    def given(**values: str) -> dict[str, str]:
        return {key: value for key, value in values.items() if value}

    subscriber = given(
        MemberID=fields.get("subscriber_member_id", "") or fields.get("member_id", ""),
        PayerID=ask.payer_id,
        GroupID=fields.get("group_number", ""),
        SubscriberRelationship=fields.get("subscriber_relationship", ""),
    )
    holder = given(
        FirstName=fields.get("subscriber_first_name", ""),
        LastName=fields.get("subscriber_last_name", ""),
        Birthdate=fields.get("subscriber_birth_date", ""),
    )
    body: dict[str, Any] = {
        "ExternalRequestId": ask.key,
        "Patient": {
            "Demographics": given(
                FirstName=fields.get("first_name", ""),
                LastName=fields.get("last_name", ""),
                Birthdate=fields.get("birth_date", ""),
                Gender=fields.get("gender", ""),
            )
        },
        "Provider": {
            **given(NPI=fields.get("provider_npi", ""), EIN=fields.get("provider_tax_id", "")),
            "TypeQualifier": "2",
            "Demographic": given(LastName=fields.get("provider_name", "")),
        },
        "Subscriber": {**subscriber, **({"SubscriberDemographic": holder} if holder else {})},
        "Options": {
            **given(EligibilityDate=fields.get("service_date", "")),
            "ServiceTypeCode": list(ask.service_types),
        },
    }
    return body


def _entry(line: Mapping[str, Any], where: str) -> dict[str, Any]:
    code = _text(line.get("BenefitInfo")).upper()
    percent = _text(line.get("Percentage"))
    amount = percent or _text(line.get("Amount"))
    period = _text(line.get("TimePeriodCode"))
    remaining = period in REMAINING_PERIODS
    notes = [_text(note) for note in _list(line.get("Message")) if _text(note)]
    authorization = _yes_no(line.get("AuthorizationRequired"))
    return {
        "where": where,
        "group": GROUPS.get(code, "description"),
        "network": NETWORKS.get(_text(line.get("InPlanNetwork")).upper(), "none"),
        "amount": "" if remaining else amount,
        "units": "Percent" if percent else ("USD" if amount else ""),
        "amount_period": _text(line.get("TimePeriod")),
        "amount_period_code": period,
        "remaining": _text(line.get("Amount")) if remaining else "",
        "level": LEVELS.get(_text(line.get("CoverageLevel")).upper(), ""),
        "level_code": _text(line.get("CoverageLevel")),
        "quantity": _text(line.get("Quantity")),
        "quantity_qualifier": _text(line.get("QuantityUnit")),
        "authorization_required": authorization,
        "authorization_unknown": authorization is None,
        "insurance_type_code": _text(line.get("InsuranceType")),
        "description": _text(line.get("PlanCoverage")),
        "status": "Active Coverage" if code == "1" else "Inactive" if code == "6" else "",
        "status_code": code if code in ("1", "6") else "",
        "notes": notes,
        "contacts": [],
    }


def _types(line: Mapping[str, Any]) -> list[str]:
    codes = [_text(code) for code in _list(line.get("ServiceTypeCodes")) if _text(code)]
    single = _text(line.get("ServiceTypeCode"))
    return codes or ([single] if single else ["30"])


def document_of(result: Mapping[str, Any], ask: CoverageAsk) -> dict[str, Any]:
    """The neutral coverage document from one Digidms result, each part saying where it
    was read. A field not known here stays in the raw answer only."""
    data = _map(result.get("Data"))
    dependent = _map(_map(data.get("Dependent")).get("Demographics"))
    subscriber = _map(data.get("Subscriber"))
    holder = _map(subscriber.get("SubscriberDemographic"))
    benefits: dict[str, dict[str, Any]] = {}
    plan_status, plan_code = "", ""
    for index, line in enumerate(_list(data.get("Eligibilities"))):
        line = _map(line)
        where = f"Data.Eligibilities[{index}]"
        entry = _entry(line, where)
        if entry["status_code"] and not plan_code:
            plan_status, plan_code = entry["status"], entry["status_code"]
        for code in _types(line):
            benefit = benefits.setdefault(
                code,
                {
                    "where": where,
                    "name": _text(line.get("ServiceType")),
                    "service_type": code,
                    "status": "",
                    "status_code": "",
                    "contacts": [],
                    "notes": [],
                    "entries": [],
                },
            )
            if entry["group"] == "status" and not benefit["status_code"]:
                benefit["status"], benefit["status_code"] = entry["status"], entry["status_code"]
            benefit["entries"].append(entry)
    active = _yes_no(data.get("ActiveCoverage"))
    if not plan_code and active is not None:
        plan_status, plan_code = ("Active Coverage", "1") if active else ("Inactive", "6")
    person = dependent or holder
    return {
        "reference": _text(result.get("InternalRequestId"))
        or _text(result.get("ExternalRequestId")),
        "status_code": _text(result.get("Status")),
        "as_of": _day(data.get("EligibilityRequestedFor")) or ask.fields.get("service_date", ""),
        "requested_service_types": [{"code": code, "name": ""} for code in ask.service_types],
        "payer": {
            "where": "Data.Subscriber",
            "name": _text(subscriber.get("PayerName")),
            "payer_id": ask.payer_id,
            "response_name": _text(subscriber.get("PayerName")),
            "response_payer_id": _text(subscriber.get("PayerID")),
            "third_party_administrator": "",
        },
        "subscriber": {
            "where": "Data.Subscriber",
            "first_name": _text(holder.get("FirstName")),
            "middle_name": _text(holder.get("MiddleName")),
            "last_name": _text(holder.get("LastName")),
            "member_id": _text(subscriber.get("MemberID")),
            "gender": _text(holder.get("Gender")),
            "birth_date": _day(holder.get("Birthdate")),
        },
        "patient": {
            "where": "Data.Dependent" if dependent else "Data.Subscriber",
            "first_name": _text(person.get("FirstName")),
            "middle_name": _text(person.get("MiddleName")),
            "last_name": _text(person.get("LastName")),
            "member_id": _text(subscriber.get("MemberID")),
            "gender": _text(person.get("Gender")),
            "birth_date": _day(person.get("Birthdate")),
            "relationship": "",
            "relationship_code": "18" if not dependent else "",
            "update_your_records": False,
        },
        "supplemental": {"eligible_for_cob": None, "out_of_area": None, "flags": []},
        "plans": [
            {
                "where": "Data",
                "status": plan_status,
                "status_code": plan_code,
                "group_number": _text(subscriber.get("GroupID")),
                "group_name": _text(subscriber.get("GroupName")),
                "plan_number": "",
                "plan_name": _text(data.get("PlanCoverageDescription")),
                "insurance_type": _text(data.get("InsuTypeDescription")),
                "insurance_type_code": _text(subscriber.get("InsuranceType")),
                "dates": {
                    "coverage_start": "",
                    "coverage_end": "",
                    "policy_effective": "",
                    "policy_expiration": "",
                    "plan_start": _day(data.get("PlanEffectiveDate")),
                    "plan_end": _day(data.get("PlanExpiryDate")),
                    "eligibility_start": _day(data.get("EligibilityBeginDate")),
                    "eligibility_end": _day(data.get("EligibilityEndDate")),
                },
                "additional_payers": [],
                "contacts": [],
                "notes": [],
                "benefits": list(benefits.values()),
            }
        ]
        if data
        else [],
    }


def reply_of(result: Mapping[str, Any], ask: CoverageAsk, *, raw: str, calls: int) -> CoverageReply:
    """The neutral reply from one Digidms result. Errors with no data are a rejection: by
    the payer when its code says the member is unknown or the payer is down, else the
    request."""
    errors = [_map(error) for error in _list(result.get("Errors"))]
    errors += [_map(error) for error in _list(_map(result.get("Data")).get("Errors"))]
    codes = [_text(error.get("Code")) for error in errors if _text(error.get("Code"))]
    status = _text(result.get("Status"))
    data = _map(result.get("Data"))
    reference = _text(result.get("InternalRequestId")) or _text(result.get("ExternalRequestId"))
    if codes and any(code in PAYER_DOWN for code in codes):
        return CoverageReply("payer_error", reference, status, raw=raw, calls=calls)
    if codes and not _list(data.get("Eligibilities")):
        problems = tuple(
            FieldProblem(_text(error.get("Section")) or "request", _text(error.get("Code")))
            for error in errors
        )
        by = "payer" if any(code in MEMBER_NOT_FOUND for code in codes) else "request"
        return CoverageReply(
            "rejected", reference, status, raw=raw, problems=problems, rejected_by=by, calls=calls
        )
    return CoverageReply(
        "complete", reference, status, document=document_of(result, ask), raw=raw, calls=calls
    )


class DigidmsSource:
    """Digidms checks through its API. One token, kept until it expires, shared by every
    check this source makes."""

    name = NAME

    def __init__(
        self,
        *,
        token_url: str,
        check_url: str,
        username: str,
        password: str,
        budget: CallBudget | None = None,
        client: httpx.AsyncClient | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._token_url = token_url.strip()
        self._check_url = check_url.strip()
        self._username = username.strip()
        self._password = password.strip()
        self._budget = budget
        self._client = client
        self._clock = clock
        self._lock = asyncio.Lock()
        self._token = ""
        self._token_until = 0.0

    @property
    def configured(self) -> bool:
        return bool(self._token_url and self._check_url and self._username and self._password)

    async def _once(
        self, calls: list[int], method: str, url: str, **options: Any
    ) -> httpx.Response:
        if self._budget is not None and not await self._budget.take(NAME):
            raise OverBudget(
                "Digidms's call budget is used for now. The check waits.", calls=calls[0]
            )
        calls[0] += 1
        try:
            if self._client is not None:
                return await self._client.request(method, url, timeout=_TIMEOUT_SECONDS, **options)
            async with httpx.AsyncClient() as client:
                return await client.request(method, url, timeout=_TIMEOUT_SECONDS, **options)
        except httpx.TimeoutException as exc:
            raise NoAnswer("Digidms did not answer in time.") from exc
        except httpx.HTTPError as exc:
            raise OutsideSystemError("Digidms could not be reached.") from exc

    async def _access(self, calls: list[int], *, fresh: bool) -> str:
        async with self._lock:
            if self._token and not fresh and self._clock() < self._token_until:
                return self._token
            answer = await self._once(
                calls,
                "POST",
                self._token_url,
                data={
                    "grant_type": "password",
                    "username": self._username,
                    "password": self._password,
                },
            )
            if answer.status_code in (400, 401, 403):
                _log.warning("digidms.token_refused", status=answer.status_code)
                raise NotConnected("Digidms refused our credentials")
            if answer.status_code != 200:
                raise OutsideSystemError(f"Digidms sign-in failed ({answer.status_code}).")
            body = _body(answer)
            token = _text(_map(body).get("access_token"))
            if not token:
                raise OutsideSystemError("Digidms sign-in returned no token.")
            try:
                lives = float(_map(body).get("expires_in") or 300)
            except TypeError, ValueError:
                lives = 300.0
            self._token = token
            self._token_until = self._clock() + max(0.0, lives - _TOKEN_MARGIN_SECONDS)
            return token

    async def start(self, ask: CoverageAsk) -> CoverageReply:
        if not self.configured:
            raise NotConnected("Digidms is not set up")
        calls = [0]

        async def send(*, fresh: bool) -> httpx.Response:
            token = await self._access(calls, fresh=fresh)
            return await self._once(
                calls,
                "POST",
                self._check_url,
                json=[request_of(ask)],
                headers={"Authorization": f"Bearer {token}"},
            )

        answer = await send(fresh=False)
        answer = await send(fresh=True) if answer.status_code == 401 else answer
        if answer.status_code in (401, 403):
            raise NotConnected("Digidms would not let us check coverage")
        if answer.status_code == 429:
            raise OverBudget("Digidms's call limit is reached. The check waits.", calls=calls[0])
        if answer.status_code >= 500:
            _log.info("digidms.unavailable", status=answer.status_code)
            return CoverageReply("communication_error", calls=calls[0])
        if answer.status_code >= 400:
            _log.info("digidms.refused", status=answer.status_code)
            return CoverageReply("rejected", rejected_by="request", calls=calls[0])
        body = _body(answer)
        results = [_map(item) for item in _list(body)] if isinstance(body, list) else [_map(body)]
        mine = next(
            (r for r in results if _text(r.get("ExternalRequestId")) == ask.key),
            results[0] if results else {},
        )
        _log.info("digidms.answered", status=_text(mine.get("Status")), calls=calls[0])
        return reply_of(mine, ask, raw=answer.text, calls=calls[0])

    async def poll(self, reference: str, ask: CoverageAsk) -> CoverageReply:
        """Digidms answers at once; a check that lost its answer asks again."""
        return await self.start(ask)

    async def cancel(self, reference: str) -> int:
        return 0

    async def payers(self) -> PayerListing:
        return PayerListing(())

    async def payer_rules(self, payer_id: str) -> PayerRulesAnswer:
        return PayerRulesAnswer(None)


def _body(answer: httpx.Response) -> Any:
    try:
        return answer.json()
    except ValueError as exc:
        raise OutsideSystemError("Digidms answered with something that is not JSON.") from exc
