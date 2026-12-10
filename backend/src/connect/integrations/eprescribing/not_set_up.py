"""The e-prescribing adapter until a vendor is contracted: it says it is not connected.

DrFirst is the first client's e-prescribing vendor. There is no agreement with DrFirst yet,
so there are no credentials and no description of their interface to build against. This
adapter calls nothing and never pretends a screen opened. When the agreement is signed, a
DrFirst adapter is added beside this one that reads the practice's details from the secret
store (see
`connect.modules.scribe.infrastructure.prescribing_accounts`), asks DrFirst for its
prescriber screen for the patient (with DrFirst's single sign-on, so the clinician does not
log in twice) and returns that address. The host then builds that adapter instead.
"""

from __future__ import annotations

from connect.integrations.ports import (
    NotConnected,
    Prescriber,
    PrescriberScreen,
    PrescribingPatient,
)

NOT_CONNECTED = "E-prescribing is not connected yet."


class NotSetUpEPrescribing:
    def __init__(self, vendor: str = "DrFirst") -> None:
        self._vendor = vendor

    @property
    def vendor(self) -> str:
        return self._vendor

    @property
    def configured(self) -> bool:
        return False

    def prescriber_screen(
        self, *, prescriber: Prescriber, patient: PrescribingPatient
    ) -> PrescriberScreen:
        raise NotConnected(NOT_CONNECTED)
