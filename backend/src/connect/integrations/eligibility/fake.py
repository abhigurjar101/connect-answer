"""A local stand-in for an eligibility provider. No vendor, no network call, no credential:
every answer is made up here, in the real structure of an Availity coverages answer, and read
by the Availity adapter's own parser, so every path of a check can be seen on a developer's
machine with synthetic members.

The answer is chosen by a deterministic key, the member id: an id that names a scenario
(`SYN-NETWORK-1`, `SYN-SPOUSE-2`) gets it; any other id gets one by its hash, the same every
time. Scenarios:

| Scenario | What comes back |
|---|---|
| `nosplit` | No network split: totals and what is left in two buckets; a year-to-date amount |
| `network` | In and out of network; three equipment lines; notes tell them apart; a vendor |
| `supplement` | A Medicare supplement plan: Medicare pays first |
| `spouse` | The patient is the subscriber's spouse; the subscriber is another person |
| `nocob` | An additional-payer entry whose only note says there is no other coverage |
| `other` | Another payer named as other coverage |
| `replacing` | A Medicare Advantage plan named that replaces the payer asked |
| `progress` | In progress first, with when to look again; the no-split answer on the next look |
| `payererror` | The payer could not be reached (tried again later) |
| `inactive` | The member is known; the plan is inactive and ended |
| `missing` | Rejected as a bad request: the group number is missing |

`active` stands for `nosplit` and `auth` for `network`. Payers: `FAKE01` to `FAKE03` are
reached; `FAKE03` requires the group number; `FAKE09` is not reached for eligibility. Every
person, payer, vendor and number is invented. Every answer is marked simulated.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

from connect.integrations.eligibility.availity_source import reply_of
from connect.integrations.ports import (
    CallBudget,
    CoverageAsk,
    CoverageReply,
    OverBudget,
    PayerField,
    PayerListing,
    PayerRules,
    PayerRulesAnswer,
    SourcePayer,
)

NAME = "fake"
SCENARIOS: tuple[str, ...] = (
    "nosplit",
    "network",
    "supplement",
    "spouse",
    "nocob",
    "other",
    "replacing",
    "progress",
    "payererror",
    "inactive",
    "missing",
)
ALIASES: dict[str, str] = {"active": "nosplit", "auth": "network"}
PAYERS: tuple[SourcePayer, ...] = (
    SourcePayer("FAKE01", "Example Health Plan", True),
    SourcePayer("FAKE02", "Example Secondary Mutual", True),
    SourcePayer("FAKE03", "Example Community Plan", True),
    SourcePayer("FAKE09", "Unreachable Example Mutual", False),
)
_BASE_FIELDS: tuple[PayerField, ...] = (
    PayerField("member_id", required=True, label="Member ID", max_length=40),
    PayerField("last_name", required=True, label="Patient last name", max_length=60),
    PayerField("first_name", required=True, label="Patient first name", max_length=35),
    PayerField(
        "birth_date", required=True, label="Patient date of birth", pattern=r"^\d{4}-\d{2}-\d{2}$"
    ),
    PayerField("provider_npi", required=True, label="Provider NPI", pattern=r"^\d{10}$"),
)
VENDOR_PHONE = "555-0142"
PAYER_PHONE = "555-0100"


def scenario_of(member_id: str) -> str:
    """The scenario for a member id: named in it, else by its hash."""
    words = member_id.upper().replace("_", "-")
    for name in (*SCENARIOS, *ALIASES):
        if f"-{name.upper()}" in words:
            return ALIASES.get(name, name)
    number = int(hashlib.sha256(member_id.encode()).hexdigest()[:8], 16)
    return SCENARIOS[number % len(SCENARIOS)]


# ---- answers in the real structure ---------------------------------------------------------


def _entry(**fields: Any) -> dict[str, Any]:
    return {k: v for k, v in fields.items() if v is not None}


def _bucket(**buckets: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    return buckets


def _people(ask: CoverageAsk, scenario: str) -> tuple[dict[str, Any], dict[str, Any]]:
    f = ask.fields
    patient: dict[str, Any] = {
        "firstName": f.get("first_name", "").upper(),
        "lastName": f.get("last_name", "").upper(),
        "birthDate": f.get("birth_date", ""),
        "memberId": f.get("member_id", ""),
        "gender": "Unknown",
        "genderCode": "U",
        "subscriberRelationship": "Self",
        "subscriberRelationshipCode": "18",
        "updateYourRecords": False,
        "address": {
            "line1": "1 Example Way",
            "city": "Sampletown",
            "state": "Example State",
            "stateCode": "EX",
            "zipCode": "00000",
        },
    }
    subscriber = {k: v for k, v in patient.items() if not k.startswith("subscriber")}
    subscriber.pop("updateYourRecords", None)
    if scenario == "spouse":
        patient["subscriberRelationship"] = "Spouse"
        patient["subscriberRelationshipCode"] = "01"
        subscriber = {
            "firstName": "ALEX",
            "lastName": "EXAMPLESON",
            "birthDate": "1968-02-02",
            "memberId": f.get("member_id", ""),
            "gender": "Unknown",
            "genderCode": "U",
        }
    return patient, subscriber


def _plan_benefit(split: bool) -> dict[str, Any]:
    """Service type 30: the plan's deductible and out-of-pocket."""
    if not split:
        # No network split: totals under notApplicableNetwork, what is left under noNetwork.
        deductibles = _bucket(
            notApplicableNetwork=[
                _entry(
                    amount="1500",
                    units="USD",
                    amountTimePeriod="Calendar Year",
                    amountTimePeriodCode="23",
                    level="Individual",
                    levelCode="IND",
                ),
                _entry(
                    amount="3000",
                    units="USD",
                    amountTimePeriod="Calendar Year",
                    amountTimePeriodCode="23",
                    level="Family",
                    levelCode="FAM",
                ),
                _entry(
                    amount="1100",
                    units="USD",
                    amountTimePeriod="Year to Date",
                    amountTimePeriodCode="24",
                    level="Individual",
                    levelCode="IND",
                ),
            ],
            noNetwork=[
                _entry(
                    amount="400",
                    units="USD",
                    amountTimePeriod="Remaining",
                    amountTimePeriodCode="29",
                    level="Individual",
                    levelCode="IND",
                ),
                _entry(
                    amount="2500",
                    units="USD",
                    amountTimePeriod="Remaining",
                    amountTimePeriodCode="29",
                    level="Family",
                    levelCode="FAM",
                ),
            ],
        )
        out_of_pocket = _bucket(
            notApplicableNetwork=[
                _entry(
                    amount="5000",
                    units="USD",
                    amountTimePeriod="Calendar Year",
                    amountTimePeriodCode="23",
                    level="Individual",
                    levelCode="IND",
                ),
            ],
            noNetwork=[
                _entry(
                    amount="3200",
                    units="USD",
                    amountTimePeriod="Remaining",
                    amountTimePeriodCode="29",
                    level="Individual",
                    levelCode="IND",
                ),
            ],
        )
    else:
        deductibles = _bucket(
            inNetwork=[
                _entry(
                    total="1000",
                    remaining="250",
                    totalTimePeriod="Calendar Year",
                    level="Individual",
                    levelCode="IND",
                    units="USD",
                ),
                _entry(
                    total="2000",
                    remaining="1250",
                    totalTimePeriod="Calendar Year",
                    level="Family",
                    levelCode="FAM",
                    units="USD",
                ),
            ],
            outOfNetwork=[
                _entry(
                    total="3000",
                    remaining="3000",
                    totalTimePeriod="Calendar Year",
                    level="Individual",
                    levelCode="IND",
                    units="USD",
                ),
            ],
        )
        out_of_pocket = _bucket(
            inNetwork=[
                _entry(
                    total="4000", remaining="2600", level="Individual", levelCode="IND", units="USD"
                ),
            ],
            outOfNetwork=[
                _entry(
                    total="8000", remaining="8000", level="Individual", levelCode="IND", units="USD"
                ),
            ],
        )
    return {
        "name": "Health Benefit Plan Coverage",
        "type": "30",
        "status": "Active Coverage",
        "statusCode": "1",
        "amounts": {"deductibles": deductibles, "outOfPocket": out_of_pocket},
    }


