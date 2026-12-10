"""What a person checks on an order: each qualification requirement with its evidence and
any mark a person made, the place on the page a value came from, and pages classified by
hand."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from uuid import UUID

from connect.modules.intake.domain.case import (
    Case,
    RuleCheck,
    RuleMark,
    requirement_id,
)
from connect.modules.intake.domain.extraction import Box, Page, locate
from connect.modules.intake.domain.orders import Document, DocumentKind, PageLabel
from connect.modules.intake.domain.rules import Qualification, question_name
from connect.platform.common.errors import ValidationError

MAX_NOTE = 300


def rule_checks(qualification: Qualification) -> tuple[RuleCheck, ...]:
    """Each requirement once, with the products that ask for it and Intake's own result. A
    person's mark is not in it: Intake's word is kept apart from the person's."""
    found: dict[str, RuleCheck] = {}
    for check in qualification.checks:
        requirement = check.requirement
        key = requirement_id(requirement.kind, requirement.key)
        own = check.passed if check.own is None else check.own
        # Intake's own result, before any mark: a mark is kept apart.
        result = check.result or ("pass" if own else "fail")
        before = found.get(key)
        if before is None:
            found[key] = RuleCheck(
                requirement.kind,
                requirement.key,
                requirement.label,
                (check.hcpcs,),
                own,
                result=result,
                why=check.why,
                counts=check.counts,
            )
        else:
            worst = max((before.outcome, result), key=_RESULT_RANK.__getitem__)
            found[key] = replace(
                before,
                hcpcs=tuple(dict.fromkeys((*before.hcpcs, check.hcpcs))),
                passed=before.passed and own,
                result=worst,
                why=before.why if worst == before.outcome else check.why,
                counts=before.counts or check.counts,
            )
    return tuple(found.values())


_RESULT_RANK: dict[str, int] = {"pass": 0, "needs_review": 1, "fail": 2}


def result_of(check: RuleCheck, marks: Sequence[RuleMark]) -> bool:
    """The result that counts: a person's mark when there is one, otherwise Intake's."""
    mark = next((m for m in marks if m.requirement == check.id), None)
    return check.passed if mark is None else mark.passed


def clean_note(note: str) -> str:
    """The short reason a person gives for a mark."""
    text = " ".join(note.split())
    if not text:
        raise ValidationError("say why, in a few words")
    if len(text) > MAX_NOTE:
        raise ValidationError(f"keep the reason under {MAX_NOTE} characters")
    return text


@dataclass(frozen=True, slots=True)
class Evidence:
    """Where on the fax a requirement was met, or why it was not."""

    quote: str
    """The words on the page, for a field or a finding. Empty for a document."""
    page: int
    """The page to open. 0 when nothing was found."""
    box: tuple[float, float, float, float] | None
    pages: tuple[int, ...] = ()
    """For a document: every page of it."""
    fax_id: UUID | None = None
    """The fax `page` is on, when it is not the case's own fax."""
    page_faxes: tuple[UUID | None, ...] = ()
    """For a document: the fax of each of `pages`, None for the case's own fax."""


def _field_for(check: RuleCheck) -> str:
    if check.kind == "field":
        return check.key
    if check.kind == "finding":
        return f"finding:{check.key}"
    if check.kind == "question":
        return question_name(check.key)
    return "signed_date"


def evidence(check: RuleCheck, case: Case) -> Evidence:
    """The evidence for one requirement, from what the case holds."""
    if check.kind == "document":
        found = [
            (page, document.fax_id)
            for document in case.documents
            if document.kind == check.key
            for page in document.pages
        ]
        pages = tuple(page for page, _fax in found)
        faxes = tuple(fax for _page, fax in found)
        return Evidence(
            "", pages[0] if pages else 0, None, pages, faxes[0] if faxes else None, faxes
        )
    value = next((v for v in case.values if v.name == _field_for(check)), None)
    if value is None:
        return Evidence("", 0, None)
    return Evidence(value.quote, value.page if value.quote else 0, value.box, fax_id=value.fax_id)


def find_place(pages: Sequence[Page], quote: str, hint: int = 0) -> tuple[int, Box] | None:
    """The page and the box a quote came from. The page it was read from is tried first,
    then the others in order. None when the words are on no page."""
    if not quote.strip():
        return None
    ordered = sorted(pages, key=lambda page: (page.number != hint, page.number))
    for page in ordered:
        box = locate(page, quote)
        if box is not None:
            return page.number, box
    return None


def relabel(
    documents: Sequence[Document], page: int, kind: DocumentKind, fax_id: UUID | None = None
) -> tuple[Document, ...]:
    """The case's documents with one page given another kind. Pages next to each other of
    the same kind become one document, as when the fax was sorted. The page is one of the
    case's own fax, or with `fax_id` one of a fax filed on the order later; the documents
    of every other fax are kept as they are."""
    filed = tuple(document for document in documents if document.fax_id != fax_id)
    documents = [document for document in documents if document.fax_id == fax_id]
    labels = [
        PageLabel(number, kind if number == page else document.kind)
        for document in documents
        for number in document.pages
    ]
    if not any(label.page == page for label in labels):
        raise ValidationError("that page is not part of this order")
    numbers = sorted(label.page for label in labels)
    # Group in the order of the pages, keeping only this case's pages.
    grouped: list[Document] = []
    by_page: dict[int, DocumentKind] = {label.page: label.kind for label in labels}
    for number in numbers:
        last = grouped[-1] if grouped else None
        here = by_page[number]
        if last and here == last.kind and last.pages[-1] == number - 1:
            grouped[-1] = Document(last.kind, (*last.pages, number), fax_id)
        else:
            grouped.append(Document(here, (number,), fax_id))
    return (*grouped, *filed) if fax_id is None else (*filed, *grouped)
