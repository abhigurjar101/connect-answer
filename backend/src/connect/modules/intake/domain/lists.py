"""The dropdown lists intake uses, with the values each one starts with.

The values come from the existing Connect Answer where its code names them. A list that
the existing product keeps only as database rows starts with common standard values, or
empty, and is marked so. Every list can be changed per client; nothing here is fixed.

The lists are kept by the shared `reference` module under the owner "intake". Its types
and rules are used here; the host adds `OWN_LISTS` to its registry at start-up, and
Intake reads and changes a client's values through the `ListValues` port.

The doctor and facility lists belong to the `directory` module since wave 1, step 3.
Intake still shows them with its own, in the same place (`DEFAULT_LISTS`), and reads a
client's values for them through the same port, which the host wires to both owners. The
payer type list belongs to `coverage` since wave 1, step 4, and the policy and eligibility
lists since step 6, the document lists belong to `documents` since step 7, and the order
type list to `orders` since step 8, and the note lists to `workqueue` since step 9; they
are shown the same way, where they were.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from connect.modules.coverage.domain.lists import DEFAULT_LISTS as COVERAGE_LISTS
from connect.modules.directory.domain.lists import DEFAULT_LISTS as DIRECTORY_LISTS
from connect.modules.documents.domain.lists import DEFAULT_LISTS as DOCUMENTS_LISTS
from connect.modules.orders.domain.lists import DEFAULT_LISTS as ORDERS_LISTS
from connect.modules.reference.domain import lists as reference
from connect.modules.reference.domain.lists import (
    MAX_OPTIONS,
    ORIGIN_NOTE,
    ListDef,
    Option,
    Origin,
    allows,
    clean_options,
    label_of,
    options_from,
)
from connect.modules.workqueue.domain.lists import DEFAULT_LISTS as WORKQUEUE_LISTS

__all__ = [
    "BY_KEY",
    "DEFAULT_LISTS",
    "GROUPS",
    "MAX_OPTIONS",
    "ORIGIN_NOTE",
    "OWNER",
    "OWN_LISTS",
    "ListDef",
    "Option",
    "Origin",
    "allows",
    "clean_options",
    "label_of",
    "merged",
]

# The module the lists belong to in `reference`.
OWNER = "intake"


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


_STATES = (
    "AL=Alabama; AK=Alaska; AZ=Arizona; AR=Arkansas; CA=California; CO=Colorado; "
    "CT=Connecticut; DE=Delaware; DC=District of Columbia; FL=Florida; GA=Georgia; HI=Hawaii; "
    "ID=Idaho; IL=Illinois; IN=Indiana; IA=Iowa; KS=Kansas; KY=Kentucky; LA=Louisiana; ME=Maine; "
    "MD=Maryland; MA=Massachusetts; MI=Michigan; MN=Minnesota; MS=Mississippi; MO=Missouri; "
    "MT=Montana; NE=Nebraska; NV=Nevada; NH=New Hampshire; NJ=New Jersey; NM=New Mexico; "
    "NY=New York; NC=North Carolina; ND=North Dakota; OH=Ohio; OK=Oklahoma; OR=Oregon; "
    "PA=Pennsylvania; PR=Puerto Rico; RI=Rhode Island; SC=South Carolina; SD=South Dakota; "
    "TN=Tennessee; TX=Texas; UT=Utah; VT=Vermont; VA=Virginia; WA=Washington; "
    "WV=West Virginia; WI=Wisconsin; WY=Wyoming"
)

_BEFORE_COVERAGE: tuple[ListDef, ...] = (
    # ---- patient
    _list("gender", "Gender", "Patient", "existing", "M=Male; F=Female; O=Other"),
    _list("title", "Title", "Patient", "standard", "MR=Mr.; MRS=Mrs.; MS=Ms.; DR=Dr."),
    _list("suffix", "Suffix", "Patient", "standard", "JR=Jr.; SR=Sr.; II=II; III=III; IV=IV"),
    _list(
        "marital_status",
        "Marital status",
        "Patient",
        "standard",
        "S=Single; M=Married; D=Divorced; W=Widowed; P=Separated; U=Unknown",
    ),
    _list("language", "Preferred language", "Patient", "partial", "en=English; es=Spanish"),
    _list(
        "contact_method",
        "Preferred contact method",
        "Patient",
        "partial",
        "CALL=Call; TEXT=Text; EMAIL=Email",
    ),
    _list(
        "call_time",
        "Preferred call time",
        "Patient",
        "standard",
        "AM=Morning; PM=Afternoon; EV=Evening; ANY=Any time",
    ),
    _list(
        "address_type",
        "Address type",
        "Patient",
        "existing",
        "P=Primary Address; B=Billing Address; D=Delivery Address; H=Home Address; "
        "E=Emergency Address; O=Office; C=Correspondence",
    ),
    _list(
        "contact_relationship",
        "Relationship of a contact",
        "Patient",
        "existing",
        "FA=Father; MO=Mother; FR=Friend; BR=Brother; SS=Sister; SO=Spouse; EM=Employee; "
        "PR=Parent; PI=Parent In-law; SP=Step Parent; GP=Grand Parent; CH=Child; GC=Grandchild; "
        "SL=Self; OT=Other",
    ),
    _list(
        "contact_kind",
        "Kind of contact",
        "Patient",
        "existing",
        "PEMC=Emergency contact; PRPC=Responsible party",
    ),
    _list(
        "race",
        "Race",
        "Patient",
        "existing",
        "2106-3=White; 2054-5=Black or African American; 2028-9=Asian; "
        "1002-5=American Indian or Alaska Native; "
        "2076-8=Native Hawaiian or Other Pacific Islander",
    ),
    _list("patient_status", "Patient status", "Patient", "partial", "A=Active; DC=Duplicate"),
    _list(
        "patient_source",
        "Where the patient came from",
        "Patient",
        "existing",
        "FAX=AI fax intake; PIFPA=Incoming fax, by hand; PQA=Quick add; PNA=Normal add; "
        "PEPA=E-prescription; PE=Patient engagement",
    ),
    _list("us_state", "State", "Patient", "standard", _STATES),
    _list(
        "time_zone",
        "Time zone",
        "Patient",
        "standard",
        "America/New_York=Eastern; America/Chicago=Central; America/Denver=Mountain; "
        "America/Phoenix=Arizona; America/Los_Angeles=Pacific; America/Anchorage=Alaska; "
        "Pacific/Honolulu=Hawaii",
    ),
)

# The order type list belongs to `orders` since wave 1, step 8; Intake's screens show it
# first of the order lists, where it was.
_AFTER_ORDERS: tuple[ListDef, ...] = (
    # ---- order
    _list(
        "order_category",
        "Order category",
        "Order",
        "existing",
        "CPAP; PAP; RESPIRATORY; VENT; SPO2; HST; SLEEP STUDIES; RESUPPLY; HME; DME; "
        "OTHER DME; MOBILITY; ORTHOTICS; BRACE; BACK BRACE; KNEE BRACE; WRIST BRACE; "
        "FOOT & ANKLE; BED AND ACCESSORIES; BATH AIDS; ENTERAL; WOUNDCARE; THERAPY DEVICE; "
        "BARRIATRICS; PODIATRY; VETERANS AFFAIRS; OUT OF POCKET; SERVICE; OTHER",
    ),
    _list("sub_order_type", "Sub order type", "Order", "empty"),
    _list(
        "order_source",
        "Where the order came from",
        "Order",
        "existing",
        "FAX=AI fax intake; OIFPA=Incoming fax, by hand; OQA=Quick add; ONA=Normal add; "
        "OEPA=E-prescription; RXFORM=Rx form; PE=Patient engagement",
    ),
    _list(
        "order_status",
        "Order status",
        "Order",
        "existing",
        "NW=New; PD=Pending Delivery; CT=Completed; CX=Cancelled; DL=Deleted; DR=Draft Rx",
    ),
    _list(
        "approval_status",
        "Approval status",
        "Order",
        "existing",
        "I=In progress; A=Approved; P=Protocol; R=Reject",
    ),
    _list(
        "order_priority",
        "Priority",
        "Order",
        "standard",
        "NORMAL=Normal; HIGH=High; URGENT=Urgent; SAMEDAY=Same day",
    ),
    _list(
        "price_type",
        "Rental or purchase",
        "Order",
        "existing",
        "PUR=Purchase; RENT=Rental; MS=Maintenance service",
    ),
    _list(
        "place_of_service",
        "Place of service",
        "Order",
        "partial",
        "12=Home; 11=Office; 13=Assisted Living Facility; 31=Skilled Nursing Facility; "
        "32=Nursing Facility; 33=Custodial Care Facility",
    ),
    _list(
        "delivery_type",
        "Delivery type",
        "Order",
        "existing",
        "D=Delivery; P=Pick up; E=Exchange",
    ),
    _list(
        "fulfilment_method",
        "How it is fulfilled",
        "Order",
        "existing",
        "SF=Self; DO=Doctor's office; SH=Shipping",
    ),
    _list(
        "appointment_type",
        "Appointment type",
        "Order",
        "existing",
        "SCH=Home/Facility Delivery; RTE=Routed Delivery; OV=Office Visit; TV=Virtual Visit",
    ),
    _list(
        "unit_of_measure",
        "Unit of measure",
        "Order",
        "partial",
        "EA=Each; DZ=Dozen; CS=Case; BX=Box",
    ),
    _list(
        "modifier",
        "Modifier",
        "Order",
        "partial",
        "RR=Rental; MS=Maintenance service; NU=New; KX=KX",
    ),
    _list("allowed_frequency", "Allowed frequency", "Order", "empty"),
    _list(
        "validation_severity",
        "Validation severity",
        "Order",
        "existing",
        "ER=Error; WA=Warning; IN=Information",
    ),
    _list(
        "pending_information",
        "Information still needed",
        "Order",
        "existing",
        "PDMG=Patient demographics; SGRX=Signed Rx; FFCN=Face-to-face chart notes; "
        "DPSG=Sleep study; TTSS=Titration study; MXCE=MRI, X-ray, CT or EMG; OTHR=Other",
    ),
    _list(
        "service_rejection",
        "Why the service is not going ahead",
        "Order",
        "existing",
        "NCIP=No contract with the insurance plan; MCBZ=Medicare competitive bidding zone; "
        "URPL=Unable to reach the patient; INPN=Invalid phone number; PDNE=Out-of-pocket cost; "
        "PHON=Order on hold; CXIP=Insurance cancelled",
    ),
    _list(
        "referral_rejection",
        "Why the referral is declined",
        "Order",
        "existing",
        "DMEC=Sent to another DME; OCAD=Order cancelled; "
        "RRCPIP=Not contracted with the patient's insurance plan; "
        "RRMCBZ=Patient is in a Medicare competitive bidding zone",
    ),
    # ---- fax and documents
    _list(
        "fax_status",
        "Fax status",
        "Fax and documents",
        "existing",
        "I=In transit; N=New; P=Processed; AP=Auto processed; R=Rejected; E=Error; L=Large fax; "
        "D=Deleted",
    ),
    _list(
        "fax_page_status",
        "Fax page status",
        "Fax and documents",
        "existing",
        "N=New; P=Processed; F=Failed; R=Rejected",
    ),
    _list(
        "fax_priority",
        "Fax priority",
        "Fax and documents",
        "partial",
        "FPT001=High; FPT002=Medium; FPT003=Low",
    ),
    _list(
        "fax_source",
        "Fax source",
        "Fax and documents",
        "existing",
        "FXS0002=Email; FXS0001=Fax server; UPLOAD=Added by hand",
    ),
    _list("fax_tag", "Fax tag", "Fax and documents", "empty"),
    _list(
        "fax_reject_reason",
        "Why a fax is rejected",
        "Fax and documents",
        "standard",
        "DUP=Duplicate; JUNK=Not for us; ILLEGIBLE=Cannot be read; WRONG=Sent to us by mistake; "
        "OTHER=Other",
    ),
)

# The document lists belong to `documents` since wave 1, step 7; Intake's screens show them
# here.
_AFTER_DOCUMENTS: tuple[ListDef, ...] = (
    _list(
        "document_status",
        "Document status",
        "Fax and documents",
        "existing",
        "P=Pending; U=Uploaded; D=Deleted",
    ),
    _list(
        "order_form",
        "Printable order form",
        "Fax and documents",
        "existing",
        "DT=Delivery Ticket; PT=Pickup Ticket; ABNF=ABN Form; AOBF=AOB Form; PTPRC=Plan of Care; "
        "POS=Plan of Service; PS=Patient Survey; ECI=Emergency Contact Info; "
        "INCO=Informed Consent; PATFINAGR=Patient Financial Agreement; "
        "AUTHFORM=Patient Authorization Form",
    ),
    # ---- workflow and notes
    _list(
        "workflow_status",
        "Workflow status",
        "Workflow and notes",
        "partial",
        "NW=New; PG=Pending; MD=Missing Document; IV=Insurance Verification; MQ=Medicare QA; "
        "PA=Pending Authorization; CP=Contact Patient; RP=Registration Pending; "
        "RC=Registration Completed; SP=Schedule Patient; RB=Ready Confirmation; "
        "PD=Pending Delivery; DD=Delivered; CT=Completed; CX=Cancelled; ER=Error",
    ),
)
# The note lists belong to the work queue since wave 1, step 9; Intake's screens show them
# right after the workflow status, where they were.
_AFTER_WORKQUEUE: tuple[ListDef, ...] = (
    # ---- authorization and CMN
    _list(
        "authorization_status",
        "Authorization status",
        "Authorization and CMN",
        "existing",
        "P=Pending; AS=Submitted; AR=Received; AP=Approved; A=Active; DN=Denied; E=Expired; "
        "S=Superseded; C=Cancelled; D=Deleted",
    ),
    _list(
        "authorization_kind",
        "Authorization kind",
        "Authorization and CMN",
        "existing",
        "I=Initial; R=Renew; CF=Carry Forward",
    ),
    _list("authorization_clinical_type", "Clinical type", "Authorization and CMN", "empty"),
    _list(
        "cmn_status",
        "CMN status",
        "Authorization and CMN",
        "existing",
        "P=Pending; PS=Pending Sign; R=Pending Review; RC=Received; A=Active; E=Expired; "
        "S=Superseded; I=Inactive; C=Cancel",
    ),
    _list(
        "cmn_type",
        "CMN type",
        "Authorization and CMN",
        "existing",
        "CMNIN=Initial; CMNRE=Revised; CMNRC=Recertification",
    ),
    _list(
        "cmn_template",
        "CMN form",
        "Authorization and CMN",
        "existing",
        "GCMN=Generic Rx; OCMN=Oxygen CMN; DIFCMN=DIF CMN",
    ),
    # ---- messages
    _list(
        "communication_type",
        "Message channel",
        "Messages",
        "existing",
        "T=Text message; E=Email; P=Voice; F=Fax",
    ),
    _list(
        "message_status",
        "Message status",
        "Messages",
        "existing",
        "PENDING=Pending; QUEUED=Queued; SENT=Sent; DELIVERED=Delivered; UNDELIVERED=Undelivered; "
        "FAILED=Failed",
    ),
)

# Intake's own lists: what the host adds to the registry under the owner "intake".
OWN_LISTS: tuple[ListDef, ...] = (
    _BEFORE_COVERAGE + _AFTER_ORDERS + _AFTER_DOCUMENTS + _AFTER_WORKQUEUE
)
# Every list Intake's screens show, in their order: its own, coverage's, the directory's,
# orders', documents' and the work queue's.
DEFAULT_LISTS: tuple[ListDef, ...] = (
    _BEFORE_COVERAGE
    + COVERAGE_LISTS
    + DIRECTORY_LISTS
    + ORDERS_LISTS
    + _AFTER_ORDERS
    + DOCUMENTS_LISTS
    + _AFTER_DOCUMENTS
    + WORKQUEUE_LISTS
    + _AFTER_WORKQUEUE
)

BY_KEY: dict[str, ListDef] = {item.key: item for item in DEFAULT_LISTS}
GROUPS: tuple[str, ...] = tuple(dict.fromkeys(item.group for item in DEFAULT_LISTS))


def merged(overrides: Mapping[str, Sequence[Option]]) -> tuple[ListDef, ...]:
    """Every intake list, with a client's own values in place of the starting ones."""
    return reference.merged(DEFAULT_LISTS, overrides)