def _status(code: str, buckets: tuple[str, ...]) -> dict[str, Any]:
    return {bucket: [_entry(status="Active Coverage", statusCode=code)] for bucket in buckets}


def _equipment(split: bool) -> list[dict[str, Any]]:
    buckets = ("inNetwork", "outOfNetwork") if split else ("notApplicableNetwork",)
    if not split:
        dme_amounts = {
            "coInsurance": _bucket(
                notApplicableNetwork=[
                    _entry(
                        amount=".2",
                        units="Percent",
                        authorizationRequired=False,
                        payerNotes=["AFTER DEDUCTIBLE"],
                    ),
                ]
            ),
            "coPayment": _bucket(notApplicableNetwork=[_entry(amount="0", units="USD")]),
        }
    else:
        dme_amounts = {
            "coInsurance": _bucket(
                inNetwork=[
                    _entry(
                        amount="0",
                        units="Percent",
                        authorizationRequired=False,
                        payerNotes=["DIABETIC SUPPLIES AND GLUCOSE MONITORS"],
                    ),
                    _entry(
                        amount=".3",
                        units="Percent",
                        authorizationRequired=True,
                        payerNotes=[
                            "MOTORIZED WHEELCHAIRS AND POWER OPERATED VEHICLES",
                            "AUTHORIZATION REQUIRED VIA EXAMPLE MOBILITY REVIEW",
                        ],
                        contacts=[
                            {
                                "type": "Vendor",
                                "typeCode": "VN",
                                "name": "Example Mobility Review",
                                "contactInformation": [{"phone": VENDOR_PHONE}],
                            }
                        ],
                    ),
                    _entry(
                        amount=".2",
                        units="Percent",
                        authorizationRequired=False,
                        payerNotes=["ALL OTHER DME", "AFTER DEDUCTIBLE"],
                    ),
                ],
                outOfNetwork=[
                    _entry(
                        amount=".4",
                        units="Percent",
                        authorizationRequiredUnknown=True,
                        payerNotes=["AFTER DEDUCTIBLE"],
                    ),
                ],
            ),
        }
    return [
        {
            "name": "Durable Medical Equipment",
            "type": "DM",
            "status": "Active Coverage",
            "statusCode": "1",
            "statusDetails": _status("1", buckets),
            "amounts": dme_amounts,
        },
        {
            "name": "Durable Medical Equipment Purchase",
            "type": "12",
            "statusDetails": _status("1", buckets),
        },
        {
            "name": "Durable Medical Equipment Rental",
            "type": "18",
            "statusDetails": _status("1", buckets),
        },
    ]


