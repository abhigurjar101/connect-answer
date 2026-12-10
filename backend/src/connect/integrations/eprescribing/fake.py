"""A made-up e-prescribing vendor for a developer's machine and tests.

It calls nothing. Its "screen" is an address on the local machine that names no patient;
it never says a prescription was sent, as no real adapter does either: prescribing happens
on the vendor's screen. The host builds it only when CONNECT_ENV is `local`.
"""

from __future__ import annotations

from datetime import timedelta

from connect.integrations.ports import Prescriber, PrescriberScreen, PrescribingPatient
from connect.platform.common.time import utcnow

LOCAL_SCREEN = "http://localhost:8000/__fake-eprescribing"


class FakeEPrescribing:
    def __init__(self, base_url: str = LOCAL_SCREEN) -> None:
        self._base_url = base_url.rstrip("/")
        self.asked: list[tuple[Prescriber, PrescribingPatient]] = []

    @property
    def vendor(self) -> str:
        return "Test e-prescribing"

    @property
    def configured(self) -> bool:
        return True

    def prescriber_screen(
        self, *, prescriber: Prescriber, patient: PrescribingPatient
    ) -> PrescriberScreen:
        self.asked.append((prescriber, patient))
        return PrescriberScreen(
            url=f"{self._base_url}/{len(self.asked)}",
            expires_at=utcnow() + timedelta(minutes=5),
        )
