"""CMN question sets, a paper shared by several orders, and draft prescriptions.

Question sets: the questions a certificate of medical necessity or a guide sheet asks, in
plain English. Built-in sets (oxygen, infusion pump information, CPAP guide sheet) live in
code and are this product's own wording, not a copy of any government form; a client adds
its own sets. A paper's answers are sealed in the order's medical part with the paper's
other content (`PaperMedical.answers`), keyed by question, with the set's key under
`SET_KEY`; the printed CMN shows the questions and answers.

Links: a paper (a CMN, a prescription) of one order may be used by other orders of the
same contact ("conjoined"), for the whole order or one item of it. The linked order's
paperwork then counts the paper. Unlinking keeps the row with who and when. When the paper
is recertified or revised, its links move to the new paper.

Rx drafts: a prescription a person prepares for a prescriber to sign, per contact and,
when it is for one, per order. What it says (lines, diagnoses, settings, notes) is sealed
where it is stored. It is printed for the prescriber, opened in the e-prescribing vendor's
screen (through the `EPrescribing` port; the vendor's screen does the prescribing), then a
person marks it prescribed or cancels it.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, get_args
from uuid import UUID

from connect.modules.orders.domain.orders import clean_diagnoses, clean_npi, clean_text
from connect.platform.common.errors import ConflictError, ValidationError

AnswerKind = Literal["yes_no", "number", "text", "choice", "date"]
ANSWER_KINDS: tuple[AnswerKind, ...] = get_args(AnswerKind)

SET_KEY = "_question_set"
"""The answer under which a paper keeps the key of its question set."""
MAX_QUESTIONS = 45
"""A paper keeps at most 50 answers; the set's key is one of them."""
MAX_ANSWER = 500

_KEY = re.compile(r"^[a-z][a-z0-9_]{0,39}$")


@dataclass(frozen=True, slots=True)
class Question:
    key: str
    text: str
    kind: AnswerKind = "text"
    choices: tuple[str, ...] = ()
    section: str = ""
    """A heading the question is printed under, such as "Section B"."""


@dataclass(frozen=True, slots=True)
class QuestionSet:
    key: str
    title: str
    questions: tuple[Question, ...]
    paper_kind: str = ""
    """The paperwork kind it is for (a code of `paperwork_kind`); empty: any."""
    built_in: bool = False
    active: bool = True
    updated_at: datetime | None = None
    updated_by: UUID | None = None


def _yn(key: str, text: str, section: str) -> Question:
    return Question(key, text, "yes_no", section=section)