def coverage_body(
    ask: CoverageAsk, scenario: str, reference: str, now: datetime | None = None
) -> dict[str, Any]:
    """A complete synthetic answer in the real structure."""
    patient, subscriber = _people(ask, scenario)
    split = scenario == "network"
    plan: dict[str, Any] = {
        "status": "Active Coverage",
        "statusCode": "1",
        "groupNumber": "GRP-SYN-100",
        "groupName": "Example Employer Group",
        "planName": "Example Health Plan Blue PPO" if split else "Example Health Plan Choice",
        "insuranceType": "Preferred Provider Organization (PPO)",
        "insuranceTypeCode": "PR",
        "coverageStartDate": "2026-01-01T00:00:00.000+00:00",
        "coverageEndDate": "9999-12-31T00:00:00.000+00:00",
        "planStartDate": "2026-01-01T00:00:00.000+00:00",
        "eligibilityStartDate": "2025-01-01T00:00:00.000+00:00",
        "contacts": [
            {
                "type": "Payer",
                "typeCode": "PR",
                "name": "Example Health Plan Member Services",
                "contactInformation": [{"phone": PAYER_PHONE, "url": "https://example.test"}],
            }
        ],
        "payerNotes": [
            {
                "type": "Disclaimer",
                "typeCode": "P",
                "message": "SYNTHETIC ANSWER FROM THE LOCAL STAND-IN.",
            }
        ],
        "benefits": [_plan_benefit(split), *_equipment(split)],
    }
    supplemental: dict[str, Any] = {
        "eligibleForCOB": False,
        "outOfArea": False,
        "professionalPatientCostEstimator": False,
    }
    if scenario == "supplement":
        plan |= {
            "planName": "Example Medigap Plan G",
            "insuranceType": "Supplemental Policy",
            "insuranceTypeCode": "SP",
        }
    if scenario == "inactive":
        plan |= {
            "status": "Inactive",
            "statusCode": "6",
            "planName": "Example Health Plan Silver",
            "coverageEndDate": "2026-06-30T00:00:00.000+00:00",
            "benefits": [],
        }
    if scenario == "nocob":
        plan["additionalPayers"] = [
            {"lastUpdateDate": "2026-03-01", "payerNotes": ["MEMBER CONFIRMED NO OTHER COVERAGE"]}
        ]
    if scenario == "other":
        supplemental["eligibleForCOB"] = True
        plan["additionalPayers"] = [
            {
                "name": "Example Secondary Mutual",
                "payerId": "FAKE02",
                "insuranceType": "Commercial",
                "lastUpdateDate": "2026-03-01",
            }
        ]
    if scenario == "replacing":
        plan["additionalPayers"] = [
            {
                "name": "Example Advantage Plan",
                "payerId": "FAKE03",
                "insuranceType": "HMO Medicare Risk",
                "insuranceTypeCode": "HN",
            }
        ]
    now = now or datetime.now(UTC)
    return {
        "id": reference,
        "customerId": "000000",
        "controlNumber": "000000001",
        "status": "Complete",
        "statusCode": "4",
        "createdDate": now.isoformat(),
        "updatedDate": now.isoformat(),
        "expirationDate": (now + timedelta(hours=24)).isoformat(),
        "asOfDate": f"{ask.fields.get('service_date', now.date().isoformat())}T00:00:00.000+00:00",
        "requestedServiceType": [{"code": c, "value": c} for c in ask.service_types],
        "subscriber": subscriber,
        "patient": patient,
        "payer": {
            "name": "Example Health Plan",
            "payerId": ask.payer_id,
            "responseName": "Example Health Plan",
            "responsePayerId": ask.payer_id,
        },
        "requestingProvider": {
            "lastName": "EXAMPLE SUPPLY",
            "npi": ask.fields.get("provider_npi", ""),
        },
        "plans": [plan],
        "supplementalInformation": supplemental,
        "hasHRAInformation": False,
        "simulatedScenario": scenario,
    }


