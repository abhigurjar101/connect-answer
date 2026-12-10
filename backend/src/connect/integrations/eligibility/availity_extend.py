"""Availity Extend as an `EligibilitySource`: a second adapter beside `AvailitySource`.

Availity Extend is Availity's newer API. The older one (`availity_source.py`, proven live on
28 November 2026) stays the default and is not touched; this one is chosen with
`CONNECT_AVAILITY_API=extend`.

    POST {token_url}                       client credentials, form encoded, no scope (900 s)
    POST {base_url}/coverages              JSON; 202 with `identifier`
    GET  {base_url}/coverages/{identifier} while the coverage is in progress
    GET  {base_url}/payer-list             (`payerIdentifier=` narrows it)

Proven against Extend's sandbox on 8 December 2026 (mock data only; the token URL is from
Availity's public material and neither it nor the base URL is guessed here: both are
settings). What is NOT proven: the production base URL, production credentials and
enrolment for Extend, and the submitter id a payer may ask for.

The request is JSON. Required: `payerIdentifier`, `providerNpi`, `providerLastName`,
`memberIdentifier`, `patientLastName`, `patientFirstName`, `patientBirthDate`. Optional:
`asOfDate`, `serviceTypes[]`, `subscriberRelationshipCode`, `providerTaxIdentifier`,
`submitterIdentifier`, `providerType`, `placeOfServiceCode`.

An answer has the older answer's shape under other names: `identifier` (not `id`),
`memberIdentifier` (not `memberId`), a `payer` block with `payerIdentifier`,
`payerResponseName`, `payerResponseIdentifier` and `isThirdPartyAdministrator`,
`requestedServiceTypes` (plural) and `isUpdateYourRecordsRequired`. `classic_shape` renames
them, and the one reader of the older adapter (`reply_of`, unchanged) does the rest. An
inactive plan is status code 6 with no `planName`; the reader falls back to `description`.

A bad member id or a missing required field is HTTP 400 with `errors[{field, code}]`, not a
payer's AAA reject: `memberIdentifier` with `INVALID_FIELD_VALUE` is "the payer does not know
this member" (a payer rejection: not found); any other field is a rejection of the request,
named in neutral field names so a person is told what to fix. 401 and 403 are "not
connected"; 429 waits for the budget; 5xx and anything else unexpected is tried again later.

Nothing from an answer is logged (it holds patient data), nor any secret or URL; only status
codes, error codes and counts.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Callable, Mapping
from typing import Any, cast

import httpx
import structlog

from connect.integrations.eligibility.availity_source import (
    NAME,
    PRIMARY,
    neutral_field,
    reply_of,
)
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
    SourcePayer,
)

_log = structlog.get_logger()

__all__ = [
    "AvailityExtendSource",
    "classic_shape",
    "extend_payers_of",
    "https_only",
]

EXTEND_NAME = "availity-extend"
"""The source name of this adapter: its own payer list and payer rules in the platform payer
catalogue, apart from the older adapter's (`availity`). The call budget stays one, under
`NAME`, because both are the same Availity account."""

_TIMEOUT_SECONDS = 30.0
_TOKEN_MARGIN_SECONDS = 30.0
_DEFAULT_TOKEN_LIFE = 900.0
_PAGES = 100
_PAGE_SIZE = 50

TO_EXTEND: dict[str, str] = {
    "member_id": "memberIdentifier",
    "first_name": "patientFirstName",
    "last_name": "patientLastName",
    "birth_date": "patientBirthDate",
    "provider_npi": "providerNpi",
    "provider_name": "providerLastName",
    "provider_tax_id": "providerTaxIdentifier",
    "submitter_id": "submitterIdentifier",
    "service_date": "asOfDate",
    "subscriber_relationship": "subscriberRelationshipCode",
    "provider_type": "providerType",
    "place_of_service_code": "placeOfServiceCode",
}
"""Neutral name to Extend's request field. A neutral field Extend has no field for (gender,
group number, the subscriber's own details) is not sent: its published request does not
take them."""
FROM_EXTEND: dict[str, str] = {
    **{name.casefold(): neutral for neutral, name in TO_EXTEND.items()},
    "payeridentifier": "payer_id",
    "servicetypes": "service_type",
    "servicetypes[]": "service_type",
}
_MEMBER_NOT_FOUND = ("memberidentifier", "invalid_field_value")


def https_only(url: str) -> str:
    """The URL when it is an https one, else empty (the adapter then is not configured)."""
    found = url.strip().rstrip("/")
    return found if found.lower().startswith("https://") else ""


def _rows(value: object) -> list[Mapping[str, Any]]:
    if isinstance(value, Mapping):
        return [cast(Mapping[str, Any], value)]
    if not isinstance(value, list):
        return []
    return [
        cast(Mapping[str, Any], row) for row in cast(list[Any], value) if isinstance(row, Mapping)
    ]


def _body(answer: httpx.Response) -> Mapping[str, Any]:
    try:
        body = answer.json()
    except ValueError:
        return {}
    return cast(Mapping[str, Any], body) if isinstance(body, Mapping) else {}


def _text(value: object) -> str:
    return "" if value is None or isinstance(value, Mapping | list) else str(value).strip()


def _person(row: object) -> dict[str, Any]:
    found = dict(cast(Mapping[str, Any], row)) if isinstance(row, Mapping) else {}
    if "memberIdentifier" in found:
        found.setdefault("memberId", found["memberIdentifier"])
    if "isUpdateYourRecordsRequired" in found:
        found.setdefault("updateYourRecords", found["isUpdateYourRecordsRequired"])
    return found


def classic_shape(body: Mapping[str, Any]) -> dict[str, Any]:
    """An Extend coverage answer under the names the older adapter's reader knows. Nothing
    is removed and a name already in the older shape is never overwritten, so the answer's
    own raw text (kept apart) is whole."""
    found: dict[str, Any] = dict(body)
    if "identifier" in found:
        found.setdefault("id", found["identifier"])
    if "requestedServiceTypes" in found:
        found.setdefault("requestedServiceType", found["requestedServiceTypes"])
    for who in ("subscriber", "patient"):
        if who in found:
            found[who] = _person(found[who])
    if isinstance(found.get("payer"), Mapping):
        payer = dict(cast(Mapping[str, Any], found["payer"]))
        if "payerIdentifier" in payer:
            payer.setdefault("payerId", payer["payerIdentifier"])
        if "payerResponseName" in payer:
            payer.setdefault("responseName", payer["payerResponseName"])
        if "payerResponseIdentifier" in payer:
            payer.setdefault("responsePayerId", payer["payerResponseIdentifier"])
        if payer.get("isThirdPartyAdministrator") is True:
            # A name is not given, only that the answering payer is an administrator.
            payer.setdefault("thirdPartyAdministrator", "Yes")
        found["payer"] = payer
    plans: list[dict[str, Any]] = []
    for plan in _rows(found.get("plans")):
        mine = dict(plan)
        others: list[dict[str, Any]] = []
        for other in _rows(plan.get("additionalPayers")):
            row = dict(other)
            if "payerIdentifier" in row:
                row.setdefault("payerId", row["payerIdentifier"])
            if "memberIdentifier" in row:
                row.setdefault("memberId", row["memberIdentifier"])
            others.append(row)
        if others:
            mine["additionalPayers"] = others
        plans.append(mine)
    if plans:
        found["plans"] = plans
    return found


def extend_payers_of(body: Mapping[str, Any]) -> list[SourcePayer]:
    """The payer list: entries keyed `payerIdentifier`. A payer is reached for eligibility
    when one of its processing routes is an "Eligibility and Benefits Inquiry"; whether that
    route's `availability` (such as "Contract Required") lets us use it is not known, so it
    is not read as a refusal."""
    found: list[SourcePayer] = []
    for row in _rows(body.get("payers")):
        payer_id = _text(row.get("payerIdentifier") or row.get("shortName"))
        if not payer_id:
            continue
        name = _text(row.get("name") or row.get("displayName"))
        routes = _rows(row.get("processingRoutes"))
        eligibility: bool | None = None
        if routes:
            eligibility = any(
                "eligibility" in _text(route.get("transactionDescription")).casefold()
                for route in routes
            )
        found.append(SourcePayer(payer_id[:80], name[:200], eligibility))
    return found


def _problems(rows: list[Mapping[str, Any]]) -> tuple[FieldProblem, ...]:
    found: list[FieldProblem] = []
    for row in rows[:20]:
        name = _text(row.get("field"))
        neutral = FROM_EXTEND.get(name.casefold()) or (neutral_field(name) if name else "")
        found.append(FieldProblem(field=neutral, code=_text(row.get("code"))[:40]))
    return tuple(found)


def _member_unknown(rows: list[Mapping[str, Any]]) -> bool:
    return any(
        (_text(row.get("field")).casefold(), _text(row.get("code")).casefold()) == _MEMBER_NOT_FOUND
        for row in rows
    )


class _Counter:
    def __init__(self) -> None:
        self.calls = 0


class AvailityExtendSource:
    """Implements `EligibilitySource` with Availity Extend. One instance per process; the
    token is shared by every check it makes."""

    name = EXTEND_NAME

    def __init__(
        self,
        *,
        token_url: str,
        base_url: str,
        client_id: str,
        client_secret: str,
        service_type_rules: Mapping[str, str] | None = None,
        budget: CallBudget | None = None,
        client: httpx.AsyncClient | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._token_url = https_only(token_url)
        self._base_url = https_only(base_url)
        if (token_url.strip() and not self._token_url) or (base_url.strip() and not self._base_url):
            _log.warning("availity_extend.url_not_https")
        self._client_id = client_id.strip()
        self._secret = client_secret.strip()
        self._type_rules = {k.casefold(): v for k, v in (service_type_rules or {}).items()}
        self._budget = budget
        self._client = client
        self._clock = clock
        self._lock = asyncio.Lock()
        self._token = ""
        self._token_until = 0.0

    @property
    def configured(self) -> bool:
        return bool(self._token_url and self._base_url and self._client_id and self._secret)

    @property
    def _coverages(self) -> str:
        return f"{self._base_url}/coverages"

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
            _log.info("availity_extend.limited", status=429)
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
                },
            )
            if answer.status_code in (400, 401, 403):
                _log.warning("availity_extend.token_refused", status=answer.status_code)
                raise NotConnected("Availity refused our credentials")
            if answer.status_code != 200:
                raise OutsideSystemError(f"Availity sign-in failed ({answer.status_code}).")
            body = _body(answer)
            token = _text(body.get("access_token"))
            if not token:
                raise OutsideSystemError("Availity sign-in returned no token.")
            try:
                lives = float(body.get("expires_in") or _DEFAULT_TOKEN_LIFE)
            except TypeError, ValueError:
                lives = _DEFAULT_TOKEN_LIFE
            self._token = token
            self._token_until = self._clock() + max(0.0, lives - _TOKEN_MARGIN_SECONDS)
            return token

    async def _call(
        self, counter: _Counter, method: str, url: str, **options: Any
    ) -> httpx.Response:
        if not self.configured:
            raise NotConnected("Eligibility is not connected yet")

        async def attempt(*, fresh: bool) -> httpx.Response:
            headers = {
                "Authorization": f"Bearer {await self._access(counter, fresh=fresh)}",
                "Accept": "application/json",
            }
            return await self._once(counter, method, url, headers=headers, **options)

        answer = await attempt(fresh=False)
        answer = await attempt(fresh=True) if answer.status_code == 401 else answer
        if answer.status_code in (401, 403):
            raise NotConnected("Availity would not let us check coverage")
        return answer

    def _request(self, ask: CoverageAsk) -> dict[str, Any]:
        body: dict[str, Any] = {"payerIdentifier": ask.payer_id}
        for name, value in ask.fields.items():
            extend = TO_EXTEND.get(name)
            if not value or extend is None:
                continue
            body[extend] = value[:10] if name == "service_date" else value
        types = list(ask.service_types)
        if self._type_rules.get(ask.payer_id.casefold()) == PRIMARY:
            # A payer that refuses several service types at once: only the first (primary).
            types = types[:1]
        body["serviceTypes"] = types
        return body

    def _answered(self, answer: httpx.Response, counter: _Counter) -> CoverageReply:
        if answer.status_code == 400:
            rows = _rows(_body(answer).get("errors"))
            problems = _problems(rows)
            _log.warning(
                "availity_extend.refused",
                status=400,
                codes=",".join(p.code for p in problems if p.code)[:100],
            )
            # The payer not knowing the member is a payer's answer (another payer may know
            # them); every other field is a request error for a person to correct.
            return CoverageReply(
                "rejected",
                problems=problems,
                rejected_by="payer" if _member_unknown(rows) else "request",
                calls=counter.calls,
            )
        if answer.status_code == 404:
            return CoverageReply("payer_error", status_code="404", calls=counter.calls)
        if answer.status_code not in (200, 201, 202):
            return CoverageReply(
                "communication_error", status_code=str(answer.status_code), calls=counter.calls
            )
        original = _body(answer)
        reply = reply_of(classic_shape(original), counter.calls)
        # The raw answer is kept as Extend sent it.
        reply = CoverageReply(
            reply.state,
            reference=reply.reference,
            status_code=reply.status_code,
            document=reply.document,
            eta=reply.eta,
            expires=reply.expires,
            raw=json.dumps(original, sort_keys=True),
            problems=reply.problems,
            rejected_by=reply.rejected_by,
            calls=reply.calls,
        )
        if reply.state != "complete":
            _log.info("availity_extend.coverage", state=reply.state, status_code=reply.status_code)
        return reply

    async def start(self, ask: CoverageAsk) -> CoverageReply:
        counter = _Counter()
        answer = await self._call(counter, "POST", self._coverages, json=self._request(ask))
        return self._answered(answer, counter)

    async def poll(self, reference: str, ask: CoverageAsk) -> CoverageReply:
        counter = _Counter()
        answer = await self._call(counter, "GET", f"{self._coverages}/{reference}")
        return self._answered(answer, counter)

    async def cancel(self, reference: str) -> int:
        """Extend's published API has no withdrawal: the coverage is left to expire."""
        return 0

    async def payers(self) -> PayerListing:
        counter = _Counter()
        found: list[SourcePayer] = []
        offset = 0
        for _ in range(_PAGES):
            answer = await self._call(
                counter,
                "GET",
                f"{self._base_url}/payer-list",
                params={"offset": offset, "limit": _PAGE_SIZE},
            )
            if answer.status_code != 200:
                raise OutsideSystemError(f"Availity's payer list failed ({answer.status_code}).")
            body = _body(answer)
            page = extend_payers_of(body)
            found.extend(page)
            try:
                total = int(body.get("totalCount") or 0)
            except TypeError, ValueError:
                total = 0
            offset += len(_rows(body.get("payers")))
            if not page or offset >= total:
                break
        return PayerListing(tuple(found), calls=counter.calls)

    async def payer_rules(self, payer_id: str) -> PayerRulesAnswer:
        """Extend has no configurations endpoint we know of: no rules, no call made."""
        return PayerRulesAnswer(None, calls=0)