BUILT_IN: tuple[QuestionSet, ...] = (
    QuestionSet(
        key="oxygen_cmn",
        title="Oxygen certificate of medical necessity",
        paper_kind="CMN",
        built_in=True,
        questions=(
            Question(
                "test_result",
                "Arterial blood gas (mm Hg) or oxygen saturation (%) result",
                "text",
                section="Testing",
            ),
            Question("test_date", "Date of the test", "date", section="Testing"),
            Question(
                "test_condition",
                "When was the test done?",
                "choice",
                ("At rest", "During exercise", "During sleep"),
                "Testing",
            ),
            _yn(
                "test_inpatient",
                "Was the test done within two days before an inpatient discharge?",
                "Testing",
            ),
            _yn(
                "portable_needed",
                "Is the patient mobile in the home and needs portable oxygen?",
                "Need",
            ),
            Question(
                "flow_rate",
                "Highest oxygen flow rate prescribed (litres a minute)",
                "number",
                section="Need",
            ),
            Question(
                "flow_over_4",
                "If over 4 litres a minute, the test result on 4 litres",
                "text",
                section="Need",
            ),
            _yn(
                "edema",
                "Does the patient have dependent edema from congestive heart failure?",
                "Need",
            ),
            _yn("cor_pulmonale", "Is there cor pulmonale or pulmonary hypertension?", "Need"),
            Question("hematocrit", "Hematocrit (%), when over 56", "number", section="Need"),
            Question(
                "length_of_need", "Length of need in months (99 for life)", "number", section="Need"
            ),
        ),
    ),
    QuestionSet(
        key="infusion_dif",
        title="External infusion pump information form",
        paper_kind="CMN",
        built_in=True,
        questions=(
            Question("drug", "Drug given through the pump", "text", section="Therapy"),
            Question(
                "route",
                "How it is given",
                "choice",
                ("Intravenous", "Subcutaneous", "Epidural", "Other"),
                "Therapy",
            ),
            Question(
                "method", "Method of giving it", "choice", ("Continuous", "Intermittent"), "Therapy"
            ),
            Question("hours_per_day", "Hours a day it is infused", "number", section="Therapy"),
            Question("days_per_week", "Days a week it is infused", "number", section="Therapy"),
            _yn("other_tried", "Were other ways of giving the drug tried or considered?", "Need"),
            Question(
                "length_of_need", "Length of need in months (99 for life)", "number", section="Need"
            ),
        ),
    ),
    QuestionSet(
        key="cpap_guide",
        title="CPAP guide sheet",
        paper_kind="",
        built_in=True,
        questions=(
            Question("study_date", "Date of the sleep study", "date", section="Sleep study"),
            Question(
                "study_type", "Kind of study", "choice", ("In a lab", "At home"), "Sleep study"
            ),
            Question(
                "ahi", "Apnea-hypopnea index (events an hour)", "number", section="Sleep study"
            ),
            _yn("face_to_face", "Was the patient seen face to face before the study?", "Visit"),
            Question("pressure", "Pressure prescribed (cm H2O)", "text", section="Settings"),
            Question("mask", "Mask kind and size", "text", section="Settings"),
            _yn("humidifier", "Is a heated humidifier prescribed?", "Settings"),
            _yn("follow_up", "Is a follow-up visit planned within 31 to 91 days?", "Follow-up"),
        ),
    ),
)
BUILT_IN_KEYS = frozenset(s.key for s in BUILT_IN)


def answer_kind_of(value: object) -> AnswerKind:
    for kind in ANSWER_KINDS:
        if kind == value:
            return kind
    raise ValidationError(f"{value} is not a kind of answer")


def clean_question_set(found: QuestionSet) -> QuestionSet:
    key = found.key.strip().lower()
    if not _KEY.match(key):
        raise ValidationError("a set's key is lower case letters, digits and _, up to 40")
    if key in BUILT_IN_KEYS:
        raise ValidationError("that key is a built-in set's")
    title = clean_text(found.title, 120)
    if not title:
        raise ValidationError("name the question set")
    if not 1 <= len(found.questions) <= MAX_QUESTIONS:
        raise ValidationError(f"a set has 1 to {MAX_QUESTIONS} questions")
    seen: set[str] = set()
    questions: list[Question] = []
    for q in found.questions:
        qkey = q.key.strip().lower()
        if not _KEY.match(qkey):
            raise ValidationError("a question's key is lower case letters, digits and _")
        if qkey in seen:
            raise ValidationError(f"{qkey} is given twice")
        seen.add(qkey)
        text = clean_text(q.text, 300)
        if not text:
            raise ValidationError(f"write the question for {qkey}")
        kind = answer_kind_of(q.kind)
        choices = tuple(dict.fromkeys(clean_text(c, 60) for c in q.choices if c.strip()))
        if kind == "choice" and not choices:
            raise ValidationError(f"list the choices for {qkey}")
        if kind != "choice" and choices:
            raise ValidationError(f"{qkey} takes no choices")
        questions.append(Question(qkey, text, kind, choices, clean_text(q.section, 60)))
    return QuestionSet(
        key=key,
        title=title,
        questions=tuple(questions),
        paper_kind=found.paper_kind.strip().upper(),
        active=found.active,
        updated_at=found.updated_at,
        updated_by=found.updated_by,
    )


