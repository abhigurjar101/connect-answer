"""The order status form: the one page Intake sends a doctor's office when documents are
missing, and the reference that brings the office's reply back to the right order.

What goes on the page is decided here. Drawing it is the printer's job.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace

from connect.modules.intake.domain.doctor_request import RequestLine
from connect.platform.common.errors import ValidationError

REFERENCE_PREFIX = "OS"
ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
"""Crockford's base 32: no I, L, O or U, so a reference reads the same on a poor fax."""
REFERENCE_BYTES = 5
"""40 random bits: about a million million references, so one cannot be guessed."""

_FIXES = str.maketrans({"O": "0", "I": "1", "L": "1", "U": "V"})
_FOUND = re.compile(r"(?<![0-9A-Z])[O0]S[\s\-_.]?([0-9A-Z]{4})[\s\-_.]?([0-9A-Z]{4})(?![0-9A-Z])")

LENGTH_OF_NEED = "length_of_need"
"""The field key whose requirement gets a blank for the months on the form."""


def new_reference(random: bytes) -> str:
    """A reference such as `OS-7K3M-9QX2`, from 5 random bytes. It is not built from the
    case, the order or the patient, so it says nothing about them."""
    if len(random) != REFERENCE_BYTES:
        raise ValueError("a reference needs 5 random bytes")
    number = int.from_bytes(random, "big")
    symbols = "".join(ALPHABET[(number >> shift) & 31] for shift in range(35, -1, -5))
    return f"{REFERENCE_PREFIX}-{symbols[:4]}-{symbols[4:]}"


def clean_reference(text: str) -> str:
    """A reference as it is stored, from what a person, a barcode or the words gave. Empty
    when it is not one."""
    found = _FOUND.search(text.upper())
    if found is None:
        return ""
    symbols = (found[1] + found[2]).translate(_FIXES)
    if any(symbol not in ALPHABET for symbol in symbols):
        return ""
    return f"{REFERENCE_PREFIX}-{symbols[:4]}-{symbols[4:]}"


def find_references(barcodes: Iterable[str], lines: Iterable[str]) -> tuple[str, ...]:
    """The references on a returned fax, the barcodes first, then the printed words. Each
    once, in the order found."""
    found: dict[str, None] = {}
    for text in (*barcodes, *lines):
        for match in _FOUND.finditer(text.upper()):
            reference = clean_reference(match[0])
            if reference:
                found[reference] = None
    return tuple(found)


@dataclass(frozen=True, slots=True)
class FormItem:
    """One thing missing, with a box to tick. `blank` is a line to fill in, if any."""

    text: str
    blank: str = ""
    why: str = ""
    """Why it is needed: the rule in plain words, written by code (or a person's reason
    for a document they added). Empty on a form made before reasons."""
    satisfies: str = ""
    """What would satisfy it, in words an office knows."""


PROVEN: frozenset[str] = frozenset({"high", "confirmed"})
"""The levels a value must have to be printed on a form for the prescriber to sign."""
MANY = frozenset({"hcpcs_codes", "icd10_codes"})
"""Fields that hold a list: each value is printed on its own when proven."""


def proven_values(values: Iterable[tuple[str, str, str]]) -> dict[str, tuple[str, ...]]:
    """The values that may be printed, from (name, value, confidence) triples.

    A value is proven when it was read at High or confirmed by a person. For a field that
    holds one value, the field is printed only when every value read for it is proven and
    they agree; otherwise it is left blank. For a list (codes), each proven value counts."""
    seen: dict[str, list[tuple[str, str]]] = {}
    for name, value, confidence in values:
        if value.strip():
            seen.setdefault(name, []).append((value.strip(), confidence))
    found: dict[str, tuple[str, ...]] = {}
    for name, read in seen.items():
        if name in MANY:
            kept = tuple(dict.fromkeys(value for value, level in read if level in PROVEN))
            if kept:
                found[name] = kept
            continue
        if all(level in PROVEN for _value, level in read) and len({v for v, _l in read}) == 1:
            found[name] = (read[0][0],)
    return found


