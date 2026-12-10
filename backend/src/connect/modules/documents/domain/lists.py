"""The lists of values documents owns, kept by the shared `reference` module under the
owner "documents". The host adds `DEFAULT_LISTS` to the registry at start-up.

The document category and document type lists moved from Intake in wave 1, step 7, with
the keys and starting values Intake had, so a client's saved values carry over (t_0024
moves their owner). The type gains "Incoming fax", the kind of a fax as it arrived.
Intake's screens show them where they were.

On 2 December 2026 the type gained the kinds orders files its printed forms as: delivery
ticket (a signed one is a completed delivery ticket, CD), assignment of benefits, consent,
order form and barcode label. A client that saved its own list adds them, or names one of
its own kinds in the form's wording settings.
"""

from __future__ import annotations

from connect.modules.reference.domain.lists import ORIGIN_NOTE, ListDef, Origin, options_from

OWNER = "documents"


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
        "document_category",
        "Document category",
        "Fax and documents",
        "existing",
        "PD=Patient document; OD=Order document; OF=Order form; CMND=CMN document; "
        "PARD=Authorization document; IPD=Insurance provider document",
    ),
    _list(
        "document_type",
        "Document type",
        "Fax and documents",
        "partial",
        "DI=Demographic Information; IC=Insurance Card; DL=Driving Licence; CN=Chart Notes; "
        "CPRX=CPAP Rx; CMN=Completed CMN; ABN=ABN; IPR=Authorization document; POC=Plan of Care; "
        "PATFACESHT=Patient Face Sheet; PHF=Patient registration form; "
        "PTWVFM=Patient Waiver Form; CD=Completed Delivery Ticket; PT=Pickup Ticket; "
        "PSS=Patient Survey; OT=Other; FAX=Incoming fax; DT=Delivery Ticket; "
        "AOB=Assignment of Benefits; CONS=Consent; OFRM=Order Form; LBL=Barcode Label",
    ),
)

KEYS: frozenset[str] = frozenset(item.key for item in DEFAULT_LISTS)