def clean_set_answers(questions: QuestionSet, values: Mapping[str, str]) -> dict[str, str]:
    """The answers to a set's questions, each checked by its kind, with the set's key."""
    by_key = {q.key: q for q in questions.questions}
    found: dict[str, str] = {SET_KEY: questions.key}
    for key, raw in values.items():
        q = by_key.get(key)
        if q is None:
            raise ValidationError(f"{key} is not a question of {questions.title}")
        text = clean_text(raw, MAX_ANSWER)
        if not text:
            continue
        if q.kind == "yes_no" and text not in ("yes", "no"):
            raise ValidationError(f"answer yes or no: {q.text}")
        if q.kind == "number":
            try:
                float(text)
            except ValueError:
                raise ValidationError(f"answer with a number: {q.text}") from None
        if q.kind == "choice" and text not in q.choices:
            raise ValidationError(f"choose an answer from the list: {q.text}")
        if q.kind == "date" and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
            raise ValidationError(f"answer with a date: {q.text}")
        found[key] = text
    return found


# ---- links -----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class PaperLink:
    """A paper of one order used by another order (for the whole order, or one item)."""

    id: UUID
    tenant_id: UUID
    paper_id: UUID
    order_id: UUID
    linked_at: datetime
    item_id: UUID | None = None
    linked_by: UUID | None = None
    unlinked_at: datetime | None = None
    unlinked_by: UUID | None = None

    @property
    def live(self) -> bool:
        return self.unlinked_at is None


# ---- Rx drafts -------------------------------------------------------------------------------

RxStatus = Literal["draft", "prescribed", "cancelled"]
RX_STATUSES: tuple[RxStatus, ...] = get_args(RxStatus)
MAX_RX_LINES = 20


@dataclass(frozen=True, slots=True)
class RxLine:
    item: str
    """What is prescribed, in words or a code (`CPAP device`, `E0601`)."""
    directions: str = ""
    quantity: str = ""
    refills: int = 0


@dataclass(frozen=True, slots=True)
class RxBody:
    """What the draft says. Sealed where it is stored."""

    lines: tuple[RxLine, ...] = ()
    diagnoses: tuple[str, ...] = ()
    settings: str = ""
    """Device settings in the prescriber's words, such as a pressure."""
    length_of_need_months: int | None = None
    notes: str = ""


@dataclass(frozen=True, slots=True)
class RxDraft:
    id: UUID
    tenant_id: UUID
    contact_id: UUID
    status: RxStatus
    body: RxBody
    created_at: datetime
    updated_at: datetime
    order_id: UUID | None = None
    prescriber_id: UUID | None = None
    """A person of `directory`, by id with no key."""
    prescriber_name: str = ""
    prescriber_npi: str = ""
    document_id: UUID | None = None
    """The last print, a document of the order or contact."""
    handed_at: datetime | None = None
    """When it was last opened in the e-prescribing vendor's screen."""
    closed_at: datetime | None = None
    closed_by: UUID | None = None
    close_note: str = ""
    external_ref: str = ""
    created_by: UUID | None = None
    updated_by: UUID | None = None


def clean_rx_body(body: RxBody) -> RxBody:
    if not 1 <= len(body.lines) <= MAX_RX_LINES:
        raise ValidationError(f"a prescription has 1 to {MAX_RX_LINES} lines")
    lines: list[RxLine] = []
    for line in body.lines:
        item = clean_text(line.item, 200)
        if not item:
            raise ValidationError("name what each line prescribes")
        if not 0 <= line.refills <= 99:
            raise ValidationError(f"refills for {item} are from 0 to 99")
        lines.append(
            RxLine(
                item, clean_text(line.directions, 500), clean_text(line.quantity, 40), line.refills
            )
        )
    months = body.length_of_need_months
    if months is not None and not 1 <= months <= 99:
        raise ValidationError("the length of need is 1 to 99 months (99 for life)")
    return RxBody(
        lines=tuple(lines),
        diagnoses=clean_diagnoses(list(body.diagnoses), "the prescription"),
        settings=clean_text(body.settings, 500),
        length_of_need_months=months,
        notes=clean_text(body.notes, 1000),
    )


def clean_prescriber(name: str, npi: str) -> tuple[str, str]:
    return clean_text(name, 120), clean_npi(npi)


def check_open(draft: RxDraft) -> None:
    if draft.status != "draft":
        raise ConflictError("this prescription is no longer a draft")
