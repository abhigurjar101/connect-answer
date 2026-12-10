"""Intake's patients, kept by the shared `contacts` module.

`PatientRecords` gives Intake's code the patient calls it always had (find, add, read,
save, consent) over three ports: `Contacts` for the person, `PatientProfiles` for the
medical part and `Policies` (kept by `coverage`) for the insurances that are policies.
`FollowContactMerges` is what the host tells when contacts merges one patient into
another, so Intake's cases, orders and opportunities follow in the same transaction.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from uuid import UUID

from connect.modules.contacts.domain.people import PatientProfile
from connect.modules.intake.application.ports import Contacts, PatientProfiles, Policies, Store
from connect.modules.intake.domain.fields import normalise
from connect.modules.intake.domain.messages import Consent
from connect.modules.intake.domain.order_checks import SameSimilarResult, on_file, with_result
from connect.modules.intake.domain.orders import Patient, PatientDetails
from connect.modules.intake.domain.patients import (
    channel_consent,
    consent_of,
    moved,
    patient_of,
    person_of,
    policies_of,
    profile_of,
)
from connect.platform.common.time import utcnow

MAX_FOUND = 25
MAX_SEARCHED = 200
"""Patients one board search reads from `contacts`: its largest page."""
SAME_SIMILAR = "same_similar"
"""Where the patient's file keeps its Same or Similar checks: Intake's part of the patient
profile (`held`), sealed with it. No table of its own."""


class PatientRecords:
    def __init__(
        self,
        contacts: Contacts,
        profiles: PatientProfiles,
        policies: Policies,
        *,
        now: Callable[[], datetime] = utcnow,
    ) -> None:
        self._contacts = contacts
        self._profiles = profiles
        self._policies = policies
        self._now = now

    async def _join(self, tenant_id: UUID, contact_id: UUID) -> Patient | None:
        person = await self._contacts.get(tenant_id, contact_id)
        if person is None:
            return None
        profile = await self._profiles.get(tenant_id, person.id)
        return patient_of(person, profile, await self._policies.of_contact(tenant_id, person.id))

    async def find(self, tenant_id: UUID, details: PatientDetails) -> list[Patient]:
        """Patients who could be this person: same date of birth and a name in common, or
        the same member ID. A merged patient is found as the one it was merged into."""
        found: dict[UUID, None] = {}
        names = [name for name in (details.first_name, details.last_name) if name]
        if details.dob and names:
            for person in await self._contacts.candidates(tenant_id, names=names, dob=details.dob):
                found[person.id] = None
        member = normalise("identifier", details.member_id)
        if member:
            for contact_id in await self._profiles.with_member(tenant_id, member):
                found[contact_id] = None
            for contact_id in await self._policies.with_member(tenant_id, member):
                found[contact_id] = None
        patients: list[Patient] = []
        for contact_id in list(found)[:MAX_FOUND]:
            patient = await self._join(tenant_id, contact_id)
            if patient is not None:
                patients.append(patient)
        return patients

    async def search_ids(self, tenant_id: UUID, query: str) -> frozenset[UUID]:
        """The patients a search finds, by the sealed fingerprints `contacts` keeps: never
        by reading every patient. At most one page of `contacts` (`MAX_SEARCHED`)."""
        found, _total = await self._contacts.search(
            tenant_id, query=query, include_inactive=True, limit=MAX_SEARCHED
        )
        return frozenset(person.id for person in found)

    async def get(self, tenant_id: UUID, patient_id: UUID) -> Patient | None:
        """The patient, or the one it was merged into."""
        return await self._join(tenant_id, patient_id)

    async def add(self, patient: Patient) -> None:
        """Intake adds a patient it read from a fax, after matching found no one on file."""
        now = self._now()
        await self._contacts.record(person_of(patient, None, at=now))
        await self._policies.replace_for_contact(
            patient.tenant_id, patient.id, policies_of(patient, at=now)
        )
        await self._profiles.save(profile_of(patient, at=now))

    async def save(self, patient: Patient) -> None:
        """A changed patient: the contact's fields and the profile."""
        now = self._now()
        before = await self._contacts.get(patient.tenant_id, patient.id)
        if before is None:
            return
        # A merged patient's id reads as the one kept; the change goes to that one.
        patient = replace(patient, id=before.id)
        # Insurances read from a profile saved before the policies moved are moved as they
        # were; after that a change is checked like any other.
        was = await self._profiles.get(patient.tenant_id, patient.id)
        await self._policies.replace_for_contact(
            patient.tenant_id, patient.id, policies_of(patient, at=now), moving=not moved(was)
        )
        await self._contacts.update(person_of(patient, before, at=now))
        profile = profile_of(patient, at=now)
        if was is not None:
            # The old patient screens' details (SSN, group, compliance set-up and the rest)
            # are not part of Intake's patient screen.
            profile = replace(profile, extra=was.extra)
        if was is not None and SAME_SIMILAR in was.held:
            # The Same or Similar checks on the file are not part of the patient screen.
            profile = replace(profile, held={**profile.held, SAME_SIMILAR: was.held[SAME_SIMILAR]})
        await self._profiles.save(profile)

    async def same_similar(
        self, tenant_id: UUID, patient_id: UUID
    ) -> tuple[SameSimilarResult, ...]:
        """The Same or Similar checks on the patient's file, newest first."""
        profile = await self._profiles.get(tenant_id, patient_id)
        return on_file(profile.held.get(SAME_SIMILAR)) if profile is not None else ()

    async def keep_same_similar(
        self, tenant_id: UUID, patient_id: UUID, result: SameSimilarResult
    ) -> bool:
        """Save a Same or Similar check to the patient's file. False when the patient is
        not on file."""
        person = await self._contacts.get(tenant_id, patient_id)
        if person is None:
            return False
        profile = await self._profiles.get(tenant_id, person.id) or PatientProfile(
            contact_id=person.id, tenant_id=tenant_id, updated_at=self._now()
        )
        held = {**profile.held, SAME_SIMILAR: with_result(profile.held.get(SAME_SIMILAR), result)}
        await self._profiles.save(replace(profile, held=held))
        return True

    async def consent(self, tenant_id: UUID, patient_id: UUID) -> Consent:
        return consent_of(await self._contacts.consent(tenant_id, patient_id))

    async def save_consent(self, tenant_id: UUID, patient_id: UUID, consent: Consent) -> None:
        before = await self._contacts.consent(tenant_id, patient_id)
        await self._contacts.save_consent(tenant_id, patient_id, channel_consent(consent, before))


class FollowContactMerges:
    """Told by `contacts` when one patient is merged into another: Intake's own records of
    the merged patient now name the one kept."""

    def __init__(self, store: Store) -> None:
        self._store = store

    async def contact_merged(self, tenant_id: UUID, kept_id: UUID, merged_id: UUID) -> None:
        await self._store.repoint_patient(tenant_id, merged_id, kept_id)