def _simulated(reply: CoverageReply) -> CoverageReply:
    return replace(reply, simulated=True)


class FakeEligibilitySource:
    """Implements `EligibilitySource`. Each call takes one from the budget, as a real
    provider's would, so queueing can be seen too."""

    name = NAME

    def __init__(
        self,
        budget: CallBudget | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._budget = budget
        self._clock = clock
        self.calls = 0

    @property
    def configured(self) -> bool:
        return True

    async def _take(self) -> None:
        if self._budget is not None and not await self._budget.take(NAME):
            raise OverBudget("The stand-in's call budget is used for now.")
        self.calls += 1

    def _complete(self, ask: CoverageAsk, scenario: str, reference: str) -> CoverageReply:
        return _simulated(reply_of(coverage_body(ask, scenario, reference, self._clock()), 1))

    async def start(self, ask: CoverageAsk) -> CoverageReply:
        await self._take()
        scenario = scenario_of(ask.fields.get("member_id", ""))
        reference = f"FAKE-{hashlib.sha256((ask.key or ask.payer_id).encode()).hexdigest()[:10]}"
        if ask.payer_id == "FAKE03" and not ask.fields.get("group_number"):
            scenario = "missing"
        now = self._clock()
        if scenario == "progress":
            return _simulated(
                reply_of(
                    {
                        "id": reference,
                        "status": "In Progress",
                        "statusCode": "0",
                        "etaDate": (now + timedelta(seconds=3)).isoformat(),
                        "expirationDate": (now + timedelta(hours=24)).isoformat(),
                    },
                    1,
                )
            )
        if scenario == "payererror":
            return _simulated(reply_of({"id": reference, "statusCode": "18"}, 1))
        if scenario == "missing":
            return _simulated(
                reply_of(
                    {
                        "id": reference,
                        "statusCode": "19",
                        "validationMessages": [{"field": "groupNumber", "code": "required"}],
                    },
                    1,
                )
            )
        return self._complete(ask, scenario, reference)

    async def poll(self, reference: str, ask: CoverageAsk) -> CoverageReply:
        await self._take()
        return self._complete(ask, "nosplit", reference)

    async def cancel(self, reference: str) -> int:
        await self._take()
        return 1

    async def payers(self) -> PayerListing:
        await self._take()
        return PayerListing(PAYERS, calls=1)

    async def payer_rules(self, payer_id: str) -> PayerRulesAnswer:
        await self._take()
        if payer_id not in {payer.payer_id for payer in PAYERS}:
            return PayerRulesAnswer(None, calls=1)
        fields = _BASE_FIELDS
        if payer_id == "FAKE03":
            fields = (*fields, PayerField("group_number", required=True, label="Group number"))
        return PayerRulesAnswer(
            PayerRules(payer_id=payer_id, fields=fields, service_types=("12", "18", "30", "DM")),
            calls=1,
        )
