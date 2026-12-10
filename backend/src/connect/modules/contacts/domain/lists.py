"""The lists of values contacts owns, kept by the shared `reference` module under the owner
"contacts". The host adds `DEFAULT_LISTS` to the registry at start-up.

The kind of link between two contacts, and the lists the old patient screens offer (patient
group, compliance type, allergies and conditions). The lists a contact's fields use
(gender, title, language, address type, state, time zone and the rest) are Intake's patient
lists until the patient screens move to contacts; the host hands them to contacts with
these.
"""

from __future__ import annotations

from connect.modules.reference.domain.lists import ORIGIN_NOTE, ListDef, Origin, options_from

OWNER = "contacts"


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
    _list(
        "contact_link_kind",
        "How a contact is linked to another",
        "Contacts",
        "standard",
        "RP=Responsible party; EC=Emergency contact; GU=Guardian; OT=Other",
    ),
    _list(
        "patient_group",
        "Patient group",
        "Contacts",
        "standard",
        "SLP=Sleep; RES=Respiratory; DIA=Diabetes; MOB=Mobility; WND=Wound care; OTH=Other",
    ),
    _list(
        "compliance_type",
        "Compliance type",
        "Contacts",
        "standard",
        "CPAP=CPAP; BIPAP=BiPAP; ASV=ASV; OXY=Oxygen; NIV=Non-invasive ventilation",
    ),
    _list(
        "allergy",
        "Allergies offered on the patient screens",
        "Contacts",
        "standard",
        "LATEX=Latex; PCN=Penicillin; SULFA=Sulfa drugs; ADH=Adhesive tape; NICKEL=Nickel; "
        "SIL=Silicone; NKA=No known allergies",
    ),
    _list(
        "disease",
        "Conditions offered on the patient screens",
        "Contacts",
        "standard",
        "OSA=Obstructive sleep apnea; COPD=COPD; CHF=Congestive heart failure; "
        "DM=Diabetes; HTN=Hypertension; AST=Asthma; OBS=Obesity",
    ),
)

KEYS: frozenset[str] = frozenset(item.key for item in DEFAULT_LISTS)
