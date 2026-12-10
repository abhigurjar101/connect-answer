"""The makers' usage adapters (ResMed AirView, React Health) against an httpx MockTransport:
no request ever leaves the machine. The sign-in is kept and reused, the answers are mapped
to the port's types, a refusal is an `OutsideSystemError`, and a client with no account is
"not set up". The account is read from a named secret. All values are invented."""

from __future__ import annotations

import json
from datetime import date
from typing import Any
from uuid import UUID

import httpx
import pytest

from connect.integrations.ports import NotConnected, OutsideSystemError, UsagePatient
from connect.integrations.usage.airview import AirViewUsage
from connect.integrations.usage.fake import FakeUsageData
from connect.integrations.usage.partner import MakerAccount, maker_secret_name, read_account
from connect.integrations.usage.react_health import ReactHealthUsage
from connect.platform.secrets.store import SecretNotFound

TENANT = UUID("11111111-1111-4111-8111-111111111111")
ACCOUNT = MakerAccount(
    client_id="client-fixture",
    client_secret="secret-fixture",
    base_url="https://maker.example.test/api",
    token_url="https://maker.example.test/oauth/token",
)
PATIENT = UsagePatient(
    reference="ref-1",
    first_name="Riley",
    last_name="Fixture",
    birth_date=date(1960, 1, 2),
    serial="SN-1",
    item_code="E0601",
    setup_on=date(2026, 9, 1),
)


class Maker:
    """A made-up maker's API: answers by path, records every request."""

    def __init__(self, answers: dict[str, Any]) -> None:
        self.answers = answers
        self.seen: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.seen.append(request)
        if request.url.path.endswith("/oauth/token"):
            return httpx.Response(200, json={"access_token": "token-1", "expires_in": 3600})
        for path, answer in self.answers.items():
            if request.url.path.endswith(path):
                if isinstance(answer, bytes):
                    return httpx.Response(200, content=answer)
                if isinstance(answer, int):
                    return httpx.Response(answer, json={})
                return httpx.Response(200, json=answer)
        return httpx.Response(404, json={})


def test_airview_reads_devices_usage_and_therapy() -> None:
    maker = Maker(
        {
            "/patients/pt-1/devices": [{"deviceId": "dev-1", "serialNumber": "SN-1"}],
            "/devices/dev-1/usage": {
                "days": [
                    {
                        "date": "2026-09-02",
                        "usageMinutes": 342,
                        "ahi": 2.4,
                        "leak": {"median": 3.1, "p95": 19},
                        "pressure": {"median": 8.2, "p95": 10.9, "max": 12},
                        "hourlyUsage": [0] * 22 + [60, 60],
                        "settings": {"mode": "AutoSet"},
                    },
                    {"date": "2026-09-03", "usageMinutes": "90"},
                    {"date": "not a day", "usageMinutes": 10},
                ]
            },
        }
    )
    usage = AirViewUsage(ACCOUNT, transport=httpx.MockTransport(maker))
    devices = usage.devices(patient_reference="pt-1")
    assert [(d.reference, d.serial) for d in devices] == [("dev-1", "SN-1")]
    days = usage.therapy(device_reference="dev-1", start=date(2026, 9, 2), end=date(2026, 9, 3))
    assert [(d.day, d.minutes) for d in days] == [(date(2026, 9, 2), 342), (date(2026, 9, 3), 90)]
    assert days[0].ahi == 2.4 and days[0].leak_95 == 19 and days[0].pressure_max == 12
    assert len(days[0].hourly) == 24 and days[0].settings == {"mode": "AutoSet"}
    assert days[1].ahi is None and days[1].hourly == ()
    readings = usage.daily_usage(
        device_reference="dev-1", start=date(2026, 9, 2), end=date(2026, 9, 3)
    )
    assert [r.minutes for r in readings] == [342, 90]
    # One sign-in for every call; each call carries the token.
    assert sum(1 for r in maker.seen if r.url.path.endswith("/oauth/token")) == 1
    assert all(
        r.headers["authorization"] == "Bearer token-1"
        for r in maker.seen
        if not r.url.path.endswith("/oauth/token")
    )
    query = next(r for r in maker.seen if r.url.path.endswith("/usage")).url.params
    assert query["startDate"] == "2026-09-02" and query["endDate"] == "2026-09-03"