def _one(proven: Mapping[str, tuple[str, ...]], name: str) -> str:
    found = proven.get(name, ())
    return found[0] if found else ""


def _months(length: str) -> str:
    if not length:
        return ""
    return "Lifetime (99)" if length == "99" else f"{length} months"


@dataclass(frozen=True, slots=True)
class OrderLine:
    """One item on the written order. An empty value prints as a line to fill in."""

    hcpcs: str
    description: str = ""
    quantity: str = ""


@dataclass(frozen=True, slots=True)
class WrittenOrder:
    """The detailed written order, prefilled for the prescriber to check and sign.

    Only values proven at High or confirmed by a person are filled in. Anything else is
    empty and prints as a line for the office to fill in; nothing is guessed. It carries
    Medicare's required elements: the beneficiary's name, the order date, a general
    description of each item, the quantity, the treating practitioner's name and NPI, and
    the practitioner's signature."""

    patient_name: str
    patient_dob: str
    order_date: str
    items: tuple[OrderLine, ...]
    more_items: bool
    """True when an item may be missing from the list: a line to add one is printed."""
    length_of_need: str
    diagnoses: tuple[str, ...]
    prescriber_name: str
    prescriber_npi: str
    supplier_lines: tuple[str, ...]
    reference: str


def written_order(
    proven: Mapping[str, tuple[str, ...]],
    *,
    supplier_name: str,
    supplier_phone: str,
    supplier_fax: str,
    reference: str,
    item_codes: Sequence[str] = (),
    descriptions: Mapping[str, str] | None = None,
) -> WrittenOrder:
    """The written order from proven values only. `item_codes` are the order's codes: a
    code that was not proven is not printed, and a line is left to add it.
    `descriptions` name a proven code's item (the catalogue, the fax's words or CMS's
    short description, P30); without one the description is left to fill in."""
    named = descriptions or {}
    codes = proven.get("hcpcs_codes", ())
    others = [code for code in item_codes if code not in codes]
    length = _one(proven, "length_of_need")
    first, last = _one(proven, "patient_first_name"), _one(proven, "patient_last_name")
    return WrittenOrder(
        patient_name=f"{first} {last}" if first and last else "",
        patient_dob=_one(proven, "patient_dob"),
        order_date=_one(proven, "order_date"),
        # The quantity is not read with a level of its own, so it is left for the office
        # to fill in. The description names the code's item, not something read.
        items=tuple(OrderLine(code, named.get(code, "")) for code in codes),
        more_items=bool(others) or not codes,
        length_of_need=_months(length),
        diagnoses=proven.get("icd10_codes", ()),
        prescriber_name=_one(proven, "physician_name"),
        prescriber_npi=_one(proven, "physician_npi"),
        supplier_lines=tuple(
            line
            for line in (
                supplier_name or "Your medical equipment provider",
                f"Phone {supplier_phone}" if supplier_phone else "",
                f"Fax {supplier_fax}" if supplier_fax else "",
            )
            if line
        ),
        reference=reference,
    )


@dataclass(frozen=True, slots=True)
class CmnPage:
    """A page in the style of a certificate of medical necessity, for a product whose rule
    set says one is needed. The supplier part is filled from proven values; the questions
    are the rule set's own and are left for the practitioner to answer."""

    title: str
    patient_name: str
    patient_dob: str
    hcpcs: tuple[str, ...]
    supplier_lines: tuple[str, ...]
    prescriber_name: str
    prescriber_npi: str
    questions: tuple[str, ...]
    reference: str


