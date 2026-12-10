"""Why a fax may belong on one of the patient's orders, and what filing it there does.

When a fax names products an order of the patient already has, a person decides whether
to file it there. Each of the patient's orders is shown with why it overlaps: the same
HCPCS codes, the same referring provider, made within the client's window (30 days by
default). A closed or cancelled order is listed too, so the person sees it, but it cannot
take documents unless a manager reopens it (`domain/reopen.py`; a cancelled order is never
reopened).

Filing sends an alert to the order's owner: an item they acknowledge. Its words name the
order, the fax and how many pages of each kind were added. No patient detail is in them.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from connect.modules.intake.domain.case import Case
from connect.modules.intake.domain.fields import normalise, words
from connect.modules.intake.domain.orders import (
    DOCUMENT_LABEL,
    Document,
    DocumentKind,
    Order,
)

ACKNOWLEDGE = "acknowledge"
"""The one choice on a "Docs filed" alert."""


@dataclass(frozen=True, slots=True)
class FaxFacts:
    """What a fax says that an order can be compared with. Business data only."""

    codes: frozenset[str]
    doctor_npi: str = ""
    doctor_name: str = ""
    kinds: frozenset[DocumentKind] = frozenset()


def fax_of(case: Case) -> FaxFacts:
    return FaxFacts(
        codes=frozenset(normalise("code", code) for code in case.all("hcpcs_codes") if code),
        doctor_npi=case.value("physician_npi"),
        doctor_name=case.written("physician_name"),
        kinds=frozenset(document.kind for document in case.documents),
    )


@dataclass(frozen=True, slots=True)
class OrderOverlap:
    order: Order
    same_codes: tuple[str, ...]
    same_doctor: bool
    days_apart: int
    """Whole days between the order being made and the fax arriving."""
    within: bool
    """Made within the client's window before or after the fax."""
    fileable: bool
    """Open: documents can be filed on it. A closed or cancelled order cannot."""
    reason: str
    """One or two sentences for the person deciding."""

    @property
    def overlaps(self) -> bool:
        return bool(self.same_codes)


def _same_doctor(fax: FaxFacts, order: Order) -> bool:
    npi, on_order = (
        normalise("identifier", fax.doctor_npi),
        normalise("identifier", order.physician_npi),
    )
    if npi and on_order:
        return npi == on_order
    name, order_name = words(fax.doctor_name), words(order.physician_name)
    return bool(name) and name == order_name


def _requested(kinds: frozenset[DocumentKind]) -> str:
    for kind in ("chart_notes", "prescription", "study", "cmn"):
        if kind in kinds:
            return DOCUMENT_LABEL[kind].lower()
    return ""


def overlap_of(
    fax: FaxFacts,
    received: datetime,
    order: Order,
    *,
    days: int,
    waiting_for_documents: bool = False,
) -> OrderOverlap:
    """How one order of the patient compares with the fax."""
    same = tuple(sorted(fax.codes & order.codes))
    doctor = _same_doctor(fax, order)
    apart = abs((received - order.created_at).days)
    within = apart <= days
    fileable = order.state == "open"
    if not fileable:
        if order.state == "cancelled":
            reason = "Cancelled. Documents cannot be filed on it, and it cannot be reopened."
        else:
            reason = "Closed. Documents cannot be filed on it unless a manager reopens it."
    elif same:
        parts = [f"same HCPCS ({', '.join(same)})"]
        if doctor:
            parts.append("same referring provider")
        parts.append(f"within {days} days" if within else f"made {apart} days from the fax")
        reason = "Overlap: " + ", ".join(parts) + "."
        requested = _requested(fax.kinds)
        if waiting_for_documents and requested:
            reason += f" This fax may be the requested {requested}."
        elif waiting_for_documents:
            reason += " The order is waiting for documents from the doctor."
    else:
        reason = "No product in common with the fax."
    return OrderOverlap(order, same, doctor, apart, within, fileable, reason)


def order_overlaps(
    fax: FaxFacts,
    received: datetime,
    orders: Sequence[Order],
    *,
    days: int,
    waiting_for_documents: frozenset[UUID] = frozenset(),
) -> tuple[OrderOverlap, ...]:
    """Every order of the patient against the fax: open orders first, the closest first
    (most codes in common, then the newest); closed and cancelled ones after them."""
    found = [
        overlap_of(
            fax,
            received,
            order,
            days=days,
            waiting_for_documents=order.id in waiting_for_documents,
        )
        for order in orders
    ]
    return tuple(
        sorted(
            found,
            key=lambda o: (
                not o.fileable,
                -len(o.same_codes),
                not o.same_doctor,
                -o.order.created_at.timestamp(),
            ),
        )
    )


def page_words(documents: Sequence[Document]) -> str:
    """How many pages of each kind, such as "2 pages of chart notes, 1 page of
    prescription"."""
    counts: dict[DocumentKind, int] = {}
    for document in documents:
        counts[document.kind] = counts.get(document.kind, 0) + len(document.pages)
    return ", ".join(
        f"{count} page{'s' if count != 1 else ''} of {DOCUMENT_LABEL[kind].lower()}"
        for kind, count in counts.items()
        if count
    )


def page_range(documents: Sequence[Document]) -> str:
    pages = sorted({page for document in documents for page in document.pages})
    if not pages:
        return "No pages"
    if pages == list(range(pages[0], pages[-1] + 1)):
        return f"Page {pages[0]}" if len(pages) == 1 else f"Pages {pages[0]} to {pages[-1]}"
    return "Pages " + ", ".join(str(page) for page in pages)


def alert_words(order_number: str, fax_number: str, documents: Sequence[Document]) -> str:
    """The alert to the order's owner, as it is sent and shown on the order's timeline."""
    pages = page_words(documents)
    return f"New documents filed on order {order_number} from fax {fax_number}" + (
        f": {pages}." if pages else "."
    )


def if_you_file(order_number: str, documents: Sequence[Document], owner: str) -> str:
    """What filing the fax on this order does, before a person does it."""
    return (
        f"{page_range(documents)} are added to the documents of order {order_number}, "
        f"an alert goes to the order owner ({owner}), and qualification runs again."
    )
