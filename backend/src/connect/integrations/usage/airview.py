"""ResMed AirView, through ResMed's partner API for equipment suppliers.

NEEDS THE OWNER'S ACCOUNT. From the partner API overview (unproven until ResMed's sandbox:
every path and answer shape is kept in the mapping functions below):

    POST {token_url}                                  client credentials, Basic auth
    GET  {base}/patients/{patient}/devices            [{"deviceId", "serialNumber"}]
    GET  {base}/devices/{device}/usage?startDate&endDate
         {"days": [{"date", "usageMinutes", "ahi", "leak": {"median", "p95"},
                    "pressure": {"median", "p95", "max"}, "hourlyUsage": [24],
                    "settings": {...}}]}
    POST {base}/patients     {"externalId", "firstName", "lastName", "dateOfBirth",
                              "device": {"serialNumber", "setupDate", "itemCode"}}
         {"patientId", "deviceId"}
    GET  {base}/patients/{patient}/reports/compliance?startDate&endDate&deviceId  (a PDF)

Whether the pattern was met is decided by our code, never taken from AirView.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date
from typing import Any, cast
from urllib.parse import quote

from connect.integrations.ports import (
    OutsideSystemError,
    TherapyDay,
    UsageDevice,
    UsageEnrolment,
    UsagePatient,
    UsageReading,
    UsageReport,
)
from connect.integrations.usage.partner import (
    PartnerApi,
    day_of,
    items,
    minutes_of,
    number_of,
    text_of,
)

NAME = "resmed"
LABEL = "ResMed AirView"


def _part(value: str) -> str:
    return quote(value, safe="")


def _range(start: date, end: date) -> dict[str, str]:
    return {"startDate": start.isoformat(), "endDate": end.isoformat()}


def _nested(row: Mapping[str, Any], key: str) -> dict[str, Any]:
    found = row.get(key)
    return cast(dict[str, Any], found) if isinstance(found, dict) else {}


def therapy_of(row: Mapping[str, Any]) -> TherapyDay | None:
    day = day_of(row.get("date"))
    if day is None:
        return None
    leak, pressure = _nested(row, "leak"), _nested(row, "pressure")
    apnea = _nested(row, "apneaIndex")
    hourly_raw = row.get("hourlyUsage")
    hourly: tuple[int, ...] = ()
    if isinstance(hourly_raw, list) and len(cast(list[object], hourly_raw)) == 24:
        hourly = tuple(min(60, minutes_of(v)) for v in cast(list[object], hourly_raw))
    settings = {str(k): str(v) for k, v in _nested(row, "settings").items() if v is not None}
    return TherapyDay(
        day=day,
        minutes=minutes_of(row.get("usageMinutes")),
        ahi=number_of(row.get("ahi")),
        leak_median=number_of(leak.get("median")),
        leak_95=number_of(leak.get("p95")),
        pressure_median=number_of(pressure.get("median")),
        pressure_95=number_of(pressure.get("p95")),
        pressure_max=number_of(pressure.get("max")),
        hourly=hourly,
        settings=settings,
        central_ai=number_of(apnea.get("central")),
        obstructive_ai=number_of(apnea.get("obstructive")),
        unknown_ai=number_of(apnea.get("unknown")),
        rera_index=number_of(row.get("rera")),
    )


class AirViewUsage(PartnerApi):
    maker = LABEL

    def devices(self, *, patient_reference: str) -> Sequence[UsageDevice]:
        found = self.get_json(f"patients/{_part(patient_reference)}/devices")
        return tuple(
            UsageDevice(reference=text_of(row, "deviceId"), serial=text_of(row, "serialNumber"))
            for row in items(found, "devices", "items")
            if text_of(row, "deviceId")
        )

    def therapy(self, *, device_reference: str, start: date, end: date) -> Sequence[TherapyDay]:
        found = self.get_json(f"devices/{_part(device_reference)}/usage", _range(start, end))
        days = (therapy_of(row) for row in items(found, "days", "items"))
        return tuple(d for d in days if d is not None and start <= d.day <= end)

    def daily_usage(
        self, *, device_reference: str, start: date, end: date
    ) -> Sequence[UsageReading]:
        return tuple(
            UsageReading(day=d.day, minutes=d.minutes)
            for d in self.therapy(device_reference=device_reference, start=start, end=end)
        )

    def add_patient(self, patient: UsagePatient) -> UsageEnrolment:
        found = self.post_json(
            "patients",
            {
                "externalId": patient.reference,
                "firstName": patient.first_name,
                "lastName": patient.last_name,
                "dateOfBirth": patient.birth_date.isoformat() if patient.birth_date else None,
                "device": {
                    "serialNumber": patient.serial,
                    "setupDate": patient.setup_on.isoformat(),
                    "itemCode": patient.item_code,
                },
            },
        )
        row = cast(dict[str, Any], found) if isinstance(found, dict) else {}
        enrolment = UsageEnrolment(
            patient_reference=text_of(row, "patientId"), device_reference=text_of(row, "deviceId")
        )
        if not enrolment.patient_reference or not enrolment.device_reference:
            raise OutsideSystemError(f"{LABEL} did not say how it knows the patient and device")
        return enrolment

    def report(
        self, *, patient_reference: str, device_reference: str, start: date, end: date
    ) -> UsageReport:
        params = _range(start, end) | {"deviceId": device_reference}
        answer = self.get_file(f"patients/{_part(patient_reference)}/reports/compliance", params)
        return UsageReport(
            name=f"airview-compliance-{start.isoformat()}-{end.isoformat()}.pdf",
            content_type="application/pdf",
            data=answer.content,
        )
