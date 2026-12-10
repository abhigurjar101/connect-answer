"""React Health, through its cloud's partner API for equipment suppliers.

NEEDS THE OWNER'S ACCOUNT. From the partner API overview (unproven until React Health's
sandbox: every path and answer shape is kept in the mapping functions below):

    POST {token_url}                                     client credentials, Basic auth
    GET  {base}/v1/patients/{patient}/devices            {"devices": [{"id", "serial"}]}
    GET  {base}/v1/devices/{device}/therapy?from&to
         {"sessions": [{"date", "usage_minutes", "ahi", "leak_median", "leak_95",
                        "pressure_median", "pressure_95", "pressure_max",
                        "hourly_minutes": [24], "settings": {...}}]}
    POST {base}/v1/patients   {"external_id", "first_name", "last_name", "birth_date",
                               "device_serial", "setup_date", "item_code"}
         {"patient_id", "device_id"}
    GET  {base}/v1/patients/{patient}/compliance-report?from&to&device_id   (a PDF)

Whether the pattern was met is decided by our code, never taken from React Health.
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

NAME = "react_health"
LABEL = "React Health"


def _part(value: str) -> str:
    return quote(value, safe="")


def _range(start: date, end: date) -> dict[str, str]:
    return {"from": start.isoformat(), "to": end.isoformat()}


def therapy_of(row: Mapping[str, Any]) -> TherapyDay | None:
    day = day_of(row.get("date"))
    if day is None:
        return None
    hourly_raw = row.get("hourly_minutes")
    hourly: tuple[int, ...] = ()
    if isinstance(hourly_raw, list) and len(cast(list[object], hourly_raw)) == 24:
        hourly = tuple(min(60, minutes_of(v)) for v in cast(list[object], hourly_raw))
    raw_settings = row.get("settings")
    settings = (
        {str(k): str(v) for k, v in cast(dict[str, Any], raw_settings).items() if v is not None}
        if isinstance(raw_settings, dict)
        else {}
    )
    return TherapyDay(
        day=day,
        minutes=minutes_of(row.get("usage_minutes")),
        ahi=number_of(row.get("ahi")),
        leak_median=number_of(row.get("leak_median")),
        leak_95=number_of(row.get("leak_95")),
        pressure_median=number_of(row.get("pressure_median")),
        pressure_95=number_of(row.get("pressure_95")),
        pressure_max=number_of(row.get("pressure_max")),
        hourly=hourly,
        settings=settings,
        central_ai=number_of(row.get("central_ai")),
        obstructive_ai=number_of(row.get("obstructive_ai")),
        unknown_ai=number_of(row.get("unknown_ai")),
        rera_index=number_of(row.get("rera_index")),
    )


class ReactHealthUsage(PartnerApi):
    maker = LABEL

    def devices(self, *, patient_reference: str) -> Sequence[UsageDevice]:
        found = self.get_json(f"v1/patients/{_part(patient_reference)}/devices")
        return tuple(
            UsageDevice(reference=text_of(row, "id"), serial=text_of(row, "serial"))
            for row in items(found, "devices")
            if text_of(row, "id")
        )

    def therapy(self, *, device_reference: str, start: date, end: date) -> Sequence[TherapyDay]:
        found = self.get_json(f"v1/devices/{_part(device_reference)}/therapy", _range(start, end))
        days = (therapy_of(row) for row in items(found, "sessions"))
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
            "v1/patients",
            {
                "external_id": patient.reference,
                "first_name": patient.first_name,
                "last_name": patient.last_name,
                "birth_date": patient.birth_date.isoformat() if patient.birth_date else None,
                "device_serial": patient.serial,
                "setup_date": patient.setup_on.isoformat(),
                "item_code": patient.item_code,
            },
        )
        row = cast(dict[str, Any], found) if isinstance(found, dict) else {}
        enrolment = UsageEnrolment(
            patient_reference=text_of(row, "patient_id"),
            device_reference=text_of(row, "device_id"),
        )
        if not enrolment.patient_reference or not enrolment.device_reference:
            raise OutsideSystemError(f"{LABEL} did not say how it knows the patient and device")
        return enrolment

    def report(
        self, *, patient_reference: str, device_reference: str, start: date, end: date
    ) -> UsageReport:
        params = _range(start, end) | {"device_id": device_reference}
        answer = self.get_file(f"v1/patients/{_part(patient_reference)}/compliance-report", params)
        return UsageReport(
            name=f"react-health-compliance-{start.isoformat()}-{end.isoformat()}.pdf",
            content_type="application/pdf",
            data=answer.content,
        )
