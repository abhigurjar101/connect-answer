"""Reviewing how a fax was split: patients, then documents, then pages.

The sorter splits a fax into one case per patient and groups each patient's pages into
documents (`domain/sorting.py`, `domain/orders.py`). A person may then move a page to
another document or another patient, add a patient, change a document's type, and merge or
split documents. Each change here is worked out on a layout: for each case of the fax, its
documents from that fax. The fax file itself never changes; only which case and which
document a page belongs to. Documents a case has from other faxes are never touched.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from uuid import UUID

from connect.modules.intake.domain.orders import Document, DocumentKind
from connect.platform.common.errors import ValidationError

Layout = Mapping[UUID, tuple[Document, ...]]
"""For each case of the fax, its documents from that fax, in page order."""


@dataclass(frozen=True, slots=True)
class Change:
    """A layout after one change, and the cases whose pages changed."""

    layout: dict[UUID, tuple[Document, ...]]
    affected: frozenset[UUID]
    detail: str
    """What was done, in plain words, with no patient detail."""


def own_documents(documents: Sequence[Document], fax_id: UUID) -> tuple[Document, ...]:
    """The documents of a case that are on this fax."""
    return tuple(document for document in documents if document.fax_id in (None, fax_id))


def other_documents(documents: Sequence[Document], fax_id: UUID) -> tuple[Document, ...]:
    """The documents of a case filed from other faxes. A split never changes them."""
    return tuple(document for document in documents if document.fax_id not in (None, fax_id))


def tidy(documents: Sequence[Document]) -> tuple[Document, ...]:
    """Each document's pages in order, empty documents dropped, documents by first page."""
    kept = [
        replace(document, pages=tuple(sorted(set(document.pages))))
        for document in documents
        if document.pages
    ]
    return tuple(sorted(kept, key=lambda document: document.pages[0]))


def where(layout: Layout, page: int) -> tuple[UUID, int]:
    """The case and the document (by position) a page is in."""
    for case_id, documents in layout.items():
        for index, document in enumerate(documents):
            if page in document.pages:
                return case_id, index
    raise ValidationError(f"page {page} is not on this fax's orders")


def _document(layout: Layout, case_id: UUID, index: int) -> Document:
    documents = layout.get(case_id)
    if documents is None:
        raise ValidationError("that order is not from this fax")
    if not 0 <= index < len(documents):
        raise ValidationError("that document is not on the order")
    return documents[index]


def move_page(
    layout: Layout,
    page: int,
    *,
    to_case: UUID,
    to_document: int | None,
    kind: DocumentKind | None = None,
) -> Change:
    """Move one page to a document of a case, or to a new document of `kind` there (the
    page's own kind when not given). A document left with no page is dropped."""
    from_case, from_index = where(layout, page)
    if to_case not in layout:
        raise ValidationError("that order is not from this fax")
    source = layout[from_case][from_index]
    if to_document is not None:
        target = _document(layout, to_case, to_document)
        if from_case == to_case and to_document == from_index:
            raise ValidationError(f"page {page} is already in that document")
    else:
        target = None
    changed = {case_id: list(documents) for case_id, documents in layout.items()}
    changed[from_case][from_index] = replace(
        source, pages=tuple(p for p in source.pages if p != page)
    )
    if target is not None and to_document is not None:
        changed[to_case][to_document] = replace(target, pages=(*target.pages, page))
    else:
        changed[to_case].append(Document(kind or source.kind, (page,)))
    result = {case_id: tidy(documents) for case_id, documents in changed.items()}
    return Change(result, frozenset({from_case, to_case}), f"Page {page} moved")


def add_patient(layout: Layout, pages: Sequence[int], new_case: UUID) -> Change:
    """Take these pages out of their documents into a new case. Each page keeps its kind;
    pages of one kind next to each other make one document."""
    chosen = sorted(set(pages))
    if not chosen:
        raise ValidationError("choose the pages for the new patient")
    if new_case in layout:
        raise ValidationError("that order is already on this fax")
    kinds: dict[int, DocumentKind] = {}
    affected: set[UUID] = {new_case}
    changed = {case_id: list(documents) for case_id, documents in layout.items()}
    for page in chosen:
        case_id, index = where(layout, page)
        kinds[page] = layout[case_id][index].kind
        affected.add(case_id)
        document = changed[case_id][index]
        changed[case_id][index] = replace(
            document, pages=tuple(p for p in document.pages if p != page)
        )
    total = sum(len(document.pages) for documents in layout.values() for document in documents)
    if len(chosen) >= total:
        raise ValidationError("leave at least one page with the patients already found")
    grouped: list[Document] = []
    for page in chosen:
        last = grouped[-1] if grouped else None
        if last is not None and last.kind == kinds[page] and last.pages[-1] == page - 1:
            grouped[-1] = replace(last, pages=(*last.pages, page))
        else:
            grouped.append(Document(kinds[page], (page,)))
    changed[new_case] = grouped
    result = {case_id: tidy(documents) for case_id, documents in changed.items()}
    return Change(result, frozenset(affected), f"A new patient was added with {_pages(chosen)}")


def retype(layout: Layout, case_id: UUID, index: int, kind: DocumentKind) -> Change:
    document = _document(layout, case_id, index)
    if document.kind == kind:
        raise ValidationError("the document already has that type")
    changed = {key: list(documents) for key, documents in layout.items()}
    changed[case_id][index] = replace(document, kind=kind)
    result = {key: tidy(documents) for key, documents in changed.items()}
    return Change(result, frozenset({case_id}), f"The document on {_pages(document.pages)} retyped")


def merge(layout: Layout, case_id: UUID, first: int, second: int) -> Change:
    """Two documents of one case become one, with the first one's type."""
    if first == second:
        raise ValidationError("choose two different documents")
    one = _document(layout, case_id, first)
    two = _document(layout, case_id, second)
    changed = {key: list(documents) for key, documents in layout.items()}
    changed[case_id][first] = replace(one, pages=(*one.pages, *two.pages))
    changed[case_id][second] = replace(two, pages=())
    result = {key: tidy(documents) for key, documents in changed.items()}
    return Change(result, frozenset({case_id}), "Two documents merged into one")


def divide(layout: Layout, case_id: UUID, index: int, at_page: int) -> Change:
    """Split a document in two: the pages before `at_page` stay, the rest become a new
    document of the same type."""
    document = _document(layout, case_id, index)
    before = tuple(page for page in document.pages if page < at_page)
    after = tuple(page for page in document.pages if page >= at_page)
    if not before or not after:
        raise ValidationError("choose a page inside the document, after its first page")
    changed = {key: list(documents) for key, documents in layout.items()}
    changed[case_id][index] = replace(document, pages=before)
    changed[case_id].append(Document(document.kind, after))
    result = {key: tidy(documents) for key, documents in changed.items()}
    return Change(result, frozenset({case_id}), f"A document split at page {at_page}")


def _pages(pages: Sequence[int]) -> str:
    numbers = sorted(set(pages))
    if len(numbers) == 1:
        return f"page {numbers[0]}"
    return "pages " + ", ".join(str(n) for n in numbers[:-1]) + f" and {numbers[-1]}"
