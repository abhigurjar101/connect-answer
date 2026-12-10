"""Question sets: what is asked before a resupply ships, and what an answer does.

A client keeps question sets. Each is for some of its items (by code; none means every
item), for one payer (none means every payer) and for some order types (none means every
order type), and holds up to twenty questions. A cycle asks every active set that applies
to its items, the contact's payer and the order type of the order it makes, in order.
An answer is cleaned by the question's kind (yes or no, a number, one of a few choices, or
a few words) and may do one thing to the order:

- `skip_item`: an answer that means "not this item" leaves the question's item out;
- `needs_person`: an answer that needs a person (a mask that no longer fits) holds the
  order until a person has looked and released it.

Code decides; nothing here guesses at what an answer meant. Answers are kept sealed.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, get_args
from uuid import UUID

from connect.modules.resupply.domain.programs import clean_code, clean_name
from connect.platform.common.errors import ValidationError

QuestionKind = Literal["yes_no", "number", "choice", "text"]
QUESTION_KINDS: tuple[QuestionKind, ...] = get_args(QuestionKind)
Effect = Literal["none", "skip_item", "needs_person"]
AnsweredBy = Literal["person", "contact"]

MAX_QUESTIONS = 20
MAX_CHOICES = 6
MAX_TEXT = 300
MAX_NUMBER = 999
_KEY = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
_YES = frozenset({"yes", "y", "yeah", "yep", "1"})
_NO = frozenset({"no", "n", "nope", "2"})


@dataclass(frozen=True, slots=True)
class Question:
    key: str
    """Stable within its set, such as `mask_fits`."""
    text: str
    """What the contact is asked, in the client's words."""
    kind: QuestionKind = "yes_no"
    choices: tuple[str, ...] = ()
    """For a choice: what may be answered, in order (a reply may give its number)."""
    required: bool = True
    item_code: str = ""
    """The item the question is about, for `skip_on`."""
    skip_on: str = ""
    """The answer that leaves `item_code` out of the order."""
    person_on: str = ""
    """The answer that holds the order until a person has looked."""


@dataclass(frozen=True, slots=True)
class QuestionSet:
    id: UUID
    tenant_id: UUID
    name: str
    questions: tuple[Question, ...]
    created_at: datetime
    updated_at: datetime
    codes: tuple[str, ...] = ()
    """The items it is for; empty for every item."""
    payer_id: str = ""
    """The payer it is for; empty for every payer."""
    order_types: tuple[str, ...] = ()
    """The order types it is for (codes of orders' `order_type` list); empty for every
    order type."""
    active: bool = True
    created_by: UUID | None = None
    updated_by: UUID | None = None

    def question(self, key: str) -> Question | None:
        return next((q for q in self.questions if q.key == key), None)


@dataclass(frozen=True, slots=True)
class Answer:
    """One answer on a cycle, as recorded. The answer is sealed where it is stored."""

    id: UUID
    tenant_id: UUID
    cycle_id: UUID
    question_set_id: UUID
    question_key: str
    question: str
    """The question as it was asked."""
    answer: str
    effect: Effect
    answered_by: AnsweredBy
    answered_at: datetime
    item_code: str = ""
    by_user: UUID | None = None
    reference: str = ""
    """How it came: a text reply's message id, a call."""


def _choice_text(value: str) -> str:
    return " ".join(value.split())[:60]


def check_question(question: Question, codes: Sequence[str]) -> Question:
    key = question.key.strip().lower()
    if not _KEY.match(key):
        raise ValidationError("a question's key is lower case letters, digits and _")
    text = " ".join(question.text.split())
    if not text:
        raise ValidationError("write the question")
    if len(text) > 300:
        raise ValidationError("a question is at most 300 characters")
    if question.kind not in QUESTION_KINDS:
        raise ValidationError(f"{question.kind} is not a kind of question")
    choices = tuple(c for c in (_choice_text(c) for c in question.choices) if c)
    if question.kind == "choice":
        if not 2 <= len(choices) <= MAX_CHOICES:
            raise ValidationError(f"a choice question has 2 to {MAX_CHOICES} choices")
        if len({c.lower() for c in choices}) != len(choices):
            raise ValidationError("a choice is given twice")
    elif choices:
        raise ValidationError("only a choice question has choices")
    item = clean_code(question.item_code) if question.item_code.strip() else ""
    if item and codes and item not in codes:
        raise ValidationError(f"{item} is not one of the set's items")
    draft = Question(key=key, text=text, kind=question.kind, choices=choices)
    skip = clean_answer(draft, question.skip_on) if question.skip_on.strip() else ""
    person = clean_answer(draft, question.person_on) if question.person_on.strip() else ""
    if skip and not item:
        raise ValidationError("name the item an answer leaves out")
    if skip and question.kind == "text":
        raise ValidationError("a few words cannot leave an item out; use yes or no or a choice")
    if person and question.kind == "text":
        raise ValidationError("a few words cannot hold an order; use yes or no or a choice")
    return Question(
        key=key,
        text=text,
        kind=question.kind,
        choices=choices,
        required=question.required,
        item_code=item,
        skip_on=skip,
        person_on=person,
    )


