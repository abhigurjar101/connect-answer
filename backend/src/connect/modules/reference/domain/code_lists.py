"""The lists of values the code tables use, kept under the owner "reference": a HCPCS
code's category and type, and an ICD-10 code's category. The host adds `DEFAULT_LISTS` to
the registry at start-up; a client changes them on the lists screen.
"""

from __future__ import annotations

from connect.modules.reference.domain.lists import ORIGIN_NOTE, ListDef, Origin, options_from

OWNER = "reference"


def _list(key: str, label: str, origin: Origin, text: str = "") -> ListDef:
    return ListDef(
        owner=OWNER,
        key=key,
        label=label,
        group="Code tables",
        options=options_from(text),
        origin=origin,
        note=ORIGIN_NOTE[origin],
    )


DEFAULT_LISTS: tuple[ListDef, ...] = (
    _list(
        "hcpcs_category",
        "HCPCS category",
        "standard",
        "CR=Capped rental; IRP=Inexpensive or routinely purchased; FSS=Frequent and "
        "substantial servicing; OXY=Oxygen; SUP=Supplies; OP=Orthotics and prosthetics; "
        "PEN=Parenteral and enteral nutrition; SD=Surgical dressings; OT=Other",
    ),
    _list(
        "hcpcs_type",
        "HCPCS type",
        "standard",
        "DME=Durable medical equipment; SUP=Supply; ORT=Orthotic; PRO=Prosthetic; "
        "SVC=Service; DRG=Drug; CPT=CPT procedure",
    ),
    _list(
        "icd_category",
        "ICD-10 category",
        "standard",
        "SLP=Sleep; RSP=Respiratory; MOB=Mobility; DIA=Diabetes; CAR=Cardiac; NEU=Neurological; "
        "WND=Wound care; URO=Urological; OT=Other",
    ),
)

KEYS: frozenset[str] = frozenset(item.key for item in DEFAULT_LISTS)