def cmn_page(order: WrittenOrder, hcpcs: Sequence[str], questions: Sequence[str]) -> CmnPage:
    return CmnPage(
        title="CERTIFICATE OF MEDICAL NECESSITY - INFORMATION FROM THE PRACTITIONER",
        patient_name=order.patient_name,
        patient_dob=order.patient_dob,
        hcpcs=tuple(dict.fromkeys(hcpcs)),
        supplier_lines=order.supplier_lines,
        prescriber_name=order.prescriber_name,
        prescriber_npi=order.prescriber_npi,
        questions=tuple(dict.fromkeys(q for q in questions if q.strip()))[:12],
        reference=order.reference,
    )


@dataclass(frozen=True, slots=True)
class CoverSheet:
    """The first page of the fax: who it is for, a short note, the reference and barcode,
    how many pages, and where to fax back."""

    client_name: str
    client_lines: tuple[str, ...]
    to_lines: tuple[str, ...]
    date: str
    reference: str
    page_count: int
    fax_back: str
    note: str
    contents: tuple[str, ...]
    notice: str = ""


def cover_sheet(
    *,
    client_name: str,
    client_phone: str,
    client_fax: str,
    doctor_name: str,
    doctor_fax: str,
    date: str,
    reference: str,
    note: str,
    has_order: bool,
    has_cmn: bool,
    notice: str = "",
) -> CoverSheet:
    """The cover sheet. The page count is every page of the fax, this one included."""
    contents = [
        "This cover sheet",
        "The documents we need, each with the reason (order status form)",
    ]
    if has_order:
        contents.append("A detailed written order to check, sign and date")
    if has_cmn:
        contents.append("A certificate of medical necessity page to complete and sign")
    return CoverSheet(
        client_name=client_name or "Your medical equipment provider",
        client_lines=tuple(
            line
            for line in (
                f"Phone {client_phone}" if client_phone else "",
                f"Fax {client_fax}" if client_fax else "",
            )
            if line
        ),
        to_lines=tuple(
            line
            for line in (
                f"To: {doctor_name or 'The ordering practitioner'}",
                f"Fax: {doctor_fax}" if doctor_fax else "",
            )
            if line
        ),
        date=date,
        reference=reference,
        page_count=len(contents),
        fax_back=client_fax,
        note=note,
        contents=tuple(contents),
        notice=notice,
    )


@dataclass(frozen=True, slots=True)
class OrderStatusForm:
    title: str
    client_name: str
    client_lines: tuple[str, ...]
    """Under the client's name: phone and fax."""
    reference: str
    date: str
    to_lines: tuple[str, ...]
    """The doctor: name, fax."""
    about_lines: tuple[str, ...]
    """The patient, shown as on the doctor request, and the order number."""
    intro: str
    items: tuple[FormItem, ...]
    on_file: tuple[tuple[str, str], ...]
    return_text: str
    notice: str
    """A line for a reminder, or empty."""
    cover: CoverSheet | None = None
    """The cover sheet printed before the form. None: the form alone, as before."""
    written: WrittenOrder | None = None
    """The prefilled detailed written order printed after the form, or None."""
    cmn: CmnPage | None = None
    """The certificate of medical necessity page, for a product whose rules need one."""

    @property
    def page_count(self) -> int:
        return 1 + sum(1 for page in (self.cover, self.written, self.cmn) if page is not None)


def with_pages(
    form: OrderStatusForm,
    *,
    note: str,
    written: WrittenOrder | None,
    cmn: CmnPage | None,
    client_phone: str,
    client_fax: str,
    doctor_fax: str,
) -> OrderStatusForm:
    """The form with its cover sheet, and the written order and CMN page when given."""
    cover = cover_sheet(
        client_name=form.client_name,
        client_phone=client_phone,
        client_fax=client_fax,
        doctor_name=form.to_lines[0].removeprefix("To: ") if form.to_lines else "",
        doctor_fax=doctor_fax,
        date=form.date,
        reference=form.reference,
        note=note,
        has_order=written is not None,
        has_cmn=cmn is not None,
        notice=form.notice,
    )
    return replace(form, cover=cover, written=written, cmn=cmn)


