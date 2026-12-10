"""The lists of values coverage owns, kept by the shared `reference` module under the owner
"coverage". The host adds `DEFAULT_LISTS` to the registry at start-up.

The payer type moved from Intake in wave 1, step 4; the policy and eligibility lists in
step 6, with the keys and starting values Intake had, so a client's saved values carry
over unchanged (t_0023 moves their owner). They are kept in the order Intake's screens
show them. `insurance_type` is the level of a policy: primary, secondary, tertiary,
worker's comp, and self pay, which is not a policy (a person who pays for themselves has
none) but stays in the list for Intake's patient screen.
"""

from __future__ import annotations

from connect.modules.coverage.domain.payer_class import PAYER_CLASS_LIST, STARTING_CLASSES
from connect.modules.reference.domain.lists import ORIGIN_NOTE, ListDef, Origin, options_from

OWNER = "coverage"

LEVEL_LIST = "insurance_type"
RELATIONSHIP_LIST = "subscriber_relationship"
SELF_PAY = "SP"
"""The level code Intake's patient screen uses for a person with no insurance."""
SELF = "S"
"""The relationship code for a policy holder who is the person."""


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


_STARTING_LISTS: tuple[ListDef, ...] = (
    _list(
        LEVEL_LIST,
        "Insurance order",
        "Insurance",
        "existing",
        "P=Primary; S=Secondary; T=Tertiary; W=Worker's Comp; SP=Self Pay",
    ),
    _list(
        RELATIONSHIP_LIST,
        "Relationship to subscriber",
        "Insurance",
        "existing",
        "S=Self; P=Spouse; C=Child; E=Employee; O=Other Adult; L=Life Partner; "
        "U=Unspecified Dependent; G=Organ Donor; D=Cadaver Donor",
    ),
    _list(
        "payer_type",
        "Payer type",
        "Insurance",
        "existing",
        "C=Commercial; M=Medicare; D=Medicaid; T=Tricare; R=Railroad Medicare; B=Blue Shield; "
        "G=Government; P=Paper",
    ),
    _list("insurance_plan", "Plan type", "Insurance", "empty"),
    _list("insurance_status", "Insurance status", "Insurance", "partial", "A=Active; I=Inactive"),
    _list(
        "eligibility_status",
        "Eligibility status",
        "Insurance",
        "existing",
        "E=Eligible; NE=Not Eligible; I=In Progress; VE=Verification error; NV=Not Verified",
    ),
    _list(
        "eligibility_method",
        "How eligibility was checked",
        "Insurance",
        "existing",
        "E=Electronic; M=Manual; ED=Eligibility database",
    ),
    _list(
        "plan_network",
        "Plan network",
        "Insurance",
        "existing",
        "I=In Network; O=Out Of Network; NA=Network Plan Not Applicable; NN=No Network",
    ),
    _list(
        "coverage_level",
        "Coverage level",
        "Insurance",
        "existing",
        "IND=Individual; EMP=Employee Only; ECH=Employee and Children; ESP=Employee and Spouse; "
        "DEP=Dependents Only; CHD=Children Only; FAM=Family; SPC=Spouse and Children; "
        "SPO=Spouse Only",
    ),
    _list(
        "benefit_type",
        "Benefit type",
        "Insurance",
        "existing",
        "COINS=Co-Insurance; DED=Deductible; OOP=Out of Pocket (Stop Loss); COPAY=Co-Payment; "
        "ACTIVE=Active Coverage; OTHER=Other or Additional Payer; LIMIT=Limitation; "
        "NONCOV=Non-Covered; EXCL=Exclusion",
    ),
    _list(
        "service_type",
        "Eligibility service type",
        "Insurance",
        "partial",
        "12=Durable Medical Equipment Purchase; 18=Durable Medical Equipment Rental; "
        "30=Health Benefit Plan Coverage; 45=Hospice",
    ),
)

MOVED_IN_STEP_6: tuple[str, ...] = tuple(
    sorted(frozenset(item.key for item in _STARTING_LISTS) - {"payer_type"})
)
"""The lists whose saved values t_0023 moves from the owner "intake" to "coverage"."""