def check_question_set(found: QuestionSet) -> QuestionSet:
    codes = tuple(dict.fromkeys(clean_code(c) for c in found.codes))
    questions = tuple(check_question(q, codes) for q in found.questions)
    if not questions:
        raise ValidationError("a question set needs at least one question")
    if len(questions) > MAX_QUESTIONS:
        raise ValidationError(f"a question set has at most {MAX_QUESTIONS} questions")
    keys = [q.key for q in questions]
    if len(set(keys)) != len(keys):
        raise ValidationError("two questions have the same key")
    payer = " ".join(found.payer_id.split())
    if len(payer) > 80:
        raise ValidationError("a payer id is at most 80 characters")
    order_types = tuple(dict.fromkeys(clean_order_type(t) for t in found.order_types if t.strip()))
    if len(order_types) > 20:
        raise ValidationError("a question set is for at most 20 order types")
    return QuestionSet(
        id=found.id,
        tenant_id=found.tenant_id,
        name=clean_name(found.name),
        questions=questions,
        created_at=found.created_at,
        updated_at=found.updated_at,
        codes=codes,
        payer_id=payer,
        order_types=order_types,
        active=found.active,
        created_by=found.created_by,
        updated_by=found.updated_by,
    )


def clean_order_type(value: str) -> str:
    code = "".join(value.split()).upper()
    if not code or len(code) > 40:
        raise ValidationError("an order type is 1 to 40 characters")
    return code


def applies(found: QuestionSet, codes: Sequence[str], payer_id: str, order_type: str = "") -> bool:
    """Whether a set is asked of a cycle with these items, this payer and an order of this
    type."""
    if not found.active:
        return False
    if found.payer_id and found.payer_id != payer_id:
        return False
    if found.order_types and order_type.upper() not in found.order_types:
        return False
    return not found.codes or bool(set(found.codes) & set(codes))


def clean_answer(question: Question, value: str) -> str:
    """The answer in its plain form (`yes`, `no`, a number, the choice's own words, a few
    words), or a `ValidationError` saying what the question takes."""
    text = " ".join(str(value).split()).strip().strip(".!").strip()
    if not text:
        raise ValidationError("give an answer")
    lower = text.lower()
    if question.kind == "yes_no":
        if lower in _YES:
            return "yes"
        if lower in _NO:
            return "no"
        raise ValidationError("answer yes or no")
    if question.kind == "number":
        if not text.isdigit() or int(text) > MAX_NUMBER:
            raise ValidationError(f"answer with a number from 0 to {MAX_NUMBER}")
        return str(int(text))
    if question.kind == "choice":
        if text.isdigit() and 1 <= int(text) <= len(question.choices):
            return question.choices[int(text) - 1]
        for choice in question.choices:
            if choice.lower() == lower:
                return choice
        raise ValidationError("answer with one of the choices")
    if len(text) > MAX_TEXT:
        raise ValidationError(f"an answer is at most {MAX_TEXT} characters")
    return text


def effect_of(question: Question, answer: str) -> Effect:
    if question.person_on and answer.lower() == question.person_on.lower():
        return "needs_person"
    if question.skip_on and answer.lower() == question.skip_on.lower():
        return "skip_item"
    return "none"


def prompt(question: Question) -> str:
    """The question as it is texted, with how to answer."""
    if question.kind == "yes_no":
        return f"{question.text} Reply YES or NO."
    if question.kind == "number":
        return f"{question.text} Reply with a number."
    if question.kind == "choice":
        options = ", ".join(f"{n} for {c}" for n, c in enumerate(question.choices, start=1))
        return f"{question.text} Reply {options}."
    return f"{question.text} Reply with a few words."


def pending(
    sets: Sequence[QuestionSet], answered: Mapping[tuple[UUID, str], Answer]
) -> tuple[QuestionSet, Question] | None:
    """The next required question with no answer yet, in order."""
    for found in sets:
        for question in found.questions:
            if question.required and (found.id, question.key) not in answered:
                return found, question
    return None


def kind_of(value: str) -> QuestionKind:
    for kind in QUESTION_KINDS:
        if kind == value:
            return kind
    raise ValidationError(f"{value[:20]} is not a kind of question")


def question_from(data: Mapping[str, Any]) -> Question:
    kind = str(data.get("kind", "yes_no"))
    return Question(
        key=str(data.get("key", "")),
        text=str(data.get("text", "")),
        kind=kind_of(kind) if kind in QUESTION_KINDS else "text",
        choices=tuple(str(c) for c in data.get("choices", ()) or ()),
        required=bool(data.get("required", True)),
        item_code=str(data.get("item_code", "")),
        skip_on=str(data.get("skip_on", "")),
        person_on=str(data.get("person_on", "")),
    )


def question_data(question: Question) -> dict[str, Any]:
    return {
        "key": question.key,
        "text": question.text,
        "kind": question.kind,
        "choices": list(question.choices),
        "required": question.required,
        "item_code": question.item_code,
        "skip_on": question.skip_on,
        "person_on": question.person_on,
    }


# ---- what a text reply to the ask means ---------------------------------------------------

AskReply = Literal["send", "not_now", "none"]
_SEND = frozenset({"1", "yes", "y", "send"})
_NOT_NOW = frozenset({"2", "later", "not now", "wait"})
_NONE = frozenset({"3", "no", "n", "none", "nothing"})


def ask_reply(text: str) -> AskReply | None:
    """A reply to the ask: 1 sends the usual supplies, 2 waits, 3 needs nothing this time.
    Anything else is not understood: a person reads it."""
    said = " ".join(text.split()).strip().strip(".!").strip().lower()
    if said in _SEND:
        return "send"
    if said in _NOT_NOW:
        return "not_now"
    if said in _NONE:
        return "none"
    return None
