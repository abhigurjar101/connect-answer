"""A local stand-in for a device maker's usage system. No vendor, no network call, no
credential, no browser: every answer is made up here from the references it is given, so
compliance can be seen working on a developer's machine.

A patient reference has one device. Its serial is the reference's own number unless one
was set with `add_device` or `add_patient`. Each day's use is between 0 and 9 hours, the
same for the same device and day every time; about one day in five is short. Therapy
detail and the hourly use follow from the same numbers. A report is a small text-only PDF
naming no person.
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from datetime import date, timedelta
from threading import Lock

from connect.integrations.ports import (
    TherapyDay,
    UsageDevice,
    UsageEnrolment,
    UsagePatient,
    UsageReading,
    UsageReport,
)

NAME = "fake"


def _number(*parts: str) -> int:
    return int(hashlib.sha256("|".join(parts).encode()).hexdigest()[:8], 16)


def _minutes(device_reference: str, day: date) -> int:
    number = _number(device_reference, day.isoformat())
    return number % 120 if number % 5 == 0 else 240 + number % 300


def _hourly(minutes: int) -> tuple[int, ...]:
    """The night's use spread from 22:00 onwards, an hour at a time."""
    hours = [0] * 24
    left = minutes
    for hour in [*range(22, 24), *range(0, 22)]:
        if left <= 0:
            break
        hours[hour] = min(60, left)
        left -= hours[hour]
    return tuple(hours)


def text_pdf(lines: Sequence[str]) -> bytes:
    """A one-page PDF of plain lines (Helvetica), for made-up reports."""
    body = (
        "BT /F1 10 Tf 50 780 Td 14 TL "
        + " ".join(
            "(" + line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)") + ") '"
            for line in lines
        )
        + " ET"
    )
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R"
        " /Resources << /Font << /F1 5 0 R >> >> >>",
        f"<< /Length {len(body)} >>\nstream\n{body}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = b"%PDF-1.4\n"
    offsets: list[int] = []
    for number, text in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n{text}\nendobj\n".encode("latin-1")
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    )
    return out


class FakeUsageData:
    def __init__(self) -> None:
        self._lock = Lock()
        self._devices: dict[str, list[UsageDevice]] = {}

    def add_device(self, patient_reference: str, serial: str) -> UsageDevice:
        device = UsageDevice(
            reference=f"FAKE-DEV-{_number(patient_reference, serial):08X}", serial=serial
        )
        with self._lock:
            self._devices.setdefault(patient_reference, []).append(device)
        return device

    def devices(self, *, patient_reference: str) -> Sequence[UsageDevice]:
        with self._lock:
            known = self._devices.get(patient_reference)
        if known is not None:
            return tuple(known)
        number = _number(patient_reference)
        return (
            UsageDevice(reference=f"FAKE-DEV-{number:08X}", serial=f"FAKE-{number % 10**6:06d}"),
        )

    def daily_usage(
        self, *, device_reference: str, start: date, end: date
    ) -> Sequence[UsageReading]:
        found: list[UsageReading] = []
        day = start
        while day <= end:
            found.append(UsageReading(day=day, minutes=_minutes(device_reference, day)))
            day += timedelta(days=1)
        return tuple(found)

    def therapy(self, *, device_reference: str, start: date, end: date) -> Sequence[TherapyDay]:
        found: list[TherapyDay] = []
        day = start
        while day <= end:
            minutes = _minutes(device_reference, day)
            number = _number(device_reference, day.isoformat(), "therapy")
            found.append(
                TherapyDay(
                    day=day,
                    minutes=minutes,
                    ahi=round((number % 80) / 10, 1),
                    leak_median=round(2 + (number % 90) / 10, 1),
                    leak_95=round(12 + (number % 200) / 10, 1),
                    pressure_median=round(7 + (number % 40) / 10, 1),
                    pressure_95=round(10 + (number % 40) / 10, 1),
                    pressure_max=14.0,
                    hourly=_hourly(minutes),
                    settings={"mode": "AutoSet", "minimum pressure": "6", "maximum pressure": "14"},
                    central_ai=round((number % 30) / 10, 1),
                    obstructive_ai=round((number % 50) / 10, 1),
                    unknown_ai=round((number % 10) / 10, 1),
                    rera_index=round((number % 20) / 10, 1),
                )
            )
            day += timedelta(days=1)
        return tuple(found)

    def add_patient(self, patient: UsagePatient) -> UsageEnrolment:
        reference = f"FAKE-PT-{_number(patient.reference):08X}"
        with self._lock:
            known = self._devices.get(reference, [])
        for device in known:
            if device.serial == patient.serial:
                return UsageEnrolment(
                    patient_reference=reference, device_reference=device.reference
                )
        device = self.add_device(reference, patient.serial)
        return UsageEnrolment(patient_reference=reference, device_reference=device.reference)

    def report(
        self, *, patient_reference: str, device_reference: str, start: date, end: date
    ) -> UsageReport:
        lines = ["Compliance report (made up by the local stand-in)", ""]
        day = start
        while day <= end and len(lines) < 50:
            minutes = _minutes(device_reference, day)
            lines.append(f"{day.isoformat()}  {minutes // 60}:{minutes % 60:02d}")
            day += timedelta(days=1)
        return UsageReport(
            name=f"compliance-{start.isoformat()}-{end.isoformat()}.pdf",
            content_type="application/pdf",
            data=text_pdf(lines),
        )