PAYER_DETAIL_LISTS: tuple[ListDef, ...] = (
    # The choices of the old Insurance Provider, Billing Payer and Insurance Payer screens
    # (t_0086). Standard starting values; a client changes them on the lists screen.
    _list("tax_type", "Payer tax type", "Insurance provider", "standard", "EIN=EIN; SSN=SSN"),
    _list(
        "fee_schedule_type",
        "Fee schedule type",
        "Insurance provider",
        "standard",
        "FS=Fee schedule; PCT=Percentage of charges; MCR=Medicare allowable; CON=Contract",
    ),
    _list(
        "insurance_classification",
        "Insurance additional classification",
        "Insurance provider",
        "standard",
        "HMO=HMO; PPO=PPO; EPO=EPO; POS=POS; MA=Medicare Advantage; MCD=Managed Medicaid; "
        "WC=Workers' compensation; AUTO=Auto insurance",
    ),
    # GF1: the class rules read for a payer or a plan (`payer_class.py`). Standard starting
    # values; the organization adds, renames or switches off its own.
    _list(PAYER_CLASS_LIST, "Payer class", "Insurance provider", "standard", STARTING_CLASSES),
    _list(
        "payment_terms",
        "Payment terms",
        "Insurance provider",
        "standard",
        "N15=Net 15; N30=Net 30; N45=Net 45; N60=Net 60; DOR=Due on receipt",
    ),
    _list(
        "portal_type",
        "Portal and contact type",
        "Insurance provider",
        "standard",
        "WEB=Website; PH=Phone; FAX=Fax; EM=Email; MAIL=Mail",
    ),
    _list(
        "transmission_type",
        "Claim transmission type",
        "Insurance provider",
        "standard",
        "EDI=Electronic (837); PAPER=Paper; PORTAL=Payer portal",
    ),
    _list(
        "submission_method",
        "Claim submission",
        "Insurance provider",
        "standard",
        "CH=Clearinghouse; DIRECT=Direct to payer; PAPER=Paper",
    ),
    _list(
        "pricing_methodology",
        "Pricing methodology",
        "Insurance provider",
        "standard",
        "FS=Fee schedule; PCT=Percentage of charges; BILLED=Billed charges; MCR=Medicare rate",
    ),
    _list(
        "claim_filing_indicator",
        "Claim filing indicator (837 SBR09)",
        "Insurance provider",
        "standard",
        "11=Other non-federal programs; 12=PPO; 13=POS; 14=EPO; 15=Indemnity insurance; "
        "16=HMO Medicare risk; 17=Dental maintenance organization; AM=Automobile medical; "
        "BL=Blue Cross/Blue Shield; CH=Champus; CI=Commercial insurance; DS=Disability; "
        "FI=Federal employees program; HM=HMO; LM=Liability medical; MA=Medicare Part A; "
        "MB=Medicare Part B; MC=Medicaid; OF=Other federal program; TV=Title V; "
        "VA=Veterans Affairs plan; WC=Workers' compensation health claim; ZZ=Mutually defined",
    ),
    _list(
        "edi_enrollment",
        "EDI enrollment",
        "Insurance provider",
        "standard",
        "NR=Not required; REQ=Required; PEND=Pending; DONE=Enrolled",
    ),
    _list(
        "remit_type",
        "Remittance type",
        "Insurance provider",
        "standard",
        "ERA=Electronic (835); EOB=Paper EOB; PORTAL=Payer portal",
    ),
    _list(
        "compliance_bucket",
        "Compliance tracking bucket",
        "Insurance provider",
        "standard",
        "CPAP=CPAP compliance; O2=Oxygen; NIV=Non-invasive ventilation; OT=Other",
    ),
    _list(
        "eligibility_field_config",
        "Eligibility insurance field configuration",
        "Insurance provider",
        "standard",
        "STD=Standard; MBI=Medicare (MBI); MCD=Medicaid ID; NOGRP=No group number",
    ),
    _list(
        "eligibility_provider",
        "Eligibility provider",
        "Insurance provider",
        "standard",
        "AVAILITY=Availity; OPTUM=Optum",
    ),
    _list(
        "eligibility_patient_search",
        "Eligibility patient search option",
        "Insurance provider",
        "standard",
        "MID_DOB_LN=Member ID, date of birth and last name; MID_DOB=Member ID and date of "
        "birth; MID_NAME=Member ID and name; NAME_DOB=Name and date of birth",
    ),
    _list(
        "eligibility_provider_search",
        "Eligibility provider search option",
        "Insurance provider",
        "standard",
        "NPI=NPI; TAXID=Tax ID; NPI_TAXID=NPI and tax ID",
    ),
)

DEFAULT_LISTS: tuple[ListDef, ...] = _STARTING_LISTS + PAYER_DETAIL_LISTS

KEYS: frozenset[str] = frozenset(item.key for item in DEFAULT_LISTS)
