"""A patient in Intake's words, made of a shared contact and its patient profile.

Patients belong to the shared `contacts` module since wave 1, step 5 (decision W1): the
person is a contact, with no medical fields, and the medical part is the contact's patient
profile. Intake still reads and writes one `Patient` with `PatientDetails`, as its code
always has; this module splits one into the other and puts them back together.

A patient's insurance policies belong to the shared `coverage` module since step 6: each
primary, secondary, tertiary or worker's comp insurance on the patient screen is a policy
there. Self pay is not a policy, so a "self pay" row stays in the profile with what else
Intake keeps of a patient until it moves (the member id and payer read from the fax, its
inline contacts and the patient code a person typed); the inline contacts move to linked
contacts when the patient screen moves. A profile saved before step 6 still holds all its
insurances; they are read from it until the patient's next save moves them to `coverage`.
The social security number is not kept at all (decision W6).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import asdict, replace
from datetime import datetime
from typing import cast
from uuid import UUID

from connect.modules.contacts.domain.people import ChannelConsent, PatientProfile, Person
from connect.modules.coverage.domain.lists import SELF_PAY
from connect.modules.coverage.domain.policies import Benefits, Policy, Subscriber
from connect.modules.intake.domain.messages import Consent
from connect.modules.intake.domain.orders import Patient, PatientDetails
from connect.modules.intake.domain.records import Contact, Insurance, from_dict

# The parts of a patient kept in the profile's `held`, for other modules until they move.
_HELD = ("legacy_id", "payer_name", "group_number", "contacts", "insurances")
# Set in `held` once the patient's policies are kept by `coverage`: its `insurances` then
# hold only the self pay rows.
MOVED = "policies_moved"


def person_of(patient: Patient, before: Person | None, *, at: datetime) -> Person:
    """The contact of a patient. What only the contact knows (whether it is active, where
    it came from, its consent and merges) stays as it was."""
    details = patient.details
    base = before or Person(
        id=patient.id,
        tenant_id=patient.tenant_id,
        first_name=details.first_name,
        last_name=details.last_name,
        created_at=patient.created_at,
        updated_at=at,
        source="intake",
    )
    return replace(
        base,
        first_name=details.first_name,
        last_name=details.last_name,
        dob=details.dob,
        middle_name=details.middle_name,
        title=details.title,
        suffix=details.suffix,
        gender=details.gender,
        marital_status=details.marital_status,
        language=details.language,
        contact_methods=details.contact_methods,
        phone=details.phone,
        mobile=details.mobile,
        work_phone=details.work_phone,
        email=details.email,
        address=details.address,
        address2=details.address2,
        city=details.city,
        state=details.state,
        zip=details.zip,
        county=details.county,
        time_zone=details.time_zone,
        addresses=details.addresses,
        status=details.status,
        do_not_contact=details.do_not_disturb,
        updated_at=at,
    )


def profile_of(patient: Patient, *, at: datetime, by: UUID | None = None) -> PatientProfile:
    """The patient profile of a patient: the medical part, and what Intake still keeps.
    Of the insurances only the self pay rows stay: the policies are kept by `coverage`."""
    details = patient.details
    held: dict[str, object] = {key: value for key, value in asdict(details).items() if key in _HELD}
    held["insurances"] = [
        asdict(insurance) for insurance in details.insurances if insurance.kind == SELF_PAY
    ]
    held[MOVED] = True
    return PatientProfile(
        contact_id=patient.id,
        tenant_id=patient.tenant_id,
        weight_lbs=details.weight_lbs,
        height_ft=details.height_ft,
        height_in=details.height_in,
        death_date=details.death_date,
        race=details.race,
        ethnicity=details.ethnicity,
        notes=details.custom,
        member_id=details.member_id,
        held=held,
        updated_at=at,
        updated_by=by,
    )


def _rows(value: object) -> Sequence[Mapping[str, object]]:
    if not isinstance(value, (list, tuple)):
        return ()
    rows = cast(Sequence[object], value)
    return [cast(Mapping[str, object], row) for row in rows if isinstance(row, Mapping)]


def moved(profile: PatientProfile | None) -> bool:
    """Whether the patient's policies are kept by `coverage` already."""
    return profile is not None and profile.held.get(MOVED) is True


def policy_of(insurance: Insurance, *, contact_id: UUID, tenant_id: UUID, at: datetime) -> Policy:
    """One insurance of the patient screen as a policy. Coverage gives it its id."""
    return Policy(
        id=UUID(int=0),
        tenant_id=tenant_id,
        contact_id=contact_id,
        level=insurance.kind,
        created_at=at,
        updated_at=at,
        payer_id=insurance.payer_id,
        payer_name=insurance.payer_name,
        member_id=insurance.policy_number,
        group_number=insurance.group_number,
        plan_type=insurance.plan_type,
        plan_number=insurance.plan_number,
        relationship=insurance.relationship,
        subscriber=Subscriber(
            first_name=insurance.insured_first_name,
            last_name=insurance.insured_last_name,
            dob=insurance.insured_dob,
            gender=insurance.insured_gender,
        ),
        starts=insurance.starts,
        ends=insurance.ends,
        benefits=Benefits(
            eligibility_status=insurance.eligibility_status,
            eligibility_method=insurance.eligibility_method,
            covered_percent=insurance.covered_percent,
            deductible_cents=insurance.deductible_cents,
            deductible_met_cents=insurance.deductible_met_cents,
            copay_cents=insurance.copay_cents,
            out_of_pocket_cents=insurance.out_of_pocket_cents,
            out_of_pocket_met_cents=insurance.out_of_pocket_met_cents,
            plan_network=insurance.plan_network,
        ),
        notes=insurance.notes,
        source="person",
    )


