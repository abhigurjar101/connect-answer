"""The resupply employee's confirmation questions, kept as versioned rule sets a person
approves in `rules` (the kind `resupply_questionnaire`, scoped by the questionnaire's key).

A body holds a title, whether it still needs the organization's review, and its questions
in order, each of the kinds resupply's question sets already ask (yes or no, a number, one
of a few choices, a few words) with what an answer does: leave an item out, or hold the
order for a person. Only an approved version is ever asked: the employee copies it into a
resupply question set, so the existing cycle asks it and records the answers as before.

The platform's starter questionnaire (still using, how often, need supplies now, address
changed) ships as a draft marked "needs your review", never approved. The wording and the
answers that hold an order are for the organization's own billing or compliance lead.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, cast

from connect.modules.resupply.domain.questions import (
    MAX_QUESTIONS,
    QUESTION_KINDS,
    Question,
    check_question,
    question_data,
    question_from,
)
from connect.platform.common.errors import ValidationError

QUESTIONNAIRE_RULES = "resupply_questionnaire"
QUESTIONNAIRE_SCOPE = ("questionnaire",)
STARTER_KEY = "starter"
SET_NAME = "Resupply employee questions"
"""The name of the resupply question set an approved version is asked through."""

QUESTIONNAIRE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["title", "questions"],
    "additionalProperties": False,
    "properties": {
        "title": {"type": "string"},
        "needs_review": {"type": "boolean"},
        "questions": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["key", "kind", "text"],
                "properties": {
                    "key": {"type": "string"},
                    "kind": {"enum": list(QUESTION_KINDS)},
                    "text": {"type": "string"},
                    "choices": {"type": "array", "items": {"type": "string"}},
                    "required": {"type": "boolean"},
                    "item_code": {"type": "string"},
                    "skip_on": {"type": "string"},
                    "person_on": {"type": "string"},
                },
            },
        },
    },
}


def questions_of(body: Mapping[str, Any]) -> tuple[Question, ...]:
    raw = body.get("questions")
    if not isinstance(raw, list) or not raw:
        raise ValidationError("a questionnaire needs at least one question")
    items = cast(list[object], raw)
    if len(items) > MAX_QUESTIONS:
        raise ValidationError(f"a questionnaire has at most {MAX_QUESTIONS} questions")
    found: list[Question] = []
    for item in items:
        if not isinstance(item, Mapping):
            raise ValidationError("each question is an object")
        found.append(check_question(question_from(cast(Mapping[str, Any], item)), ()))
    keys = [q.key for q in found]
    if len(set(keys)) != len(keys):
        raise ValidationError("two questions have the same key")
    return tuple(found)


def clean_questionnaire(body: Mapping[str, Any]) -> dict[str, Any]:
    """The body cleaned, or a `ValidationError` (the rule kind's validator)."""
    unknown = set(body) - {"title", "needs_review", "questions"}
    if unknown:
        raise ValidationError(f"a resupply questionnaire has no {sorted(unknown)[0]}")
    title = " ".join(str(body.get("title", "")).split())
    if not title or len(title) > 120:
        raise ValidationError("give the questionnaire a title of at most 120 characters")
    return {
        "title": title,
        "needs_review": bool(body.get("needs_review", False)),
        "questions": [question_data(q) for q in questions_of(body)],
    }


def starter_body() -> dict[str, Any]:
    """The platform's starter questions: a draft that needs the organization's review. Not
    specific to one product; no payer's rule is assumed."""
    return {
        "title": "Starter resupply questions (needs your review)",
        "needs_review": True,
        "questions": [
            {
                "key": "still_using",
                "kind": "yes_no",
                "text": "Are you still using your equipment?",
                "required": True,
                "person_on": "no",
            },
            {
                "key": "usage",
                "kind": "choice",
                "text": "How often do you use it?",
                "choices": ["Every day or night", "Most days", "A few days a week", "Rarely"],
                "required": True,
                "person_on": "Rarely",
            },
            {
                "key": "need_items",
                "kind": "yes_no",
                "text": "Do you need new supplies this time?",
                "required": True,
                "person_on": "no",
            },
            {
                "key": "address_changed",
                "kind": "yes_no",
                "text": "Has your delivery address changed?",
                "required": True,
                "person_on": "yes",
            },
        ],
    }