def order_status_form(
    *,
    client_name: str,
    client_phone: str,
    client_fax: str,
    doctor_name: str,
    doctor_fax: str,
    reference: str,
    date: str,
    patient_initials: str,
    patient_dob: str,
    order_number: str,
    missing: Sequence[str],
    length_of_need_labels: Iterable[str] = (),
    on_file: Sequence[tuple[str, str]] = (),
    reminder: int = 0,
    final: bool = False,
    lines: Sequence[RequestLine] = (),
    doctor_npi: str = "",
    ordered: Sequence[tuple[str, str]] = (),
) -> OrderStatusForm:
    """The form for one request. The patient is named by initials and date of birth only,
    as on the doctor request. With `lines`, each item carries its reason and what would
    satisfy it, and the lines are what is asked (in place of `missing`). The doctor's NPI
    goes under their name, and `ordered` ((description, HCPCS) of each item) names what
    the doctor ordered: this paper goes to the doctor's office, which may see the items."""
    if not reference:
        raise ValidationError("the form needs its reference")
    if not missing and not lines:
        raise ValidationError("nothing is asked of the doctor on this order")
    lengths = set(length_of_need_labels)
    blank = "________ months (99 = lifetime)"
    items = (
        tuple(
            FormItem(
                line.what,
                blank if line.what in lengths or line.key == f"field:{LENGTH_OF_NEED}" else "",
                line.why,
                line.satisfies,
            )
            for line in lines
        )
        if lines
        else tuple(FormItem(text, blank if text in lengths else "") for text in missing)
    )
    back = f"fax it back to {client_fax}" if client_fax else "fax it back to us"
    call = f" Questions: call {client_phone}." if client_phone else ""
    notice = (
        "FINAL REMINDER. Please send these as soon as you can."
        if final
        else f"Reminder {reminder}. We have not received these yet."
        if reminder
        else ""
    )
    return OrderStatusForm(
        title="ORDER STATUS - ACTION NEEDED",
        client_name=client_name or "Your medical equipment provider",
        client_lines=tuple(
            line
            for line in (
                f"Phone {client_phone}" if client_phone else "",
                f"Fax {client_fax}" if client_fax else "",
            )
            if line
        ),
        reference=reference,
        date=date,
        to_lines=tuple(
            line
            for line in (
                f"To: {doctor_name or 'The ordering physician'}",
                f"NPI: {doctor_npi}" if doctor_npi else "",
                f"Fax: {doctor_fax}" if doctor_fax else "",
            )
            if line
        ),
        about_lines=(
            f"Patient: {patient_initials or 'see order'}"
            + (f", born {patient_dob}" if patient_dob else ""),
            f"Our order: {order_number}",
        ),
        intro=ordered_sentence(ordered) + " To go ahead, we need the items ticked below.",
        items=items,
        on_file=tuple((label, value) for label, value in on_file if value),
        return_text=(
            "Tick each item you send. Sign and date this page, then "
            f"{back} with the documents, this page on top. The reference and the barcode "
            f"file your reply on this order.{call}"
        ),
        notice=notice,
    )


def ordered_sentence(ordered: Sequence[tuple[str, str]]) -> str:
    """ "We received your order for: CPAP device (E0601), full face mask (A7030)." A line
    with no description is named by its code alone. With no items: "We received your
    order." """
    named = [
        f"{_lower_first(words)} ({code})" if words.strip() else code
        for words, code in ordered
        if code.strip()
    ]
    if not named:
        return "We received your order."
    return f"We received your order for: {', '.join(named)}."


def _lower_first(words: str) -> str:
    """ "Full face mask" becomes "full face mask"; "CPAP device" stays as it is."""
    text = " ".join(words.split())
    if len(text) > 1 and text[0].isupper() and text[1].islower():
        return text[0].lower() + text[1:]
    return text


def form_file_name(reference: str) -> str:
    return f"order-status-{reference}.pdf"