def policies_of(patient: Patient, *, at: datetime) -> list[Policy]:
    """The patient's insurances that are policies: every one but self pay."""
    return [
        policy_of(insurance, contact_id=patient.id, tenant_id=patient.tenant_id, at=at)
        for insurance in patient.details.insurances
        if insurance.kind != SELF_PAY
    ]


def insurance_of(policy: Policy) -> Insurance:
    """A policy as one insurance of the patient screen."""
    benefits = policy.benefits
    return Insurance(
        kind=policy.level,
        policy_number=policy.member_id,
        payer_id=policy.payer_id,
        payer_name=policy.payer_name,
        relationship=policy.relationship,
        starts=policy.starts,
        ends=policy.ends,
        group_number=policy.group_number,
        plan_type=policy.plan_type,
        plan_number=policy.plan_number,
        insured_first_name=policy.subscriber.first_name,
        insured_last_name=policy.subscriber.last_name,
        insured_dob=policy.subscriber.dob,
        insured_gender=policy.subscriber.gender,
        eligibility_status=benefits.eligibility_status,
        eligibility_method=benefits.eligibility_method,
        covered_percent=benefits.covered_percent,
        deductible_cents=benefits.deductible_cents,
        deductible_met_cents=benefits.deductible_met_cents,
        copay_cents=benefits.copay_cents,
        out_of_pocket_cents=benefits.out_of_pocket_cents,
        out_of_pocket_met_cents=benefits.out_of_pocket_met_cents,
        plan_network=benefits.plan_network,
        notes=policy.notes,
    )


def _insurances(
    profile: PatientProfile | None, policies: Sequence[Policy]
) -> tuple[Insurance, ...]:
    """The insurances of the patient screen: the policies kept by `coverage`, then the self
    pay rows. A profile saved before the policies moved still holds them all."""
    held = profile.held if profile is not None else {}
    rows = [from_dict(Insurance, row) for row in _rows(held.get("insurances"))]
    kept = [insurance_of(policy) for policy in policies]
    if moved(profile):
        return (*kept, *(row for row in rows if row.kind == SELF_PAY))
    return (*rows, *kept)


def patient_of(
    person: Person, profile: PatientProfile | None, policies: Sequence[Policy] = ()
) -> Patient:
    """A contact, its profile and its policies as Intake's patient."""
    held = profile.held if profile is not None else {}
    details = PatientDetails(
        first_name=person.first_name,
        last_name=person.last_name,
        dob=person.dob,
        phone=person.phone,
        address=person.address,
        city=person.city,
        state=person.state,
        zip=person.zip,
        member_id=profile.member_id if profile else "",
        payer_name=str(held.get("payer_name") or ""),
        group_number=str(held.get("group_number") or ""),
        middle_name=person.middle_name,
        title=person.title,
        suffix=person.suffix,
        gender=person.gender,
        status=person.status,
        marital_status=person.marital_status,
        legacy_id=str(held.get("legacy_id") or ""),
        language=person.language,
        contact_methods=person.contact_methods,
        mobile=person.mobile,
        work_phone=person.work_phone,
        email=person.email,
        do_not_disturb=person.do_not_contact,
        death_date=profile.death_date if profile else "",
        race=profile.race if profile else "",
        ethnicity=profile.ethnicity if profile else "",
        weight_lbs=profile.weight_lbs if profile else None,
        height_ft=profile.height_ft if profile else None,
        height_in=profile.height_in if profile else None,
        custom=profile.notes if profile else "",
        address2=person.address2,
        county=person.county,
        time_zone=person.time_zone,
        addresses=person.addresses,
        contacts=tuple(from_dict(Contact, row) for row in _rows(held.get("contacts"))),
        insurances=_insurances(profile, policies),
    )
    return Patient(person.id, person.tenant_id, details, person.created_at)


def consent_of(consent: ChannelConsent) -> Consent:
    return Consent(
        text=consent.text,
        email=consent.email,
        phone=consent.phone,
        email_address=consent.email_address,
    )


def channel_consent(consent: Consent, before: ChannelConsent) -> ChannelConsent:
    """Intake records text and email consent; consent to calls, and how it was recorded,
    stays as it was."""
    return replace(
        before,
        text=consent.text,
        email=consent.email,
        phone=consent.phone,
        email_address=consent.email_address,
    )