def test_airview_adds_a_patient_and_gives_the_report() -> None:
    maker = Maker(
        {
            "/patients": {"patientId": "pt-9", "deviceId": "dev-9"},
            "/patients/pt-9/reports/compliance": b"%PDF-1.4 report",
        }
    )
    usage = AirViewUsage(ACCOUNT, transport=httpx.MockTransport(maker))
    enrolment = usage.add_patient(PATIENT)
    assert (enrolment.patient_reference, enrolment.device_reference) == ("pt-9", "dev-9")
    sent = json.loads(
        next(
            r for r in maker.seen if r.method == "POST" and r.url.path.endswith("/patients")
        ).content
    )
    assert sent["externalId"] == "ref-1" and sent["device"]["serialNumber"] == "SN-1"
    report = usage.report(
        patient_reference="pt-9",
        device_reference="dev-9",
        start=date(2026, 9, 1),
        end=date(2026, 9, 30),
    )
    assert report.data == b"%PDF-1.4 report" and report.content_type == "application/pdf"


def test_react_health_maps_its_own_names() -> None:
    maker = Maker(
        {
            "/v1/patients/pt-1/devices": {"devices": [{"id": "d-1", "serial": "SN-1"}]},
            "/v1/devices/d-1/therapy": {
                "sessions": [
                    {
                        "date": "2026-09-02",
                        "usage_minutes": 400,
                        "ahi": 1.2,
                        "leak_median": 2,
                        "leak_95": 15,
                        "pressure_median": 9,
                        "pressure_95": 11,
                        "pressure_max": 13,
                        "hourly_minutes": [10] * 24,
                    }
                ]
            },
            "/v1/patients": {"patient_id": "p-2", "device_id": "d-2"},
        }
    )
    usage = ReactHealthUsage(ACCOUNT, transport=httpx.MockTransport(maker))
    assert usage.devices(patient_reference="pt-1")[0].reference == "d-1"
    day = usage.therapy(device_reference="d-1", start=date(2026, 9, 1), end=date(2026, 9, 5))[0]
    assert (day.minutes, day.ahi, day.pressure_95, sum(day.hourly)) == (400, 1.2, 11, 240)
    assert usage.add_patient(PATIENT).device_reference == "d-2"


def test_a_refusal_or_a_missing_account_is_not_a_guess() -> None:
    usage = AirViewUsage(ACCOUNT, transport=httpx.MockTransport(Maker({"/devices": 500})))
    with pytest.raises(OutsideSystemError):
        usage.devices(patient_reference="pt-1")
    no_answer = AirViewUsage(ACCOUNT, transport=httpx.MockTransport(Maker({"/patients": {}})))
    with pytest.raises(OutsideSystemError, match="did not say"):
        no_answer.add_patient(PATIENT)
    not_set_up = ReactHealthUsage(None)
    assert not not_set_up.configured
    with pytest.raises(NotConnected, match="not set up"):
        not_set_up.devices(patient_reference="pt-1")


def test_the_account_is_a_named_secret_per_client() -> None:
    class Store:
        def __init__(self, values: dict[str, str]) -> None:
            self.values = values

        def get(self, name: str) -> str:
            if name not in self.values:
                raise SecretNotFound(name)
            return self.values[name]

        def put(self, name: str, value: str) -> None:
            self.values[name] = value

        def delete(self, name: str) -> None:
            self.values.pop(name, None)

    name = maker_secret_name(TENANT, "resmed")
    assert name == f"tenants/{TENANT}/compliance/usage/resmed"
    assert read_account(Store({}), TENANT, "resmed") is None
    assert read_account(Store({name: "not json"}), TENANT, "resmed") is None
    assert read_account(Store({name: json.dumps({"client_id": "x"})}), TENANT, "resmed") is None
    found = read_account(
        Store(
            {
                name: json.dumps(
                    {
                        "client_id": "x",
                        "client_secret": "y",
                        "base_url": "https://maker.example.test",
                        "token_url": "https://maker.example.test/token",
                    }
                )
            }
        ),
        TENANT,
        "resmed",
    )
    assert found is not None and found.complete and "y" not in repr(found)


def test_the_local_fake_gives_therapy_a_patient_and_a_report() -> None:
    fake = FakeUsageData()
    enrolment = fake.add_patient(PATIENT)
    again = fake.add_patient(PATIENT)
    assert enrolment == again
    days = fake.therapy(
        device_reference=enrolment.device_reference, start=date(2026, 9, 1), end=date(2026, 9, 3)
    )
    assert len(days) == 3 and all(sum(d.hourly) == d.minutes for d in days)
    report = fake.report(
        patient_reference=enrolment.patient_reference,
        device_reference=enrolment.device_reference,
        start=date(2026, 9, 1),
        end=date(2026, 9, 3),
    )
    assert report.data.startswith(b"%PDF-1.4") and b"2026-09-02" in report.data
