"""The lists of values the directory owns, kept by the shared `reference` module under the
owner "directory". The host adds `DEFAULT_LISTS` to the registry at start-up.

The keys and starting values are the ones Intake had before the directory moved out of it
(wave 1, step 3), so a client's saved values carry over unchanged. The state on an
address uses the `us_state` list, which Intake still owns; the host hands it to the
directory with these.
"""

from __future__ import annotations

from connect.modules.reference.domain.lists import ORIGIN_NOTE, ListDef, Origin, options_from

OWNER = "directory"


def _list(key: str, label: str, group: str, origin: Origin, text: str = "") -> ListDef:
    return ListDef(
        owner=OWNER,
        key=key,
        label=label,
        group=group,
        options=options_from(text),
        origin=origin,
        note=ORIGIN_NOTE[origin],
    )


DEFAULT_LISTS: tuple[ListDef, ...] = (
    # ---- doctor
    _list("speciality", "Speciality", "Doctor", "empty"),
    _list(
        "doctor_contact_preference",
        "How the doctor prefers to be reached",
        "Doctor",
        "existing",
        "F=Fax; E=Email; B=Both",
    ),
    _list("doctor_status", "Doctor status", "Doctor", "partial", "A=Active; I=Inactive"),
    _list("referral_source", "Referral source", "Doctor", "empty"),
    _list(
        "doctor_credential",
        "Credential",
        "Doctor",
        "standard",
        "MD=MD; DO=DO; NP=NP; PA=PA; DPM=DPM; DDS=DDS; DMD=DMD; OD=OD; APRN=APRN; "
        "CRNP=CRNP; FNP=FNP; DNP=DNP",
    ),
    _list(
        "doctor_prefix",
        "Prefix",
        "Doctor",
        "standard",
        "DR=Dr.; MR=Mr.; MRS=Mrs.; MS=Ms.; MX=Mx.",
    ),
    _list("doctor_rule_group", "Compliance rule group", "Doctor", "empty"),
    # ---- facility
    _list(
        "facility_type",
        "Facility type",
        "Facility",
        "standard",
        "HOSP=Hospital; CLIN=Clinic; OFF=Physician office; SNF=Skilled nursing facility; "
        "NF=Nursing facility; ALF=Assisted living facility; HHA=Home health agency; "
        "HOSPICE=Hospice; SLEEP=Sleep lab; LAB=Laboratory; IMG=Imaging center; "
        "REHAB=Rehabilitation facility; OTH=Other",
    ),
    _list("facility_lead_source", "Lead source", "Facility", "empty"),
    _list(
        "facility_sales_stage",
        "Sales stage",
        "Facility",
        "standard",
        "PROSPECT=Prospect; CONTACTED=Contacted; QUALIFIED=Qualified; REFERRING=Referring; "
        "INACTIVE=Inactive",
    ),
)

KEYS: frozenset[str] = frozenset(item.key for item in DEFAULT_LISTS)

ADDED_KEYS: frozenset[str] = frozenset(
    {"doctor_prefix", "doctor_rule_group", "facility_lead_source", "facility_sales_stage"}
)
"""Lists the directory gained after it moved out of Intake (t_0086, the old screens'
prefix, rule group, lead source and sales stage): no client had values for them to move."""
